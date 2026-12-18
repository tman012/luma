"""v202 the native movie watchlist (test only), movies.db created 0600, HD-1080p default."""
import json
import os
import sqlite3

import pytest

from app import instance, movie_settings, movie_watchlist
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401
from tests.test_v182_series_detail import _req

W = '/api/movies/watchlist'


@pytest.fixture
def ms(tmp_path, monkeypatch, owner):  # noqa: F811
    monkeypatch.setitem(movie_settings._cfg, 'db_path', str(tmp_path / 'mdb' / 'movies.db'))
    monkeypatch.setitem(movie_settings._cfg, 'seed_path', str(movie_settings.SEED_FILE))
    return owner


def test_add_list_and_remove_with_the_default_profile(ms):
    assert _req(ms, 'get', W + '/tmdb-ids').get_json() == {'tmdb_ids': []}          # never seeded
    r = _req(ms, 'post', W, {'tmdb_id': 438631, 'title': 'Dune', 'year': 2021})
    assert r.status_code == 201, r.get_json()
    profiles = {p['id']: p['name'] for p in _req(ms, 'get', '/api/settings/movies').get_json()['profiles']}
    assert profiles[r.get_json()['movie']['profile_id']] == 'HD-1080p'
    pid = next(i for i, n in profiles.items() if n == '2160p Remux')
    assert _req(ms, 'post', W, {'tmdb_id': 693134, 'title': 'Dune: Part Two', 'profile_id': pid}).status_code == 201
    assert sorted(_req(ms, 'get', W + '/tmdb-ids').get_json()['tmdb_ids']) == [438631, 693134]
    for bad in ({'tmdb_id': 'x', 'title': 'a'}, {'tmdb_id': 1}, {'tmdb_id': 1, 'title': 'a', 'profile_id': 999},
                {'tmdb_id': 1, 'title': 'a', 'radarr': 1}, {'tmdb_id': 1, 'title': 'a', 'year': 1}):
        assert _req(ms, 'post', W, bad).status_code == 400, bad
    assert _req(ms, 'delete', W + '/438631').status_code == 200
    assert _req(ms, 'delete', W + '/438631').status_code == 404
    assert _req(ms, 'get', W + '/tmdb-ids').get_json()['tmdb_ids'] == [693134]


def test_writes_need_the_signed_in_owner(ms):
    from flask import jsonify
    from app import tv_settings
    tv_settings._cfg['signed_in_owner'] = lambda: (None, (jsonify({'error': 'Sign in'}), 401))
    try:
        assert _req(ms, 'post', W, {'tmdb_id': 1, 'title': 'a'}).status_code == 401
        assert _req(ms, 'delete', W + '/1').status_code == 401
    finally:
        tv_settings._cfg.pop('signed_in_owner', None)


def test_nothing_touches_radarr():
    src = open(movie_watchlist.__file__).read()
    assert 'import requests' not in src and 'radarr_' not in src.lower()


def test_the_db_is_created_0600_before_sqlite_opens_it(tmp_path, monkeypatch):
    monkeypatch.setitem(movie_settings._cfg, 'db_path', str(tmp_path / 'm' / 'movies.db'))
    seen = []
    real = sqlite3.connect

    def spy(path, *a, **k):
        seen.append(oct(os.stat(path).st_mode & 0o777))
        return real(path, *a, **k)
    monkeypatch.setattr(movie_settings.sqlite3, 'connect', spy)
    old = os.umask(0o022)
    try:
        movie_settings.profiles()
    finally:
        os.umask(old)
    assert seen[0] == '0o600'


def _old_store(tmp_path, monkeypatch, changed=False):
    """A movies.db from 1b650df: seeded from the export with 'Any' as the default."""
    db = tmp_path / 'old' / 'movies.db'
    monkeypatch.setitem(movie_settings._cfg, 'db_path', str(db))
    monkeypatch.setitem(movie_settings._cfg, 'seed_path', str(movie_settings.SEED_FILE))
    movie_settings.profiles()
    c = sqlite3.connect(db)
    c.execute("UPDATE profiles SET is_default = (name = 'Any')")
    c.execute("DELETE FROM meta WHERE key = 'default_mig_tflix'")
    if changed:
        c.execute("INSERT INTO meta (key, value) VALUES ('default_changed', 'true')")
    c.commit()
    c.close()


def test_the_owner_s_own_default_is_never_migrated(tmp_path, monkeypatch):
    _old_store(tmp_path, monkeypatch, changed=True)
    assert [p['name'] for p in movie_settings.profiles() if p['default']] == ['Any']


def test_readding_deleted_movie_reopens_imported_grab_and_blocklists_old_release(tmp_path, monkeypatch):
    from app import movie_grabs, movie_scanner
    monkeypatch.setitem(movie_settings._cfg, 'db_path', str(tmp_path / 'readd' / 'movies.db'))
    monkeypatch.setitem(movie_settings._cfg, 'seed_path', str(movie_settings.SEED_FILE))
    monkeypatch.setattr(movie_scanner, 'on_watchlist_added', lambda *a, **k: None)

    with movie_settings.connect() as conn:
        movie_scanner.ensure(conn)
    old_hash = 'a' * 40
    old_release = 'Digger 2026 1080p WEB-DL AAC5 1 H 264-DUDU'
    movie_grabs.record(1248832, old_release, old_hash, now=1000.0)
    movie_grabs.mark_imported(old_hash, path='/movies/Digger (2026)/Digger (2026).mkv', now=1100.0)
    assert old_hash not in movie_grabs.open_hashes()

    # Movie was deleted from library and is NOT on watchlist; user re-adds it to watchlist
    row = movie_watchlist.add({'tmdb_id': 1248832, 'title': 'Digger', 'year': 2026}, now=2000.0)
    assert row['tmdb_id'] == 1248832

    # Old imported grab is now 'replaced', stays excluded from open_hashes/pending, and is blocklisted
    g = movie_grabs.by_hash(old_hash)
    assert g is not None and g['state'] == 'replaced'
    assert old_hash not in movie_grabs.open_hashes()
    assert all(r['hash'] != old_hash for r in movie_grabs.pending())
    with movie_settings.connect() as conn:
        assert 1248832 in [m['tmdb_id'] for m in movie_scanner.wanted(conn)]
        blocked = movie_scanner._blocked(conn, 1248832)
        bl = conn.execute(
            'SELECT release_title, info_hash FROM movie_blocklist WHERE tmdb_id = ?',
            (1248832,),
        ).fetchall()
    assert len(bl) == 1
    assert bl[0]['release_title'] == old_release
    assert bl[0]['info_hash'] == old_hash

    prof = next(p for p in movie_settings.view()['profiles'] if p['id'] == row['profile_id'])
    movie = {'tmdb_id': 1248832, 'title': 'Digger', 'year': 2026, 'runtime': 110}
    cands = movie_scanner.candidates([
        {'title': old_release, 'guid': 'g1', 'size': 4 * 1024**3, 'seeders': 25, 'indexerId': 1},
        {'title': 'Digger 2026 1080p WEB-DL DDP5.1 H.264-FLUX', 'guid': 'g2', 'size': 5 * 1024**3, 'seeders': 20, 'indexerId': 1},
    ], movie, prof, blocked)
    assert [c['item']['title'] for c in cands] == ['Digger 2026 1080p WEB-DL DDP5.1 H.264-FLUX']

    # Re-calling add() while ALREADY on watchlist (profile change) does NOT touch an imported grab
    h2 = 'b' * 40
    movie_grabs.record(1248832, 'Digger 2026 1080p WEB-DL DDP5.1 H.264-FLUX', h2, now=3000.0)
    movie_grabs.mark_imported(h2, path='/movies/Digger (2026)/Digger (2026).mkv', now=3100.0)
    movie_watchlist.add({'tmdb_id': 1248832, 'title': 'Digger', 'year': 2026, 'profile_id': row['profile_id']}, now=3200.0)
    assert movie_grabs.by_hash(h2)['state'] == 'imported'
