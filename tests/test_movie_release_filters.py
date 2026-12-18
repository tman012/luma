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


def _bencode(v) -> bytes:
    if isinstance(v, int):
        return f'i{v}e'.encode()
    if isinstance(v, bytes):
        return f'{len(v)}:'.encode() + v
    if isinstance(v, str):
        b = v.encode('utf-8')
        return f'{len(b)}:'.encode() + b
    if isinstance(v, list):
        return b'l' + b''.join(_bencode(x) for x in v) + b'e'
    if isinstance(v, dict):
        items = sorted((k.encode() if isinstance(k, str) else k, val) for k, val in v.items())
        return b'd' + b''.join(_bencode(k) + _bencode(val) for k, val in items) + b'e'
    raise TypeError(type(v))


def test_payload_and_import_filters_catch_disguised_hc_torrent_and_mkv(ms, tmp_path, monkeypatch):
    """Exact Digger/PrivateHD failure mode: tracker listing omits 'HC', but the .torrent
    and downloaded .mkv filename contain '.HC.' -> rejected before qBit AND refused at import."""
    from app import import_reconciler, instance, movie_dupes, movie_grabs, movie_import, movie_watchlist, tv_grab

    hc_torrent = _bencode({
        'announce': 'https://tracker.example/announce',
        'info': {
            'name': 'Digger.2026.HC.1080p.WEB-DL.AAC5.1.H.264-DUDU.mkv',
            'length': 4_000_000_000,
            'piece length': 262144,
            'pieces': b'\x00' * 20,
        },
    })
    assert mrf.payload_rejection_reasons('torrent', hc_torrent) == ['Hardcoded subtitles']

    # Multi-file torrent whose root folder omits HC but main video file has .HC.
    multi_hc = _bencode({
        'info': {
            'name': 'Digger.2026.1080p.WEB-DL-DUDU',
            'files': [
                {'length': 5000, 'path': ['README.txt']},
                {'length': 4_000_000_000, 'path': ['Digger.2026.HC.1080p.WEB-DL.AAC5.1.H.264-DUDU.mkv']},
            ],
            'piece length': 262144,
            'pieces': b'\x00' * 20,
        },
    })
    assert mrf.payload_rejection_reasons('torrent', multi_hc) == ['Hardcoded subtitles']

    # Magnet link dn= with HC
    mag = 'magnet:?xt=urn:btih:' + ('1' * 40) + '&dn=Digger.2026.HC.1080p.WEB-DL.mkv'
    assert mrf.payload_rejection_reasons('magnet', mag) == ['Hardcoded subtitles']

    # Clean torrent passes even when must_contain is configured (must_contain is checked on tracker listing)
    clean_torrent = _bencode({
        'info': {
            'name': 'Digger.2026.1080p.WEB-DL.DDP5.1.H.264-FLUX.mkv',
            'length': 5_000_000_000,
            'piece length': 262144,
            'pieces': b'\x00' * 20,
        },
    })
    assert mrf.payload_rejection_reasons('torrent', clean_torrent, {'must_contain': ['WEB-DL']}) == []

    # 1. Grab-time guard: movie_scanner.grab() rejects & blocklists BEFORE touching qBittorrent
    monkeypatch.setattr(instance, 'writes_allowed', lambda *a, **k: True)
    monkeypatch.setattr(movie_dupes, 'check', lambda *a, **k: None)
    qbit_called = []

    def fail_if_qbit(*a, **k):
        qbit_called.append(True)
        raise AssertionError('qBittorrent must never be contacted for a disguised HC torrent')

    item = {
        'title': 'Digger 2026 1080p WEB-DL AAC 5.1 x264-DUDU',
        'downloadUrl': 'https://tracker.example/dl/1',
    }
    res = movie_scanner.grab(
        item, 1248832, origin='auto', now=5000.0,
        session_factory=fail_if_qbit,
        fetch=lambda _u: ('torrent', hc_torrent),
        movie={'title': 'Digger', 'year': 2026},
    )
    assert res == {'ok': False, 'error': 'Hardcoded subtitles', 'filtered': True}
    assert qbit_called == []
    h_hc = tv_grab.info_hash('torrent', hc_torrent)
    with movie_settings.connect() as conn:
        bl = conn.execute(
            'SELECT release_title, info_hash FROM movie_blocklist WHERE tmdb_id = ?',
            (1248832,),
        ).fetchall()
    assert len(bl) == 1
    assert bl[0]['release_title'] == item['title']
    assert bl[0]['info_hash'] == h_hc

    # 2. Import-time safety net: even if a disguised download reached disk, movie_import refuses & blocklists it
    monkeypatch.setattr(movie_scanner, 'on_watchlist_added', lambda *a, **k: None)
    movie_watchlist.add({'tmdb_id': 1567605, 'title': 'Ebenezer', 'year': 2026}, now=6000.0)
    h2 = 'c' * 40
    movie_grabs.record(1567605, 'Ebenezer 2026 1080p WEB-DL AAC 5.1 x264-DUDU', h2, now=6001.0)
    dl_dir = tmp_path / 'dl_hc'
    dl_dir.mkdir(exist_ok=True)
    hc_mkv = dl_dir / 'Ebenezer.2026.HC.1080p.WEB-DL.AAC5.1.H.264-DUDU.mkv'
    hc_mkv.write_bytes(b'\x00' * 1024)
    lib_dir = tmp_path / 'movies_hc'
    lib_dir.mkdir(exist_ok=True)

    with pytest.raises(movie_import.Refused, match='Release filter: Hardcoded subtitles'):
        movie_import.import_one(
            {'hash': h2, 'name': 'Ebenezer.2026.HC.1080p.WEB-DL.AAC5.1.H.264-DUDU.mkv', 'content_path': str(hc_mkv)},
            str(lib_dir),
            now=6010.0,
        )
    # Never copied to library, still on watchlist, and blocklisted
    assert list(lib_dir.iterdir()) == []
    assert 1567605 in movie_watchlist.tmdb_ids()
    assert import_reconciler.permanent('Release filter: Hardcoded subtitles') is True
    with movie_settings.connect() as conn:
        bl2 = conn.execute('SELECT info_hash FROM movie_blocklist WHERE tmdb_id = ?', (1567605,)).fetchall()
    assert [r['info_hash'] for r in bl2] == [h2]
