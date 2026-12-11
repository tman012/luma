"""Existing installs must not flip to auth-required on LAN (round 3, items 6 and 7)."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import app.user_auth as user_auth
from app.settings_manager import SettingsManager

ROOT = Path(__file__).resolve().parents[1]

RESTART = textwrap.dedent('''
    import json
    from werkzeug.test import Client
    import app.main as m
    m.app.config['START_BACKGROUND_THREADS'] = False
    m.start_services(m.app)
    c = Client(m.app.wsgi_app)
    lan = c.get('/api/settings', environ_base={'REMOTE_ADDR': '192.168.1.20'})
    wan = c.get('/api/settings', environ_base={'REMOTE_ADDR': '203.0.113.9'})
    me = c.get('/api/auth/me', environ_base={'REMOTE_ADDR': '192.168.1.20'})
    print(json.dumps({'lan': lan.status_code, 'wan': wan.status_code,
                      'me': json.loads(me.get_data()), 'mode': m.settings.get('security.auth_required')}))
''')


def test_main_never_writes_access_mode():
    src = (ROOT / 'app' / 'main.py').read_text()
    assert 'access_mode' not in src
    src = (ROOT / 'app' / 'start_flow.py').read_text()
    assert "'access_mode'" not in src


def test_access_mode_helpers_removed():
    import app.access as access
    assert not hasattr(access, 'mode') and not hasattr(access, 'needs_pin')


