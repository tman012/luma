"""Kodi players & multi-player rooms: JSON-RPC probe, add/edit/remove/test extra players,
primary player label rename, Watch playback routing by device_id, and no-ADB wake."""
from __future__ import annotations

import pytest
import requests

from app import adb_utils, device_wake, kodi_service, rooms_setup
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401
from tests.test_v182_series_detail import _req
from tests.test_v224_rooms_setup import API, _create_empty, rs  # noqa: F401


class _Resp:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


# ---------------------------------------------------------------- kodi_service.probe_kodi

def test_probe_kodi_classifies_ok_auth_timeout_unreachable_and_bad_json(monkeypatch):
    monkeypatch.setattr(requests, 'post', lambda url, **k: _Resp(200, {'jsonrpc': '2.0', 'id': 1, 'result': 'pong'}))
    assert kodi_service.probe_kodi('192.168.1.165', 8080)['ok'] is True

    monkeypatch.setattr(requests, 'post', lambda url, **k: _Resp(401, {}))
    assert kodi_service.probe_kodi('192.168.1.165', 8080)['hint'] == 'kodi_auth'

    monkeypatch.setattr(requests, 'post', lambda url, **k: _Resp(200, {'hello': 'world'}))
    assert kodi_service.probe_kodi('192.168.1.165', 8080)['hint'] == 'not_kodi'

    def _timeout(*a, **k):
        raise requests.exceptions.Timeout('timeout')
    monkeypatch.setattr(requests, 'post', _timeout)
    assert kodi_service.probe_kodi('192.168.1.165', 8080)['hint'] == 'timeout'

    def _conn(*a, **k):
        raise requests.exceptions.ConnectionError('refused')
    monkeypatch.setattr(requests, 'post', _conn)
    assert kodi_service.probe_kodi('192.168.1.165', 8080)['hint'] == 'kodi_unreachable'

    assert kodi_service.probe_kodi('bad host!', 8080)['hint'] == 'unreachable'


# ---------------------------------------------------------------- multi-player rooms API

def test_add_edit_test_and_remove_labeled_kodi_player_in_room(rs, monkeypatch):  # noqa: F811
    c, fake, _ = rs
    rid = _create_empty(c, 'Basement').get_json()['rooms'][0]['id']
    assert _req(c, 'post', f'{API}/{rid}/connect', {
        'player': {'host': '192.168.1.108', 'name': 'Basement TV', 'platform': 'android_tv'},
    }).get_json()['ok']

    # Failed probe does not persist an orphan
    monkeypatch.setitem(
        rooms_setup._cfg, 'kodi_probe_fn',
        lambda h, p, u, pw: {'ok': False, 'state': 'failed', 'hint': 'kodi_auth', 'detail': 'bad auth'},
    )
    fail = _req(c, 'post', f'{API}/{rid}/players', {
        'name': 'Ugoos', 'host': '192.168.1.165', 'port': 8080, 'kodi_username': 'kodi', 'kodi_password': 'wrong',
    }).get_json()
    assert fail['ok'] is False and fail['hint'] == 'kodi_auth'
    assert len(fake._settings['devices']['rooms'][0]['devices']) == 1

    # Successful probe appends Ugoos alongside Basement TV
    seen = []
    def _ok_probe(h, p, u, pw):
        seen.append((h, p, u, pw))
        return {'ok': True, 'state': 'connected', 'hint': 'connected', 'detail': ''}
    monkeypatch.setitem(rooms_setup._cfg, 'kodi_probe_fn', _ok_probe)
    monkeypatch.setitem(rooms_setup._cfg, 'kodi_online_fn', lambda dev: True)
    monkeypatch.setitem(rooms_setup._cfg, 'adb_online_fn', lambda dev: False)

    res = _req(c, 'post', f'{API}/{rid}/players', {
        'name': 'Ugoos', 'host': '192.168.1.165', 'port': 8080, 'kodi_username': 'kodi', 'kodi_password': 'secret',
    })
    assert res.status_code == 201
    body = res.get_json()
    assert body['ok'] is True
    pid = body['player_id']
    assert seen == [('192.168.1.165', 8080, 'kodi', 'secret')]

    room = _req(c, 'get', API).get_json()['rooms'][0]
    assert room['online'] is True
    assert [pl['name'] for pl in room['players']] == ['Basement TV', 'Ugoos']
    ugoos = room['players'][1]
    assert ugoos['id'] == pid and ugoos['service'] == 'kodi' and ugoos['host'] == '192.168.1.165'
    assert ugoos['port'] == 8080 and ugoos['online'] is True
    assert ugoos['kodi_username'] == 'kodi' and ugoos['kodi_password_set'] is True
    assert 'kodi_password' not in ugoos  # never leak password in GET response

    # Edit label without sending password -> stored password preserved
    upd = _req(c, 'put', f'{API}/{rid}/players/{pid}', {'name': 'Ugoos AM6B+', 'port': 8081})
    assert upd.status_code == 200
    u2 = upd.get_json()['rooms'][0]['players'][1]
    assert u2['name'] == 'Ugoos AM6B+' and u2['port'] == 8081 and u2['kodi_password_set'] is True
    stored_svc = fake._settings['devices']['rooms'][0]['devices'][1]['services'][0]
    assert stored_svc['kodi_password'] == 'secret' and stored_svc['kodi_port'] == 8081

    # Rename primary player label via PUT /api/rooms/<id>
    r_ren = _req(c, 'put', f'{API}/{rid}', {'player_name': 'Basement Shield'})
    assert r_ren.status_code == 200
    assert r_ren.get_json()['rooms'][0]['player']['name'] == 'Basement Shield'

    # Test specific player endpoint uses stored host/port/creds
    seen.clear()
    tst = _req(c, 'post', f'{API}/{rid}/players/{pid}/connect')
    assert tst.status_code == 200 and tst.get_json()['ok'] is True
    assert seen == [('192.168.1.165', 8081, 'kodi', 'secret')]

    # Delete extra player leaves primary intact
    dl = _req(c, 'delete', f'{API}/{rid}/players/{pid}')
    assert dl.status_code == 200
    assert [pl['name'] for pl in dl.get_json()['rooms'][0]['players']] == ['Basement Shield']


def test_connect_kodi_as_primary_room_player(rs, monkeypatch):  # noqa: F811
    c, fake, _ = rs
    rid = _create_empty(c, 'Theater').get_json()['rooms'][0]['id']
    monkeypatch.setitem(rooms_setup._cfg, 'wait_fn', lambda *a, **k: pytest.fail('ADB must not run for Kodi'))
    monkeypatch.setitem(
        rooms_setup._cfg, 'kodi_probe_fn',
        lambda h, p, u, pw: {'ok': True, 'state': 'connected', 'hint': 'connected', 'detail': ''},
    )
    monkeypatch.setitem(rooms_setup._cfg, 'kodi_online_fn', lambda dev: True)

    res = _req(c, 'post', f'{API}/{rid}/connect', {
        'player': {'host': '192.168.1.165', 'name': 'Ugoos', 'platform': 'network'},
        'port': 8080, 'service': 'kodi',
    }).get_json()
    assert res['ok'] is True and res['connectPort'] == 8080 and res['deviceName'] == 'Ugoos'
    room = _req(c, 'get', API).get_json()['rooms'][0]
    assert room['player']['name'] == 'Ugoos' and room['player']['service'] == 'kodi' and room['player']['online'] is True
    assert fake._settings['devices']['rooms'][0]['devices'][0]['services'][0]['type'] == 'kodi'


# ---------------------------------------------------------------- device_wake & playback routing

def test_device_wake_kodi_network_never_calls_adb(monkeypatch):
    monkeypatch.setattr(adb_utils, 'run_adb', lambda *a, **k: pytest.fail('ADB called for Kodi'))
    monkeypatch.setattr(device_wake, 'run_adb', lambda *a, **k: pytest.fail('ADB called for Kodi'))
    monkeypatch.setattr(device_wake, 'get_wake_state', lambda *a, **k: pytest.fail('ADB get_wake_state called for Kodi'))
    monkeypatch.setattr('time.sleep', lambda s: None)

    from app import harmony_service
    monkeypatch.setattr(harmony_service, 'get_current_activity', lambda ip: 'off')
    monkeypatch.setattr(harmony_service, 'start_activity', lambda ip, act: True)
    monkeypatch.setattr(kodi_service.KodiService, 'ping', lambda self: True)

    dev = {
        'id': 'ugoos', 'name': 'Ugoos', 'platform': 'network', 'host': '192.168.1.165',
        'connectPort': 8080, 'harmonyActivity': 'Watch Ugoos',
        'services': [{'id': 'svc-k', 'type': 'kodi', 'kodi_port': 8080}],
    }
    room = {'id': 'bs', 'name': 'Basement', 'useHarmonyHub': True, 'harmonyHubIp': '192.168.1.19', 'devices': [dev]}
    res = device_wake.ensure_device_ready(dev, room, timeout=2)
    assert res['ok'] is True


def test_player_play_routes_selected_kodi_device_in_multi_player_room(minimal_app, owner, monkeypatch):  # noqa: F811
    import app.main as M
    from tests.test_home_rails import REMOTE

    basement = {
        'id': 'bs', 'name': 'Basement', 'useHarmonyHub': False, 'harmonyHubIp': '',
        'devices': [
            {
                'id': 'tv1', 'name': 'Basement TV', 'platform': 'android_tv', 'host': '192.168.1.108',
                'connectPort': 5555, 'services': [{'id': 's-plex', 'type': 'plex'}],
            },
            {
                'id': 'ugoos', 'name': 'Ugoos', 'platform': 'network', 'host': '192.168.1.165',
                'connectPort': 8080, 'services': [{'id': 's-kodi', 'type': 'kodi', 'kodi_port': 8080}],
            },
        ],
    }
    monkeypatch.setattr(M.settings, 'get_room_by_id', lambda rid: basement if rid == 'bs' else None)
    monkeypatch.setattr(M.settings, 'get', lambda key, default=None: [basement] if key == 'devices.rooms' else default)

    called = []
    def _fake_kodi(service, rk, offset, room_name, ip, port, platform=''):
        called.append((service.get('id'), rk, offset, room_name, ip, port, platform))
        return M.jsonify({'success': True, 'message': f'Kodi playback initiated in {room_name}'})

    monkeypatch.setattr(M, '_play_via_kodi', _fake_kodi)
    monkeypatch.setattr(M, '_play_via_plex', lambda *a, **k: pytest.fail('Plex play called instead of Kodi'))

    r = owner.post('/api/player/play', json={
        'rating_key': 555, 'client_ip': '192.168.1.165', 'room_id': 'bs',
        'device_id': 'ugoos', 'service_id': 's-kodi', 'resume_offset': 12000,
    }, environ_base=REMOTE, headers=HDR)
    assert r.status_code == 200 and r.get_json()['success'] is True
    assert called == [('s-kodi', 555, 12000, 'Basement', '192.168.1.165', 8080, 'network')]
