"""Background artwork preparation (app/art_warm.py): what it queues for Home, in what order, and that it gets out of the
way of requests from people."""
import threading
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest import mock

import pytest

from app import art_cache, art_warm, image_routes

JPG = b'\xff\xd8\xff\xe0' + b'J' * 500
PLEX = SimpleNamespace(plex_url='http://plex.test:32400', plex_token='tok', is_configured=True)


@pytest.fixture(autouse=True)
def empty_queue():
    with art_warm._cv:
        art_warm._heap.clear(); art_warm._queued.clear()
    yield
    with art_warm._cv:
        art_warm._heap.clear(); art_warm._queued.clear()


def _keys():
    with art_warm._cv:
        return [(p, k) for p, _n, k, _w in sorted(art_warm._heap)]


CW = {'poster': '/api/img/plex?url=%2Flibrary%2Fmetadata%2F1%2Fthumb%2F11&w=300',
      'art': '/api/img/plex?url=%2Flibrary%2Fmetadata%2F1%2Fart%2F11&w=480',
      'art_path': '/library/metadata/1/art/11',
      'clearlogo_url': 'https://image.tmdb.org/t/p/original/logo.png'}
TRENDING = {'poster': 'https://image.tmdb.org/t/p/w342/p.jpg'}


def test_home_cards_queue_the_sizes_a_phone_requests_continue_watching_first(monkeypatch):
    monkeypatch.setattr(art_warm, '_started', True)
    art_warm.warm_home([CW], [{'items': [TRENDING]}], PLEX)
    assert _keys() == [
        (0, 'plex|http://plex.test:32400|/library/metadata/1/thumb/11|500x0'),
        (0, 'plex|http://plex.test:32400|/library/metadata/1/art/11|960x0'),
        (0, 'plex|http://plex.test:32400|/library/metadata/1/art/11|1280x720'),
        (0, 'https://image.tmdb.org/t/p/w500/logo.png'),
        (1, 'https://image.tmdb.org/t/p/w342/p.jpg'),
    ]


def test_a_warmed_image_is_the_one_the_proxy_serves(test_app, signed_in_gate, monkeypatch):
    """Same key from both sides: the phone's request after a warm makes no Plex call."""
    get = mock.Mock(return_value=SimpleNamespace(status_code=200, headers={'Content-Type': 'image/jpeg'},
                                                 iter_content=lambda chunk_size: iter([JPG]), close=lambda: None))
    monkeypatch.setattr(image_routes.requests, 'get', get)
    for _key, work in art_warm.card_jobs([CW], PLEX.plex_url, PLEX.plex_token)[:3]:
        work()
    calls = get.call_count
    monkeypatch.setattr(image_routes, '_plex_for_request', lambda: PLEX)
    c = test_app.test_client()
    for u in ('/api/img/plex?url=/library/metadata/1/thumb/11&w=500',
              '/api/img/plex?url=/library/metadata/1/art/11&w=960',
              '/api/img/plex?url=/library/metadata/1/art/11&w=1280&h=720'):
        assert c.get(u).data == JPG
    assert get.call_count == calls


def test_stored_or_queued_keys_are_not_queued_again(monkeypatch):
    art_cache.store().put('https://image.tmdb.org/t/p/w342/p.jpg', JPG)
    assert art_warm.enqueue([('https://image.tmdb.org/t/p/w342/p.jpg', lambda: None)], 1) == 0
    assert art_warm.enqueue([('k', lambda: None)], 1) == 1
    assert art_warm.enqueue([('k', lambda: None)], 1) == 0
    assert art_warm.enqueue([('k', lambda: None)], 2) == 0
    # Dec 17, 2026: more urgent than where it waits (a title just added to Plex, app/library_watch.py) queues it again,
    # ahead; it was "never again" before. test_library_watch checks the copy that runs second does nothing.
    assert art_warm.enqueue([('k', lambda: None)], 0) == 1


def test_unsafe_paths_are_never_queued(monkeypatch):
    bad = {'poster': '/api/img/plex?url=%2F..%2Fetc%2Fpasswd&w=300', 'art_path': 'http://evil/x',
           'clearlogo_url': 'https://evil.test/t/p/original/x.png'}
    assert art_warm.card_jobs([bad], PLEX.plex_url, PLEX.plex_token) == []


def test_the_worker_waits_while_a_person_is_loading_an_image():
    done = threading.Event()
    art_warm.enqueue([('k2', done.set)], 2)
    store = art_cache.store()
    t = threading.Thread(target=art_warm.run_next, daemon=True)   # one job, then the thread ends
    with store.foreground():
        t.start()
        time.sleep(0.3)
        assert not done.is_set()
    assert done.wait(2)
    t.join(2)
    assert not t.is_alive()


def test_library_pass_queues_every_title_poster_and_popup_art():
    plex = SimpleNamespace(plex_url='http://p', plex_token='t')
    sections = ET.fromstring('<M><Directory key="1" type="movie"/><Directory key="2" type="artist"/></M>')
    items = ET.fromstring('<M><Video thumb="/library/metadata/9/thumb/5" art="/library/metadata/9/art/5"/></M>')
    plex._get = lambda path, **k: sections if path == '/library/sections' else items
    assert [k for k, _ in art_warm.library_jobs(plex)] == ['plex|http://p|/library/metadata/9/thumb/5|500x0',
                                                            'plex|http://p|/library/metadata/9/art/5|1280x720']
