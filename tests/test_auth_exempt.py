"""What a signed-out visitor can reach (round 4, item 7)."""

import pytest

import app.main
import app.user_auth as user_auth

WAN = {'REMOTE_ADDR': '203.0.113.9'}
LAN = {'REMOTE_ADDR': '192.168.1.20'}
NEW = {'name': 'guest', 'email': 'guest@example.com', 'pin': 'abcd1234'}


@pytest.fixture
def client(test_app, monkeypatch):
    user_auth.create_user('owner', '1234', is_admin=True)
    monkeypatch.setattr(app.main, '_send_account_request_notification', lambda *a, **k: None)
    return test_app.test_client()


@pytest.mark.parametrize('path,method,exempt', [
    ('/static/request/request.js', 'GET', True),
    ('/static/images/luma_text.png', 'GET', True),
    ('/static/js/movie-orb-screensaver.js', 'GET', False),
    ('/static/hero_cache/x.jpg', 'GET', False),
    ('/static/spa/index.html', 'GET', True),
    ('/api/auth/check-user', 'POST', False),
    ('/api/auth/register', 'POST', True),
    ('/login', 'GET', True),
    ('/request', 'GET', True),
    ('/request/', 'GET', True),
    ('/api/settings', 'GET', False),
])
def test_exempt_list(path, method, exempt):
    assert app.main._is_auth_exempt(path, method) is exempt


def test_spa_no_longer_calls_check_user():
    from pathlib import Path
    src = Path(__file__).resolve().parent.parent / 'frontend' / 'src'
    for f in src.rglob('*.ts*'):
        assert 'check-user' not in f.read_text(encoding='utf-8'), f
