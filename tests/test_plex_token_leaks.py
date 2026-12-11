"""Prod hotfix: the Plex token never goes into a URL, never reaches a
caller-chosen host, and never comes back to the browser."""

import inspect
import json
from types import SimpleNamespace

import pytest

import app.main

pytestmark = pytest.mark.usefixtures('signed_in_gate')   # v385: everyone signs in

LAN = {'REMOTE_ADDR': '192.168.1.20'}
TOKEN = 'secret-plex-token-xyz'
ADMIN = {'id': 1, 'username': 'owner', 'is_admin': True}
MEMBER = {'id': 2, 'username': 'member', 'is_admin': False}

PLAYBACK = [
    ('/api/plex/playback/control', {'command': 'pause'}),
    ('/api/plex/playback/stop', {}),
    ('/api/plex/playback/seek', {'offset_seconds': 30}),
    ('/api/plex/playback/seek', {'offset_seconds': -30}),
    ('/api/plex/playback/seekTo', {'position_ms': 60000}),
]


class _Resp:
    def __init__(self, status=200, content=b'', data=None):
        self.status_code = status
        self.content = content
        self._data = data
        self.headers = {}

    def json(self):
        return self._data


@pytest.fixture
def plex(test_app, monkeypatch):
    app.main.settings.update({
        'plex': {'url': 'http://plex.test', 'token': TOKEN, 'client_port': 32500},
        'devices': {'rooms': [
            {'id': 'r1', 'name': 'Living room',
             'devices': [{'id': 'd1', 'host': '10.0.0.5', 'services': [{'id': 's1', 'type': 'plex'}]}]},
            {'id': 'r2', 'name': 'Den', 'host': '10.0.0.6'},
        ]},
    })
    calls = []
    state = {'user': ADMIN, 'clients_xml': b'<MediaContainer/>'}
    monkeypatch.setattr(app.main, '_plex_clients_cache', {})
    monkeypatch.setattr(app.main, '_get_current_user', lambda: state['user'])

    def fake_get(url, **k):
        calls.append(SimpleNamespace(url=url, **k))
        if url == 'http://plex.test/clients':
            return _Resp(200, state['clients_xml'])
        return _Resp(200, b'')
    monkeypatch.setattr(app.main.requests, 'get', fake_get)
    return test_app.test_client(), calls, state


def _post(client, path, body):
    return client.post(path, data=json.dumps(body), content_type='application/json', environ_base=LAN)


def _assert_token_only_in_headers(calls):
    for c in calls:
        assert TOKEN not in c.url
        assert TOKEN not in json.dumps(getattr(c, 'params', None) or {}, default=str)
        assert c.headers.get('X-Plex-Token') == TOKEN
        assert c.allow_redirects is False


def test_player_play_rejects_caller_supplied_address(plex):
    client, calls, _ = plex
    r = _post(client, '/api/player/play', {'rating_key': 5, 'client_ip': '127.0.0.1:6124/steal?'})
    assert r.status_code == 400
    assert [c for c in calls if '/player/' in c.url] == []
    r = _post(client, '/api/player/play', {'rating_key': 5, 'client_ip': '10.0.0.99'})
    assert r.status_code == 400


def test_no_token_in_any_url_in_main():
    src = inspect.getsource(app.main)
    assert 'X-Plex-Token=' not in src
    assert "?X-Plex-Token" not in src


def _fake_adb(cmd, **k):
    assert isinstance(cmd, list) and not k.get('shell')
    if cmd[-1] == 'window':
        out = 'mCurrentFocus=Window{1 u0 com.plexapp.android/com.plexapp.main}'
    else:
        out = '\n'.join([
            'Sessions Stack',
            '  Plex package=com.plexapp.android',
            '    active=true',
            '    state=PlaybackState {state=3, position=1000, buffered position=0}',
        ])
    return SimpleNamespace(returncode=0, stdout=out, stderr='')


@pytest.fixture
def play(plex, monkeypatch):
    """Real users with each approval state; playback itself is stubbed."""
    import app.user_auth as ua
    client, calls, state = plex
    state['clients_xml'] = (b'<MediaContainer><Server host="10.0.0.7" port="32500" '
                            b'machineIdentifier="abc"/></MediaContainer>')
    ids = {}
    ids['approved'] = ua.create_user('approved', '1234')['id']
    ua.save_user_settings(ids['approved'], {'use_shared_server': True, 'plex_access_status': 'approved'})
    ids['unapproved'] = ua.create_user('unapproved', '1234')['id']
    ids['pending'] = ua.create_user('pendingplex', '1234')['id']
    ua.save_user_settings(ids['pending'], {'plex_access_status': 'pending'})
    ids['denied'] = ua.create_user('denied', '1234')['id']
    ua.save_user_settings(ids['denied'], {'use_shared_server': False, 'plex_access_status': 'denied'})
    ids['revoked'] = ua.create_user('revoked', '1234')['id']
    ua.save_user_settings(ids['revoked'], {'use_shared_server': True, 'plex_access_status': 'denied'})
    ids['inactive'] = ua.create_user('inactive', '1234', status='pending')['id']
    ua.save_user_settings(ids['inactive'], {'use_shared_server': True, 'plex_access_status': 'approved'})
    played = []

    def fake_play(service, rating_key, resume_offset, room_name, device_ip, *a, **k):
        played.append(device_ip)
        return app.main.jsonify({'success': True})
    monkeypatch.setattr(app.main, '_play_via_plex', fake_play)
    monkeypatch.setattr(app.main, '_play_via_kodi', fake_play)

    def as_user(kind):
        state['user'] = None if kind == 'anonymous' else (
            ADMIN if kind == 'admin' else {'id': ids[kind], 'username': kind, 'is_admin': False})
    return client, calls, as_user, played


def test_no_token_query_params_in_app():
    import pathlib
    root = pathlib.Path(app.main.__file__).parent
    for f in root.rglob('*.py'):
        src = f.read_text()
        assert "params={'X-Plex-Token'" not in src, f
        assert "'X-Plex-Token': token,\n" not in src, f


def test_hero_cache_plex_download_token_in_header_and_no_redirects(tmp_path, monkeypatch):
    """A fake Plex that 302s elsewhere: the download fails and nothing is
    fetched from the redirect target; the token is never in a URL."""
    import requests
    from requests.adapters import BaseAdapter
    from requests.models import Response as RResponse
    from app.hero_cache import HeroCache

    seen = []

    class FakePlex(BaseAdapter):
        def send(self, request, **kwargs):
            seen.append((request.url, request.headers.get('X-Plex-Token')))
            r = RResponse()
            r.request, r.url = request, request.url
            r.raw = __import__('io').BytesIO(b'stolen')
            if request.url.startswith('http://plex.test/'):
                r.status_code = 302
                r.headers['Location'] = 'http://evil.test/steal'
            else:
                r.status_code = 200
            return r

        def close(self):
            pass

    hc = HeroCache.__new__(HeroCache)
    hc.plex_url, hc.plex_token = 'http://plex.test', TOKEN
    hc.cache_dir = tmp_path
    hc.session = requests.Session()
    hc.session.mount('http://', FakePlex())
    url = hc._plex_download_url('/library/metadata/5/thumb/1')
    assert TOKEN not in url
    assert hc.download_image(url, 'p.jpg', headers=hc._plex_headers()) is None
    assert seen == [('http://plex.test/library/metadata/5/thumb/1', TOKEN)]
    assert not (tmp_path / 'p.jpg').exists()


# --- plexapi clients/sessions/control -----------------------------------------

def _fake_plexapi_server(client_title='Shield'):
    log = []

    class FakeClient:
        title = client_title
        machineIdentifier = 'abc'

        def proxyThroughServer(self, value=True, server=None):
            log.append(('proxy', value, server is not None))

        def pause(self):
            log.append(('pause',))

    session = SimpleNamespace(
        players=[], duration=1000, viewOffset=10, title='Heat', year=1995, type='movie',
        thumb='/library/metadata/5/thumb/1700000000', art='/library/metadata/5/art/1700000000',
        thumbUrl='http://plex.test/library/metadata/5/thumb/1?X-Plex-Token=' + TOKEN,
        artUrl='http://plex.test/library/metadata/5/art/1?X-Plex-Token=' + TOKEN)
    server = SimpleNamespace(clients=lambda: [FakeClient()], sessions=lambda: [session])
    return server, log


@pytest.mark.parametrize('host', ['10.0.0.5\n', '10.0.0.5 ', '१०.0.0.5', '10.0.0.5;id'])
def test_shield_helper_host_must_fully_match(monkeypatch, host):
    seen = []
    monkeypatch.setattr(app.main.subprocess, 'run', lambda *a, **k: seen.append(a))
    assert app.main._query_adb_activity({'host': host}) is None
    assert seen == []


def test_hero_rt_score_lookup_does_not_follow_redirects(monkeypatch):
    import requests
    from app.hero_cache import HeroCache
    hc = HeroCache.__new__(HeroCache)
    hc.plex_url, hc.plex_token = 'http://plex.test', TOKEN
    hc.session = requests.Session()
    seen = []

    def fake_get(url, **k):
        seen.append((url, k))
        return _Resp(302, b'')
    monkeypatch.setattr(hc.session, 'get', fake_get)
    assert hc.get_rt_score_from_plex(5) is None
    [(url, k)] = seen
    assert TOKEN not in url and k['headers']['X-Plex-Token'] == TOKEN and k['allow_redirects'] is False