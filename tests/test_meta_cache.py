"""The popups' metadata on disk (app/meta_cache.py) and the detail routes reading through it (app/detail_routes.py).

Dec 17, 2026: a popup opened after a restart, or more than 30 minutes after the title was last asked for, waited on
TMDb (110-180 ms measured from the server) before its details could show."""
import threading
import time

import pytest

from app import meta_cache


@pytest.fixture(autouse=True)
def empty_queue():
    meta_cache._reset_queue()
    yield
    meta_cache._reset_queue()


class Upstream:
    def __init__(self, answer=None, delay=0.0):
        self.answer = answer if answer is not None else {'id': 1, 'title': 'Arrival'}
        self.delay = delay
        self.calls = 0

    def __call__(self):
        self.calls += 1
        time.sleep(self.delay)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_a_stored_answer_is_served_without_asking_upstream_again():
    up = Upstream()
    assert meta_cache.store().fetch('tmdb:movie:1', up) == {'id': 1, 'title': 'Arrival'}
    assert meta_cache.store().fetch('tmdb:movie:1', up) == {'id': 1, 'title': 'Arrival'}
    assert up.calls == 1


def test_it_survives_a_new_process(tmp_path, monkeypatch):
    monkeypatch.setenv('LUMA_META_CACHE_PATH', str(tmp_path / 'm.sqlite3'))
    meta_cache.store().fetch('tmdb:tv:2', Upstream({'id': 2, 'name': 'Severance'}))
    fresh = meta_cache.MetaCache(tmp_path / 'm.sqlite3')       # what the next start-up opens
    data, age = fresh.get('tmdb:tv:2')
    assert data == {'id': 2, 'name': 'Severance'} and age < 5


def test_an_old_answer_is_served_at_once_and_refreshed_in_the_background(monkeypatch):
    s = meta_cache.store()
    s.put('k', {'v': 'old'})
    s._conn().execute('UPDATE meta SET fetched = ?', (time.time() - meta_cache.FRESH_S - 5,))
    up = Upstream({'v': 'new'}, delay=0.2)
    t0 = time.monotonic()
    assert s.fetch('k', up) == {'v': 'old'}
    assert time.monotonic() - t0 < 0.1
    for _ in range(50):
        if s.get('k')[0] == {'v': 'new'}:
            break
        time.sleep(0.02)
    assert s.get('k')[0] == {'v': 'new'} and up.calls == 1


def test_a_failed_fetch_serves_the_older_copy():
    s = meta_cache.store()
    s.put('k', {'v': 'old'})
    s._conn().execute('UPDATE meta SET fetched = ?', (time.time() - meta_cache.KEEP_S - 5,))
    assert s.fetch('k', Upstream(RuntimeError('tmdb down'))) == {'v': 'old'}
    assert s.fetch('k2', Upstream(RuntimeError('tmdb down'))) is None


def test_an_empty_answer_is_not_stored():
    up = Upstream({})
    assert not meta_cache.store().fetch('k', up)
    assert meta_cache.store().get('k') is None


def test_requests_at_the_same_moment_share_one_upstream_fetch():
    up = Upstream(delay=0.2)
    out = []
    ts = [threading.Thread(target=lambda: out.append(meta_cache.store().fetch('k', up))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert up.calls == 1 and out == [up.answer] * 6


def test_past_the_cap_the_least_recently_used_go():
    s = meta_cache.store()
    for i in range(5):
        s.put(f'k{i}', {'i': i})
        s._conn().execute('UPDATE meta SET used = ? WHERE key = ?', (1000 + i, f'k{i}'))
    s.get('k0')                       # used now: kept
    assert s.trim(3) == 2
    assert s.get('k1') is None and s.get('k2') is None and s.get('k0') and s.get('k4')


def test_an_unreadable_row_counts_as_missing():
    s = meta_cache.store()
    s.put('k', {'v': 1})
    s._conn().execute("UPDATE meta SET body = X'00'")
    assert s.get('k') is None
    assert s.fetch('k', Upstream({'v': 2})) == {'v': 2}


def test_warm_skips_fresh_titles_and_runs_the_most_urgent_first():
    s = meta_cache.store()
    s.put('fresh', {'v': 1})
    order = []
    jobs = lambda names: [(n, (lambda n=n: order.append(n) or {'n': n})) for n in names]  # noqa: E731
    assert meta_cache.warm(jobs(['lib1', 'lib2', 'fresh']), meta_cache.PRIO_LIBRARY) == 2
    assert meta_cache.warm(jobs(['home1']), meta_cache.PRIO_HOME) == 1
    while meta_cache.run_next(block=False):
        pass
    assert order == ['home1', 'lib1', 'lib2']
    assert s.get('lib2')[0] == {'n': 'lib2'}


# -- the routes ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def tmdb_counting(monkeypatch):
    import app.main as m
    calls = []

    class Fake:
        api_key = 'k'

        def get_movie_details(self, i):
            calls.append(('movie', i))
            return {'id': i, 'title': f'Movie {i}', 'release_date': '2020-01-01'}

        def get_tv_details(self, i):
            calls.append(('tv', i))
            return {'id': i, 'name': f'Show {i}', 'credits': {'cast': []}}
    monkeypatch.setattr(m, 'tmdb', Fake())
    monkeypatch.setattr(m, 'inline_ratings', lambda *a, **k: ({}, False, False))
    with m._tmdb_detail_cache_lock:
        m._tmdb_detail_cache.clear()
    return calls


def test_a_detail_answer_outlives_the_memory_cache(test_app, signed_in_gate, tmdb_counting):
    import app.main as m
    c = test_app.test_client()
    assert c.get('/api/movie/7').get_json()['title'] == 'Movie 7'
    assert c.get('/api/tv/8').get_json()['name'] == 'Show 8'
    with m._tmdb_detail_cache_lock:
        m._tmdb_detail_cache.clear()                     # a restart, or 30 minutes later
    assert c.get('/api/movie/7').get_json()['title'] == 'Movie 7'
    assert c.get('/api/tv/8').get_json()['name'] == 'Show 8'
    assert tmdb_counting == [('movie', 7), ('tv', 8)]


def test_home_cards_queue_what_their_popups_open(tmdb_counting):
    import app.main  # noqa: F401 - wires app/detail_routes.py
    from app import detail_routes, home_rails
    cards = [{'type': 'movie', 'tmdb_id': 11}, {'type': 'episode', 'tmdb_hint': 12}, {'type': 'show', 'key': '5'}, 'junk']
    assert home_rails.card_titles(cards) == [('movie', 11), ('tv', 12)]
    assert detail_routes.warm_titles(home_rails.card_titles(cards)) == 2
    while meta_cache.run_next(block=False):
        pass
    assert sorted(tmdb_counting) == [('movie', 11), ('tv', 12)]
    assert detail_routes.warm_titles([('movie', 11)]) == 0          # stored fresh: not again


def test_the_library_pass_queues_every_owned_title(tmdb_counting):
    import app.main  # noqa: F401
    from app import detail_routes

    class Plex:
        def build_ownership_index(self):
            return {'movies_by_tmdb': {21: {}, 22: {}}, 'tv_by_tmdb': {31: {}}}
    assert detail_routes.warm_library(Plex()) == 3
