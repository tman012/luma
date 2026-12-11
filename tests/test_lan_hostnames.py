"""Home-network host names on a default install (round 5, item 1 + PM constraint).

Implicit owner needs BOTH a local client address AND a known Host; the Host
header alone never grants access.
"""

import pytest

import app.main
import app.user_auth as user_auth
from app import access


@pytest.fixture
def client(test_app, monkeypatch):
    monkeypatch.setattr(access.socket, 'gethostname', lambda: 'mybox.example.net')
    user_auth.create_user('owner', '1234', is_admin=True)
    return test_app.test_client()


def _me(client, host, peer, **headers):
    return client.get('/api/auth/me', headers={'Host': host, **headers}, environ_base={'REMOTE_ADDR': peer})


def test_is_home_name():
    for name in ('docker-server', 'luma.local', 'a.lan:80', 'x.home.arpa', 'y.internal'):
        assert access.is_home_name(name)
    for name in ('evil.com', '192.168.1.62', '[::1]', '', 'luma.local.evil.com'):
        assert not access.is_home_name(name)
