"""API CSRF protection: a cookie-signed-in POST/PUT/PATCH/DELETE to /api/ needs a same-origin Origin or Referer.

v385: the same checks as Batch B item 5b, against a live route (/api/setup/checklist; the old /api/settings target
is no longer served) and a real session cookie (there is no form sign-in any more)."""

import pytest

import app.user_auth as user_auth

URL = '/api/setup/checklist'
BASE = 'https://localhost'


@pytest.fixture
def client(test_app):
    from app.auth_routes import AUTH_COOKIE
    user_auth.init_db()
    u = user_auth.get_user_by_name('csrfowner') or user_auth.create_user('csrfowner', 'testpass123', is_admin=True)
    c = test_app.test_client()
    c.set_cookie(AUTH_COOKIE, user_auth.create_session(u['id']), domain='localhost')
    return c


def _blocked(resp):
    return resp.status_code == 403 and 'CSRF' in (resp.get_json() or {}).get('error', '')


@pytest.mark.parametrize('method', ['post', 'put', 'patch', 'delete'])
def test_no_origin_or_referer_is_refused(client, method):
    resp = getattr(client, method)(URL, json={'hidden': True}, headers={'Host': 'localhost'}, base_url=BASE)
    assert _blocked(resp), (resp.status_code, resp.get_data(as_text=True))


@pytest.mark.parametrize('method', ['post', 'put', 'patch', 'delete'])
def test_a_foreign_origin_is_refused(client, method):
    resp = getattr(client, method)(URL, json={'hidden': True},
                                   headers={'Origin': 'https://evil.example', 'Host': 'localhost'}, base_url=BASE)
    assert _blocked(resp)


def test_same_origin_passes_the_check(client):
    resp = client.put(URL, json={'hidden': True}, headers={'Origin': BASE, 'Host': 'localhost'}, base_url=BASE)
    assert not _blocked(resp)


def test_same_origin_referer_passes_the_check(client):
    resp = client.put(URL, json={'hidden': True}, headers={'Referer': BASE + '/settings', 'Host': 'localhost'},
                      base_url=BASE)
    assert not _blocked(resp)


def test_get_is_not_checked(client):
    assert not _blocked(client.get(URL, headers={'Host': 'localhost'}, base_url=BASE))


def test_signed_out_is_not_a_csrf_refusal(test_app):
    resp = test_app.test_client().put(URL, json={'hidden': True}, headers={'Host': 'localhost'}, base_url=BASE)
    assert resp.status_code == 401


def test_the_service_key_is_not_checked(test_app):
    import app.main
    key = app.main._SERVICE_API_KEY
    if not key:
        pytest.skip('no service key in this environment')
    resp = test_app.test_client().put(URL, json={'hidden': True}, headers={'X-API-Key': key, 'Host': 'localhost'},
                                      base_url=BASE)
    assert not _blocked(resp)
