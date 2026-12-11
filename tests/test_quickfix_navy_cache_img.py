"""Quick-fix round: navy on server pages, cache busting, the Plex image proxy
allowlist, minimal-mode sign-up off and image URLs under the URL base."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.main
from app import theme

ROOT = Path(__file__).resolve().parent.parent
LAN = {'REMOTE_ADDR': '192.168.1.20'}


# -- navy ---------------------------------------------------------------------


def test_manifest_and_static_colors_are_navy(test_app):
    body = test_app.test_client().get('/manifest.json', environ_base=LAN).json
    assert body['background_color'] == '#15102a' and body['theme_color'] == '#15102a'
    static = json.loads((ROOT / 'static/manifest.json').read_text())
    assert static['background_color'] == static['theme_color'] == '#15102a'
    html = (ROOT / 'frontend/index.html').read_text()
    assert '<meta name="theme-color" content="#15102a">' in html and '#000000' not in html


# -- cache busting -------------------------------------------------------------

def test_sw_and_index_are_never_cached(test_app):
    c = test_app.test_client()
    for path in ('/sw.js', '/static/sw.js'):
        r = c.get(path, environ_base=LAN)
        assert r.status_code == 200 and r.headers['Cache-Control'] == 'no-cache', path
    sw = (ROOT / 'static/sw.js').read_text()
    import re
    m = re.search(r"CACHE_VERSION = 'media-kiosk-v(\d+)'", sw)
    from scripts.sw_stamp import LAST_SHIPPED   # each frontend change bumps it (tests/test_sw_stamp.py)
    assert m and int(m.group(1)) > LAST_SHIPPED
    assert "fetch(event.request, { cache: 'no-store' })" in sw
    assert 'self.skipWaiting()' in sw and 'self.clients.claim()' in sw


def test_hashed_assets_stay_immutable():
    src = (ROOT / 'app/main.py').read_text()
    block = src.split('def spa_assets')[1][:400]
    assert "'public, max-age=31536000, immutable'" in block


# -- image proxy -----------------------------------------------------------------

class _Resp:
    status_code = 200
    content = b'img'

    def __init__(self, ctype='image/jpeg'):
        self.headers = {'Content-Type': ctype}

    def iter_content(self, chunk_size=1):
        yield self.content

    def close(self):
        pass


@pytest.fixture
def proxy(test_app, monkeypatch):
    calls = []
    state = {'ctype': 'image/jpeg'}
    monkeypatch.setattr(app.main, 'get_plex_for_request',
                        lambda: SimpleNamespace(plex_url='http://plex.test', plex_token='t'))

    def fake_get(url, **k):
        calls.append(url)
        return _Resp(state['ctype'])
    monkeypatch.setattr(app.main.requests, 'get', fake_get)
    return test_app.test_client(), calls, state


# -- minimal mode: no sign-up ------------------------------------------------------

def test_minimal_mode_has_no_signup(test_app, monkeypatch):
    monkeypatch.setenv('LUMA_MINIMAL', '1')
    c = test_app.test_client()
    r = c.post('/api/auth/register', json={'name': 'x', 'email': 'x@example.com', 'pin': 'pass-word-1'},
               environ_base=LAN)
    assert r.status_code == 404
    with test_app.test_request_context('/', environ_base=LAN):
        assert app.main._signup_open() is False


# -- image URLs carry the URL base once --------------------------------------------

def test_home_image_urls_include_url_base_once(test_app, monkeypatch):
    from app import home_rails
    monkeypatch.setitem(test_app.config, 'URL_BASE', '/luma')
    with test_app.app_context():
        url = home_rails._img('/library/metadata/1/thumb', 300)
    assert url == '/luma/api/img/plex?url=%2Flibrary%2Fmetadata%2F1%2Fthumb&w=300'
    assert not re.search(r'/luma/luma/', url)


# -- Plex people photos: thumbnails through the user's Plex transcoder only --------

PEOPLE = 'https://metadata-static.plex.tv/b/people/b604d520903d1d1f445458008ab9d1f3.jpg'


