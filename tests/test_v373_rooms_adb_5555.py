"""v373 Rooms: after a connect on a Wireless debugging port (random, changes on reboot) Luma moves the TV's adbd to 5555
(`adb tcpip 5555`), reconnects on 5555 and saves 5555; when that fails the old port keeps working. This works on a fresh
Pair + Connect and on Connect for a TV already paired on a Wireless debugging port. adb is a mocked subprocess; nothing
contacts a device or the network."""
import subprocess

import pytest

from app import adb_utils, rooms_setup
from tests.test_v224_rooms_setup import API, rs  # noqa: F401
from tests.test_v182_series_detail import _req
from tests.test_file_management import minimal as minimal_app, store  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401

HOST, PAIR_PORT, WD_PORT, CODE = '192.168.1.41', 37123, 41555, '482913'


class FakeTv:
    """`adb` stand-in for one TV: Wireless debugging on WD_PORT; `tcpip 5555` restarts adbd on 5555 after `late`
    failed connects. tcpip='fail' answers like an old adbd; on5555='never' never comes up; on5555='unauthorized'."""

    def __init__(self, tcpip='ok', late=0, on5555='device', wd_after='down'):
        self.tcpip, self.late, self.on5555, self.wd_after = tcpip, late, on5555, wd_after
        self.calls, self.connected, self.restarted, self.misses = [], set(), False, 0

    def _ports_up(self):
        if not self.restarted:
            return {WD_PORT}
        up = set() if self.on5555 == 'never' or self.misses < self.late else {5555}
        if self.wd_after == 'up':
            up.add(WD_PORT)
        return up

    def __call__(self, args, **kw):
        self.calls.append(list(args))
        sub = adb_utils._subcommand(args)
        out = ''
        if sub == 'pair':
            out = f'Successfully paired to {args[2]} [guid=adb-1234-abcd]'
        elif sub == 'connect':
            port = int(args[2].rsplit(':', 1)[1])
            if port in self._ports_up():
                self.connected.add(port)
                out = f'connected to {args[2]}'
            else:
                if port == 5555 and self.restarted:
                    self.misses += 1
                out = f"failed to connect to '{args[2]}': Connection refused"
        elif sub == 'disconnect':
            self.connected.discard(int(args[2].rsplit(':', 1)[1]))
            out = f'disconnected {args[2]}'
        elif sub == 'tcpip':
            if self.tcpip in ('ok', 'closed'):
                self.restarted = True
                self.connected.discard(WD_PORT)
                if self.tcpip == 'closed':     # adbd restarted before it answered (live .108, Dec 1 2026)
                    return subprocess.CompletedProcess(args, 1, '', 'error: closed')
                out = 'restarting in TCP mode port: 5555'
            else:
                return subprocess.CompletedProcess(args, 1, '', 'error: closed')
        elif sub == 'devices':
            out = 'List of devices attached\n'
            for p in sorted(self.connected):
                st = self.on5555 if (p == 5555 and self.on5555 == 'unauthorized') else 'device'
                out += f'{HOST}:{p}\t{st}\n'
        return subprocess.CompletedProcess(args, 0, out, '')

    def subs(self):
        return [adb_utils._subcommand(a) for a in self.calls]


@pytest.fixture
def adb(rs, monkeypatch, tmp_path):  # noqa: F811
    c, fake_settings, _ = rs
    monkeypatch.setitem(rooms_setup._cfg, 'wait_fn', None)
    monkeypatch.setitem(rooms_setup._cfg, 'pair_fn', None)
    monkeypatch.setitem(rooms_setup._cfg, 'adb_online_fn', lambda d: None)
    monkeypatch.setitem(rooms_setup._cfg, 'switch_fn', lambda h, p: adb_utils.switch_to_fixed_port(h, p, sleep=lambda s: None))
    monkeypatch.setattr(rooms_setup, 'PAIR_WAIT_S', 0.0)
    monkeypatch.setattr(adb_utils, '_has_adb', lambda: True)
    monkeypatch.setattr(adb_utils, 'ADB_HOME', str(tmp_path))
    monkeypatch.setattr(adb_utils, 'ADB_ENV', {'HOME': str(tmp_path)})
    monkeypatch.setattr(adb_utils, '_ADB_ALLOWED', frozenset({'connect', 'disconnect', 'devices', 'pair', 'shell', 'tcpip'}))

    def use(**kw):
        fake = FakeTv(**kw)
        monkeypatch.setattr(adb_utils.subprocess, 'run', fake)
        return fake
    return c, fake_settings, use


def _room(c, name='Basement'):
    r = _req(c, 'post', API, {'name': name})
    return next(x['id'] for x in r.get_json()['rooms'] if x['name'] == name)


def _pair(c, rid):
    return _req(c, 'post', f'{API}/{rid}/connect',
                {'player': {'host': HOST}, 'port': WD_PORT, 'pair_port': PAIR_PORT, 'pair_code': CODE}).get_json()


def _dev(settings):
    return settings._settings['devices']['rooms'][0]['devices'][0]


def test_pair_and_connect_on_a_wireless_debugging_port_moves_the_tv_to_5555_and_saves_it(adb):
    c, settings, use = adb
    tv = use()
    d = _pair(c, _room(c))
    assert d['ok'] is True and d['switchedTo5555'] is True and d['connectPort'] == 5555 and 'switchReason' not in d
    assert ['adb', '-s', f'{HOST}:{WD_PORT}', 'tcpip', '5555'] in tv.calls
    assert tv.subs().index('tcpip') < max(i for i, a in enumerate(tv.calls) if a[1:3] == ['connect', f'{HOST}:5555'])
    assert tv.calls[-1] == ['adb', 'disconnect', f'{HOST}:{WD_PORT}'], 'the old Wireless debugging session is dropped'
    dev = _dev(settings)
    assert (dev['connectPort'], dev['pairPort'], dev['paired'], dev['powerMethod']) == (5555, PAIR_PORT, True, 'adb')
    assert _req(c, 'get', API).get_json()['rooms'][0]['player']['port'] == 5555


def test_5555_comes_up_late_and_a_retry_connects(adb):
    c, settings, use = adb
    tv = use(late=2)
    d = _pair(c, _room(c))
    assert d['switchedTo5555'] is True and _dev(settings)['connectPort'] == 5555
    assert sum(1 for a in tv.calls if a[1:3] == ['connect', f'{HOST}:5555']) == 3


def test_tcpip_refused_keeps_the_wireless_debugging_port(adb):
    c, settings, use = adb
    tv = use(tcpip='fail')
    d = _pair(c, _room(c))
    assert d['ok'] is True and d['switchedTo5555'] is False and d['switchReason'] == 'tcpip_failed' and d['connectPort'] == WD_PORT
    assert _dev(settings)['connectPort'] == WD_PORT
    assert not any(a[1:3] == ['connect', f'{HOST}:5555'] for a in tv.calls)
    assert WD_PORT in tv.connected


def test_5555_never_answers_reconnects_the_old_port_when_it_is_still_up(adb):
    c, settings, use = adb
    tv = use(on5555='never', wd_after='up')
    d = _pair(c, _room(c))
    assert (d['ok'], d['switchedTo5555'], d['switchReason'], d['connectPort']) == (True, False, 'no_answer', WD_PORT)
    assert _dev(settings)['connectPort'] == WD_PORT and WD_PORT in tv.connected
    assert sum(1 for a in tv.calls if a[1:3] == ['connect', f'{HOST}:5555']) == 4


def test_5555_unauthorized_is_reported(adb):
    c, settings, use = adb
    use(on5555='unauthorized', wd_after='up')
    d = _pair(c, _room(c))
    assert d['switchedTo5555'] is False and d['switchReason'] == 'unauthorized'
    assert _dev(settings)['connectPort'] == WD_PORT


def test_connect_on_a_tv_already_paired_on_a_wireless_debugging_port_switches_without_a_new_code(adb):
    c, settings, use = adb
    use(tcpip='fail')                      # first Pair: stays on its Wireless debugging port
    rid = _room(c)
    assert _pair(c, rid)['connectPort'] == WD_PORT
    tv = use()                             # later: Connect only (Settings > Rooms > the room > Connect)
    d = _req(c, 'post', f'{API}/{rid}/connect', {}).get_json()
    assert d['ok'] is True and d['switchedTo5555'] is True and d['connectPort'] == 5555
    assert 'pair' not in tv.subs(), 'no pairing code needed'
    assert tv.calls[0][1:3] == ['disconnect', f'{HOST}:{WD_PORT}'] and ['adb', 'connect', f'{HOST}:{WD_PORT}'] in tv.calls
    dev = _dev(settings)
    assert (dev['connectPort'], dev['pairPort'], dev['paired']) == (5555, PAIR_PORT, True)


def test_a_tv_on_5555_never_runs_tcpip(adb):
    c, settings, use = adb
    tv = use()
    rid = _room(c)
    d = _req(c, 'post', f'{API}/{rid}/connect', {'player': {'host': HOST}}).get_json()
    assert 'tcpip' not in tv.subs() and 'switchedTo5555' not in d


def test_switch_helper_already_on_5555_is_a_no_op(monkeypatch):
    called = []
    monkeypatch.setattr(adb_utils, 'run_adb', lambda *a, **k: called.append(a) or {'ok': True, 'stdout': '', 'stderr': ''})
    assert adb_utils.switch_to_fixed_port(HOST, 5555) == {'ok': True, 'switched': False, 'port': 5555, 'reason': 'already', 'detail': ''}
    assert called == []


def test_switch_helper_reports_a_tcpip_the_install_does_not_allow(monkeypatch):
    monkeypatch.delenv('LUMA_DISABLE_ADB', raising=False)
    monkeypatch.setattr(adb_utils, '_ADB_ALLOWED', frozenset({'connect', 'disconnect', 'devices', 'pair', 'shell'}))
    monkeypatch.setattr(adb_utils, '_has_adb', lambda: True)
    runs = []
    monkeypatch.setattr(adb_utils.subprocess, 'run', lambda args, **k: runs.append(args) or subprocess.CompletedProcess(
        args, 0, f'List of devices attached\n{HOST}:{WD_PORT}\tdevice\n' if 'devices' in args else '', ''))
    r = adb_utils.switch_to_fixed_port(HOST, WD_PORT, sleep=lambda s: None)
    assert {k: r[k] for k in ('ok', 'switched', 'port', 'reason')} == {'ok': True, 'switched': False, 'port': WD_PORT, 'reason': 'tcpip_not_allowed'}
    assert not any('tcpip' in a for a in runs)


def test_tcpip_answers_closed_but_the_tv_moved_so_5555_is_tried_and_saved(adb, caplog):
    """Live .108 at 9:55 PM ET: tcpip failed in 164 ms and the old session was gone, so the TV had restarted adbd."""
    c, settings, use = adb
    caplog.set_level('INFO')
    tv = use(tcpip='closed')
    d = _pair(c, _room(c))
    assert d['switchedTo5555'] is True and d['connectPort'] == 5555 and _dev(settings)['connectPort'] == 5555
    assert any(a[1:3] == ['connect', f'{HOST}:5555'] for a in tv.calls)
    assert "rc=1 out='' err='error: closed'" in caplog.text, 'the exact adb answer is logged'


def test_tcpip_closed_and_nothing_answers_reports_the_lost_port(adb, caplog):
    c, settings, use = adb
    caplog.set_level('INFO')
    use(tcpip='closed', on5555='never')
    d = _pair(c, _room(c))
    assert (d['ok'], d['switchedTo5555'], d['switchReason'], d['portLost'], d['connectPort']) == (True, False, 'tcpip_failed', True, WD_PORT)
    assert 'try 4/4' in caplog.text and 'old port 41555 lost' in caplog.text


def test_failed_switch_with_the_old_port_kept_says_so(adb):
    c, settings, use = adb
    use(tcpip='fail')
    d = _pair(c, _room(c))
    assert d['portLost'] is False and d['switchReason'] == 'tcpip_failed'
