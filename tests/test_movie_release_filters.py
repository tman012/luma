"""Tests for Settings > Movies release filters (hardcoded subs / HC, CAM/TS, 3D, custom terms)
and enforcement across movie_scanner, latest_grab, and remux4k."""
import pytest

from app import movie_release_filters as mrf, movie_scanner, movie_settings
from app.automation import latest_grab
from tests.test_file_management import minimal as minimal_app, store  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401
from tests.test_v182_series_detail import _req

API = '/api/settings/movies'


@pytest.fixture
def ms(tmp_path, monkeypatch, owner):  # noqa: F811
    monkeypatch.setitem(movie_settings._cfg, 'db_path', str(tmp_path / 'mdb' / 'movies.db'))
    monkeypatch.setitem(movie_settings._cfg, 'seed_path', str(tmp_path / 'no-seed.json'))
    monkeypatch.setattr(movie_settings, '_tracker_records', lambda: [])
    return owner


def test_hardcoded_subs_detection_and_toggle():
    for bad in (
        'Dune.Part.Two.2024.1080p.HC.WEBRip.x264-GRP',
        'Dune.Part.Two.2024.HC.1080p.HDRip.AAC2.0-GRP',
        'Dune.Part.Two.2024.1080p.KORSUB.HDRip.x264-GRP',
        'Dune.Part.Two.2024.1080p.WEBRip.HARDSUB-GRP',
        'Dune.Part.Two.2024.1080p.WEB-DL.Hardcoded.Subs-GRP',
        'Dune.Part.Two.2024.1080p.CHNSUB.WEBRip-GRP',
        'HC.Dune.Part.Two.2024.1080p.WEBRip-GRP',
    ):
        assert 'Hardcoded subtitles' in mrf.rejection_reasons(bad, mrf.DEFAULTS), bad

    # Clean releases (including words containing 'hc') must NOT false-match
    for good in (
        'Dune.Part.Two.2024.1080p.WEB-DL.DDP5.1.H.264-FLUX',
        'Archive.2020.1080p.BluRay.x264-GROUP',
        'Witchcraft.2025.1080p.WEB-DL-NTb',
    ):
        assert mrf.rejection_reasons(good, mrf.DEFAULTS) == [], good

    # Turning reject_hardcoded_subs off allows HC releases through
    off = {**mrf.DEFAULTS, 'reject_hardcoded_subs': False}
    assert mrf.rejection_reasons('Dune.Part.Two.2024.1080p.HC.WEBRip.x264-GRP', off) == []


def test_cam_ts_3d_upscale_sample_and_optional_toggles():
    assert 'CAM / Telesync' in mrf.rejection_reasons('Movie.2026.1080p.HDTS.x264-GRP', mrf.DEFAULTS)
    assert 'CAM / Telesync' in mrf.rejection_reasons('Movie.2026.720p.HDCAM-GRP', mrf.DEFAULTS)
    assert 'CAM / Telesync' in mrf.rejection_reasons('Movie.2026.DVDSCR.XviD-GRP', mrf.DEFAULTS)
    # DTS audio must NOT be misclassified as TS
    assert mrf.rejection_reasons('Movie.2026.1080p.BluRay.DTS-HD.MA.5.1-GRP', mrf.DEFAULTS) == []

    # 3D in tail is blocked; 3D in movie title before year is allowed
    assert '3D release' in mrf.rejection_reasons('Avatar.2009.1080p.3D.HSBS.BluRay-GRP', mrf.DEFAULTS)
    assert mrf.rejection_reasons('Step.Up.3D.2010.1080p.BluRay.x264-GRP', mrf.DEFAULTS) == []

    assert 'Upscaled' in mrf.rejection_reasons('Movie.2026.2160p.AI.Upscale.WEB-DL-GRP', mrf.DEFAULTS)
    assert 'Sample / Extras' in mrf.rejection_reasons('Movie.2026.1080p.WEB-DL.SAMPLE-GRP', mrf.DEFAULTS)

    # Optional toggles default off
    assert mrf.rejection_reasons('Movie.2026.1080p.WEB-DL.x265-GRP', mrf.DEFAULTS) == []
    assert 'x265 / HEVC' in mrf.rejection_reasons('Movie.2026.1080p.WEB-DL.x265-GRP', {**mrf.DEFAULTS, 'reject_x265': True})

    # Dolby Vision only vs DV + HDR10 hybrid
    dv_cfg = {**mrf.DEFAULTS, 'reject_dv_only': True}
    assert 'Dolby Vision only' in mrf.rejection_reasons('Movie.2026.2160p.WEB-DL.DV.DDP5.1-GRP', dv_cfg)
    assert mrf.rejection_reasons('Movie.2026.2160p.WEB-DL.DV.HDR10.DDP5.1-GRP', dv_cfg) == []

    # AV1 and Non-English
    assert 'AV1' in mrf.rejection_reasons('Movie.2026.1080p.WEB-DL.AV1-GRP', {**mrf.DEFAULTS, 'reject_av1': True})
    assert 'Non-English' in mrf.rejection_reasons('Movie.2026.1080p.FRENCH.WEB-DL-GRP', {**mrf.DEFAULTS, 'reject_non_english': True})


def test_custom_must_not_contain_and_must_contain():
    cfg = {**mrf.DEFAULTS, 'must_not_contain': ['YTS', 'BONE'], 'must_contain': ['FLUX', 'NTb']}
    assert mrf.rejection_reasons('Movie.2026.1080p.WEB-DL.DDP5.1-FLUX', cfg) == []
    assert 'Blocked term: YTS' in mrf.rejection_reasons('Movie.2026.1080p.WEB-DL-YTS', cfg)
    # Token-boundary match: 'YTS' must not match inside 'Bytes'
    assert mrf.rejection_reasons('Bytes.2026.1080p.WEB-DL-NTb', cfg) == []
    assert 'Missing required term' in mrf.rejection_reasons('Movie.2026.1080p.WEB-DL-OTHER', cfg)


def test_settings_api_get_and_put_release_filters(ms):
    r = _req(ms, 'get', API)
    assert r.status_code == 200
    rf = r.get_json()['release_filters']
    assert rf == mrf.DEFAULTS

    # Partial update merges cleanly and deduplicates terms case-insensitively
    r2 = _req(ms, 'put', API, {
        'release_filters': {
            'reject_dv_only': True,
            'must_not_contain': ['YTS', ' evo ', 'yts'],
            'must_contain': ['FLUX'],
        }
    })
    assert r2.status_code == 200, r2.get_json()
    rf2 = r2.get_json()['release_filters']
    assert rf2['reject_hardcoded_subs'] is True
    assert rf2['reject_dv_only'] is True
    assert rf2['must_not_contain'] == ['YTS', 'evo']
    assert rf2['must_contain'] == ['FLUX']

    # Invalid payloads return 400
    for bad in (
        {'release_filters': {}},
        {'release_filters': {'unknown_flag': True}},
        {'release_filters': {'reject_hardcoded_subs': 'yes'}},
        {'release_filters': {'must_not_contain': ['']}},
        {'release_filters': {'must_not_contain': ['x' * 61]}},
        {'release_filters': {'must_not_contain': ['a'] * 41}},
    ):
        assert _req(ms, 'put', API, bad).status_code == 400, bad


def test_movie_scanner_and_latest_grab_enforce_release_filters(ms):
    prof = movie_settings.view()['profiles'][0]
    movie = {'tmdb_id': 100, 'title': 'Paper Tiger', 'year': 2026, 'runtime': 110}
    hc = {'title': 'Paper.Tiger.2026.1080p.HC.WEBRip.x264-GRP', 'seeders': 500, 'size': 3 * 1024**3, 'indexerId': 1}
    clean = {'title': 'Paper.Tiger.2026.1080p.WEB-DL.DDP5.1.H.264-FLUX', 'seeders': 50, 'size': 4 * 1024**3, 'indexerId': 1}
    blocked_grp = {'title': 'Paper.Tiger.2026.1080p.WEB-DL.x264-YTS', 'seeders': 900, 'size': 2 * 1024**3, 'indexerId': 1}

    movie_settings.apply_put({'release_filters': {'must_not_contain': ['YTS']}})

    # candidates() skips HC and YTS even though they have far more seeders
    picks = movie_scanner.candidates([hc, blocked_grp, clean], movie, prof)
    assert [p['item']['title'] for p in picks] == [clean['title']]

    # _release() surfaces clear rejection reasons for interactive search
    rel_hc = movie_scanner._release(hc, movie, prof, set(), False)
    assert 'Hardcoded subtitles' in rel_hc['rejections']
    rel_yts = movie_scanner._release(blocked_grp, movie, prof, set(), False)
    assert 'Blocked term: YTS' in rel_yts['rejections']

    # latest_grab.matches() also rejects HC and must_not_contain while allowing clean releases
    ok_hc, why_hc = latest_grab.matches(hc['title'], hc['size'], latest_grab.DEFAULTS)
    assert not ok_hc and why_hc == 'Hardcoded subtitles'
    ok_yts, why_yts = latest_grab.matches(blocked_grp['title'], blocked_grp['size'], latest_grab.DEFAULTS)
    assert not ok_yts and why_yts == 'Blocked term: YTS'
    ok_clean, _ = latest_grab.matches(clean['title'], clean['size'], latest_grab.DEFAULTS)
    assert ok_clean is True
