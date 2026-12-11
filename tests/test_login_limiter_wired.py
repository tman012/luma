"""/login uses app.login_limiter; no duplicate limiter in auth_routes (round 3, item 10)."""

import re
from pathlib import Path

import app.user_auth as user_auth


def _post(c, password, ip='203.0.113.9'):
    page = c.get('/login', environ_base={'REMOTE_ADDR': ip})
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True)).group(1)
    return c.post('/login', data={'username': 'owner', 'password': password, 'csrf_token': token},
                  environ_base={'REMOTE_ADDR': ip})


# -- only wrong credentials count --------------------------------------------


def test_api_blank_pin_not_counted(test_app):
    from app import login_limiter
    user_auth.create_user('owner', '1234', is_admin=True)
    c = test_app.test_client()
    for _ in range(login_limiter.MAX_FAILURES * 2):
        r = c.post('/api/auth/login', json={'name': 'owner', 'pin': ''},
                   environ_base={'REMOTE_ADDR': '203.0.113.9'})
        assert r.status_code == 400
    assert login_limiter._fail == {}
    r = c.post('/api/auth/login', json={'name': 'owner', 'pin': 'nope'},
               environ_base={'REMOTE_ADDR': '203.0.113.9'})
    assert r.status_code == 401 and login_limiter._fail


def test_unlock_blank_pin_not_counted(test_app, monkeypatch):
    import app.main as main
    from app import login_limiter
    monkeypatch.setattr(main._start_flow, 'created_by_start', lambda: True)
    monkeypatch.setattr(main, '_pin_state', lambda: True)
    c = test_app.test_client()
    for _ in range(login_limiter.MAX_FAILURES * 2):
        r = c.post('/api/auth/unlock', json={'pin': ''}, environ_base={'REMOTE_ADDR': '203.0.113.9'})
        assert r.status_code == 400 and r.json['error'] == 'Enter your PIN'
    assert login_limiter._fail == {}
