"""v378 (Taylor 2026-12-10): in minimal mode Luma's service key (SmartHome's Movies page) may add a show to Luma's TV
(POST /api/settings/tv/shows, which searches for what it monitors), read whether a show is there (GET
/api/settings/tv/shows/by-tmdb/<id>) and grab a season (tests/test_tv_grab_v165.py). Nothing else on Settings > TV
opens: edits, deletes, searches, bulk changes and imports stay owner-only. No network: fake TMDB, tmp tv.db."""
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_home_rails import REMOTE
from tests.test_tv_calendar import aired, scanned  # noqa: F401
from tests.test_tv_calendar_service_key import KEY, api_key, _no_refresh  # noqa: F401
from tests.test_tv_libraries import tv_env  # noqa: F401
from tests.test_tv_scan import PID, lib, select  # noqa: F401
from tests.tv_fake import fake_tmdb  # noqa: F401

SHOWS = '/api/settings/tv/shows'


def _h(key=None):
    return dict(HDR, **({'X-API-Key': key} if key else {}))


def _no_search(monkeypatch):
    from app import tv_calendar
    calls = []
    monkeypatch.setattr(tv_calendar, '_search_on_add', lambda sid, now=None: calls.append(sid))
    return calls


def test_the_key_adds_a_show_and_reads_it_back(minimal_app, scanned, api_key, monkeypatch):  # noqa: F811
    from app import tv_store
    from tests.tv_fake import SHOWS as FAKE
    searched = _no_search(monkeypatch)
    c = minimal_app.test_client()
    with tv_store.connect() as conn:
        known = {r['tmdb_id'] for r in conn.execute('SELECT tmdb_id FROM series WHERE path_id IS NOT NULL')}
    tid = next(t for t in sorted(FAKE) if t not in known)      # a show the fake TMDB has and Luma's TV doesn't
    assert c.get(f'{SHOWS}/by-tmdb/{tid}', environ_base=REMOTE, headers=_h(api_key)).status_code == 404
    r = c.post(SHOWS, json={'tmdb_id': tid, 'monitor': 'future'}, environ_base=REMOTE, headers=_h(api_key))
    assert r.status_code == 201, r.get_json()
    assert searched == [r.get_json()['series_id']]                # added shows search for what they monitor
    g = c.get(f'{SHOWS}/by-tmdb/{tid}', environ_base=REMOTE, headers=_h(api_key))
    assert g.status_code == 200 and g.get_json()['tmdb_id'] == tid and g.get_json()['monitor'] == 'future'
    again = c.post(SHOWS, json={'tmdb_id': tid}, environ_base=REMOTE, headers=_h(api_key))
    assert again.status_code == 409


def test_the_key_adds_chosen_seasons_with_a_profile(minimal_app, scanned, api_key, monkeypatch):  # noqa: F811
    from app import tv_store
    from tests.tv_fake import SHOWS as FAKE
    _no_search(monkeypatch)
    c = minimal_app.test_client()
    tid = 7001
    monkeypatch.setitem(FAKE, tid, {'name': 'Two Seasons', 'first_air_date': '2016-01-01', 'seasons': {1: 3, 2: 4}})
    with tv_store.write() as conn:
        conn.execute("INSERT INTO quality_profiles (name, items, cutoff, upgrades) VALUES ('HD', '[]', NULL, 0)")
    opts = c.get('/api/settings/tv/add-options', environ_base=REMOTE, headers=_h(api_key)).get_json()
    assert set(opts) == {'profiles', 'libraries'} and [set(x) for x in opts['libraries']] == [{'id', 'name'}]
    assert all(set(p) == {'id', 'name', 'default'} for p in opts['profiles']) and opts['profiles']
    pid = opts['profiles'][-1]['id']
    for season in (2, 1):                                     # new, then hidden (its library unselected) and added again
        r = c.post(SHOWS, json={'tmdb_id': tid, 'seasons': [season], 'profile_id': pid, 'path_id': opts['libraries'][0]['id']},
                   environ_base=REMOTE, headers=_h(api_key))
        assert r.status_code == 201, r.get_json()
        g = c.get(f'{SHOWS}/by-tmdb/{tid}', environ_base=REMOTE, headers=_h(api_key)).get_json()
        assert g['monitored'] is True and g['profile_id'] == pid
        assert {e['season'] for e in g['episodes'] if e['monitored']} == {season}
        with tv_store.write() as conn:
            conn.execute('UPDATE series SET path_id = NULL WHERE tmdb_id = ?', (tid,))


def test_the_key_validates_like_the_owner(minimal_app, scanned, api_key, monkeypatch):  # noqa: F811
    _no_search(monkeypatch)
    c = minimal_app.test_client()
    for body in ({}, {'tmdb_id': 'x'}, {'tmdb_id': 1, 'monitor': 'everything'}, {'tmdb_id': 1, 'seasons': []},
                 {'tmdb_id': 1, 'seasons': [True]}, {'tmdb_id': 1, 'seasons': '1'}, {'tmdb_id': 1, 'profile_id': 99999}):
        assert c.post(SHOWS, json=body, environ_base=REMOTE, headers=_h(api_key)).status_code == 400, body


def test_no_key_or_a_wrong_key_is_401(minimal_app, scanned, api_key, monkeypatch):  # noqa: F811
    searched = _no_search(monkeypatch)
    c = minimal_app.test_client()
    for h in (_h(), _h(KEY + 'x'), _h('wrong')):
        assert c.post(SHOWS, json={'tmdb_id': 6001}, environ_base=REMOTE, headers=h).status_code == 401
        assert c.get(f'{SHOWS}/by-tmdb/6001', environ_base=REMOTE, headers=h).status_code == 401
        assert c.get('/api/settings/tv/add-options', environ_base=REMOTE, headers=h).status_code == 401
    assert searched == []


def test_the_key_still_cannot_edit_delete_or_search(minimal_app, scanned, api_key):  # noqa: F811
    from app import tv_store
    with tv_store.connect() as conn:
        sid = conn.execute('SELECT id FROM series LIMIT 1').fetchone()['id']
    c = minimal_app.test_client()
    h = _h(api_key)
    for m, u in (('put', f'{SHOWS}/{sid}'), ('delete', f'{SHOWS}/{sid}'), ('put', f'{SHOWS}/{sid}/monitored'),
                 ('post', f'{SHOWS}/{sid}/search'), ('post', f'{SHOWS}/{sid}/monitor-search'),
                 ('post', f'{SHOWS}/{sid}/interactive'), ('put', f'{SHOWS}/bulk'), ('post', f'{SHOWS}/monitor-missing'),
                 ('get', f'{SHOWS}/{sid}'), ('get', '/api/settings/tv/downloads')):
        r = getattr(c, m)(u, json={'monitored': False}, environ_base=REMOTE, headers=h)
        assert r.status_code in (401, 403), (m, u, r.status_code)
