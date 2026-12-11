"""v379 What you're missing, full list (automation/wym_full.py): a decade-by-decade TMDb Discover pool of well-rated,
released films; served with stricter rules, genre/decade filters and sorts, minus owned, watchlisted and dismissed
films; the route is allowlisted on minimal builds and needs sign-in like the rail. Outside services are fakes."""
from datetime import date

import pytest

from app import daily_missing as dm, minimal
from app.automation import wym_full as wf, wym_store as ws
from tests.test_v254_wym_pool import Resp


def film(tid, title, year, avg, votes, genres=(18,), lang='en', pop=10.0):
    return {'id': tid, 'title': title, 'release_date': f'{year}-05-01', 'vote_average': avg, 'vote_count': votes,
            'genre_ids': list(genres), 'original_language': lang, 'poster_path': f'/p{tid}.jpg', 'popularity': pop}


FILMS = [film(1, 'Heat', 1995, 7.9, 7000, (28, 80)), film(2, 'Owned One', 1999, 8.0, 9000),
         film(3, 'Fine Film', 2004, 6.9, 1500, (35,), pop=90), film(4, 'Great Western', 1972, 8.1, 2500, (37,)),
         film(5, 'Dismissed', 2010, 7.5, 4000), film(6, 'Watchlisted', 2015, 7.4, 3000)]


@pytest.fixture
def full(tmp_path, monkeypatch):
    monkeypatch.setitem(ws._cfg, 'data_dir', str(tmp_path))
    monkeypatch.setattr(dm, 'TMDB_SLEEP_S', 0)
    monkeypatch.setattr(dm, 'tmdb_key', lambda: 'k')
    monkeypatch.setattr(wf, '_mem', None)
    monkeypatch.setattr(wf, '_state', {'building': False, 'last_error': None, 'failed_at': 0.0})
    calls = []

    def http_get(url, params, headers=None, timeout=12):
        calls.append(dict(params))
        if params.get('page') != 1:
            return Resp({'results': [], 'total_pages': 1})
        y0 = int(params['primary_release_date.gte'][:4])
        return Resp({'results': [f for f in FILMS if y0 <= int(f['release_date'][:4]) < y0 + 10], 'total_pages': 1})
    monkeypatch.setattr(dm, 'http_get', http_get)
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: {'movies_by_tmdb': {'2': {'title': 'Owned One', 'year': 1999}}})
    monkeypatch.setattr(dm, 'in_flight', lambda: set())
    monkeypatch.setattr(dm, 'watchlist_ids', lambda: {6})
    monkeypatch.setattr(dm, '_read_dismissed', lambda: {5})
    return calls


def test_queries_are_released_well_rated_decades():
    q = wf.queries(ws.settings(), today=date(2026, 12, 11))
    assert [x['primary_release_date.gte'] for x in q][:2] == ['1970-01-01', '1980-01-01']
    assert q[-1]['primary_release_date.lte'] == '2026-12-11'           # nothing unreleased
    assert all(x['vote_average.gte'] == wf.POOL_MIN_RATING and x['vote_count.gte'] == wf.POOL_MIN_VOTES for x in q)


def test_build_and_serve_filters(full):
    pool = wf.build()
    assert {c['tmdb_id'] for c in pool['candidates']} == {1, 2, 3, 4, 5, 6}
    r = wf.serve({})                                                 # default: 7.0 and 2,000 votes, best rated first
    assert [m['tmdb_id'] for m in r['movies']] == [1, 4]               # owned, watchlisted, dismissed, too few votes: out; 7.9 from 7,000 votes beats 8.1 from 2,500
    assert r['pool_size'] == 6 and r['rules']['min_rating'] == 7.0
    loose = wf.serve({'min_rating': '6.5', 'min_votes': '1000', 'sort': 'popular'})
    assert [m['tmdb_id'] for m in loose['movies']][0] == 3 and len(loose['movies']) == 3
    assert [m['tmdb_id'] for m in wf.serve({'genre': '37'})['movies']] == [4]
    assert [m['tmdb_id'] for m in wf.serve({'decade': '1990'})['movies']] == [1]
    assert any(g['name'] == 'Western' for g in r['genres'])
    assert wf.serve({'min_rating': '2'})['rules']['min_rating'] == wf.POOL_MIN_RATING    # never below the floor


def test_due_and_failed_build_keeps_old_pool(full, monkeypatch):
    assert wf.due()
    wf.rebuild()
    assert not wf.due() and wf.read()
    monkeypatch.setattr(dm, 'tmdb_key', lambda: '')
    wf.rebuild()
    assert wf._state['last_error'] == 'No TMDb key' and len(wf.read()['candidates']) == 6


def test_allowlisted():
    assert minimal.path_allowed('/api/rails/what-youre-missing/all')


def test_the_module_never_writes_outside_its_json():
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / 'app' / 'automation' / 'wym_full.py').read_text()
    for bad in ('requests.post', 'requests.put', 'requests.delete', '.unlink(', 'shutil', 'qbit', 'add_movie',
                'grab(', 'sqlite3', 'os.remove', 'rmtree'):
        assert bad not in src, bad
    assert set(re.findall(r'(\w+)\.write_text\(', src)) == {'tmp'}


def test_highest_rated_weighs_votes(full):
    FILMS.extend([film(7, 'Few Votes', 2020, 8.6, 2100), film(8, 'Classic', 1980, 8.3, 17000)])
    try:
        wf.build()
        ids = [m['tmdb_id'] for m in wf.serve({})['movies']]
        assert ids.index(8) < ids.index(7)                               # 8.3 from 17,000 votes beats 8.6 from 2,100
    finally:
        del FILMS[-2:]


def test_no_plex_no_list(full, monkeypatch):
    wf.build()
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: {})
    r = wf.serve({})
    assert r['movies'] == [] and r['error'] == "Can't reach Plex"


def test_a_cold_index_reads_plex(full, monkeypatch):
    wf.build()
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: {} if cached_only else {'movies_by_tmdb': {'1': {}}})
    assert 1 not in [m['tmdb_id'] for m in wf.serve({})['movies']]
