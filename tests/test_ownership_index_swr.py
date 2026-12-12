"""The Plex ownership index never makes a request wait once one is held (first Home load after an idle spell).
Stale: the held index answers at once and ONE background refresh replaces it. Concurrent builds share one walk."""
import threading
import time

import pytest

from app import plex_service as ps


def _svc(monkeypatch, walk_s=0.0, fail=False):
    svc = ps.PlexService('http://plex.invalid', 'x')
    # per-instance state (the class-level lock is shared, as in production)
    svc.walks = 0
    gate = threading.Event()
    gate.set()

    def sections():
        return [{'id': '1', 'type': 'movie', 'title': 'Films'}]

    def movies(section_id, limit=200, offset=0, timeout=30):
        svc.walks += 1
        gate.wait(5)
        if walk_s:
            time.sleep(walk_s)
        if fail:
            raise RuntimeError('plex down')
        return {'movies': [{'title': f'Film {svc.walks}', 'year': 2020, 'ratingKey': 1}], 'has_more': False}

    monkeypatch.setattr(svc, 'get_sections_lean', sections)
    monkeypatch.setattr(svc, 'get_all_movies', movies)
    svc.gate = gate
    return svc


def _wait(pred, s=3.0):
    end = time.time() + s
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_first_build_blocks_then_fresh_index_is_reused(monkeypatch):
    svc = _svc(monkeypatch)
    a = svc.build_ownership_index()
    b = svc.build_ownership_index()
    assert a is b and svc.walks == 1


def test_stale_index_answers_at_once_and_refreshes_once_in_background(monkeypatch):
    svc = _svc(monkeypatch, walk_s=0.4)
    first = svc.build_ownership_index()
    svc._ownership_index_ts = time.time() - 10_000          # long past the 5-minute TTL
    t0 = time.time()
    got = [svc.build_ownership_index() for _ in range(5)]
    assert time.time() - t0 < 0.2                             # nobody waited for the 0.4 s walk
    assert all(g is first for g in got)                       # the held index answered
    assert _wait(lambda: svc._ownership_index is not first)  # then the refresh replaced it
    assert svc.walks == 2                                     # one refresh for five callers
    assert svc.build_ownership_index() is svc._ownership_index
    assert svc.walks == 2


def test_concurrent_first_callers_share_one_walk(monkeypatch):
    svc = _svc(monkeypatch, walk_s=0.3)
    out = []
    ts = [threading.Thread(target=lambda: out.append(svc.build_ownership_index())) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert svc.walks == 1 and len(out) == 4 and all(o is out[0] for o in out)


def test_force_builds_fresh_and_waits(monkeypatch):
    svc = _svc(monkeypatch)
    first = svc.build_ownership_index()
    forced = svc.build_ownership_index(force=True)
    assert forced is not first and svc.walks == 2
    assert svc.build_ownership_index() is forced


def test_force_does_not_accept_a_build_that_began_before_it(monkeypatch):
    svc = _svc(monkeypatch, walk_s=0.4)
    svc.build_ownership_index()
    svc._ownership_index_ts = time.time() - 10_000
    svc.build_ownership_index()                               # starts the background refresh (walk 2)
    time.sleep(0.1)
    forced = svc.build_ownership_index(force=True)           # asked after that walk began: needs its own (walk 3)
    assert svc.walks == 3
    assert svc._ownership_index is forced


def test_failed_refresh_keeps_serving_the_held_index_and_pauses(monkeypatch):
    svc = _svc(monkeypatch)
    first = svc.build_ownership_index()
    svc._ownership_index_ts = time.time() - 10_000
    monkeypatch.setattr(svc, 'get_all_movies', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('down')))
    assert svc.build_ownership_index() is first
    assert _wait(lambda: not svc._ownership_refreshing)
    assert svc._ownership_refresh_after > time.time()
    assert svc.build_ownership_index() is first               # still served; no new refresh inside the pause
    assert not svc._ownership_refreshing


def test_start_ownership_warm_runs_once(monkeypatch):
    from app import cache_updater as cu
    calls = []
    monkeypatch.setattr(cu, '_ownership_warm_started', False)
    monkeypatch.setattr(ps.plex_service, 'build_ownership_index', lambda force=False: calls.append(force) or {})
    import types
    monkeypatch.setattr(cu, 'time', types.SimpleNamespace(sleep=lambda s: threading.Event().wait(30), time=time.time))   # park the loop after one build
    assert cu.start_ownership_warm(5) is True
    assert cu.start_ownership_warm(5) is False
    assert _wait(lambda: calls == [False])


# ------------------------------------------------------------------ a library Plex doesn't answer for

def _xml_svc(monkeypatch, down):
    """A service over a fake Plex with two movie libraries and a show one; *down* holds the paths that fail."""
    import xml.etree.ElementTree as ET
    svc = ps.PlexService('http://plex.invalid', 'x')
    svc._ownership_index, svc._ownership_index_ts, svc._ownership_refresh_after = None, 0, 0
    kinds = {'1': 'movie', '2': 'movie', '3': 'show'}

    def get(path, params=None, timeout=15):
        if path in down:
            return None
        if path == '/library/sections':
            return ET.fromstring('<M>' + ''.join(f'<Directory key="{k}" type="{v}" title="Lib {k}"/>'
                                                 for k, v in kinds.items()) + '</M>')
        sid = path.split('/')[3]
        tag = 'Video' if kinds[sid] == 'movie' else 'Directory'
        return ET.fromstring(f'<M totalSize="1"><{tag} ratingKey="{sid}" title="Title {sid}" year="2020"/></M>')
    monkeypatch.setattr(svc, '_get', get)
    return svc


@pytest.mark.parametrize('path', ['/library/sections', '/library/sections/2/all', '/library/sections/3/all'])
def test_a_library_that_does_not_answer_never_replaces_the_complete_index(monkeypatch, path):
    down = set()
    svc = _xml_svc(monkeypatch, down)
    good = svc.build_ownership_index()
    assert good['complete'] and len(good['movies']) == 2 and len(good['tv']) == 1
    down.add(path)
    assert svc.build_ownership_index(force=True) is good
    svc._ownership_index_ts = time.time() - 10_000
    assert svc.build_ownership_index() is good and svc.ownership_for_grabs() is good
    down.clear()
    fresh = svc.build_ownership_index(force=True)
    assert fresh is not good and fresh['complete']


def test_an_incomplete_first_index_is_shown_but_never_used_to_grab(monkeypatch):
    down = {'/library/sections/2/all'}
    svc = _xml_svc(monkeypatch, down)
    first = svc.build_ownership_index()
    assert first['complete'] is False and list(first['movies']) == ['title 1|2020']
    assert svc.ownership_for_grabs() == {}
    down.clear()
    assert svc.build_ownership_index() is first               # inside the retry pause
    svc._ownership_refresh_after = 0
    svc.build_ownership_index()                               # incomplete: refreshed without waiting for the TTL
    assert _wait(lambda: svc._ownership_index.get('complete'))
    assert len(svc.ownership_for_grabs()['movies']) == 2
