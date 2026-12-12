"""v254 What you're missing: the rail's settings, the day's slate dealt from the Missing movies list (ownership is
Plex + in-flight grabs + the native watchlist), dismiss and restore, and the data-dir-only exemption. The list, TMDb
and Plex are fakes."""
import json
import os
import re
from datetime import date
from pathlib import Path

import pytest

from app import daily_missing as dm, instance
from app.automation import wym_full, wym_store as ws

ROOT = Path(__file__).resolve().parents[1]
YEAR = date.today().year


def film(tid, title, year=2010, genres=(18,), poster=True):
    return {'tmdb_id': tid, 'title': title, 'year': year, 'poster_path': f'/p{tid}.jpg' if poster else None,
            'original_language': 'en', 'genre_ids': list(genres)}


LIST = [film(1, 'Heat', 1995), film(2, 'Owned By Id', 2000), film(3, 'Owned By Title', 2001), film(4, 'Grabbing', 2002),
        film(5, 'Watchlisted', 2003), film(9, 'No Poster', 2006, poster=False), film(10, 'Spooky', 2007, genres=(27,)),
        film(13, 'Soft Tier', 2011), film(14, 'Recent', YEAR), film(15, 'Comedy', 2012, genres=(35,)),
        film(20, 'Trakt Only', 2013)]


@pytest.fixture
def svc(tmp_path, monkeypatch):
    """Fake outside services and a fake Missing movies list (st['pool']); data files in tmp_path."""
    monkeypatch.setitem(ws._cfg, 'data_dir', str(tmp_path))
    dm._forget_memory()
    calls = []
    plex = {'movies_by_tmdb': {'2': {'title': 'Owned By Id', 'year': 2000, 'tmdb_id': 2}},
            'movies_by_title': {'x': [{'title': 'Owned by title', 'year': 2001}]}}
    st = {'plex': plex, 'on': True, 'pool': list(LIST), 'calls': calls}
    monkeypatch.setattr(dm, 'http_get', lambda url, *a, **k: calls.append(url))
    monkeypatch.setattr(dm, 'tmdb_key', lambda: 'key')
    monkeypatch.setattr(dm, 'plex_index', lambda cached_only=False: st['plex'])
    monkeypatch.setattr(dm, 'in_flight', lambda: {4})
    monkeypatch.setattr(dm, 'watchlist_ids', lambda: {5})
    monkeypatch.setattr(dm, 'rail_on', lambda: st['on'])

    def fake_list(args, cached_only=False):
        # v383: the rail deals from the Missing movies list (wym_full.serve), which leaves out owned, in-flight,
        # watchlisted and dismissed films.
        own, gone = dm._owned(cached_only=cached_only), dm._read_dismissed()
        movies = [c for c in st['pool'] if not dm._is_owned(c, own) and int(c['tmdb_id']) not in gone]
        return {'movies': movies, 'total': len(movies), 'built_at_iso': 'today'}
    monkeypatch.setattr(wym_full, 'serve', fake_list)
    monkeypatch.setattr(wym_full, 'read', lambda: {'source': 'imdb', 'candidates': st['pool']})
    yield st
    dm._forget_memory()


def ids(movies):
    return sorted(m['tmdb_id'] for m in movies)


# ---------------------------------------------------------------- settings

def test_defaults():
    assert ws.defaults() == {'movies_shown': 20, 'no_repeat_days': 3, 'exclude_genres': [], 'require_poster': True}
    assert len(ws.GENRES) == 14                                   # (Home screen owns show/hide)


def test_save_validates_and_writes_0600(svc, tmp_path):
    ws.save({'movies_shown': 40, 'exclude_genres': ['Horror', 'Comedy']})
    s = ws.settings()
    assert s['movies_shown'] == 40 and s['exclude_genres'] == ['Comedy', 'Horror']
    assert oct(os.stat(tmp_path / ws.SETTINGS_FILE).st_mode & 0o777) == '0o600'
    for bad in ({'movies_shown': 4}, {'movies_shown': 41}, {'no_repeat_days': 15}, {'exclude_genres': ['War']},
                {'require_poster': 'yes'}, {'show': False}, {'languages': ['en']}, None):
        with pytest.raises(ws.Invalid):
            ws.save(bad)


def test_bad_saved_values_and_an_older_versions_keys_are_ignored(svc, tmp_path):
    (tmp_path / ws.SETTINGS_FILE).write_text(json.dumps(
        {'movies_shown': 99, 'no_repeat_days': 5, 'rebuild_hours': 8, 'trakt_lists': ['popular'], 'year_to': None}))
    assert ws.settings() == {**ws.defaults(), 'no_repeat_days': 5}
    ws.save({'movies_shown': 10})
    assert ws.settings()['no_repeat_days'] == 5


# ---------------------------------------------------------------- ownership

def test_no_radarr_or_upgrade_db_in_ownership():
    code = (ROOT / 'app' / 'daily_missing.py').read_text().split('"""', 2)[2]          # past the module doc
    assert 'radarr' not in code.lower() and 'upgrade_library' not in code


# ---------------------------------------------------------------- the slate

def test_slate_applies_settings_at_once_and_is_stable(svc):
    a = dm.get_rail()
    assert a['title'] == "What you're missing" and ids(a['movies']) == [1, 10, 13, 14, 15, 20]
    assert dm.get_rail()['movies'] == a['movies']                 # stable for the day
    ws.save({'exclude_genres': ['Horror'], 'movies_shown': 5})
    b = dm.get_rail()
    assert len(b['movies']) == 5 and 10 not in ids(b['movies'])
    assert all(m['owned'] is False and m['media_type'] == 'movie' for m in b['movies'])


def test_slate_rechecks_ownership(svc, monkeypatch):
    monkeypatch.setattr(dm, 'in_flight', lambda: {1, 4})
    assert 1 not in ids(dm.get_rail()['movies'])


def test_dont_repeat_prefers_unseen_titles(svc, monkeypatch):
    monkeypatch.setattr(dm, '_today_ny', lambda: '2026-10-22')
    ws.save({'movies_shown': 5})
    first = ids(dm.get_rail()['movies'])
    monkeypatch.setattr(dm, '_today_ny', lambda: '2026-10-23')
    dm._forget_memory()
    second = ids(dm.get_rail()['movies'])
    assert set(first) | set(second) == {1, 10, 13, 14, 15, 20} and len(set(first) & set(second)) == 4
    ws.save({'no_repeat_days': 0})
    assert len(ids(dm.get_rail()['movies'])) == 5


def test_dismiss_and_restore(svc):
    r = dm.dismiss(1)
    assert r['ok'] and r['dismissed_count'] == 1 and 1 not in ids(dm.get_rail()['movies'])
    d = dm.list_dismissed()
    assert svc['calls'] == []                                     # the title comes from the list, not a TMDb lookup
    assert d['items'][0]['tmdb_id'] == 1 and d['items'][0]['title'] == 'Heat' and d['items'][0]['year'] == 1995
    assert dm.dismiss(1)['already'] is True
    assert dm.restore(1)['restored'] is True and 1 in ids(dm.get_rail()['movies'])
    assert dm.list_dismissed()['count'] == 0
    with pytest.raises(ValueError):
        dm.dismiss(0)


def test_hidden_rail_serves_nothing(svc):
    svc['on'] = False
    r = dm.get_rail()
    assert r['enabled'] is False and r['movies'] == []
    assert dm.status()['on_home'] is False


def test_an_empty_list_serves_nothing(svc):
    svc['pool'] = []
    r = dm.get_rail()
    assert r['empty'] and r['movies'] == [] and not svc['calls']


def test_the_rail_deals_only_from_the_missing_movies_list(svc, monkeypatch):
    keep = [c for c in LIST if c['tmdb_id'] in (1, 14)]
    monkeypatch.setattr(wym_full, 'serve', lambda args, cached_only=False: {'movies': keep, 'built_at_iso': 'x'})
    r = dm.get_rail()
    assert ids(r['movies']) == [1, 14] and r['source'] == 'imdb' and r['pool_size'] == 2


def test_the_home_rail_reads_the_list_with_the_cached_plex_index(svc, monkeypatch):
    seen = []
    monkeypatch.setattr(wym_full, 'serve', lambda args, cached_only=False: seen.append(cached_only) or {'movies': []})
    dm.get_rail(cached_owned=True)
    dm.get_rail()
    assert seen == [True, False]


def test_status_is_the_lists(svc, monkeypatch):
    """v384: the rail deals from the Missing movies list, so its status is the list's; pool_size is what it can deal."""
    monkeypatch.setattr(wym_full, 'status', lambda: {'building': True, 'error': None, 'built_at_iso': '2026-12-11T06:00:00-05:00'})
    s = dm.status()
    assert s == {'on_home': True, 'building': True, 'last_rebuilt': '2026-12-11T06:00:00-05:00', 'pool_size': 6,
                 'next_rebuild': None, 'error': None}
    ws.save({'exclude_genres': ['Horror']})
    assert dm.status()['pool_size'] == 5                          # the rail's own filters count


# ---------------------------------------------------------------- the exemption

def test_daily_missing_is_data_dir_only_not_gated():
    assert instance.writes_allowed('daily_missing') and instance.data_dir_only('daily_missing')
    assert all(job != 'daily_missing' for _, job in instance.ENDPOINTS)


def test_the_refresher_starts(monkeypatch):
    from app.automation import wym_full
    monkeypatch.setattr(dm, '_thread_started', False)
    monkeypatch.setattr(wym_full, '_thread_started', False)
    started = []
    monkeypatch.setattr(dm.threading.Thread, 'start', lambda self: started.append(self.name))
    assert dm.start_daily_missing_thread() is True and started == ['wym-full-pool']
    assert dm.start_daily_missing_thread() is False


def test_the_module_never_writes_outside_its_json():
    src = (ROOT / 'app' / 'daily_missing.py').read_text()
    for bad in ('requests.post', 'requests.put', 'requests.delete', '.unlink(', 'shutil', 'qbit', 'add_movie',
                'grab(', 'sqlite3', 'os.remove', 'rmtree'):
        assert bad not in src, bad
    writes = re.findall(r'(\w+)\.write_text\(', src)
    assert writes and set(writes) == {'tmp'}
    assert re.findall(r"_data_dir\(\) / '([^']+)'", src) == ['what_youre_missing_dismissed.json',
                                                            'what_youre_missing_served.json']
