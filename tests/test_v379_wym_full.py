"""What you're missing, full list (automation/wym_full.py). v381: built from IMDb's datasets (ratings daily, titles
weekly), each film matched to TMDb once; served with IMDb rules, language, genre and decade filters and sorts, minus
owned (TMDb id, IMDb id, title and year), watchlisted and dismissed films; the route is allowlisted on minimal
builds. IMDb, TMDb and Plex are fakes."""
import pytest

from app import daily_missing as dm, minimal
from app.automation import wym_full as wf, wym_store as ws

HEAD_R = 'tconst\taverageRating\tnumVotes\n'
HEAD_B = 'tconst\ttitleType\tprimaryTitle\toriginalTitle\tisAdult\tstartYear\tendYear\truntimeMinutes\tgenres\n'

# tconst, type, title, year, genres, rating, votes, tmdb id, language
FILMS = [
    ('tt01', 'movie', 'Heat', 1995, 'Action,Crime', 8.3, 750000, 949, 'en', [28, 80]),
    ('tt02', 'movie', 'Owned One', 1999, 'Drama', 8.0, 90000, 2, 'en', [18]),
    ('tt03', 'movie', 'Crowd Pleaser', 2004, 'Comedy', 6.7, 30000, 3, 'en', [35]),
    ('tt04', 'movie', 'Spaghetti Western', 1972, 'Western', 7.8, 26000, 4, 'it', [37]),
    ('tt05', 'movie', 'Dismissed', 2010, 'Drama', 7.5, 40000, 5, 'en', [18]),
    ('tt06', 'movie', 'Owned By Imdb', 2015, 'Drama', 7.4, 60000, 6, 'en', [18]),
    ('tt07', 'movie', 'Brigaded', 2022, 'Drama', 8.6, 500000, 7, 'hi', [18]),
    ('tt08', 'tvSeries', 'A Show', 2010, 'Drama', 9.0, 900000, 8, 'en', [18]),
    ('tt09', 'movie', 'A Documentary', 2010, 'Documentary', 8.0, 90000, 9, 'en', [99]),
    ('tt10', 'movie', 'Too Few Votes', 2010, 'Drama', 8.0, 4000, 10, 'en', [18]),
    ('tt11', 'movie', 'Too Old', 1960, 'Drama', 8.5, 300000, 11, 'en', [18]),
    ('tt12', 'movie', 'Low Rated', 2010, 'Drama', 5.9, 300000, 12, 'en', [18]),
    ('tt13', 'movie', 'Seoul Thriller', 2016, 'Thriller', 7.6, 26000, 13, 'ko', [53]),
]


@pytest.fixture
def full(tmp_path, monkeypatch):
    monkeypatch.setitem(ws._cfg, 'data_dir', str(tmp_path))
    monkeypatch.setattr(dm, 'tmdb_key', lambda: 'k')
    monkeypatch.setattr(wf, '_mem', None)
    monkeypatch.setattr(wf, '_state', {'building': False, 'last_error': None, 'failed_at': 0.0})
    calls = {'basics': 0, 'find': []}

    def imdb_lines(name):
        if name == 'title.ratings.tsv.gz':
            return iter([HEAD_R] + [f'{f[0]}\t{f[5]}\t{f[6]}\n' for f in FILMS])
        calls['basics'] += 1
        return iter([HEAD_B] + [f'{f[0]}\t{f[1]}\t{f[2]}\t{f[2]}\t0\t{f[3]}\t\\N\t120\t{f[4]}\n' for f in FILMS])

    def tmdb_find(imdb_id, key):
        calls['find'].append(imdb_id)
        f = next(x for x in FILMS if x[0] == imdb_id)
        return {'tmdb_id': f[7], 'title': f[2], 'overview': '', 'poster_path': f'/p{f[7]}.jpg', 'backdrop_path': None,
                'original_language': f[8], 'genre_ids': f[9], 'popularity': float(f[7]), 'release_date': f'{f[3]}-01-01'}
    monkeypatch.setattr(wf, 'imdb_lines', imdb_lines)
    monkeypatch.setattr(wf, 'tmdb_find', tmdb_find)
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: {
        'movies_by_tmdb': {'2': {'title': 'Owned One', 'year': 1999}},
        'movies_by_title': {'x': [{'title': 'Something Else', 'year': 2015, 'imdb_id': 'tt06'}]}})
    monkeypatch.setattr(dm, 'in_flight', lambda: set())
    monkeypatch.setattr(dm, 'watchlist_ids', lambda: set())
    monkeypatch.setattr(dm, '_read_dismissed', lambda: {5})
    return calls


def ids(r):
    return [m['tmdb_id'] for m in r['movies']]


def test_the_pool_is_imdb_feature_films_rated_and_voted_in_kept_languages(full):
    pool = wf.build()
    assert pool['source'] == 'imdb'
    assert {c['tmdb_id'] for c in pool['candidates']} == {949, 2, 3, 4, 5, 6, 13}   # no show, documentary, hindi, old,
    heat = next(c for c in pool['candidates'] if c['tmdb_id'] == 949)                 # low-rated or low-voted film
    assert (heat['imdb_id'], heat['imdb_rating'], heat['imdb_votes'], heat['year']) == ('tt01', 8.3, 750000, 1995)


def test_serve_default_is_imdb_6_5_with_25000_votes_minus_owned_and_dismissed(full):
    wf.build()
    r = wf.serve({})
    assert set(ids(r)) == {949, 3, 4, 13}                 # owned by TMDb id (2) and by IMDb id (6), dismissed (5): out
    assert r['rules'] == {'min_rating': 6.5, 'min_votes': 25000, 'year_from': 1970, 'language': 'any', 'source': 'imdb'}
    assert ids(r)[0] == 949                               # 8.3 from 750,000 votes ranks first
    assert ids(wf.serve({'min_rating': '7.5', 'min_votes': '100000'})) == [949]
    assert set(ids(wf.serve({'language': 'foreign'}))) == {4, 13}
    assert set(ids(wf.serve({'language': 'en'}))) == {949, 3}
    assert ids(wf.serve({'genre': '37'})) == [4]
    assert ids(wf.serve({'decade': '1990'})) == [949]
    assert any(g['name'] == 'Western' for g in r['genres'])
    assert wf.serve({'min_rating': '2', 'min_votes': '5'})['rules']['min_votes'] == wf.POOL_MIN_VOTES


def test_weighted_rating_puts_many_votes_above_a_few(full):
    wf.build()
    r = wf.serve({'min_rating': '7.5', 'min_votes': '25000'})
    assert ids(r) == [949, 4, 13]                         # 8.3/750k, then 7.8/26k above 7.6/26k


def test_titles_weekly_matches_cached_and_misses_retried(full, monkeypatch):
    wf.build()
    first = len(full['find'])
    wf.build()
    assert full['basics'] == 1 and len(full['find']) == first        # titles cached a week, TMDb matches kept


def test_failed_build_keeps_old_pool(full, monkeypatch):
    wf.rebuild()
    assert not wf.due() and len(wf.read()['candidates']) == 7
    monkeypatch.setattr(dm, 'tmdb_key', lambda: '')
    wf.rebuild()
    assert wf._state['last_error'] == 'No TMDb key' and len(wf.read()['candidates']) == 7


def test_an_old_tmdb_pool_is_rebuilt_and_never_served(full):
    wf._write_json(wf._path(), {'built_at': 9e9, 'candidates': [{'tmdb_id': 1, 'title': 'Old'}]})
    assert wf.due()
    assert wf.serve({})['movies'] == []


def test_no_plex_no_list(full, monkeypatch):
    wf.build()
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: {})
    r = wf.serve({})
    assert r['movies'] == [] and r['error'] == "Can't reach Plex"


def test_a_cold_index_reads_plex(full, monkeypatch):
    wf.build()
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: {} if cached_only else {'movies_by_tmdb': {'949': {}}})
    assert 949 not in ids(wf.serve({}))


def test_read_basics_parses_imdb_rows():
    rows = [HEAD_B, 'tt1\tmovie\tA\tA\t0\t2001\t\\N\t\\N\t\\N\n', 'tt2\tmovie\tB\tB\t1\t2001\t\\N\t90\tDrama\n']
    assert wf.read_basics(rows, {'tt1', 'tt2'}, 2026) == {'tt1': {'title': 'A', 'year': 2001, 'runtime': None, 'genres': []}}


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


def test_a_title_a_year_off_counts_as_owned_but_a_remake_does_not(full, monkeypatch):
    wf.build()
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: {'movies_by_title': {'x': [
        {'title': 'Crowd Pleaser', 'year': 2005}, {'title': 'Heat', 'year': 2013}]}})
    got = ids(wf.serve({}))
    assert 3 not in got and 949 in got
