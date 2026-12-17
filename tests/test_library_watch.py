"""Titles added to Plex are prepared without anyone opening Luma (app/library_watch.py): what one look at Plex asks,
what it queues and how urgently, retries, restarts, changed art and removals."""
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from app import art_cache, art_warm, home_rails, library_watch, meta_cache, ultrablur_routes

NOW = 1_800_000_000.0
JPG = b'\xff\xd8\xff\xe0' + b'J' * 500
UB = '<UltraBlurColors topLeft="112233" topRight="445566" bottomRight="778899" bottomLeft="aabbcc"/>'


def movie(rk, added, updated=None, tmdb=840430, thumb_v=1, art_v=1, guid=True, blur=True):
    g = f'<Guid id="tmdb://{tmdb}"/>' if guid else ''
    return (f'<Video ratingKey="{rk}" type="movie" title="Film {rk}" addedAt="{int(added)}" '
            f'updatedAt="{int(updated or added)}" thumb="/library/metadata/{rk}/thumb/{thumb_v}" '
            f'art="/library/metadata/{rk}/art/{art_v}">{g}{UB if blur else ""}</Video>')


def show(rk, tmdb=1399):
    return (f'<Directory ratingKey="{rk}" type="show" title="Show {rk}" addedAt="1" updatedAt="{int(NOW)}" '
            f'thumb="/library/metadata/{rk}/thumb/5" art="/library/metadata/{rk}/art/5">'
            f'<Guid id="tmdb://{tmdb}"/>{UB}</Directory>')


def episode(rk, show_rk, added):
    return (f'<Video ratingKey="{rk}" type="episode" grandparentRatingKey="{show_rk}" parentRatingKey="{rk - 1}" '
            f'title="Ep" addedAt="{int(added)}" updatedAt="{int(added)}" thumb="/library/metadata/{rk}/thumb/1"/>')


class FakePlex:
    """Plex's library API as library_watch reads it. `items[(section, type)]` lists the XML of the titles there."""
    plex_url, plex_token, is_configured = 'http://plex.test:32400', 'tok', True

    def __init__(self):
        self.sections = {'2': ('movie', '100'), '3': ('show', '200')}
        self.items = {}
        self.metadata = {}
        self.calls = []
        self.down = set()
        self.index = {'complete': True, 'movies_by_title': {}, 'tv_by_title': {}}
        self.index_refreshes = 0

    def _get(self, path, params=None, timeout=None):
        self.calls.append((path, dict(params or {})))
        if path in self.down:
            return None
        if path == '/library/sections':
            return ET.fromstring('<MediaContainer>' + ''.join(
                f'<Directory key="{k}" type="{t}" contentChangedAt="{c}"/>' for k, (t, c) in self.sections.items())
                + '</MediaContainer>')
        if path.startswith('/library/sections/'):
            sec = path.split('/')[3]
            since = float(params['updatedAt>'])
            els = [ET.fromstring(x) for x in self.items.get((sec, params['type']), [])]
            return ET.fromstring('<MediaContainer/>') if not els else _container(
                [e for e in els if float(e.get('updatedAt')) > since])
        if path.startswith('/library/metadata/'):
            keys = path.rsplit('/', 1)[1].split(',')
            return _container([ET.fromstring(self.metadata[k]) for k in keys if k in self.metadata])
        raise AssertionError(path)

    def build_ownership_index(self):
        return self.index

    def refresh_ownership_index(self):
        self.index_refreshes += 1
        return self.index


def _container(els):
    root = ET.Element('MediaContainer')
    root.extend(els)
    return root


@pytest.fixture
def watch(tmp_path, monkeypatch):
    """A fresh watch: its state file, the blur renders and every queue in a test folder; TMDb, logos recorded."""
    monkeypatch.setattr(library_watch, '_state_path', lambda: tmp_path / 'library_watch.json')
    monkeypatch.setattr(ultrablur_routes, '_blur_dir', lambda: tmp_path)
    monkeypatch.setattr(library_watch, '_timings', [])
    monkeypatch.setattr(library_watch, '_last_keys', None)
    monkeypatch.setattr(library_watch, '_refresh_index', lambda plex: plex.refresh_ownership_index())
    monkeypatch.setattr(library_watch, '_index_asked', 0.0)
    rec = SimpleNamespace(details=[], logos=[], logo_known={})
    from app import detail_routes
    monkeypatch.setattr(detail_routes, 'warm_titles',
                        lambda titles, priority, max_age=meta_cache.FRESH_S: rec.details.append((list(titles), priority, max_age)))
    monkeypatch.setitem(home_rails._cfg, 'logo_warm', lambda pairs: rec.logos.extend(pairs) or {})
    monkeypatch.setitem(home_rails._cfg, 'logo_cached', lambda tid, kind: rec.logo_known.get((tid, kind), (False, None)))
    with art_warm._cv:
        art_warm._heap.clear(); art_warm._queued.clear()
    meta_cache._reset_queue()
    library_watch._load()
    plex = FakePlex()
    library_watch._state.update(server=plex.plex_url, cursor=NOW - 600)
    yield plex, rec
    with art_warm._cv:
        art_warm._heap.clear(); art_warm._queued.clear()
    meta_cache._reset_queue()


def _queued():
    with art_warm._cv:
        return sorted((p, k) for p, _n, k, _w in art_warm._heap)


def _store_all(plex, rk, rec, tmdb, kind='movie'):
    """Everything the title's popup needs, stored (what the workers would have done)."""
    item = library_watch._state['pending'][rk]
    for key, _w in library_watch._plex_keys(plex, item).values():
        art_cache.store().put(key, JPG, library=True)
    (ultrablur_routes._blur_dir() / ('-'.join(item['corners']) + '.png')).write_bytes(b'\x89PNG')
    meta_cache.store().put(f'tmdb:{kind}:{tmdb}', {'id': tmdb})
    rec.logo_known[(tmdb, kind if kind == 'movie' else 'tv')] = (True, None)


def test_a_new_movie_is_queued_ahead_of_everything_and_reported_ready(watch, caplog):
    plex, rec = watch
    art_warm.enqueue([('plex|http://plex.test:32400|/library/metadata/1/thumb/1|500x0', lambda: None)],
                     art_warm.PRIO_LIBRARY)
    plex.items[('2', 1)] = [movie(99414, added=NOW - 20)]
    library_watch.look(plex, now=NOW)

    q = _queued()
    assert [p for p, _k in q[:3]] == [art_warm.PRIO_NEW] * 3                     # ahead of the daily pass
    keys = [k for _p, k in q]
    assert 'plex|http://plex.test:32400|/library/metadata/99414/thumb/1|500x0' in keys
    assert 'plex|http://plex.test:32400|/library/metadata/99414/art/1|1280x720' in keys
    assert 'blur|112233-445566-778899-aabbcc' in keys
    assert rec.details == [([('movie', 840430)], meta_cache.PRIO_NEW, meta_cache.FRESH_S)]
    assert rec.logos == [(840430, 'movie')]
    assert library_watch.check(plex, now=NOW + 1) == 1                          # nothing stored yet

    _store_all(plex, '99414', rec, 840430)
    with caplog.at_level('INFO', logger='app.library_watch'):
        assert library_watch.check(plex, now=NOW + 40) == 0
    assert "movie 99414 'Film 99414' ready 60 s after Plex added it (seen after 20 s)" in caplog.text
    assert library_watch.stats()['plex_to_ready_p50_s'] == 60


def test_an_unchanged_library_costs_one_request(watch):
    plex, _rec = watch
    library_watch.look(plex, now=NOW)
    plex.calls.clear()
    library_watch.look(plex, now=NOW + 30)
    assert [c[0] for c in plex.calls] == ['/library/sections']


def test_each_look_starts_where_the_last_ended_with_an_overlap(watch):
    plex, _rec = watch
    library_watch.look(plex, now=NOW)
    plex.sections['2'] = ('movie', '101')
    plex.calls.clear()
    library_watch.look(plex, now=NOW + 30)
    asked = [p for path, p in plex.calls if path == '/library/sections/2/all']
    assert asked == [{'type': 1, 'updatedAt>': int(NOW - library_watch.OVERLAP_S), 'includeGuids': 1}]


def test_a_library_that_cannot_be_read_is_asked_again_from_the_same_place(watch):
    plex, _rec = watch
    plex.down.add('/library/sections/2/all')
    library_watch.look(plex, now=NOW)
    assert library_watch._state['cursor'] == NOW - 600 and '2' not in library_watch._state['counters']
    plex.down.clear()
    plex.items[('2', 1)] = [movie(7, added=NOW - 300)]
    library_watch.look(plex, now=NOW + 30)
    assert '7' in library_watch._state['pending']


def test_overlap_does_not_prepare_the_same_version_twice(watch):
    plex, rec = watch
    plex.items[('2', 1)] = [movie(7, added=NOW - 20)]
    library_watch.look(plex, now=NOW)
    plex.sections['2'] = ('movie', '101')
    library_watch.look(plex, now=NOW + 30)
    assert len(rec.details) == 1


def test_a_new_episode_prepares_its_show_with_current_details(watch):
    plex, rec = watch
    plex.items[('3', 4)] = [episode(501, 500, added=NOW - 10)]
    plex.metadata['500'] = show(500)
    library_watch.look(plex, now=NOW)
    item = library_watch._state['pending']['500']
    assert item['kind'] == 'tv' and item['reason'] == 'episode'
    assert rec.details == [([('tv', 1399)], meta_cache.PRIO_NEW, library_watch.SHOW_DETAILS_MAX_AGE_S)]
    meta_cache.store().put('tmdb:tv:1399', {'id': 1399})          # stored before the episode came: not current
    import time
    assert 'details' in library_watch.missing(plex, dict(item, seen=time.time() + 5))


def test_a_restart_resumes_the_cursor_and_the_pending_titles(watch):
    plex, _rec = watch
    plex.items[('2', 1)] = [movie(7, added=NOW - 20)]
    library_watch.look(plex, now=NOW)
    library_watch._state.clear()
    library_watch._load()
    assert library_watch._state['cursor'] == NOW and '7' in library_watch._state['pending']
    assert library_watch._state['counters'] == {'2': '100', '3': '200'}


def test_a_title_still_missing_parts_is_read_again_then_left_to_the_daily_pass(watch, caplog):
    plex, rec = watch
    plex.items[('2', 1)] = [movie(7, added=NOW - 20, guid=False)]           # Plex has not matched it yet
    library_watch.look(plex, now=NOW)
    assert rec.details == []
    plex.metadata['7'] = movie(7, added=NOW - 20, guid=True)               # ...and now has
    library_watch.check(plex, now=NOW + library_watch.RETRY_S)
    assert library_watch._state['pending']['7']['tmdb'] == 840430
    assert rec.details[-1][0] == [('movie', 840430)]
    t = NOW
    with caplog.at_level('WARNING', logger='app.library_watch'):
        for _ in range(library_watch.MAX_ATTEMPTS + 1):
            t = library_watch._state['pending'].get('7', {}).get('next', t)
            library_watch.check(plex, now=t)
    assert '7' not in library_watch._state['pending'] and 'left to the daily pass' in caplog.text


def test_changed_art_replaces_the_old_version_only(watch):
    plex, _rec = watch
    s = art_cache.store()
    old_thumb = 'plex|http://plex.test:32400|/library/metadata/7/thumb/1|500x0'
    old_art = 'plex|http://plex.test:32400|/library/metadata/7/art/1|1280x720'
    other = 'plex|http://plex.test:32400|/library/metadata/70/thumb/1|500x0'
    for k in (old_thumb, old_art, other):
        s.put(k, JPG)
    plex.items[('2', 1)] = [movie(7, added=1, updated=NOW - 5, thumb_v=2)]  # a new poster, the same art
    library_watch.look(plex, now=NOW)
    assert library_watch._state['pending']['7']['reason'] == 'updated'
    assert not s.has(old_thumb) and s.has(old_art) and s.has(other)


def _index(*rks):
    return {'complete': True, 'movies_by_title': {f't{r}': [{'rating_key': r}] for r in rks}, 'tv_by_title': {}}


def test_a_title_gone_from_plex_has_its_images_removed(watch):
    _plex, _rec = watch
    s = art_cache.store()
    gone = 'plex|http://plex.test:32400|/library/metadata/7/thumb/1|500x0'
    kept = 'plex|http://plex.test:32400|/library/metadata/8/thumb/1|500x0'
    s.put(gone, JPG); s.put(kept, JPG)
    library_watch.forget_removed(_index(*range(1, 30)))
    assert library_watch.forget_removed(_index(*[r for r in range(1, 30) if r != 7])) == 1
    assert not s.has(gone) and s.has(kept)


def test_a_mass_disappearance_is_not_taken_for_removals(watch):
    _plex, _rec = watch
    s = art_cache.store()
    key = 'plex|http://plex.test:32400|/library/metadata/7/thumb/1|500x0'
    s.put(key, JPG)
    library_watch.forget_removed(_index(*range(1, 1000)))
    assert library_watch.forget_removed(_index(*range(500, 1000))) == 0
    assert s.has(key)


def test_a_library_change_with_nothing_updated_refreshes_the_index_for_removals(watch):
    plex, _rec = watch
    library_watch.look(plex, now=NOW)
    plex.sections['2'] = ('movie', '101')
    library_watch.look(plex, now=NOW + 30)
    assert plex.index_refreshes == 1
    plex.sections['2'] = ('movie', '102')
    library_watch.look(plex, now=NOW + 60)           # within INDEX_GAP_S of the last one
    assert plex.index_refreshes == 1


def test_another_plex_server_starts_afresh(watch):
    plex, _rec = watch
    library_watch._state.update(pending={'7': {}}, counters={'2': '100'})
    plex.plex_url = 'http://other:32400'
    library_watch.look(plex, now=NOW)
    assert library_watch._state['pending'] == {} and library_watch._state['server'] == 'http://other:32400'


def test_a_key_queued_by_the_daily_pass_runs_first_once_it_is_new(watch):
    ran = []
    art_warm.enqueue([('k', lambda: ran.append('low'))], art_warm.PRIO_LIBRARY)
    art_warm.enqueue([('other', lambda: ran.append('other'))], art_warm.PRIO_LIBRARY)
    art_warm.enqueue([('k', lambda: ran.append('new'))], art_warm.PRIO_NEW)
    assert _queued()[0] == (art_warm.PRIO_NEW, 'k')
    store = art_cache.store()
    real = {'new': lambda: store.put('k', JPG)}
    with art_warm._cv:          # the work stores the image, as a real fetch does
        art_warm._heap[:] = [(p, n, key, (real['new'] if (key, p) == ('k', art_warm.PRIO_NEW) else w))
                             for p, n, key, w in art_warm._heap]
    for _ in range(3):
        art_warm.run_next()
    assert ran == ['other']     # the daily pass's copy of 'k' found it stored and did nothing


def test_metadata_queued_by_the_daily_pass_runs_first_once_it_is_new(watch):
    fetched = []
    meta_cache.warm([('tmdb:movie:2', lambda: fetched.append(2) or {'id': 2})], meta_cache.PRIO_LIBRARY)
    meta_cache.warm([('tmdb:movie:1', lambda: fetched.append(1) or {'id': 1})], meta_cache.PRIO_LIBRARY)
    meta_cache.warm([('tmdb:movie:1', lambda: fetched.append(1) or {'id': 1})], meta_cache.PRIO_NEW)
    while meta_cache.run_next(block=False):
        pass
    assert fetched == [1, 2]


def test_an_older_copy_is_fetched_again_when_a_younger_one_is_asked_for(watch):
    meta_cache.store().put('tmdb:tv:5', {'id': 5, 'old': True})
    meta_cache.warm([('tmdb:tv:5', lambda: {'id': 5})], meta_cache.PRIO_NEW, max_age=0)
    assert meta_cache.run_next(block=False)
    assert meta_cache.store().get('tmdb:tv:5')[0] == {'id': 5}
