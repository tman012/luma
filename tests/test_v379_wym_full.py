"""What you're missing, full list (automation/wym_full.py). v381: built from IMDb's datasets (ratings daily, titles
weekly), each film matched to TMDb once; served with IMDb rules, language, genre and decade filters and sorts, minus
owned (TMDb id, IMDb id, title and year), watchlisted and dismissed films; the route is allowlisted on minimal
builds. IMDb, TMDb and Plex are fakes."""
import pytest

from app import daily_missing as dm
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
    ('tt14', 'movie', 'Anime Film', 2016, 'Animation', 8.4, 300000, 14, 'ja', [16]),
    ('tt15', 'movie', 'Pixar Film', 2009, 'Animation', 8.3, 900000, 15, 'en', [16]),
]


@pytest.fixture
def full(tmp_path, monkeypatch):
    monkeypatch.setitem(ws._cfg, 'data_dir', str(tmp_path))
    monkeypatch.setattr(dm, 'tmdb_key', lambda: 'k')
    (tmp_path / wf.LIST_FILE).write_text('{"languages": ["en", "it", "ko"]}')
    monkeypatch.setattr(wf, '_mem', None)
    monkeypatch.setattr(wf, '_state', {'building': False, 'last_error': None, 'failed_at': 0.0, 'again': False})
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


def test_the_pool_is_imdb_feature_films_at_the_default_rules(full):
    pool = wf.build()
    assert pool['source'] == 'imdb' and pool['rules'] == {'min_rating': 6.5, 'min_votes': 25000, 'year_from': 1970,
                                                         'documentaries': False}
    assert {c['tmdb_id'] for c in pool['candidates']} == {949, 2, 3, 4, 5, 6, 7, 13, 14, 15}  # no show, documentary, old,
    heat = next(c for c in pool['candidates'] if c['tmdb_id'] == 949)                 # low-rated or low-voted film
    assert (heat['imdb_id'], heat['imdb_rating'], heat['imdb_votes'], heat['year']) == ('tt01', 8.3, 750000, 1995)


def test_serve_default_is_imdb_6_5_with_25000_votes_minus_owned_and_dismissed(full):
    wf.build()
    r = wf.serve({})
    assert set(ids(r)) == {949, 3, 4, 13, 15}                 # owned by TMDb id (2) and by IMDb id (6), dismissed (5): out
    assert r['rules'] == {'min_rating': 6.5, 'min_votes': 25000, 'year_from': 1970, 'language': 'any', 'source': 'imdb'}
    assert ids(r)[0] == 15                                # 8.3 from 900,000 votes ranks first                               # 8.3 from 750,000 votes ranks first
    assert ids(wf.serve({'min_rating': '7.5', 'min_votes': '100000'})) == [15, 949]
    assert set(ids(wf.serve({'language': 'foreign'}))) == {4, 13}
    assert set(ids(wf.serve({'language': 'en'}))) == {949, 3, 15}
    assert ids(wf.serve({'genre': '37'})) == [4]
    assert ids(wf.serve({'decade': '1990'})) == [949]
    assert any(g['name'] == 'Western' for g in r['genres'])
    assert wf.serve({'min_rating': '2', 'min_votes': '5'})['rules']['min_votes'] == 25000   # only tightens
    assert 7 not in ids(r)                                # Hindi isn't a default language


def test_weighted_rating_puts_many_votes_above_a_few(full):
    wf.build()
    r = wf.serve({'min_rating': '7.5', 'min_votes': '25000'})
    assert ids(r) == [15, 949, 4, 13]                         # 8.3/750k, then 7.8/26k above 7.6/26k


def test_titles_weekly_matches_cached_and_misses_retried(full, monkeypatch):
    wf.build()
    first = len(full['find'])
    wf.build()
    assert full['basics'] == 1 and len(full['find']) == first        # titles cached a week, TMDb matches kept


def test_failed_build_keeps_old_pool(full, monkeypatch):
    wf.rebuild()
    assert not wf.due() and len(wf.read()['candidates']) == 10
    monkeypatch.setattr(dm, 'tmdb_key', lambda: '')
    wf.rebuild()
    assert wf._state['last_error'] == 'No TMDb key' and len(wf.read()['candidates']) == 10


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


def test_settings_default_validate_and_save(full, monkeypatch):
    soon = []
    monkeypatch.setattr(wf, 'rebuild_soon', lambda: soon.append(1) or True)
    (wf._dir() / wf.LIST_FILE).unlink()
    assert wf.list_settings() == {**wf.LIST_DEFAULTS}
    assert wf.LIST_DEFAULTS['languages'] == ['en'] and wf.LIST_DEFAULTS['anime'] is False
    for bad in ({'min_rating': 0.5}, {'min_rating': '7'}, {'min_votes': 500}, {'min_votes': 2.5}, {'year_from': 3000},
                {'languages': []}, {'languages': ['xx']}, {'documentaries': 1}, {'nope': 1}, [1]):
        with pytest.raises(wf.Invalid):
            wf.save_list_settings(bad)
    assert soon == []
    assert wf.save_list_settings({'languages': ['hi', 'en']})['languages'] == ['en', 'hi']
    assert soon == []                                     # languages apply at serve time, no rebuild
    got = wf.save_list_settings({'min_rating': 7.04, 'min_votes': 50000})
    assert (got['min_rating'], got['min_votes'], soon) == (7.0, 50000, [1])
    assert wf.list_settings()['min_votes'] == 50000       # saved


def test_languages_documentaries_and_year_follow_the_settings(full, monkeypatch):
    monkeypatch.setattr(wf, 'rebuild_soon', lambda: True)
    wf.build()
    wf.save_list_settings({'languages': ['en', 'hi']})
    assert set(ids(wf.serve({}))) == {949, 3, 7, 15}          # Hindi in, Italian and Korean out, at once
    wf.save_list_settings({'documentaries': True, 'year_from': 1950, 'min_votes': 5000})
    assert wf.due()                                       # the pool was built at other rules
    wf.build()
    got = set(ids(wf.serve({})))
    assert {9, 11} <= got and 10 not in got               # a documentary and a 1960 film in; 4,000 votes still out
    assert not wf.due()


def test_lower_votes_recut_the_titles(full, monkeypatch):
    monkeypatch.setattr(wf, 'rebuild_soon', lambda: True)
    wf.build()
    assert full['basics'] == 1
    wf.save_list_settings({'min_votes': 2000})            # below the 3,000 cut: the titles are read again
    wf.build()
    assert full['basics'] == 2 and 10 in ids(wf.serve({}))
    wf.build()
    assert full['basics'] == 2


def test_a_change_during_a_build_builds_again(full, monkeypatch):
    n = []

    def build():
        n.append(1)
        if len(n) == 1:
            wf.rebuild()                                  # a settings change arrives mid-build
    monkeypatch.setattr(wf, 'build', build)
    wf.rebuild()
    assert len(n) == 2 and not wf._state['building']


def test_anime_is_off_until_switched_on(full, monkeypatch):
    monkeypatch.setattr(wf, 'rebuild_soon', lambda: True)
    wf.build()
    wf.save_list_settings({'languages': ['en', 'ja']})
    got = ids(wf.serve({}))
    assert 14 not in got and 15 in got                    # Japanese animation out, Western animation in
    wf.save_list_settings({'anime': True})
    assert 14 in ids(wf.serve({}))


def test_serving_with_no_list_starts_no_background_build_in_tests(full):
    """conftest's _no_background_wym_build: serve() with nothing stored asks for a rebuild, which in tests must not
    become a thread that outlives the test (it reached the real IMDb and TMDb through later tests' mocks)."""
    import threading
    wf.serve({})
    assert not [t for t in threading.enumerate() if t.name == 'wym-full-build']
