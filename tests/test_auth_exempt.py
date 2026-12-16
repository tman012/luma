"""What a signed-out visitor can reach (round 4, item 7)."""

import pytest

import app.main



@pytest.mark.parametrize('path,method,exempt', [
    ('/static/images/luma_text.webp', 'GET', True),
    ('/static/js/any.js', 'GET', False),
    ('/static/hero_cache/x.jpg', 'GET', False),
    ('/static/spa/index.html', 'GET', True),
    ('/api/auth/check-user', 'POST', False),
    ('/login', 'GET', True),
    ('/api/settings', 'GET', False),
    # The old request portal and its sign-up are gone: nothing of theirs is open.
    ('/static/request/request.js', 'GET', False),
    ('/api/auth/register', 'POST', False),
    ('/request', 'GET', False),
])
def test_exempt_list(path, method, exempt):
    assert app.main._is_auth_exempt(path, method) is exempt


def test_spa_no_longer_calls_check_user():
    from pathlib import Path
    src = Path(__file__).resolve().parent.parent / 'frontend' / 'src'
    for f in src.rglob('*.ts*'):
        assert 'check-user' not in f.read_text(encoding='utf-8'), f
