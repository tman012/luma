"""Endpoints Luma's outside callers use keep working with the same access rules.

The callers (Dec 2026): SmartHome (~/smarthome/lib/luma.js), sports-hub (app/lib/luma.js), Home Assistant's
rest_commands (play, watch-game, watch-channel, search, downloads/add) and luma_mcp (luma_mcp/server.py). Each sends
the service key as X-API-Key. Before removing or restricting a route, check these callers; when one of them starts or
stops using a route, change this list. (The Alfred agent and the Android kiosk app are retired: their routes are gone.
SmartHome's /api/library/browse calls are a fallback it never takes while its own Plex is set; Luma removed them in v385.)
"""

import pytest
import requests

import app.main

SMARTHOME = 'smarthome'
SPORTS_HUB = 'sports-hub'
HOME_ASSISTANT = 'home-assistant'
MCP = 'luma_mcp'
KEEP = 'keep (PM list)'

ENDPOINTS = [
    # SmartHome (lib/luma.js)
    ('GET', '/api/clearlogo/603', SMARTHOME),
    ('GET', '/api/downloads/history?limit=30', SMARTHOME),
    ('GET', '/api/downloads/queue', SMARTHOME),
    ('POST', '/api/downloads/add', SMARTHOME),
    ('POST', f"/api/downloads/cancel/{'a' * 40}", SMARTHOME),
    ('GET', '/api/home', SMARTHOME),
    ('GET', '/api/home/libraries', SMARTHOME),
    ('GET', '/api/library/search?q=example', SMARTHOME),
    ('GET', '/api/movie/603', SMARTHOME),
    ('GET', '/api/movies/watchlist/tmdb-ids', SMARTHOME),
    ('GET', '/api/movies/watchlist/profiles', SMARTHOME),
    ('POST', '/api/movies/watchlist', SMARTHOME),
    ('DELETE', '/api/movies/watchlist/603', SMARTHOME),
    ('POST', '/api/player/play', SMARTHOME),
    ('POST', '/api/plex/playqueue', SMARTHOME),
    ('GET', '/api/plex/file-info/123', SMARTHOME),
    ('GET', '/api/plex/match/123/search', SMARTHOME),
    ('POST', '/api/plex/match/123/apply', SMARTHOME),
    ('GET', '/api/plex/movie/123', SMARTHOME),
    ('GET', '/api/plex/resume_info/123', SMARTHOME),
    ('GET', '/api/plex/tv/123', SMARTHOME),
    ('GET', '/api/plex/tv/123/seasons', SMARTHOME),
    ('GET', '/api/rails/what-youre-missing/all', SMARTHOME),
    ('POST', '/api/rails/what-youre-missing/dismiss', SMARTHOME),
    ('GET', '/api/plex/sessions/active', SMARTHOME),
    ('GET', '/api/push/vapid-key', SMARTHOME),
    ('POST', '/api/push/subscribe', SMARTHOME),
    ('POST', '/api/push/unsubscribe', SMARTHOME),
    ('POST', '/api/push/test', SMARTHOME),
    ('GET', '/api/reviews/top?title=Example', SMARTHOME),
    ('GET', '/api/tmdb/person_by_id/70/credits', SMARTHOME),
    ('POST', '/api/check-ownership-batch', SMARTHOME),
    ('GET', '/api/rt/reviews?title=Example', SMARTHOME),
    ('GET', '/api/settings/rooms', SMARTHOME),
    ('GET', '/api/settings/tv/calendar?start=2026-12-01&days=62', SMARTHOME),
    ('GET', '/api/settings/tv/add-options', SMARTHOME),
    ('GET', '/api/settings/tv/shows/by-tmdb/1399', SMARTHOME),
    ('POST', '/api/settings/tv/shows', SMARTHOME),
    ('POST', '/api/settings/tv/grab', SMARTHOME),
    ('GET', '/api/sources/all-results?tmdb_id=603', SMARTHOME),
    ('GET', '/api/tv/1399', SMARTHOME),
    ('GET', '/api/tv/episodes?show_rating_key=1&season=1&episode=1', SMARTHOME),
    ('GET', '/api/tv/ownership/121361?title=Example', SMARTHOME),
    ('GET', '/api/tv/seasons/1399', SMARTHOME),
    # sports-hub (app/lib/luma.js)
    ('POST', '/api/ha/service', SPORTS_HUB),
    # Home Assistant rest_commands
    ('POST', '/api/bot/play', HOME_ASSISTANT),
    ('POST', '/api/bot/watch-game', HOME_ASSISTANT),
    ('POST', '/api/bot/watch-channel', HOME_ASSISTANT),
    ('GET', '/api/bot/search?title=Example', HOME_ASSISTANT),
    # luma_mcp (server.py)
    ('POST', '/api/bot/download', MCP),
    ('GET', '/api/bot/recent', MCP),
    ('GET', '/api/bot/rooms', MCP),
    ('GET', '/api/bot/watchlist', MCP),
    ('GET', '/api/library/search/fast?q=example', MCP),
    ('DELETE', '/api/movies/watchlist/603', MCP),
    ('GET', '/api/plex/file-info/123', MCP),
    ('GET', '/api/tmdb/match-search?q=example', MCP),
    # Kept on request
    ('GET', '/api/version', KEEP),
    ('GET', '/api/tv/show?title=Example', KEEP),
    ('GET', '/api/plex/ratings/resolve?tmdb_id=603', KEEP),
    ('GET', '/api/plex/ultrablur/resolve?tmdb_id=603', KEEP),
]

IDS = [f'{m} {p}' for m, p, _ in ENDPOINTS]
LOCAL = {'REMOTE_ADDR': '127.0.0.1'}
LAN = {'REMOTE_ADDR': '192.168.1.40'}
REMOTE = {'REMOTE_ADDR': '203.0.113.7'}


@pytest.fixture
def client(test_app, monkeypatch):
    import app.user_auth as user_auth
    user_auth.create_user('owner', '1234', is_admin=True)
    def offline(*a, **k):
        raise requests.ConnectionError('offline in tests')
    monkeypatch.setattr(requests.Session, 'request', offline)
    monkeypatch.setattr(requests, 'request', offline)
    for verb in ('get', 'post', 'put', 'delete'):
        monkeypatch.setattr(requests, verb, offline)
    import subprocess

    def no_adb(*a, **k):
        raise FileNotFoundError('adb not available in tests')
    monkeypatch.setattr(subprocess, 'run', no_adb)
    return test_app.test_client()


def _call(client, method, path, env, headers=None):
    return client.open(path, method=method, json={}, environ_base=env,
                       headers={'Host': 'localhost:5001', **(headers or {})})


@pytest.mark.parametrize('method,path,who', ENDPOINTS, ids=IDS)
def test_route_exists(test_app, method, path, who):
    adapter = test_app.url_map.bind('localhost')
    endpoint, _ = adapter.match(path.split('?')[0], method=method)
    assert endpoint


@pytest.mark.parametrize('method,path,who', ENDPOINTS, ids=IDS)
def test_service_key_works_from_anywhere(client, method, path, who):
    r = _call(client, method, path, REMOTE, {'X-API-Key': app.main._SERVICE_API_KEY})
    assert r.status_code not in (401, 403, 405), (path, r.status_code)


@pytest.mark.parametrize('method,path,who', [e for e in ENDPOINTS if e[1] != '/api/version'],
                         ids=[i for i in IDS if not i.endswith('/api/version')])
def test_remote_caller_without_key_signs_in(client, method, path, who):
    assert _call(client, method, path, REMOTE).status_code == 401


