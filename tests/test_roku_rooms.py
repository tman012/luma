"""Roku TV support (ECP :8060, no ADB): probe, rooms_setup, device_wake, remote, activity, and Plex playback."""
from __future__ import annotations

import pytest
import requests

from app import adb_utils, device_wake, roku_service, rooms_setup
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401
from tests.test_v182_series_detail import _req
from tests.test_v224_rooms_setup import API, _create_empty, rs  # noqa: F401


DEVICE_INFO_XML = b"""<?xml version="1.0" encoding="UTF-8" ?>
<device-info>
  <user-device-name>Bedroom Roku TV</user-device-name>
  <friendly-model-name>TCL 55" 4K Roku TV</friendly-model-name>
  <serial-number>YK00123456</serial-number>
  <power-mode>PowerOn</power-mode>
  <is-tv>true</is-tv>
  <network-type>wifi</network-type>
  <wifi-mac>aa:bb:cc:dd:ee:ff</wifi-mac>
</device-info>
"""

DEVICE_INFO_OFF_XML = DEVICE_INFO_XML.replace(b'PowerOn', b'DisplayOff')

ACTIVE_APP_NETFLIX_XML = b"""<?xml version="1.0" encoding="UTF-8" ?>
<active-app>
  <app id="12" type="appl" version="5.1">Netflix</app>
</active-app>
"""

ACTIVE_APP_HOME_XML = b"""<?xml version="1.0" encoding="UTF-8" ?>
<active-app>
  <app>Roku</app>
</active-app>
"""

MEDIA_PLAYER_PLAY_XML = b"""<?xml version="1.0" encoding="UTF-8" ?>
<player error="false" state="play">
  <plugin id="12" name="Netflix" />
  <position>120000 ms</position>
  <duration>3600000 ms</duration>
</player>
"""


class _Resp:
    def __init__(self, status_code=200, content=b''):
        self.status_code = status_code
        self.content = content


# ---------------------------------------------------------------- roku_service

def test_probe_device_parses_xml_and_classifies_errors(monkeypatch):
    monkeypatch.setattr(requests, 'get', lambda url, **k: _Resp(200, DEVICE_INFO_XML))
    res = roku_service.probe_device('192.168.1.90')
    assert res['ok'] is True and res['state'] == 'connected'
    assert res['info']['name'] == 'Bedroom Roku TV'
    assert res['info']['mac'] == 'AA:BB:CC:DD:EE:FF'
    assert res['info']['power_mode'] == 'PowerOn'
    assert res['info']['is_tv'] is True

    monkeypatch.setattr(requests, 'get', lambda url, **k: _Resp(403, b'Forbidden'))
    assert roku_service.probe_device('192.168.1.90')['hint'] == 'roku_disabled'

    monkeypatch.setattr(requests, 'get', lambda url, **k: _Resp(200, b'<html>not roku</html>'))
    assert roku_service.probe_device('192.168.1.90')['hint'] == 'not_roku'

    def _timeout(*a, **k):
        raise requests.exceptions.Timeout('timed out')
    monkeypatch.setattr(requests, 'get', _timeout)
    assert roku_service.probe_device('192.168.1.90')['hint'] == 'timeout'

    def _conn_err(*a, **k):
        raise requests.exceptions.ConnectionError('refused')
    monkeypatch.setattr(requests, 'get', _conn_err)
    assert roku_service.probe_device('192.168.1.90')['hint'] == 'roku_unreachable'

    assert roku_service.probe_device('not a host!')['hint'] == 'unreachable'


def test_send_keypress_maps_commands_and_handles_403(monkeypatch):
    seen = []
    monkeypatch.setattr(requests, 'post', lambda url, **k: seen.append(url) or _Resp(200))
    for cmd, ecp in (('power', 'Power'), ('home', 'Home'), ('select', 'Select'),
                     ('play_pause', 'Play'), ('stop', 'Back'), ('vol_up', 'VolumeUp'),
                     ('mute', 'VolumeMute'), ('channel_down', 'ChannelDown')):
        r = roku_service.send_keypress('192.168.1.90', cmd, port=8060)
        assert r['ok'] is True
        assert seen[-1] == f'http://192.168.1.90:8060/keypress/{ecp}'

    assert roku_service.send_keypress('192.168.1.90', 'unknown_key')['ok'] is False

    monkeypatch.setattr(requests, 'post', lambda url, **k: _Resp(403))
    r = roku_service.send_keypress('192.168.1.90', 'home')
    assert r['ok'] is False and 'Control by mobile apps' in r['detail']


def test_query_activity_returns_playing_app_and_skips_home(monkeypatch):
    def _get(url, **k):
        if url.endswith('/query/active-app'):
            return _Resp(200, ACTIVE_APP_NETFLIX_XML)
        if url.endswith('/query/media-player'):
            return _Resp(200, MEDIA_PLAYER_PLAY_XML)
        return _Resp(404)

    monkeypatch.setattr(requests, 'get', _get)
    act = roku_service.query_activity({'id': 'd1', 'host': '192.168.1.90', 'connectPort': 8060})
    assert act is not None
    assert act['appName'] == 'Netflix' and act['state'] == 'playing'
    assert act['position'] == 120000 and act['duration'] == 3600000 and act['progressPercent'] == 3

    monkeypatch.setattr(requests, 'get', lambda url, **k: _Resp(200, ACTIVE_APP_HOME_XML))
    assert roku_service.query_activity({'id': 'd1', 'host': '192.168.1.90'}) is None


def test_play_plex_media_creates_playqueue_token_flings_and_verifies_session(monkeypatch):
    posts, play_calls = [], []

    def _post(url, **k):
        posts.append((url, k.get('params')))
        if url.endswith('/playQueues'):
            return _Resp(200, b'<MediaContainer playQueueID="888" />')
        return _Resp(200)

    sessions_calls = {'n': 0}

    def _get(url, **k):
        if url.endswith('/query/active-app'):
            return _Resp(200, ACTIVE_APP_HOME_XML)
        if url.endswith(':8324/resources'):
            return _Resp(200, b'<MediaContainer><Player machineIdentifier="roku-mid-1" /></MediaContainer>')
        if url.endswith('/security/token'):
            return _Resp(200, b'<MediaContainer token="transient-tok-1" />')
        if url.endswith('/status/sessions'):
            sessions_calls['n'] += 1
            if sessions_calls['n'] == 1:
                return _Resp(200, b'<MediaContainer size="0" />')  # before launch
            return _Resp(
                200,
                b'<MediaContainer size="1"><Video sessionKey="s9" ratingKey="42" title="Bluey">'
                b'<Player address="192.168.1.90" machineIdentifier="roku-mid-1" state="playing" />'
                b'</Video></MediaContainer>',
            )
        if url.endswith('/player/playback/playMedia'):
            play_calls.append((url, k.get('params'), k.get('headers')))
            return _Resp(200, b'<Response code="200" status="OK" />')
        return _Resp(404)

    monkeypatch.setattr(requests, 'post', _post)
    monkeypatch.setattr(requests, 'get', _get)

    body, status = roku_service.play_plex_media(
        device_ip='192.168.1.90',
        ecp_port=8060,
        plex_url='https://192-168-1-25.hash.plex.direct:32400',
        plex_token='tok',
        server_machine_id='srv-1',
        rating_key='42',
        offset_ms=5000,
        room_name="Mikey's Room",
        sleep=lambda s: None,
    )
    assert status == 200 and body['success'] is True and body['verified'] == 'session'
    assert posts[0][0] == 'http://192.168.1.90:8060/launch/13535'
    assert posts[1][0].endswith('/playQueues')
    assert len(play_calls) == 1
    url, params, headers = play_calls[0]
    assert url == 'http://192.168.1.90:8324/player/playback/playMedia'
    assert params['providerIdentifier'] == 'com.plexapp.plugins.library'
    assert params['containerKey'] == '/playQueues/888?window=100&own=1'
    assert params['token'] == 'transient-tok-1'
    assert params['offset'] == '5000'
    assert params['protocol'] == 'https'
    assert headers['X-Plex-Target-Client-Identifier'] == 'roku-mid-1'


def test_play_plex_media_returns_error_when_200_starts_no_session(monkeypatch):
    """Regression: Roku Plex returning HTTP 200 without starting a PMS session must NOT report Playing."""
    play_urls = []
    monkeypatch.setattr(requests, 'post', lambda url, **k: _Resp(200, b'<MediaContainer playQueueID="999" />'))

    def _get(url, **k):
        if url.endswith('/query/active-app'):
            return _Resp(200, ACTIVE_APP_HOME_XML)
        if url.endswith(':8324/resources'):
            return _Resp(200, b'<MediaContainer><Player machineIdentifier="roku-mid-1" /></MediaContainer>')
        if url.endswith('/security/token'):
            return _Resp(200, b'<MediaContainer token="t1" />')
        if url.endswith('/status/sessions'):
            return _Resp(200, b'<MediaContainer size="0" />')  # nothing ever starts playing
        if url.endswith('/player/playback/playMedia'):
            play_urls.append(url)
            return _Resp(200, b'<Response code="200" status="OK" />')
        return _Resp(404)

    monkeypatch.setattr(requests, 'get', _get)

    body, status = roku_service.play_plex_media(
        device_ip='192.168.1.154',
        ecp_port=8060,
        plex_url='https://192-168-1-25.hash.plex.direct:32400',
        plex_token='tok',
        server_machine_id='srv-1',
        rating_key='42',
        offset_ms=0,
        room_name="Mikey's Room",
        sleep=lambda s: None,
    )
    assert status == 409 and body['success'] is False
    # Tried direct :8324 first, then fell back to PMS-proxied playMedia
    assert play_urls == [
        'http://192.168.1.154:8324/player/playback/playMedia',
        'https://192-168-1-25.hash.plex.direct:32400/player/playback/playMedia',
    ]


def test_play_plex_media_falls_back_to_pms_proxy_when_direct_fails(monkeypatch):
    play_urls = []
    sessions_calls = {'n': 0}
    monkeypatch.setattr(requests, 'post', lambda url, **k: _Resp(200, b'<MediaContainer playQueueID="777" />'))

    def _get(url, **k):
        if url.endswith('/query/active-app'):
            return _Resp(200, b'<active-app><app id="13535">Plex</app></active-app>')
        if url.endswith(':8324/resources'):
            raise requests.exceptions.ConnectionError('blocked')
        if url.endswith('/clients'):
            return _Resp(200, b'<MediaContainer><Server address="192.168.1.154" port="8324" machineIdentifier="roku-mid-2" /></MediaContainer>')
        if url.endswith('/security/token'):
            return _Resp(200, b'<MediaContainer token="t2" />')
        if url.endswith('/player/playback/playMedia'):
            play_urls.append(url)
            if ':8324' in url:
                return _Resp(200, b'<Response code="400" status="Bad Request" />')
            return _Resp(200, b'<Response code="200" status="OK" />')
        if url.endswith('/status/sessions'):
            sessions_calls['n'] += 1
            if sessions_calls['n'] == 1:
                return _Resp(200, b'<MediaContainer size="0" />')
            return _Resp(
                200,
                b'<MediaContainer size="1"><Video sessionKey="s10" ratingKey="42">'
                b'<Player address="192.168.1.154" machineIdentifier="roku-mid-2" state="playing" />'
                b'</Video></MediaContainer>',
            )
        return _Resp(404)

    monkeypatch.setattr(requests, 'get', _get)
    body, status = roku_service.play_plex_media(
        device_ip='192.168.1.154',
        ecp_port=8060,
        plex_url='https://192-168-1-25.hash.plex.direct:32400',
        plex_token='tok',
        server_machine_id='srv-1',
        rating_key='42',
        offset_ms=0,
        room_name="Mikey's Room",
        sleep=lambda s: None,
    )
    assert status == 200 and body['success'] is True and body['verified'] == 'session'
    assert play_urls == [
        'http://192.168.1.154:8324/player/playback/playMedia',
        'https://192-168-1-25.hash.plex.direct:32400/player/playback/playMedia',
    ]


def test_play_plex_media_uses_unique_command_ids_and_rejects_duplicate_event_response(monkeypatch):
    """Regression: reusing commandID=1 causes Roku Plex to drop repeat plays with HTTP 200 'Ignoring duplicate...'."""
    seen_cmd_ids = []
    monkeypatch.setattr(requests, 'post', lambda url, **k: _Resp(200, b'<MediaContainer playQueueID="555" />'))

    def _get(url, **k):
        if url.endswith('/query/active-app'):
            return _Resp(200, b'<active-app><app id="13535">Plex</app></active-app>')
        if url.endswith(':8324/resources'):
            return _Resp(200, b'<MediaContainer><Player machineIdentifier="roku-mid-1" /></MediaContainer>')
        if url.endswith('/security/token'):
            return _Resp(200, b'<MediaContainer token="t1" />')
        if url.endswith('/status/sessions'):
            return _Resp(200, b'<MediaContainer size="0" />')
        if url.endswith('/player/playback/playMedia'):
            seen_cmd_ids.append(k['params']['commandID'])
            return _Resp(200, b'Ignoring duplicate playback event sent from controller.')
        return _Resp(404)

    monkeypatch.setattr(requests, 'get', _get)

    ok, detail = roku_service._companion_response_ok(_Resp(200, b'Ignoring duplicate playback event sent from controller.'))
    assert ok is False and 'duplicate' in detail.lower()

    for _ in range(2):
        body, status = roku_service.play_plex_media(
            device_ip='192.168.1.154',
            ecp_port=8060,
            plex_url='https://192-168-1-25.hash.plex.direct:32400',
            plex_token='tok',
            server_machine_id='srv-1',
            rating_key='42',
            offset_ms=0,
            room_name="Mikey's Room",
            sleep=lambda s: None,
        )
        assert status == 409 and '192.168.1.154' in body['message']

    # Every playMedia call gets a distinct commandID (never stuck at '1')
    assert len(seen_cmd_ids) == 4
    assert len(set(seen_cmd_ids)) == 4
    assert '1' not in seen_cmd_ids


# ---------------------------------------------------------------- rooms_setup

def test_rooms_connect_roku_probes_before_persisting_and_sets_defaults(rs, monkeypatch):  # noqa: F811
    c, fake, _ = rs
    rid = _create_empty(c, 'Bedroom').get_json()['rooms'][0]['id']

    # Never calls ADB when connecting a Roku
    monkeypatch.setitem(rooms_setup._cfg, 'wait_fn', lambda *a, **k: pytest.fail('ADB wait_fn called for Roku'))

    # Failed probe leaves the room empty (no offline orphan)
    monkeypatch.setitem(
        rooms_setup._cfg, 'roku_probe_fn',
        lambda host, port: {'ok': False, 'state': 'failed', 'hint': 'roku_disabled', 'detail': 'disabled'},
    )
    fail = _req(c, 'post', f'{API}/{rid}/connect', {'player': {'host': '192.168.1.90', 'platform': 'roku'}}).get_json()
    assert fail['ok'] is False and fail['hint'] == 'roku_disabled'
    assert fake._settings['devices']['rooms'][0]['devices'] == []

    # Successful probe persists with discovered name, MAC, port 8060, and wake=roku
    seen_probe = []
    def _ok_probe(host, port):
        seen_probe.append((host, port))
        return {
            'ok': True, 'state': 'connected', 'hint': 'connected', 'detail': '',
            'info': {'name': 'Bedroom Roku TV', 'mac': 'AA:BB:CC:DD:EE:FF', 'power_mode': 'PowerOn'},
        }
    monkeypatch.setitem(rooms_setup._cfg, 'roku_probe_fn', _ok_probe)
    monkeypatch.setitem(rooms_setup._cfg, 'roku_online_fn', lambda dev: True)

    ok = _req(c, 'post', f'{API}/{rid}/connect', {'player': {'host': '192.168.1.90', 'platform': 'roku'}}).get_json()
    assert ok['ok'] is True and ok['connectPort'] == 8060 and ok['deviceName'] == 'Bedroom Roku TV'
    assert seen_probe == [('192.168.1.90', 8060)]

    room = _req(c, 'get', API).get_json()['rooms'][0]
    p = room['player']
    assert p['name'] == 'Bedroom Roku TV'
    assert p['platform'] == 'roku'
    assert p['host'] == '192.168.1.90'
    assert p['port'] == 8060
    assert p['mac'] == 'AA:BB:CC:DD:EE:FF'
    assert p['wake'] == 'roku'
    assert p['paired'] is True
    assert p['online'] is True

    # Offline when roku_online_fn returns False
    monkeypatch.setitem(rooms_setup._cfg, 'roku_online_fn', lambda dev: False)
    assert _req(c, 'get', API).get_json()['rooms'][0]['player']['online'] is False

    # Updating wake to homeassistant, harmony, wol, back to roku works
    r = _req(c, 'put', f'{API}/{rid}', {'wake': 'homeassistant', 'ha_power_entity': 'scene.bed_tv'})
    assert r.status_code == 200 and r.get_json()['rooms'][0]['player']['wake'] == 'homeassistant'
    r = _req(c, 'put', f'{API}/{rid}', {'wake': 'roku'})
    assert r.status_code == 200 and r.get_json()['rooms'][0]['player']['wake'] == 'roku'


def test_switching_android_room_to_roku_uses_port_8060(rs, monkeypatch):  # noqa: F811
    c, _, _ = rs
    rid = _create_empty(c, 'Den').get_json()['rooms'][0]['id']
    assert _req(c, 'post', f'{API}/{rid}/connect', {'player': {'host': '192.168.1.50', 'platform': 'android_tv'}}).get_json()['ok']

    seen = []
    monkeypatch.setitem(
        rooms_setup._cfg, 'roku_probe_fn',
        lambda host, port: seen.append((host, port)) or {
            'ok': True, 'state': 'connected', 'hint': 'connected', 'info': {'name': 'Den Roku'},
        },
    )
    monkeypatch.setitem(rooms_setup._cfg, 'roku_online_fn', lambda dev: True)
    res = _req(c, 'post', f'{API}/{rid}/connect', {'player': {'host': '192.168.1.91', 'platform': 'roku'}}).get_json()
    assert res['ok'] is True and res['connectPort'] == 8060
    assert seen == [('192.168.1.91', 8060)]
    p = _req(c, 'get', API).get_json()['rooms'][0]['player']
    assert p['platform'] == 'roku' and p['port'] == 8060 and p['wake'] == 'roku'


# ---------------------------------------------------------------- device_wake

def test_device_wake_roku_never_runs_adb(monkeypatch):
    monkeypatch.setattr(adb_utils, 'run_adb', lambda *a, **k: pytest.fail('ADB must never run for Roku'))
    monkeypatch.setattr(device_wake, 'run_adb', lambda *a, **k: pytest.fail('ADB must never run for Roku'))

    modes = iter(['DisplayOff', 'PowerOn'])
    monkeypatch.setattr(roku_service, 'get_power_mode', lambda host, port=8060, timeout=2.0: next(modes, 'PowerOn'))
    keys = []
    monkeypatch.setattr(roku_service, 'send_keypress', lambda host, k, port=8060, timeout=4.0: keys.append((host, port, k)) or {'ok': True, 'detail': f'Roku {k}'})
    monkeypatch.setattr('time.sleep', lambda s: None)

    dev = {'id': 'd1', 'platform': 'roku', 'host': '192.168.1.90', 'connectPort': 8060, 'powerMethod': 'roku'}
    res = device_wake.ensure_device_ready(dev, {'id': 'r1', 'name': 'Bedroom'}, timeout=3)
    assert res['ok'] is True
    assert keys == [('192.168.1.90', 8060, 'PowerOn')]

    # powerMethod='none' does nothing and never runs ADB
    res_none = device_wake.ensure_device_ready({**dev, 'powerMethod': 'none'}, {'id': 'r1'}, timeout=1)
    assert res_none['ok'] is True


# ---------------------------------------------------------------- remote route

def test_room_remote_routes_roku_to_ecp_and_never_adb(minimal_app, owner, monkeypatch):  # noqa: F811
    import app.main as M
    from tests.test_home_rails import REMOTE

    monkeypatch.setattr(adb_utils, 'send_key_event', lambda *a, **k: pytest.fail('ADB remote called for Roku'))
    seen = []
    monkeypatch.setattr(roku_service, 'send_keypress', lambda host, cmd, port=8060: seen.append((host, port, cmd)) or {'ok': True, 'detail': f'Roku {cmd}'})

    room = {
        'id': 'br', 'name': 'Bedroom', 'useHarmonyHub': False, 'harmonyHubIp': '',
        'devices': [{'id': 'd1', 'platform': 'roku', 'host': '192.168.1.90', 'connectPort': 8060, 'powerMethod': 'roku', 'services': [{'id': 's1', 'type': 'plex'}]}],
    }
    monkeypatch.setattr(M.settings, 'get_room_by_id', lambda rid: room)
    r = owner.post('/api/room/br/remote', json={'command': 'vol_up'}, environ_base=REMOTE, headers=HDR)
    assert r.status_code == 200 and r.get_json()['ok'] is True
    assert seen == [('192.168.1.90', 8060, 'vol_up')]
