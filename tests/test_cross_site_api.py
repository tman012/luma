"""Cross-site reads, forwarded host and DNS rebinding (round 4, item 1)."""

from types import SimpleNamespace

import pytest

import app.main
import app.user_auth as user_auth
from app import access

LAN = {'REMOTE_ADDR': '192.168.1.20'}
PROXY = {'REMOTE_ADDR': '10.0.0.1'}


@pytest.fixture
def client(test_app):
    user_auth.create_user('owner', '1234', is_admin=True)
    return test_app.test_client()


def test_flask_cors_removed():
    assert 'flask_cors' not in open(app.main.__file__).read()
    reqs = open(app.main.__file__.replace('app/main.py', 'requirements.txt')).read().lower()
    assert 'flask-cors' not in reqs


def test_preflight_grants_nothing(client):
    r = client.options('/api/security', headers={
        'Origin': 'http://evil.com', 'Access-Control-Request-Method': 'PUT',
        'Access-Control-Request-Headers': 'X-Forwarded-Host, Content-Type'}, environ_base=LAN)
    for h in ('Access-Control-Allow-Origin', 'Access-Control-Allow-Headers',
              'Access-Control-Allow-Methods', 'Access-Control-Allow-Credentials'):
        assert h not in r.headers


def test_unknown_host_can_still_sign_in(client):
    app.main.settings.update({'security': {'hostnames': ''}})
    r = client.post('/api/auth/login', json={'name': 'owner', 'pin': '1234'},
                    headers={'Host': 'kiosk.home'}, environ_base=LAN)
    assert r.status_code == 200


@pytest.mark.parametrize('value,name', [
    ('Luma.Lan:5001', 'luma.lan'), ('[::1]:80', '::1'), ('::1', '::1'),
    ('10.0.0.5', '10.0.0.5'), ('example.com.', 'example.com'), ('', ''),
])
def test_split_host(value, name):
    assert access.split_host(value) == name


def test_configured_hostnames_parsing():
    s = SimpleNamespace(get=lambda k, d=None: ' a.example.com, B.example.com;c.lan  d.lan:5001 ' if k == 'security.hostnames' else d)
    assert access.configured_hostnames(s) == {'a.example.com', 'b.example.com', 'c.lan', 'd.lan'}
    assert access.is_known_host('b.example.com:443', s)
    assert not access.is_known_host('e.example.com', s)
    assert access.is_known_host('127.0.0.1', None)
    assert access.is_known_host('192.168.1.20:8000', None)
    assert access.is_known_host('[fe80::1]:8000', None)
    assert not access.is_known_host('203.0.113.7', None)
    assert not access.is_known_host('[2001:db8::1]:8000', None)
    listed = SimpleNamespace(get=lambda k, d=None: '203.0.113.7' if k == 'security.hostnames' else d)
    assert access.is_known_host('203.0.113.7:8000', listed)
    assert not access.is_known_host('', None)
