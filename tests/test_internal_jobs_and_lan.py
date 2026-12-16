"""No job calls Luma over HTTP (no loopback trust); LAN and kiosk clients get open access; tunnel and WAN stay remote."""

import pytest

import app.user_auth as user_auth

PROXIES = '127.0.0.1/32, ::1/128'


def _prod_like(auth_required='disabled_local'):
    import app.main
    app.main.settings.update({'security': {
        'trusted_proxies': PROXIES,
        'hostnames': 'docker-server, docker-server.local, docker-server.lan',
        'auth_required': auth_required}})


def test_no_job_calls_luma_over_http():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / 'app'
    for p in root.glob('*.py'):
        src = p.read_text()
        assert 'localhost:5001/api' not in src and '127.0.0.1:5001/api' not in src, p.name


# --- who gets open access ---

def _get(test_app, peer, host, headers=None):
    return test_app.test_client().get('/api/auth/me', base_url='http://' + host,
                                      headers=headers or {}, environ_base={'REMOTE_ADDR': peer})


@pytest.mark.parametrize('peer,host,headers', [
    ('192.168.1.95', '192.168.1.62:5001', {}),                                # LAN kiosk, direct
    ('192.168.1.95', 'docker-server:5001', {}),                                # LAN by host name
    ('127.0.0.1', '192.168.1.62', {'X-Forwarded-For': '192.168.1.95'}),       # LAN via Caddy
    ('::1', '192.168.1.62', {'X-Forwarded-For': '192.168.1.95'}),
])
def test_lan_still_signs_in(test_app, peer, host, headers):
    # Everyone signs in (access.should_authenticate): a LAN address, even with the old disabled_local setting, gets
    # no implicit owner. (Until Dec 16 this asserted open access and passed only on the removed gate's 404.)
    user_auth.create_user('Owner', 'x-pass-1', is_admin=True)
    _prod_like()
    r = _get(test_app, peer, host, headers)
    assert r.status_code == 200, r.get_data(as_text=True)          # /api/auth/me answers signed out
    assert r.json.get('authenticated') is False
    r = test_app.test_client().get('/api/movies/watchlist/tmdb-ids', base_url='http://' + host,
                                   headers=headers, environ_base={'REMOTE_ADDR': peer})
    assert r.status_code == 401


