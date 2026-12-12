"""v252 Settings > Automation > Genre Roulette (native, no Radarr): engine rules with every outside service
mocked (the What you're missing list, trackers, qBittorrent, Plex). v380: the list is the only source; the genre,
IMDb, collection and language rules and their tests are gone."""
import random
import re
from datetime import date
from pathlib import Path

import pytest

from app.automation import gr_engine as eng, gr_select as sel, gr_store as gs
from app.movie_scanner import grab as REAL_GRAB

G = gs.GENRES
NOW = 2e9


def film(i, title, genres, votes=5000, year=2005, collection=0, imdb=(7.0, 300000)):
    return {'id': i, 'title': title, 'genre_ids': [G[g] for g in genres], 'votes': votes, 'year': year,
            'collection': collection, 'imdb': imdb}


class World:
    """TMDb + OMDb + Plex + trackers + qBittorrent, all fake."""

    def __init__(self, cat):
        self.cat = {f['id']: f for f in cat}
        self.owned = []                    # (tmdb_id, title, year, section)
        self.releases = {}                 # tmdb id -> list of release dicts ('ok' search) ; missing -> []
        self.search_status = 'ok'
        self.grab_result = {}              # tmdb id -> dict returned by grab
        self.grabs, self.searches, self.tmdb_calls = [], [], []
        self.omdb_fail = set()
        self.omdb_key = False
        self.plex_fail = False
        self.pushes = []
        self.list_args, self.list_down = [], False

    def tmdb_get(self, path, params):
        self.tmdb_calls.append(path)
        if path == '/discover/movie':
            g = int(params['with_genres'])
            lo, hi = int(params['primary_release_date.gte'][:4]), int(params['primary_release_date.lte'][:4])
            rows = [f for f in self.cat.values() if g in f['genre_ids'] and f['votes'] >= params['vote_count.gte']
                    and lo <= f['year'] <= hi]
            rows.sort(key=lambda f: -f['votes'])
            page = int(params['page'])
            chunk = rows[(page - 1) * 20: page * 20]
            return {'total_pages': max(1, -(-len(rows) // 20)),
                    'results': [{'id': f['id'], 'title': f['title'], 'release_date': f'{f["year"]}-05-01',
                                 'genre_ids': f['genre_ids'], 'vote_count': f['votes'], 'vote_average': 6.0}
                                for f in chunk]}
        m = re.match(r'^/movie/(\d+)$', path)
        if m:
            f = self.cat.get(int(m.group(1)))
            if not f:
                return None
            return {'imdb_id': f'tt{f["id"]:07d}', 'runtime': 120,
                    'belongs_to_collection': {'id': f['collection']} if f['collection'] else None}
        m = re.match(r'^/collection/(\d+)$', path)
        if m:
            c = int(m.group(1))
            parts = [{'id': f['id'], 'title': f['title'], 'release_date': f'{f["year"]}-01-01'}
                     for f in self.cat.values() if f['collection'] == c]
            parts += [{'id': o[0], 'title': o[1], 'release_date': f'{o[2]}-01-01'} for o in self.owned
                      if len(o) > 4 and o[4] == c]
            return {'parts': parts}
        return None

    def serve(self, args):
        """v380: What you're missing's list (wym_full.serve), the catalogue as it would serve it."""
        self.list_args.append(dict(args))
        if self.list_down:
            return {'movies': [], 'total': 0, 'pool_size': 0, 'error': None}
        movies = [{'tmdb_id': f['id'], 'title': f['title'], 'year': f['year'], 'genre_ids': f['genre_ids'],
                   'imdb_votes': f['votes'], 'imdb_rating': 7.5, 'poster_path': None}
                  for f in self.cat.values()]
        return {'movies': movies, 'total': len(movies), 'pool_size': max(1, len(movies)), 'error': None}

    def imdb(self, imdb_id):
        tid = int(imdb_id[2:])
        if tid in self.omdb_fail:
            return None
        r, v = self.cat[tid]['imdb']
        return {'rating': r, 'votes': v}

    def plex(self):
        if self.plex_fail:
            raise RuntimeError('down')
        by = {}
        for o in self.owned:
            by.setdefault(o[1].lower(), []).append({'tmdb_id': o[0], 'title': o[1], 'year': o[2],
                                                    'library_name': o[3] if len(o) > 3 else 'Movies'})
        return {'movies_by_title': by}

    def search(self, f, cfgs, now):
        self.searches.append(f['tmdb_id'])
        if self.search_status != 'ok':
            return [], [{'id': 1, 'name': 'IPT', 'status': self.search_status}]
        return list(self.releases.get(f['tmdb_id'], [])), [{'id': 1, 'name': 'IPT', 'status': 'ok'}]

    def grab(self, item, movie, now):
        self.grabs.append((movie['tmdb_id'], item['title']))
        r = self.grab_result.get(movie['tmdb_id'])
        if callable(r):
            return r(item)
        return r or {'ok': True, 'hash': f'{movie["tmdb_id"]:040x}'}


def rel(tid, title='X', seeders=20):
    return {'title': f'{title}.2005.1080p.WEB-DL-GRP', 'size': 8 * 1024 ** 3, 'seeders': seeders, 'indexerId': 1,
            'indexer': 'IPT', 'downloadUrl': '/x', 'quality': 'webdl-1080p'}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setitem(gs._cfg, 'db_path', str(tmp_path / 'automation.db'))
    monkeypatch.setattr(gs, '_mirror_legacy_settings', lambda cfg: None)            # settings.json is shared by the whole run
    w = World([])
    monkeypatch.setattr(sel, 'tmdb_key', lambda: 'k')
    monkeypatch.setattr(sel, 'tmdb_get', w.tmdb_get)
    monkeypatch.setattr(sel, 'omdb_key_set', lambda: w.omdb_key)
    monkeypatch.setattr(sel, 'plex_index', w.plex)
    monkeypatch.setattr(sel, 'in_flight', lambda: set())
    monkeypatch.setattr(eng, 'trackers', lambda: [{'id': 1, 'name': 'IPT'}])
    monkeypatch.setattr(eng, 'profile', lambda pid: {'id': 1, 'items': [{'id': 'webdl-1080p', 'allowed': True}]})
    monkeypatch.setattr(eng, 'grabs_allowed', lambda: True)
    monkeypatch.setattr(eng, 'search', w.search)
    monkeypatch.setattr(eng, 'rank', lambda items, movie, prof, cfgs, ms: [
        {'item': it} for it in sorted(items, key=lambda i: -i['seeders']) if it['seeders'] >= ms])
    monkeypatch.setattr(eng, 'grab', w.grab)
    monkeypatch.setattr(eng, 'note_origin', lambda h, f, it: None)
    monkeypatch.setattr(eng, 'notify', lambda t, b: w.pushes.append((t, b)))
    from app.automation import wym_full
    monkeypatch.setattr(wym_full, 'serve', w.serve)        # v380: the list is the catalogue
    w.owned.append((999999, 'Some Owned Film', 1999, 'Movies'))
    return w


def cfg(**k):
    c = gs.defaults(date(2026, 10, 23))
    c.update({'year_from': 1900, 'year_to': 2026, **k})
    return c


def go(w, c=None, seed=1, **k):
    return eng.run(k.pop('kind', 'manual'), cfg=c or cfg(), now=NOW, rng=random.Random(seed), sleep=lambda s: None, **k)


def three_genre_world(w):
    cat = []
    i = 100
    for g in ('Action', 'Comedy', 'Drama'):
        for n in range(5):
            i += 1
            cat.append(film(i, f'{g} {n}', [g], votes=10000 - n * 100))
    w.cat = {f['id']: f for f in cat}
    for f in cat:
        w.releases[f['id']] = [rel(f['id'])]
    return cat


ONLY3 = {'include_genres': ['Action', 'Comedy', 'Drama']}


# ------------------------------------------------------------------ defaults and settings

def test_defaults_match_prod_and_the_final_decisions(world, monkeypatch):
    monkeypatch.setattr(gs, '_legacy', dict)
    d = gs.settings()
    assert d['enabled'] is False                                   # prod: off until enabled
    assert (d['genres_per_run'], d['movies_per_genre'], d['time']) == (3, 1, '22:50')
    assert (d['min_votes'], d['imdb_min_rating'], d['imdb_min_votes'], d['min_seeders']) == (800, 0.0, 120000, 5)
    assert d['skip_same_collection'] is True and d['language'] == 'en' and d['dry_run'] is False
    y = date.today().year
    assert (d['year_from'], d['year_to']) == (y - 40, y - 3)
    assert (d['attempt_budget'], d['time_budget_min'], d['notify'], d['history_days']) == (60, 45, 'failure', 90)
    assert 'min_rating' not in d and 'destination_path' not in d and 'library' not in d


def test_settings_validate_and_round_trip(world):
    assert gs.save({'genres_per_run': 4, 'exclude_genres': ['Horror'], 'time': '21:05'})['genres_per_run'] == 4
    assert gs.settings()['time'] == '21:05'
    for bad in ({'genres_per_run': 0}, {'genres_per_run': True}, {'time': '25:00'}, {'include_genres': ['Nope']},
                {'imdb_min_rating': 11}, {'year_from': 2020, 'year_to': 2000}, {'min_rating': 6.5},
                {'include_genres': ['Horror']}, {'profile_id': 'x'}, {'destination_path': '/x'}):
        with pytest.raises(gs.Invalid):
            gs.save(bad)
    assert gs.save({'profile_id': 3})['profile_id'] == 3 and gs.save({'profile_id': None})['profile_id'] is None


def test_prod_keys_are_imported_once_and_off(world, monkeypatch):
    vals = {'automation.genre_roulette.hour': 22, 'automation.genre_roulette.minute': 50,
            'automation.genre_roulette.enabled': True, 'automation.genre_roulette.genres': 'Action,Comedy',
            'automation.genre_roulette.imdb_min_votes': 250000, 'automation.genre_roulette.quality_profile_id': 7}

    class SM:
        def get(self, k, d=None):
            return vals.get(k, d)
    import app.settings_manager as smod
    monkeypatch.setattr(smod, 'SettingsFile', SM)
    d = gs.settings()
    assert d['enabled'] is False and d['time'] == '22:50' and d['include_genres'] == ['Action', 'Comedy']
    assert d['imdb_min_votes'] == 250000 and d['profile_id'] is None


# ------------------------------------------------------------------ rules

def test_1b_keeps_filling_past_the_old_25_search_limit(world):
    cat = [film(200 + n, f'Drama {n}', ['Drama'], votes=90000 - n) for n in range(40)]
    world.cat = {f['id']: f for f in cat}
    world.releases = {239: [rel(239)]}                          # only the 40th has a release
    world.releases = {}                                         # no releases: every film is searched
    r = go(world, cfg(movies_per_night=1))
    assert r['stats']['attempts'] == 40 and r['stop_reason'] == 'pool_exhausted'
    world.releases = {239: [rel(239)]}                          # only one has a release: found however deep it is
    gs.save_state({})
    r = go(world, cfg(movies_per_night=1), seed=5)
    assert r['grabbed'] == 1 and r['picks'][0]['tmdb_id'] == 239 and r['stop_reason'] == 'target_met'


def test_1b_stop_reasons_are_recorded_in_history(world):
    cat = [film(200 + n, f'Drama {n}', ['Drama']) for n in range(10)]
    world.cat = {f['id']: f for f in cat}
    r = go(world, cfg(include_genres=['Drama'], genres_per_run=1, attempt_budget=4))
    assert r['stop_reason'] == 'attempt_budget' and r['stats']['attempts'] == 4 and r['grabbed'] == 0
    r = go(world, cfg(include_genres=['Drama'], genres_per_run=1))
    assert r['stop_reason'] == 'pool_exhausted'
    t = [0.0]

    def clock():
        t[0] += 60
        return t[0]
    r = eng.run('manual', cfg=cfg(include_genres=['Drama'], genres_per_run=1, time_budget_min=3), now=NOW,
                rng=random.Random(1), sleep=lambda s: None, clock=clock)
    assert r['stop_reason'] == 'time_budget'
    h = gs.runs()
    assert [x['stop_reason'] for x in h] == ['time_budget', 'pool_exhausted', 'attempt_budget']
    assert h[2]['stats']['attempts'] == 4 and h[0]['kind'] == 'manual' and h[0]['status'] == 'done'


def test_trackers_unreachable_abort_without_advancing_the_wheel(world):
    three_genre_world(world)
    gs.save_state({'recent_genres': ['War'], 'cursors': {'sig': 'old', 'pages': {}}})
    world.search_status = 'error'
    r = go(world, cfg(**ONLY3))
    assert r['stop_reason'] == 'tracker_unreachable' and r['error'] and len(world.searches) == 3
    assert gs.state()['recent_genres'] == ['War'] and gs.state()['cursors']['sig'] == 'old'
    assert gs.runs()[0]['status'] == 'error'


def test_qbit_unreachable_stops_the_run(world):
    three_genre_world(world)
    world.grab_result = {i: {'ok': False, 'client': True, 'error': 'x'} for i in world.cat}
    r = go(world, cfg(**ONLY3))
    assert r['stop_reason'] == 'qbit_unreachable' and len(world.grabs) == 1


def test_duplicate_in_library_or_qbit_is_never_retried_with_another_release(world):
    three_genre_world(world)
    world.releases[101] = [rel(101, 'A'), rel(101, 'B'), rel(101, 'C')]
    world.grab_result[101] = {'ok': False, 'duplicate': True, 'error': 'already in qBittorrent', 'blocked': True}
    r = go(world, cfg(**ONLY3))
    assert [g for g in world.grabs if g[0] == 101] == [(101, 'A.2005.1080p.WEB-DL-GRP')]
    assert r['skips']['owned'][0]['title'] == 'Action 0' and r['grabbed'] == 3


def test_a_refused_release_tries_the_next_one(world):
    three_genre_world(world)
    world.releases[101] = [rel(101, 'A', 30), rel(101, 'B', 20)]
    world.grab_result[101] = lambda it: {'ok': it['title'].startswith('B'), 'hash': 'f' * 40, 'error': 'refused'}
    r = go(world, cfg(**ONLY3))
    assert len([g for g in world.grabs if g[0] == 101]) == 2
    assert [p['release'] for p in r['picks'] if p['tmdb_id'] == 101] == ['B.2005.1080p.WEB-DL-GRP']


def test_a_second_run_never_regrabs(world):
    three_genre_world(world)
    first = {p['tmdb_id'] for p in go(world, cfg(**ONLY3))['picks']}
    second = {p['tmdb_id'] for p in go(world, cfg(**ONLY3), seed=9)['picks']}
    assert first and second and not first & second
    assert gs.title_for(next(iter(first)))['title']


def test_empty_plex_refuses_to_run(world):
    three_genre_world(world)
    world.owned = []
    r = go(world, cfg(**ONLY3))
    assert r['error'] == 'Plex library unavailable' and world.searches == []
    world.plex_fail = True
    assert go(world, cfg(**ONLY3))['error'] == 'Plex library unavailable'


def test_owned_films_by_id_or_title_and_year_are_never_picked(world):
    three_genre_world(world)
    world.owned += [(101, 'Action 0', 2005, 'Movies'), (None, 'Comedy 0', 2005, '4K')]
    r = go(world, cfg(**ONLY3))
    assert not {101, 106} & {p['tmdb_id'] for p in r['picks']}
    assert not {101, 106} & set(world.searches)


def test_owned_sections_limit_what_counts_as_owned(world):
    three_genre_world(world)
    world.owned += [(101, 'Action 0', 2005, 'Kids')]
    r = go(world, cfg(owned_sections=['Movies'], **ONLY3))
    assert 101 in {p['tmdb_id'] for p in r['picks']}


def test_in_flight_grabs_count_as_owned(world, monkeypatch):
    three_genre_world(world)
    monkeypatch.setattr(sel, 'in_flight', lambda: {101})
    assert 101 not in {p['tmdb_id'] for p in go(world, cfg(**ONLY3))['picks']}


def test_dry_run_grabs_nothing_and_writes_no_state(world):
    three_genre_world(world)
    r = go(world, cfg(dry_run=True, **ONLY3))
    assert r['dry'] and r['grabbed'] == 3 and world.grabs == [] and gs.state() == {}
    assert gs.runs()[0]['dry'] is True and world.pushes == []
    p = go(world, cfg(**ONLY3), kind='preview')
    assert p['dry'] and world.grabs == [] and len(gs.runs()) == 1


def test_engine_reads_automation_db_when_settings_json_diverges(world, monkeypatch):
    three_genre_world(world)
    gs.save({'movies_per_night': 1, 'year_from': 1900, 'year_to': 2026})

    class SM:
        def get(self, k, d=None):
            return {
                'automation.genre_roulette.genres_per_night': 9,
                'automation.genre_roulette.movies_per_night': 9,
                'automation.genre_roulette.imdb_min_votes': 250000,
                'automation.genre_roulette.year_from': 1985,
                'automation.genre_roulette.year_to': 0,
                'automation.genre_roulette.genres': 'Comedy',
            }.get(k, d)
    import app.settings_manager as smod
    monkeypatch.setattr(smod, 'SettingsFile', SM)
    live = gs.settings()
    assert live['movies_per_night'] == 1 and live['year_from'] == 1900       # settings.json's 9 is not read
    r = eng.run('manual', now=NOW, rng=random.Random(1), sleep=lambda s: None)
    assert r['wanted'] == 1 and len(r['picks']) == 1


def test_notifies_admins_only_on_failure_by_default(world):
    """v296: grab/run-finish Web Push is off (import-only). Setting may still be stored."""
    three_genre_world(world)
    go(world, cfg(**ONLY3))
    assert world.pushes == []
    for i in world.cat:
        world.releases[i] = []
    go(world, cfg(**ONLY3), seed=7)
    assert world.pushes == []
    go(world, cfg(notify='finish', **ONLY3), seed=8)
    assert world.pushes == []
    go(world, cfg(notify='off', **ONLY3), seed=9)
    assert world.pushes == []


def test_history_is_pruned_by_history_days(world):
    three_genre_world(world)
    old = gs.start_run('scheduled', False, NOW - 100 * 86400)
    gs.finish_run(old, {'status': 'done'}, NOW - 100 * 86400)
    go(world, cfg(**ONLY3))
    assert all(r['started_at'] > NOW - 90 * 86400 for r in gs.runs())


def test_a_running_run_blocks_another(world):
    three_genre_world(world)
    eng._status['running'] = True
    try:
        assert go(world, cfg(**ONLY3))['status'] == 'busy'
    finally:
        eng._status['running'] = False


def test_no_radarr_anywhere_under_app_automation():
    root = Path(__file__).resolve().parent.parent / 'app' / 'automation'
    files = list(root.rglob('*.py'))
    assert files
    for p in files:
        src = p.read_text()
        assert not re.search(r'^\s*(from|import)\s+[\w.]*radarr', src, re.M | re.I), p
        assert not re.search(r'radarr_api|RadarrAPI|radarr_service', src), p


def test_importer_files_a_roulette_grab_under_its_title(world):
    from app import movie_import
    gs.record_grab('a' * 40, 4242, 'Zodiac', 2007, None, NOW)
    assert movie_import._watch(4242) == {'title': 'Zodiac', 'year': 2007}


# ------------------------------------------------------------------ the real search/rank/grab path (fakes at the edges)

from tests.test_v203_movie_scanner import mv, rel as srel, _torrent  # noqa: E402,F401
from tests.test_tv_libraries import owner, tv_env  # noqa: E402,F401
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: E402,F401
from tests.test_tv_v158c import guard  # noqa: E402,F401


def test_grabs_through_the_movie_scanner_path_into_qbittorrent(mv, tmp_path, monkeypatch):  # noqa: F811
    from app import grab_origin, movie_grabs, movie_scanner as sc
    monkeypatch.setitem(gs._cfg, 'db_path', str(tmp_path / 'automation.db'))
    w = World([film(693134, 'Dune: Part Two', ['Science Fiction'], year=2024, votes=9000)])
    w.owned.append((1, 'Owned', 1990, 'Movies'))
    monkeypatch.setattr(sel, 'tmdb_key', lambda: 'k')
    monkeypatch.setattr(sel, 'tmdb_get', w.tmdb_get)
    monkeypatch.setattr(sel, 'omdb_key_set', lambda: False)
    monkeypatch.setattr(sel, 'plex_index', w.plex)
    monkeypatch.setattr(eng, 'notify', lambda t, b: None)
    from app.automation import wym_full
    monkeypatch.setattr(wym_full, 'serve', w.serve)                 # v380: picks come from What you're missing
    origins = []
    monkeypatch.setattr(grab_origin, 'record', lambda origin, **k: origins.append((origin, k)))
    monkeypatch.setattr(grab_origin, 'load_store', list)          # other tests' grabs of the same film don't count
    q = mv.q                                        # FakeQbit and a fake link; movie/pending passed through
    monkeypatch.setattr(sc, 'grab', lambda item, tid, origin, now=None, **k: REAL_GRAB(
        item, tid, origin, now, session_factory=q.factory, fetch=lambda u: ('torrent', _torrent(item['title'])), **k))
    mv.results = {1: [srel('Dune.Part.Two.2024.1080p.WEB-DL.DDP5.1-GRP', seeders=3),
                      srel('Dune.Part.Two.2024.1080p.WEB-DL.DDP5.1-OK', seeders=40)]}
    r = eng.run('manual', cfg=cfg(), now=NOW,
                rng=random.Random(1), sleep=lambda s: None)
    assert r['grabbed'] == 1, r
    assert r['picks'][0]['release'].endswith('-OK')                 # 3 seeders is under the minimum 5
    assert [g['tmdb_id'] for g in movie_grabs.all_rows()] == [693134]
    assert origins and origins[0][0] == 'genre_roulette' and origins[0][1]['tmdb_id'] == 693134
    assert gs.title_for(693134) == {'title': 'Dune: Part Two', 'year': 2024}
    assert any(c[1] == 'torrents/add' for c in mv.q.calls)


# ------------------------------------------------------------------ v380: random picks from the list

def test_v380_takes_movies_per_night_at_random_from_the_list(world):
    three_genre_world(world)
    r = go(world, cfg(movies_per_night=4), seed=3)
    assert r['grabbed'] == 4 and r['stop_reason'] == 'target_met' and r['genres'] == []
    assert world.list_args[-1] == {}
    other = go(world, cfg(movies_per_night=4), seed=4)                # a later night never regrabs
    assert not {p['tmdb_id'] for p in r['picks']} & {p['tmdb_id'] for p in other['picks']}


def test_v380_order_is_random_not_by_votes_or_genre(world):
    three_genre_world(world)
    firsts = set()
    for seed in range(1, 8):
        r = go(world, cfg(movies_per_night=1), seed=seed, dry=True)
        firsts.add(r['picks'][0]['tmdb_id'])
    assert len(firsts) > 2


def test_v380_a_film_without_a_release_is_skipped_and_parked(world):
    three_genre_world(world)
    for tid in list(world.releases)[:10]:
        world.releases[tid] = [rel(tid, seeders=0)]
    r = go(world, cfg(movies_per_night=3))
    assert r['grabbed'] == 3
    parked = gs.state()['parked']
    assert all(int(t) in list(world.releases)[:10] for t in parked)


def test_v380_no_list_yet_says_so_and_grabs_nothing(world):
    three_genre_world(world)
    world.list_down = True
    r = go(world)
    assert r['error'] == "What you're missing isn't ready yet" and not world.grabs


def test_v380_movies_per_night_setting(world):
    assert gs.settings()['movies_per_night'] == 3
    gs.save({'movies_per_night': 5})
    assert gs.settings()['movies_per_night'] == 5
    for bad in (0, 21, 'x', True):
        with pytest.raises(gs.Invalid):
            gs.save({'movies_per_night': bad})


def test_v380_an_old_install_keeps_its_total(world):
    with gs.connect() as conn:
        gs._set_meta(conn, 'settings', {**gs.defaults(), 'genres_per_run': 2, 'movies_per_genre': 2,
                                        **{'movies_per_night': None}})
        cur = gs._meta(conn, 'settings', {})
        cur.pop('movies_per_night')
        gs._set_meta(conn, 'settings', cur)
    assert gs.settings()['movies_per_night'] == 4

