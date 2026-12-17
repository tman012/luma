"""Image proxies: Plex library art and people photos (/api/img/plex), TMDb and TheTVDB art (/api/img/tmdb).

Moved out of app.main unchanged (Dec 17, 2026); app.main passes in its per-request Plex resolver and the settings
(init). The browser never sees the Plex token or talks to TMDb itself.
"""
import logging
import re
import threading
from typing import Any, Callable

import requests
from flask import Blueprint, Response, request

from app import art_cache

logger = logging.getLogger(__name__)
bp = Blueprint('image_proxy', __name__)

settings: Any = None
_plex_for_request: Callable[[], Any] = lambda: None  # noqa: E731 (set by init)


def init(*, plex_for_request: Callable[[], Any], settings_manager) -> None:
    global _plex_for_request, settings
    _plex_for_request, settings = plex_for_request, settings_manager


_PLEX_IMG_PATH = re.compile(
    r'/library/(?:metadata|collections)/[0-9]+/(?:thumb|art|clearLogo|banner|composite|poster)(?:/[0-9]+)?'
    r'|/library/sections/[0-9]+/composite/[0-9]+',
    re.ASCII)
_PLEX_NO_STORE = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'}
# A served image may be kept by this browser for a day (never by a shared
# cache), so the kiosk and the detail popup don't re-download every poster,
# backdrop and logo. Vary: Cookie so a browser never hands one account's copy
# to another. Errors and refusals stay no-store.
_PLEX_IMG_CACHE = {'Cache-Control': 'private, max-age=86400', 'X-Content-Type-Options': 'nosniff', 'Vary': 'Cookie'}
# A path with Plex's update stamp never changes (a new image gets a new stamp): the browser keeps it for a year.
_PLEX_IMG_CACHE_VERSIONED = {**_PLEX_IMG_CACHE, 'Cache-Control': 'private, max-age=31536000, immutable'}
_PLEX_VERSIONED = re.compile(r'/(?:thumb|art|clearLogo|banner|poster|composite)/[0-9]+$')
_PLEX_IMG_TYPES = frozenset({'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/avif'})
_PLEX_IMG_MAX_BYTES = 20 * 1024 * 1024


def _plex_image_path(raw: str):
    """The Plex library image path to fetch, or None. Anything with '..', a
    backslash or a leftover percent sign (encoded or double-encoded) is refused.
    A photo-transcode URL is accepted only when its inner url is itself a
    library image path."""
    from urllib.parse import parse_qs, urlsplit
    raw = raw or ''
    if raw.startswith('/photo/:/transcode?'):
        inner = parse_qs(urlsplit(raw).query).get('url', [''])
        if len(inner) != 1:
            return None
        raw = inner[0]
    if '..' in raw or '\\' in raw or '%' in raw:
        return None
    return raw if _PLEX_IMG_PATH.fullmatch(raw) else None


# Plex's own people photos: full-size originals (~0.3-0.5 MB each). Only this
# exact host and shape is accepted, and only as a small transcode through the
# user's Plex server (the token goes to that server only, never to plex.tv).
_PLEX_PEOPLE_URL = re.compile(r'https://metadata-static\.plex\.tv/[0-9a-f]/people/[0-9a-f]{32}\.(?:jpe?g|png)', re.I)
PEOPLE_THUMB_MAX = 400


@bp.route('/api/img/plex')
def img_plex_proxy():
    """Secure proxy for Plex images. Never exposes PLEX_TOKEN to the browser.

    Usage: /api/img/plex?url=/library/metadata/12345/thumb/1234567890

    Optional w/h params request a resized copy via Plex's photo transcoder.
    Plex serves full-resolution originals (~1MB per poster) otherwise, which
    is wasteful for small thumbnails/grid cards — transcoded copies are ~15KB.
    """
    plex_path = request.args.get('url', '')

    if not plex_path:
        return Response('Missing url parameter', status=400, mimetype='text/plain', headers=_PLEX_NO_STORE)

    people = bool(_PLEX_PEOPLE_URL.fullmatch(plex_path.strip()))
    if people:
        plex_path = plex_path.strip()
    else:
        # Security: only Plex's own library image paths, never an outside URL.
        plex_path = _plex_image_path(plex_path)
        if not plex_path:
            return Response('Not a Plex image path', status=400, mimetype='text/plain', headers=_PLEX_NO_STORE)

    # Optional resize via Plex photo transcoder (clamped to sane bounds)
    def _clamp_dim(raw):
        try:
            v = int(raw)
        except (TypeError, ValueError):
            return None
        # 2560: the desktop sheet's art at DPR >= 2 (2560x1440, v341s); one side alone still fits a 2000 box.
        return max(16, min(v, 2560)) if v > 0 else None

    req_w = _clamp_dim(request.args.get('w'))
    req_h = _clamp_dim(request.args.get('h'))
    if people:
        # People photos only ever as a thumbnail, never the original.
        if not (req_w or req_h):
            return 'Size required', 400
        req_w = min(req_w, PEOPLE_THUMB_MAX) if req_w else None
        req_h = min(req_h, PEOPLE_THUMB_MAX) if req_h else None

    # Try user's Plex first, fall back to global
    _user_plex = _plex_for_request()
    plex_url = _user_plex.plex_url if _user_plex else settings.get('plex.url')
    plex_token = _user_plex.plex_token if _user_plex else settings.get('plex.token')

    if not plex_url or not plex_token:
        return Response('Plex not configured', status=503, mimetype='text/plain', headers=_PLEX_NO_STORE)

    versioned = people or bool(_PLEX_VERSIONED.search(plex_path))
    try:
        with art_cache.store().foreground():
            (status, ctype, body), _src = plex_image(plex_url, plex_token, plex_path, req_w, req_h, people)
    except _Refused as r:
        return Response(r.message, status=r.status, mimetype='text/plain', headers=_PLEX_NO_STORE)
    except requests.RequestException as e:
        logger.error(f"Plex image proxy error: {e}")
        return Response('Error fetching image', status=502, mimetype='text/plain', headers=_PLEX_NO_STORE)
    return Response(body, content_type=ctype, headers=_PLEX_IMG_CACHE_VERSIONED if versioned else _PLEX_IMG_CACHE)


def plex_image(plex_url: str, plex_token: str, plex_path: str, w=None, h=None, people: bool = False):
    """((status, content type, body), source) for one Plex image at one size: from the disk cache, else from Plex and
    stored. The proxy and the background warmer (app/art_warm.py) both use it, so they share one entry per image.
    One entry per Plex server, image and size (never per token: the same server's image is the same bytes). A path that
    ends in Plex's update stamp (/thumb/1797393463) names one version for good; a bare one (/thumb) can change, so it
    is fetched again after a day. Raises _Refused or requests.RequestException (unless a stored copy can answer)."""
    versioned = people or bool(_PLEX_VERSIONED.search(plex_path))
    return art_cache.store().fetch(
        f"plex|{plex_url.rstrip('/')}|{plex_path}|{w or 0}x{h or 0}",
        lambda: _plex_fetch(plex_url, plex_token, plex_path, w, h, people),
        library=not people, ttl_s=None if versioned else 86400)


class _Refused(Exception):
    """An upstream answer Luma will not pass on (status and text for the client); never stored."""
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _plex_fetch(plex_url: str, plex_token: str, plex_path: str, req_w, req_h, people: bool):
    """(200, content type, body) of one Plex image, or raises _Refused / requests.RequestException."""
    original_url = f"{plex_url}{plex_path}"
    if req_w or req_h:
        # Plex's photo transcoder needs both width and height. With only
        # one given, fit inside a box twice as long the other way
        # (minSize=0), so the requested side is the one that limits.
        from urllib.parse import quote
        fit = 0 if not (req_w and req_h) else 1
        w = req_w or min(2000, req_h * 2)
        h = req_h or min(2000, req_w * 2)
        full_url = (f"{plex_url}/photo/:/transcode?minSize={fit}&upscale=0"
                    f"&width={w}&height={h}&url={quote(plex_path, safe='')}")
    else:
        full_url = original_url
    resp = requests.get(
        full_url,
        headers={'X-Plex-Token': plex_token},
        timeout=15,
        stream=True,
        # Never follow a redirect: it would carry the Plex token to another host.
        allow_redirects=False,
    )
    if resp.status_code != 200 and full_url != original_url and not people:
        # Transcoder refused: serve the original rather than no image.
        resp.close()
        resp = requests.get(original_url, headers={'X-Plex-Token': plex_token}, timeout=15, stream=True,
                            allow_redirects=False)
    try:
        if 300 <= resp.status_code < 400:
            raise _Refused(502, 'Redirect refused')
        if resp.status_code != 200:
            # Never cached: the reply can depend on who is signed in.
            raise _Refused(404, 'Image not found')
        # Only ever answer with an image; anything else from upstream is refused.
        ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype not in _PLEX_IMG_TYPES:
            raise _Refused(502, 'Not an image')
        try:
            if int(resp.headers.get('Content-Length') or 0) > _PLEX_IMG_MAX_BYTES:
                raise _Refused(502, 'Image too large')
        except ValueError:
            pass
        body = bytearray()
        for chunk in resp.iter_content(chunk_size=65536):
            body += chunk
            if len(body) > _PLEX_IMG_MAX_BYTES:
                raise _Refused(502, 'Image too large')
        return 200, ctype, bytes(body)
    finally:
        resp.close()

_TVDB_ART = 'https://artworks.thetvdb.com'
IMG_PROXY_MAX_BYTES = 10 * 1024 * 1024          # one image through /api/img/tmdb, at most


class _ImgTooLarge(Exception):
    pass


# cw-logo: one pooled keep-alive session for upstream images (a new Session per image paid a TLS handshake on every
# first fetch). Repeats are served from the disk cache (app/art_cache.py), which replaced the 24 MB memory LRU of
# small TMDb images (it never held a backdrop: anything over 256 KB was fetched from TMDb on every request).
_IMG_SESSION_LOCAL = threading.local()


def _img_session() -> requests.Session:
    """This thread's pooled session (rebuilt if requests.Session itself was replaced, e.g. by a test double)."""
    held = getattr(_IMG_SESSION_LOCAL, 'held', None)
    if held is None or held[0] is not requests.Session:
        sess = requests.Session()
        sess.trust_env = False
        held = (requests.Session, sess)
        _IMG_SESSION_LOCAL.held = held
    return held[1]


def _img_fetch(url: str):
    """(status, content type, body) for one upstream image: no proxy env, no redirects, streamed and
    capped at IMG_PROXY_MAX_BYTES (a bigger Content-Length is refused before reading; a body that runs
    past the cap is cut off). Raises _ImgTooLarge or requests.RequestException."""
    sess = _img_session()
    if sess is not None:
        resp = sess.get(url, timeout=15, allow_redirects=False, stream=True)
        try:
            ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if resp.status_code != 200 or not ctype.startswith('image/'):
                return resp.status_code, ctype, b''
            try:
                if int(resp.headers.get('Content-Length') or 0) > IMG_PROXY_MAX_BYTES:
                    raise _ImgTooLarge()
            except ValueError:
                pass
            buf, n = [], 0
            for chunk in resp.iter_content(chunk_size=65536):
                n += len(chunk)
                if n > IMG_PROXY_MAX_BYTES:
                    raise _ImgTooLarge()
                buf.append(chunk)
            return 200, ctype, b''.join(buf)
        finally:
            resp.close()


# TMDb file paths name one image for good (a new image is a new path): the browser keeps it a year. TheTVDB keeps a week.
_TMDB_IMG_CACHE = {'Cache-Control': 'public, max-age=31536000, immutable'}
_TVDB_IMG_CACHE = {'Cache-Control': 'public, max-age=604800'}


def _upstream(url: str):
    """_img_fetch with an oversized image as a refusal the cache never stores."""
    try:
        return _img_fetch(url)
    except _ImgTooLarge:
        raise _Refused(502, 'Image too large') from None


def cached_image(url: str):
    """((status, content type, body), source) for one TMDb / TheTVDB image URL: from the disk cache, else fetched and
    stored. Raises _Refused or requests.RequestException (unless a stored copy can answer). The logo warm-up uses it."""
    return art_cache.store().fetch(url, lambda: _upstream(url))


def _img_response(url: str, label: str):
    try:
        with art_cache.store().foreground():
            (status, ctype, body), _src = cached_image(url)
    except _Refused as r:
        logger.warning('%s image proxy: upstream image over %d bytes refused', label, IMG_PROXY_MAX_BYTES)
        return r.message, r.status
    except requests.RequestException as e:
        logger.error('%s image proxy error: %s', label, type(e).__name__)
        return 'Error fetching image', 502
    if status != 200 or not body:
        return 'Image not found', 404
    return Response(body, content_type=ctype, headers=_TMDB_IMG_CACHE if label == 'TMDb' else _TVDB_IMG_CACHE)


def _img_tvdb(path: str):
    """One TheTVDB artwork image through the proxy: the host is fixed, the
    path is a plain image path (no '..', '//', query or odd characters), a
    redirect is not followed and only an image answer is passed on."""
    if ('..' in path or '//' in path or len(path) > 300
            or not re.fullmatch(r'/[A-Za-z0-9/_\-.]+', path)):
        return 'Invalid path', 400
    return _img_response(_TVDB_ART + path, 'TheTVDB')


@bp.route('/api/img/tmdb')
def img_tmdb_proxy():
    """Proxy for TMDb images. Caches aggressively since TMDb images rarely change.

    Usage: /api/img/tmdb?path=/xYz123.jpg&size=w500
    TheTVDB episode images (TV Calendar): /api/img/tmdb?host=tvdb&path=/banners/....jpg
    (artworks.thetvdb.com only, same path rules; no redirects, images only).
    """
    tmdb_path = request.args.get('path', '')
    size = request.args.get('size', 'w500')

    if not tmdb_path:
        return 'Missing path parameter', 400

    # Security: only allow image-like paths
    if not tmdb_path.startswith('/') or not any(tmdb_path.lower().endswith(ext) for ext in ('.jpg', '.jpeg', '.png', '.webp')):
        return 'Invalid path', 400

    if request.args.get('host') == 'tvdb':
        return _img_tvdb(tmdb_path)

    # Validate size parameter
    # w45/w300: TMDb's logo sizes (phones ask for logos at w300; it fell back to w500 before, a bigger first fetch).
    valid_sizes = {'w45', 'w92', 'w154', 'w185', 'w300', 'w342', 'w500', 'w780', 'w1280', 'original'}
    if size not in valid_sizes:
        size = 'w500'

    if '..' in tmdb_path or '//' in tmdb_path or len(tmdb_path) > 300:
        return 'Invalid path', 400
    return _img_response(f"https://image.tmdb.org/t/p/{size}{tmdb_path}", 'TMDb')
