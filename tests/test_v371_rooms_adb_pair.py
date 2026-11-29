"""v371 Add Room Pair (Android 11+ Wireless debugging): POST /api/rooms/<id>/connect with
{player.host, port (connect port), pair_port, pair_code} runs `adb pair host:pairPort code`, then
`adb connect host:connectPort`, and persists the device only when both succeed. adb is a mocked
subprocess; nothing contacts a device or the network."""
import subprocess

import pytest

from app import adb_utils, rooms_setup
from tests.test_v224_rooms_setup import API, rs  # noqa: F401
from tests.test_v182_series_detail import _req
from tests.test_file_management import minimal as minimal_app, store  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401

HOST, PAIR_PORT, CONNECT_PORT, CODE = '192.168.1.41', 37123, 41555, '482913'


class FakeAdb:
    """`adb` CLI stand-in: records argv in order and answers like adb 34."""

    def __init__(self, pair='ok', connect='ok', state='device'):
        self.pair, self.connect, self.state = pair, connect, state
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append(list(args))
        sub = adb_utils._subcommand(args)
        out = ''
        if sub == 'pair':
            out = (f'Successfully paired to {args[2]} [guid=adb-1234-abcd]' if self.pair == 'ok'
                   else 'Failed: Wrong password or connection was dropped.')
        elif sub == 'connect':
            out = (f'connected to {args[2]}' if self.connect == 'ok'
                   else f"failed to connect to '{args[2]}': Connection refused")
        elif sub == 'devices':
            out = 'List of devices attached\n'
            if self.connect == 'ok':
                out += f'{HOST}:{CONNECT_PORT}\t{self.state}\n'
        return subprocess.CompletedProcess(args, 0, out, '')

    def subs(self):
        return [adb_utils._subcommand(a) for a in self.calls]


@pytest.fixture
def adb(rs, monkeypatch, tmp_path):  # noqa: F811
    c, fake_settings, _ = rs
    monkeypatch.setitem(rooms_setup._cfg, 'wait_fn', None)     # the real wait_for_authorization
    monkeypatch.setitem(rooms_setup._cfg, 'pair_fn', None)     # the real adb_pair
    monkeypatch.setitem(rooms_setup._cfg, 'adb_online_fn', lambda d: None)
    monkeypatch.setattr(rooms_setup, 'PAIR_WAIT_S', 0.0)
    monkeypatch.setattr(adb_utils, '_has_adb', lambda: True)
    monkeypatch.setattr(adb_utils, 'ADB_HOME', str(tmp_path))
    monkeypatch.setattr(adb_utils, 'ADB_ENV', {'HOME': str(tmp_path)})
    monkeypatch.setattr(adb_utils, '_ADB_ALLOWED', frozenset())

    def use(**kw):
        fake = FakeAdb(**kw)
        monkeypatch.setattr(adb_utils.subprocess, 'run', fake)
        return fake
    return c, fake_settings, use


def _empty_room(c, name='Family Room'):
    r = _req(c, 'post', API, {'name': name})
    assert r.status_code == 201
    return next(x['id'] for x in r.get_json()['rooms'] if x['name'] == name)


def _pair(c, rid, **over):
    body = {'player': {'host': HOST}, 'port': CONNECT_PORT, 'pair_port': PAIR_PORT, 'pair_code': CODE}
    body.update(over)
    return _req(c, 'post', f'{API}/{rid}/connect', body)


def test_pair_then_connect_on_their_own_ports_and_the_room_lists_the_device(adb, caplog):
    c, settings, use = adb
    fake = use()
    rid = _empty_room(c)
    r = _pair(c, rid)
    assert r.status_code == 200 and r.get_json() == {'ok': True, 'state': 'connected', 'hint': 'connected'}
    assert fake.calls[0] == ['adb', 'pair', f'{HOST}:{PAIR_PORT}', CODE]
    assert fake.subs()[:3] == ['pair', 'disconnect', 'connect']
    assert ['adb', 'connect', f'{HOST}:{CONNECT_PORT}'] in fake.calls
    assert not any(a[1] == 'connect' and a[2].endswith(':5555') for a in fake.calls)
    dev = settings._settings['devices']['rooms'][0]['devices'][0]
    assert (dev['host'], dev['connectPort'], dev['pairPort'], dev['paired'], dev['powerMethod']) == (HOST, CONNECT_PORT, PAIR_PORT, True, 'adb')
    room = _req(c, 'get', API).get_json()['rooms'][0]
    assert room['name'] == 'Family Room' and room['player']['host'] == HOST and room['player']['port'] == CONNECT_PORT
    assert CODE not in r.get_data(as_text=True) and CODE not in caplog.text


def test_wrong_code_is_pair_failed_and_never_connects_or_adds_a_device(adb):
    c, settings, use = adb
    fake = use(pair='fail')
    rid = _empty_room(c)
    d = _pair(c, rid).get_json()
    assert d['ok'] is False and d['hint'] == 'pair_failed' and d['stage'] == 'pair' and d['state'] == 'failed'
    assert fake.subs() == ['pair']
    assert settings._settings['devices']['rooms'][0]['devices'] == []
    assert _req(c, 'get', API).get_json()['rooms'][0]['player'] is None


def test_paired_but_connect_refused_is_connect_failed_and_adds_no_device(adb):
    c, settings, use = adb
    use(connect='fail')
    rid = _empty_room(c)
    d = _pair(c, rid).get_json()
    assert (d['ok'], d['hint'], d['stage'], d['state']) == (False, 'connect_failed', 'connect', 'failed')
    assert settings._settings['devices']['rooms'][0]['devices'] == []


def test_connected_but_unauthorized_is_reported_and_adds_no_device(adb):
    c, settings, use = adb
    use(state='unauthorized')
    rid = _empty_room(c)
    d = _pair(c, rid).get_json()
    assert (d['ok'], d['hint'], d['stage'], d['state']) == (False, 'unauthorized', 'connect', 'unauthorized')
    assert settings._settings['devices']['rooms'][0]['devices'] == []


def test_grouped_code_and_string_ports_are_accepted(adb):
    c, _, use = adb
    fake = use()
    rid = _empty_room(c)
    r = _pair(c, rid, pair_code=' 482 913 ', pair_port=str(PAIR_PORT), port=str(CONNECT_PORT))
    assert r.get_json()['ok'] is True
    assert fake.calls[0] == ['adb', 'pair', f'{HOST}:{PAIR_PORT}', CODE]


@pytest.mark.parametrize('over', [
    {'pair_code': ''},                       # pairing port without a code
    {'pair_port': ''},                       # code without a pairing port
    {'pair_code': '12345'},
    {'pair_code': '12ab56'},
    {'pair_port': 70000},
    {'pair_port': True},
])
def test_half_filled_or_malformed_pairing_is_rejected_before_adb(adb, over):
    c, settings, use = adb
    fake = use()
    rid = _empty_room(c)
    r = _pair(c, rid, **over)
    assert r.status_code == 400 and r.get_json()['hint'] == 'pair_failed' and r.get_json()['stage'] == 'pair'
    assert fake.calls == []
    assert settings._settings['devices']['rooms'][0]['devices'] == []


def test_bad_connect_port_is_rejected_before_adb(adb):
    c, _, use = adb
    fake = use()
    rid = _empty_room(c)
    r = _pair(c, rid, port=70000)
    assert r.status_code == 400 and r.get_json()['hint'] == 'wrong_port'
    assert fake.calls == []


def test_legacy_connect_only_path_is_unchanged(adb, monkeypatch):
    """No pairing fields: connect-only (adb tcpip 5555 + Allow prompt), no `adb pair`, no stage."""
    c, _, use = adb
    fake = use()
    monkeypatch.setitem(rooms_setup._cfg, 'wait_fn', lambda h, p, timeout: {'ok': True, 'state': 'connected', 'hint': 'connected'})
    rid = _empty_room(c)
    r = _req(c, 'post', f'{API}/{rid}/connect', {'player': {'host': HOST}})
    assert r.get_json() == {'ok': True, 'state': 'connected', 'hint': 'connected'}
    assert 'pair' not in fake.subs()
