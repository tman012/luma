"""Prod hotfix: adb routes never run a shell, only talk to configured
devices, and are admin-only."""

import inspect
import json
import subprocess
from types import SimpleNamespace

import pytest

import app.main

LAN = {'REMOTE_ADDR': '192.168.1.20'}
ADMIN = {'id': 1, 'username': 'owner', 'is_admin': True}
MEMBER = {'id': 2, 'username': 'member', 'is_admin': False}

PAYLOADS = [
    '10.0.0.5; id',
    '10.0.0.5;id',
    '10.0.0.5 | nc evil.test 1',
    '10.0.0.5|id',
    '$(id)',
    '10.0.0.5$(touch /tmp/x)',
    '`id`',
    '10.0.0.5`id`',
    '10.0.0.5\nid',
    '10.0.0.5\n',
    '10.0.0.5 && id',
    '10.0.0.5 -s other',
    '-H',
    '10.0.0.5:5555',
    '10.0.0.5/x',
    '10.0.0.99',
    'evil.test',
    'fe80::1%eth0',
    '',
]


@pytest.fixture
def adb(test_app, monkeypatch):
    app.main.settings.update({
        'devices': {'rooms': [
            {'id': 'r1', 'name': 'Living room', 'host': '10.0.0.5', 'connectPort': 5555,
             'devices': [{'id': 'd1', 'host': 'shield.lan', 'services': []}]},
            {'id': 'r2', 'name': 'Den', 'ip': 'fd00::5'},
        ]},
    })
    runs = []
    state = {'user': ADMIN}
    monkeypatch.setattr(app.main, '_get_current_user', lambda: state['user'])

    def fake_run(args, **k):
        runs.append((args, k))
        assert isinstance(args, list), 'subprocess must get an argument list'
        assert not k.get('shell')
        if 'window' in args:
            out = 'junk\n  mCurrentFocus=Window{1 u0 com.plexapp.android/com.plexapp.Main}\nmore'
        else:
            out = ''
        return SimpleNamespace(returncode=0, stdout=out, stderr='')
    monkeypatch.setattr(subprocess, 'run', fake_run)
    monkeypatch.setattr(app.main.subprocess, 'run', fake_run)
    return test_app.test_client(), runs, state


def _activity(client, path, ip):
    from urllib.parse import quote
    return client.get(f'{path}?device_ip={quote(ip)}', environ_base=LAN)


def _control(client, ip):
    return client.post('/api/adb/control', data=json.dumps({'device_ip': ip, 'command': 'play_pause'}),
                       content_type='application/json', environ_base=LAN)


def _subs(client, ip):
    return client.post('/api/plex/playback/subtitles', data=json.dumps({'client_ip': ip}),
                       content_type='application/json', environ_base=LAN)


CALLS = [
    lambda c, ip: _activity(c, '/api/activity', ip),
    lambda c, ip: _activity(c, '/api/adb/shield_activity', ip),
    _control,
    _subs,
]
CALL_IDS = ['activity', 'shield_activity', 'control', 'subtitles']


@pytest.mark.parametrize('port', [0, 65536, -1, 'x', True, '5555; id'])
def test_bad_port_rejected(port):
    assert app.main._adb_target('10.0.0.5', port) is None


def test_no_shell_anywhere_in_app():
    import pathlib
    root = pathlib.Path(app.main.__file__).parent
    for f in root.rglob('*.py'):
        src = f.read_text()
        assert 'shell=True' not in src, f
        assert 'os.system(' not in src, f
        assert 'os.popen(' not in src, f

# ---- who may read now-playing (read-only) ------------------------------------

@pytest.fixture
def users(test_app):
    import app.user_auth as ua
    ids = {'owner': ua.create_user('owner', '1234', is_admin=True)['id']}
    ids['approved'] = ua.create_user('approved', '1234')['id']
    ua.save_user_settings(ids['approved'], {'use_shared_server': True, 'plex_access_status': 'approved'})
    ids['unapproved'] = ua.create_user('unapproved', '1234')['id']
    ids['denied'] = ua.create_user('denied', '1234')['id']
    ua.save_user_settings(ids['denied'], {'use_shared_server': False, 'plex_access_status': 'denied'})
    ids['inactive'] = ua.create_user('inactive', '1234', status='pending')['id']
    ua.save_user_settings(ids['inactive'], {'use_shared_server': True, 'plex_access_status': 'approved'})
    return ids


def test_default_device_ip_reads_host():
    sm = app.main.settings
    sm.update({'devices': {'rooms': [{'id': 'a', 'host': '10.0.0.8'}]}})
    assert sm.get_default_device_ip() == '10.0.0.8'
    sm.update({'devices': {'rooms': [{'id': 'a', 'devices': [{'host': 'tv.lan'}]}]}})
    assert sm.get_default_device_ip() == 'tv.lan'
    sm.update({'devices': {'rooms': [{'id': 'a', 'ip': '10.0.0.9'}]}})
    assert sm.get_default_device_ip() == '10.0.0.9'


# ---- /api/plex/client/control 'back' ------------------------------------------

def _client_back(client, ip):
    return client.post('/api/plex/client/control',
                       data=json.dumps({'client_name': 'Shield', 'action': 'back', 'device_ip': ip}),
                       content_type='application/json', environ_base=LAN)


# ---- arguments after 'adb shell' are re-joined on the device ------------------

EVIL_NAMES = [
    'smb://nas/Movies/A;touch marker;.mkv',
    'smb://nas/Movies/$(id) and `id`.mkv',
    "smb://nas/Movies/It's | rm -rf x & y.mkv",
    'smb://nas/Movies/new\nline.mkv',
]


@pytest.mark.parametrize('url', EVIL_NAMES)
def test_kodi_launch_is_one_quoted_shell_arg(url):
    import shlex
    args = app.main._kodi_launch_args('10.0.0.5:5555', url)
    assert args[:4] == ['adb', '-s', '10.0.0.5:5555', 'shell']
    assert len(args) == 5
    # What the device's sh sees splits back into exactly the intended argv.
    assert shlex.split(args[4]) == ['am', 'start', '-a', 'android.intent.action.VIEW', '-d', url,
                                    '-t', 'video/*', '-n', 'org.xbmc.kodi/.Splash']
    assert f"'{url}'" in args[4] or "'\"'\"'" in args[4]


@pytest.mark.parametrize('uri', ["plex://server://x/library/metadata/5';id;'?autoPlay=1",
                                 'plex://watch/video?uri=a&autoPlay=1&offset=3', 'plex://x/$(id)'])
@pytest.mark.parametrize('extra', [False, True])
def test_plex_deeplink_is_one_quoted_shell_arg(uri, extra):
    import shlex
    args = app.main._plex_deeplink_args('10.0.0.5:5555', uri, extra)
    assert args[:4] == ['adb', '-s', '10.0.0.5:5555', 'shell'] and len(args) == 5
    want = ['am', 'start'] + (['--ez', 'android.intent.extra.START_PLAYBACK', 'true'] if extra else []) + \
        ['-a', 'android.intent.action.VIEW', '-d', uri, 'com.plexapp.android']
    assert shlex.split(args[4]) == want


def test_no_unquoted_dynamic_args_after_adb_shell():
    """Every 'shell' call in app/ is either all literals or one shell_command()."""
    import ast
    import pathlib
    root = pathlib.Path(app.main.__file__).parent
    for f in root.rglob('*.py'):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.List) and any(isinstance(e, ast.Constant) and e.value == 'shell'
                                                  for e in node.elts):
                idx = next(i for i, e in enumerate(node.elts) if isinstance(e, ast.Constant) and e.value == 'shell')
                rest = node.elts[idx + 1:]
                dynamic = [e for e in rest if not isinstance(e, ast.Constant)]
                ok = not dynamic or (len(rest) == 1 and isinstance(rest[0], ast.Call)
                                     and getattr(rest[0].func, 'id', getattr(rest[0].func, 'attr', '')) == 'shell_command')
                # keyevent code from a fixed allowlist / str(int) is allowed
                ok = ok or all(isinstance(e, ast.Name) and e.id in ('keycode',) or
                               (isinstance(e, ast.Call) and getattr(e.func, 'id', '') == 'str') for e in dynamic)
                assert ok, f'{f.name}:{node.lineno}'
