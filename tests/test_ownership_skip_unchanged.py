"""The routine ownership refresh reads Plex's libraries again only when something in them changed, or hourly."""
import time
import types
import xml.etree.ElementTree as ET

import pytest

from app import cache_updater, plex_service as ps


@pytest.fixture
def plex(monkeypatch):
    """A fake Plex with a movie and a show library. walks counts the full reads."""
    svc = ps.PlexService('http://plex.invalid', 'x')
    lib = {'1': {'type': 'movie', 'counter': 10, 'titles': ['A', 'B']},
           '2': {'type': 'show', 'counter': 20, 'titles': ['S']}}
    state = types.SimpleNamespace(svc=svc, lib=lib, walks=0, down=set(), during_walk=None)

    def get(path, params=None, timeout=15):
        if path in state.down:
            return None
        if path == '/library/sections':
            return ET.fromstring('<M>' + ''.join(
                f'<Directory key="{k}" type="{v["type"]}" title="L{k}"'
                + (f' contentChangedAt="{v["counter"]}"' if v['counter'] else '') + '/>' for k, v in lib.items())
                + '<Directory key="9" type="artist" title="Music" contentChangedAt="1"/></M>')
        key = path.split('/')[3]
        titles = lib[key]['titles']
        if params['X-Plex-Container-Size'] == 0:
            return ET.fromstring(f'<M totalSize="{len(titles)}"/>')
        tag = 'Video' if lib[key]['type'] == 'movie' else 'Directory'
        xml = f'<M totalSize="{len(titles)}">' + ''.join(
            f'<{tag} ratingKey="{n}" title="{t}" year="2020"/>' for n, t in enumerate(titles, 1)) + '</M>'
        if key == '1':
            state.walks += 1
            if state.during_walk:
                state.during_walk()
        return ET.fromstring(xml)
    monkeypatch.setattr(svc, '_get', get)
    svc.build_ownership_index()
    svc.refresh_ownership_index()          # the second read with the same marks: settled from here
    assert state.walks == 2
    return state


def _movies(state):
    return sorted(m['title'] for m in state.svc._ownership_index['movies'].values())


def test_nothing_changed_keeps_the_index_and_counts_as_fresh(plex):
    held = plex.svc._ownership_index
    plex.svc._ownership_index_ts = 0
    assert plex.svc.refresh_ownership_index() is held and plex.walks == 2
    assert time.time() - plex.svc._ownership_index_ts < 5


@pytest.mark.parametrize('counter_moves', [True, False])
def test_a_removed_movie_is_noticed_even_if_the_counter_stays(plex, counter_moves):
    plex.lib['1']['titles'].remove('B')
    plex.lib['1']['counter'] += counter_moves
    plex.svc.refresh_ownership_index()
    assert _movies(plex) == ['A']


def test_one_in_one_out_is_noticed_by_the_counter_and_read_twice(plex):
    plex.lib['1'].update(titles=['A', 'C'], counter=11)
    plex.svc.refresh_ownership_index()
    assert _movies(plex) == ['A', 'C'] and plex.walks == 3
    plex.svc.refresh_ownership_index()     # ids Plex fills in just after adding a title are caught here
    assert plex.walks == 4
    plex.svc.refresh_ownership_index()
    assert plex.walks == 4


def test_a_change_during_the_read_is_read_again(plex):
    def add():
        plex.during_walk = None
        plex.lib['1'].update(titles=['A', 'B', 'D'], counter=12)
    plex.lib['1']['counter'] = 11
    plex.during_walk = add
    plex.svc.refresh_ownership_index()
    assert _movies(plex) == ['A', 'B']
    plex.svc.refresh_ownership_index()
    assert _movies(plex) == ['A', 'B', 'D']


def test_an_unreported_edit_waits_an_hour_at_most(plex):
    plex.lib['1']['titles'] = ['A', 'Renamed']
    plex.svc.refresh_ownership_index()
    assert _movies(plex) == ['A', 'B']
    plex.svc._ownership_full_ts -= plex.svc._OWNERSHIP_FULL_S
    plex.svc.refresh_ownership_index()
    assert _movies(plex) == ['A', 'Renamed']


def test_a_new_library_another_server_and_force_all_read(plex):
    plex.lib['3'] = {'type': 'movie', 'counter': 5, 'titles': ['Z']}
    plex.svc.refresh_ownership_index()
    assert _movies(plex) == ['A', 'B', 'Z']
    plex.svc.refresh_ownership_index()
    walks = plex.walks
    plex.svc.build_ownership_index(force=True)
    assert plex.walks == walks + 1
    plex.svc.plex_url = 'http://other.invalid'
    plex.svc.refresh_ownership_index()
    assert plex.walks == walks + 2


def test_a_plex_without_counters_is_read_every_time(plex):
    plex.lib['2']['counter'] = None
    for n in (3, 4, 5):
        plex.svc.refresh_ownership_index()
        assert plex.walks == n


def test_a_library_that_stops_answering_never_counts_as_unchanged_or_empty(plex):
    held = plex.svc._ownership_index
    plex.down.add('/library/sections/2/all')
    assert plex.svc.refresh_ownership_index() is held and plex.walks == 3
    plex.down.clear()
    plex.svc.refresh_ownership_index()
    assert plex.walks == 3                 # back, with the marks the held index was read with


def test_the_stale_refresh_a_page_starts_skips_too(plex):
    plex.svc._ownership_index_ts = 0
    held = plex.svc.build_ownership_index()
    end = time.time() + 3
    while (plex.svc._ownership_refreshing or not plex.svc._ownership_index_ts) and time.time() < end:
        time.sleep(0.01)
    assert plex.svc._ownership_index is held and plex.svc._ownership_index_ts and plex.walks == 2


def test_the_warm_loop_builds_once_then_uses_the_routine_refresh(monkeypatch):
    calls = []

    class Stop(BaseException):
        pass

    def sleep(_):
        if len(calls) == 3:
            raise Stop
    monkeypatch.setattr(cache_updater, '_ownership_warm_started', False)
    monkeypatch.setattr(cache_updater, 'time', types.SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(ps.plex_service, 'build_ownership_index', lambda force=False: calls.append(('build', force)))
    monkeypatch.setattr(ps.plex_service, 'refresh_ownership_index', lambda: calls.append('refresh'))
    monkeypatch.setattr(cache_updater.threading, 'Thread',
                        lambda target, **k: types.SimpleNamespace(start=target))
    with pytest.raises(Stop):
        cache_updater.start_ownership_warm(1)
    assert calls == [('build', False), 'refresh', 'refresh']


def test_the_hourly_resources_line_has_numbers():
    import re
    assert re.fullmatch(r'[1-9]\d* MB, [1-9]\d* threads, [1-9]\d* open files', cache_updater.resources())
