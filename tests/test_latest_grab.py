"""Settings > Automation > Latest auto-grab, native (Dec 16: prod's latest_auto_grab.py without Prowlarr or Radarr).
Trackers, TMDb, Plex and the grab path are replaced here; the release filters are the module's own."""
import time

import pytest

from app import movie_import
from app.automation import gr_store, latest_grab, remux4k

H = 3600
PROD = {'enabled': True, 'min_seeders': 200, 'max_age_hours': 24, 'scan_interval_minutes': 15}
FILTERS = {'resolutions': ['720p', '1080p'], 'sources': ['WEB-DL', 'WEBRip', 'BluRay'], 'x265': False,
           'english_only': True, 'max_size_gb': 0}


def item(title, seeders=300, age_h=2.0, tracker='IPT', guid=None, now=None):
    now = time.time() if now is None else now
    pub = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - age_h * H)) if age_h is not None else None
    return {'title': title, 'seeders': seeders, 'size': 4_000_000_000, 'indexer': tracker, 'indexerId': 1,
            'publishDate': pub, 'downloadUrl': f'/x/{guid or title}', 'guid': guid or f'g:{tracker}:{title}'}


class World:
    def __init__(self):
        self.items = {'IPT': [], 'BHD': []}
        self.searches = []
        self.tmdb = {}
        self.plex = {'movies_by_title': {
            'a': [{'title': 'Owned Movie', 'year': 2025, 'library_section_id': 1, 'tmdb_id': 900}],
            'b': [{'title': 'Only In 4K', 'year': 2025, 'library_section_id': 4, 'tmdb_id': 901}]}}
        self.grabs = []


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setitem(gr_store._cfg, 'db_path', str(tmp_path / 'automation.db'))
    monkeypatch.setattr(latest_grab, '_legacy', lambda: dict(PROD))
    world = World()

    def search(cfg, now):
        world.searches.append(cfg['name'])
        return list(world.items[cfg['name']]), [{'name': cfg['name'], 'status': 'ok'}]

    def grab(it, tmdb_id, movie, now, uhd=False):
        world.grabs.append((it['title'], tmdb_id) if not uhd else (it['title'], tmdb_id, '4k'))
        return {'ok': True, 'hash': f'h{len(world.grabs)}'}

    monkeypatch.setattr(latest_grab, 'tracker_list', lambda: [{'id': 1, 'name': 'IPT'}, {'id': 2, 'name': 'BHD'}])
    monkeypatch.setattr(latest_grab, 'search', search)
    monkeypatch.setattr(latest_grab, 'plex_index', lambda: world.plex)
    monkeypatch.setattr(latest_grab, 'grabs_allowed', lambda: True)
    monkeypatch.setattr(latest_grab, 'grab', grab)
    monkeypatch.setattr(latest_grab, 'note_origin', lambda h, it, c: None)
    monkeypatch.setattr(remux4k, 'settings', lambda: {'plex_4k_section_id': 4})
    monkeypatch.setattr(remux4k, 'tmdb_key', lambda: 'k')
    monkeypatch.setattr(remux4k, 'tmdb_get', lambda path, params: world.tmdb.get(params.get('query'), {'results': []}))
    monkeypatch.setitem(remux4k._sleep, 'fn', lambda s: None)
    monkeypatch.setitem(latest_grab._preview, 'result', None)
    return world


def movie(world, query, tmdb_id, title, year=2025):
    world.tmdb[query] = {'results': [{'id': tmdb_id, 'title': title, 'original_title': title,
                                      'release_date': f'{year}-05-01'}]}


def decisions(res):
    return {r['release']: r['decision'] for r in res['releases']}


def test_prods_settings_come_back_and_the_interval_is_never_under_15_minutes(w):
    assert latest_grab.settings() == {**PROD, **FILTERS}       # prod's numbers; its Radarr profile = the default filters
    with pytest.raises(latest_grab.Invalid) as e:
        latest_grab.save({'scan_interval_minutes': 14})
    assert 'scan_interval_minutes' in e.value.errors


def test_legacy_reads_prods_block(monkeypatch):
    from app import settings_manager
    block = {'enabled': True, 'max_age_hours': 24, 'min_seeders': 200, 'quality_profile_id': 7,
             'scan_interval_minutes': 15, 'plex_4k_section_id': 0}

    class Fake:
        def get(self, key, default=None):
            return block.get(key.rsplit('.', 1)[1], default)
    monkeypatch.setattr(settings_manager, 'SettingsFile', Fake)
    assert latest_grab._legacy() == PROD


def test_a_run_grabs_new_high_seeded_movies_the_filters_allow_and_plex_lacks(w):
    movie(w, 'hot movie', 1, 'Hot Movie')
    movie(w, 'owned movie', 900, 'Owned Movie')
    movie(w, 'only in 4k', 901, 'Only In 4K')
    movie(w, 'old movie', 3, 'Old Movie')
    movie(w, 'uhd only', 4, 'UHD Only')
    w.items['IPT'] = [item('Hot.Movie.2025.1080p.WEB-DL.H264-A', seeders=900),
                      item('Owned.Movie.2025.1080p.WEB-DL.H264-A', seeders=500),
                      item('Only.In.4K.2025.1080p.WEB-DL.H264-A', seeders=400),
                      item('Old.Movie.2025.1080p.WEB-DL.H264-A', seeders=800, age_h=30),
                      item('UHD.Only.2025.2160p.WEB-DL.DV-A', seeders=700),
                      item('Quiet.Movie.2025.1080p.WEB-DL.H264-A', seeders=20)]
    w.items['BHD'] = [item('Hot.Movie.2025.1080p.WEB-DL.H264-B', seeders=300, tracker='BHD')]
    res = latest_grab.run('manual')
    assert sorted(w.grabs) == [('Hot.Movie.2025.1080p.WEB-DL.H264-A', 1), ('Only.In.4K.2025.1080p.WEB-DL.H264-A', 901)]
    d = decisions(res)
    assert d['Owned.Movie.2025.1080p.WEB-DL.H264-A'] == 'in_plex'
    assert d['Old.Movie.2025.1080p.WEB-DL.H264-A'] == 'age'
    assert d['UHD.Only.2025.2160p.WEB-DL.DV-A'] == 'filtered'          # 2160p is off by default, as on prod
    assert d['Hot.Movie.2025.1080p.WEB-DL.H264-B'] == 'same_movie'
    assert 'Quiet.Movie.2025.1080p.WEB-DL.H264-A' not in d          # under the seeders: counted, not listed
    assert res['checked'] == 7 and res['grabbed'] == 2
    ipt = next(t for t in res['trackers'] if t['name'] == 'IPT')
    assert ipt['top_seeders'] == 900 and 29.9 <= ipt['span_hours'] <= 30.1     # what the page covered: shown per run
    assert movie_import._watch(1) == {'tmdb_id': 1, 'title': 'Hot Movie', 'year': 2025}


def test_one_page_per_tracker_per_run_and_a_grabbed_movie_is_not_grabbed_again(w):
    movie(w, 'hot movie', 1, 'Hot Movie')
    w.items['IPT'] = [item('Hot.Movie.2025.1080p.WEB-DL.H264-A', seeders=900)]
    latest_grab.run('manual')
    w.items['IPT'] = [item('Hot.Movie.2025.1080p.WEB-DL.H264-C', seeders=950)]
    res = latest_grab.run('manual')
    assert w.searches == ['IPT', 'BHD', 'IPT', 'BHD']
    assert len(w.grabs) == 1 and decisions(res)['Hot.Movie.2025.1080p.WEB-DL.H264-C'] == 'already_grabbed'
    assert res['candidates'] == 0 and res['already_grabbed'] == 1      # the last-run line says why nothing was grabbed


def test_preview_grabs_nothing_and_plex_unread_refuses(w):
    movie(w, 'hot movie', 1, 'Hot Movie')
    w.items['IPT'] = [item('Hot.Movie.2025.1080p.WEB-DL.H264-A', seeders=900)]
    res = latest_grab.run('preview')
    assert res['would_grab'] == 1 and not w.grabs and latest_grab.history() == []
    w.plex = {}
    res = latest_grab.run('manual')
    assert res['error'] == "Couldn't read Plex" and not w.grabs


def test_its_search_is_the_guarded_automatic_movie_search(monkeypatch):
    """One empty search (the tracker's newest page) on the automation purpose in the movies section: the guard's movie
    bucket, spacing, daily cap and backoff hold it. Never the feed purpose, which has no cap."""
    from app import movie_scanner, tv_search
    calls = []
    monkeypatch.setattr(tv_search, 'query_trackers', lambda *a, **k: calls.append((a, k)) or ([], []))
    latest_grab.search({'id': 1, 'name': 'IPT'}, 1.0)
    (args, kw), = calls
    assert args[:4] == ('', tv_search.AUTOMATION, None, False)
    assert kw == {'categories': movie_scanner.MOVIE_CATEGORIES, 'section': movie_scanner.SECTION}
    assert latest_grab.FIRST_RUN_S - remux4k.FIRST_RUN_S >= 60     # never queued on a tracker behind 4K Remux


def test_ipt_also_reads_its_most_seeded_page_so_the_age_window_is_real(monkeypatch):
    """Dec 16: IPT's newest page reached back ~1.5 hours, so I Play Rocky and Paper Tiger (1.5 days old, ~2,000
    seeders) were never seen with 48 hours set. IPT also lists its most seeded first: that page is read too, after
    the newest one, and both feed the age and seeders filters."""
    from app import tv_search
    calls = []

    def fake(*a, **k):
        calls.append(k.get('sort', ''))
        page = [{'title': 'Paper.Tiger.2026.1080p'}] if k.get('sort') == 'seeders' else [{'title': 'New.Thing.2026'}]
        return page, [{'status': 'ok'}]
    monkeypatch.setattr(tv_search, 'query_trackers', fake)
    got, sts = latest_grab.search({'id': 1, 'name': 'IPTorrents', 'type': 'iptorrents'}, 1.0)
    assert calls == ['', 'seeders']
    assert [g['title'] for g in got] == ['New.Thing.2026', 'Paper.Tiger.2026.1080p'] and sts == [{'status': 'ok'}]
    calls.clear()
    latest_grab.search({'id': 2, 'name': 'BeyondHD', 'type': 'beyondhd'}, 1.0)   # its seeders sort is all-time
    assert calls == ['']


def test_a_most_seeded_page_that_fails_leaves_the_newest_page_and_a_failed_newest_page_sends_no_second(monkeypatch):
    from app import tv_search
    answers = {'': ([{'title': 'New.Thing.2026'}], [{'status': 'ok'}]), 'seeders': ([], [{'status': 'skipped'}])}
    calls = []
    monkeypatch.setattr(tv_search, 'query_trackers', lambda *a, **k: calls.append(k.get('sort', '')) or answers[k.get('sort', '')])
    cfg = {'id': 1, 'name': 'IPTorrents', 'type': 'iptorrents'}
    assert latest_grab.search(cfg, 1.0) == ([{'title': 'New.Thing.2026'}], [{'status': 'ok'}])
    answers[''] = ([], [{'status': 'failed'}])
    calls.clear()
    assert latest_grab.search(cfg, 1.0) == ([], [{'status': 'failed'}]) and calls == ['']


def test_the_most_seeded_page_waits_for_the_guards_movie_spacing_instead_of_giving_up(monkeypatch):
    """Seen live on the first scan after the change: the second IPT request went out at once and the guard refused it
    ('movie spacing'). It now waits for the slot the guard names (remux4k.paced), then is sent again."""
    import time as _t
    from app import tv_search
    slept, calls = [], []
    seeded = iter([([], [{'status': 'rate', 'reset_at': _t.time() + 30}]),
                   ([{'title': 'I.Play.Rocky.2026.1080p'}], [{'status': 'ok'}])])

    def fake(*a, **k):
        calls.append(k.get('sort', ''))
        return next(seeded) if k.get('sort') == 'seeders' else ([{'title': 'New.Thing.2026'}], [{'status': 'ok'}])
    monkeypatch.setattr(tv_search, 'query_trackers', fake)
    monkeypatch.setitem(remux4k._sleep, 'fn', slept.append)
    monkeypatch.setattr(remux4k, 'spacing_s', lambda: 60.0)
    got, _ = latest_grab.search({'id': 1, 'name': 'IPTorrents', 'type': 'iptorrents'}, 1.0)
    assert calls == ['', 'seeders', 'seeders'] and len(slept) == 1 and 25 <= slept[0] <= 31
    assert [g['title'] for g in got] == ['New.Thing.2026', 'I.Play.Rocky.2026.1080p']


def ok(name, size=None, **cfg):
    return latest_grab.matches(name, size, {**FILTERS, **cfg})


def test_the_default_filters_are_the_originals_standard_rule():
    """The original's _matches_standard and foreign-language filter, ported verbatim (checked against the original's
    own code on 158 live release names, Dec 16)."""
    assert ok('Hot.Movie.2025.1080p.WEB-DL.H264-A')[0] and ok('Hot.Movie.2025.720p.BluRay.x264-A')[0]
    assert ok('Hot.Movie.2025.1080p.WEB.h264-ELEVATE')[0] and ok('Hot Movie 2025 1080p WEBRip x264')[0]
    assert ok('Hot.Movie.2025.1080p.WEB.x265-A') == (False, 'x265/HEVC')
    assert ok('Hot.Movie.2025.1080p.BluRay.HEVC-A') == (False, 'x265/HEVC')
    assert ok('Hot.Movie.2025.1080p.BluRay.REMUX.AVC-A') == (False, 'REMUX (only WEB-DL/WEBRip/BluRay)')
    assert ok('Hot.Movie.2025.2160p.WEB-DL.DV-A') == (False, '2160p (only 720p/1080p)')
    assert ok('Hot.Movie.2025.1080p.HDTV.x264-A') == (False, 'HDTV (only WEB-DL/WEBRip/BluRay)')
    assert ok('Hot.Movie.2025.FRENCH.1080p.WEB.H264-A') == (False, 'foreign-language')
    assert ok('Hot.Movie.2025.MULTi.1080p.BluRay.x264-A') == (False, 'foreign-language')


def test_the_filters_choose_4k_remuxes_web_dl_only_x265_and_a_size_cap():
    remux = 'Hot.Movie.2025.2160p.UHD.BluRay.REMUX.DV.HEVC-A'
    assert not ok(remux)[0]
    assert ok(remux, resolutions=['2160p'], sources=['Remux'], x265=True)[0]
    assert ok(remux, resolutions=['2160p'], sources=['Remux']) == (False, 'x265/HEVC')
    assert not ok('Hot.Movie.2025.2160p.WEB-DL.DV-A', resolutions=['2160p'], sources=['Remux'])[0]
    assert not ok('Hot.Movie.2025.1080p.BluRay.x264-A', sources=['WEB-DL'])[0]
    assert ok('Hot.Movie.2025.FRENCH.1080p.WEB.H264-A', english_only=False)[0]
    assert ok('Hot.Movie.2025.1080p.WEB-DL.H264-A', 70 * 1024 ** 3, max_size_gb=60) == (False, '70.0 GB (over 60 GB)')
    assert ok('Hot.Movie.2025.1080p.WEB-DL.H264-A', 7 * 1024 ** 3, max_size_gb=60)[0]


def test_filter_settings_are_checked(w):
    assert latest_grab.save({'resolutions': ['2160p', '1080p'], 'sources': ['Remux'], 'x265': True})['resolutions'] \
        == ['1080p', '2160p']
    for bad in ({'resolutions': []}, {'sources': ['DVD']}, {'x265': 1}, {'max_size_gb': 501}):
        with pytest.raises(latest_grab.Invalid):
            latest_grab.save(bad)


def test_a_run_skips_what_the_filters_skip(w):
    movie(w, 'hot movie', 1, 'Hot Movie')
    w.items['IPT'] = [item('Hot.Movie.2025.1080p.WEB.x265-A', seeders=900)]
    res = latest_grab.run('manual')
    assert not w.grabs and decisions(res)['Hot.Movie.2025.1080p.WEB.x265-A'] == 'filtered'


def test_a_4k_pick_is_judged_against_the_4k_library_and_grabbed_as_4k(w):
    """'Only In 4K' (in the 4K library) is owned for a 2160p pick; 'Owned Movie' (only standard) gets its 4K copy,
    and a movie can have both a standard and a 4K grab."""
    latest_grab.save({'resolutions': ['1080p', '2160p'], 'sources': ['WEB-DL', 'Remux'], 'x265': True})
    movie(w, 'owned movie', 900, 'Owned Movie')
    movie(w, 'only in 4k', 901, 'Only In 4K')
    movie(w, 'hot movie', 1, 'Hot Movie')
    w.items['IPT'] = [item('Owned.Movie.2025.2160p.BluRay.REMUX.HEVC-A', seeders=900),
                      item('Only.In.4K.2025.2160p.BluRay.REMUX.HEVC-A', seeders=800),
                      item('Hot.Movie.2025.2160p.BluRay.REMUX.HEVC-A', seeders=700),
                      item('Hot.Movie.2025.1080p.WEB-DL.H264-A', seeders=600)]
    res = latest_grab.run('manual')
    assert sorted(w.grabs) == [('Hot.Movie.2025.1080p.WEB-DL.H264-A', 1),
                               ('Hot.Movie.2025.2160p.BluRay.REMUX.HEVC-A', 1, '4k'),
                               ('Owned.Movie.2025.2160p.BluRay.REMUX.HEVC-A', 900, '4k')]
    assert decisions(res)['Only.In.4K.2025.2160p.BluRay.REMUX.HEVC-A'] == 'in_plex'
    w.items['IPT'] = [item('Hot.Movie.2025.2160p.BluRay.REMUX.HEVC-B', seeders=990)]
    assert decisions(latest_grab.run('manual'))['Hot.Movie.2025.2160p.BluRay.REMUX.HEVC-B'] == 'already_grabbed'


def test_a_4k_pick_without_the_4k_library_refuses(w, monkeypatch):
    monkeypatch.setattr(remux4k, 'settings', lambda: {'plex_4k_section_id': 0})
    latest_grab.save({'resolutions': ['2160p'], 'sources': ['Remux'], 'x265': True})
    movie(w, 'hot movie', 1, 'Hot Movie')
    w.items['IPT'] = [item('Hot.Movie.2025.2160p.BluRay.REMUX.HEVC-A', seeders=900)]
    res = latest_grab.run('manual')
    assert not w.grabs and res['error'].startswith('Choose the 4K Plex library')
