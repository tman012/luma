"""The portal host's root redirects to the portal page; the main host's root
is unchanged."""
import pytest

import app.main

PORTAL = 'requests.example.com'


@pytest.fixture
def client(test_app, monkeypatch):
    saved = app.main.settings.get('request_portal')
    app.main.settings.update({'request_portal': {'hostname': PORTAL, 'enabled': True}})
    monkeypatch.setitem(test_app.config, 'URL_BASE', '')
    yield test_app.test_client()
    if saved is not None:
        app.main.settings.update({'request_portal': saved})


def test_main_host_root_unchanged(client, monkeypatch):
    """The main host's / still serves the app (same response as with no portal)."""
    def get_root():
        r = client.get('/', headers={'Host': 'luma.example.com'}, environ_base={'REMOTE_ADDR': '127.0.0.1'})
        return r.status_code, r.headers.get('Location')
    with_portal = get_root()
    app.main.settings.update({'request_portal': {'hostname': '', 'enabled': False}})
    assert with_portal == get_root()
    assert not (with_portal[1] or '').endswith('/request')


@pytest.mark.parametrize('path', ['/library', '/api/settings', '/favicon.ico', '/request/../settings'])
def test_other_portal_paths_serve_nothing(client, path):
    # Signed out, nothing is served on the portal host: not found, or sign in first.
    assert client.get(path, headers={'Host': PORTAL}).status_code in (302, 401, 404)
