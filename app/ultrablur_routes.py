"""Detail-popup color blur: Plex's UltraBlurColors per title, and a palette from a TMDb backdrop.

GET /api/plex/ultrablur/<rating_key>   Plex's UltraBlurColors for a library title
GET /api/plex/ultrablur/resolve        the same by tmdb_id / imdb_id (outside clients use it: SmartHome)
GET /api/tmdb/colors/<tmdb_id>         a palette extracted from the TMDb backdrop (?type=tv for shows)

Moved out of app.main unchanged (Dec 15, 2026); app.main passes in the Plex service, the settings and its bounded
cache writer (init).
"""
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import requests
from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)
bp = Blueprint('ultrablur', __name__)

plex_service: Any = None
settings: Any = None
_cache_put: Callable[..., None] = lambda cache, key, value, limit=500: None  # noqa: E731 (set by init)


def init(*, plex, settings_manager, cache_put: Callable[..., None]) -> None:
    global plex_service, settings, _cache_put
    plex_service, settings, _cache_put = plex, settings_manager, cache_put


# ---------------------------------------------------------------------------
# UltraBlurColors — 6-hour memory cache
# ---------------------------------------------------------------------------
_ultrablur_cache: dict = {}          # ratingKey → {colors, ts}
_ultrablur_guid_cache: dict = {}     # "tmdb:123" / "imdb:tt123" → ratingKey
_ULTRABLUR_TTL = 6 * 3600           # 6 hours
_HEX6 = re.compile(r'^[0-9a-fA-F]{6}$')


def _corners_from(el) -> dict:
    """The four '#rrggbb' corners of a Plex <UltraBlurColors> element (None where Plex gave no valid one)."""
    out = {}
    for key in ('topLeft', 'topRight', 'bottomRight', 'bottomLeft'):
        raw = el.get(key, '') if el is not None else ''
        out[key] = f'#{raw}' if _HEX6.match(raw) else None
    return out


def _palette_from_corners(corner_hexes: dict) -> dict:
    """The palette answer (format, blobs, the four corners) for Plex's four corner colours.

    The web app draws Plex's own render of the corners (/api/plex/ultrablur/image); the blobs stay for outside
    clients of /api/plex/ultrablur/resolve (SmartHome)."""
    corner_positions = {
        'topLeft':     (0.1, 0.15),
        'topRight':    (0.9, 0.15),
        'bottomRight': (0.85, 0.85),
        'bottomLeft':  (0.15, 0.85),
    }
    blobs = []
    rgb_values = []
    for key, (bx, by) in corner_positions.items():
        hex_color = corner_hexes.get(key)
        if hex_color:
            r = int(hex_color[1:3], 16)
            g = int(hex_color[3:5], 16)
            b = int(hex_color[5:7], 16)
            rgb_values.append((r, g, b))
            blobs.append({
                'color': hex_color,
                'x': bx,
                'y': by,
                'weight': 0.11,
            })

    # Synthesize 5th center blob by averaging the corner colors
    if rgb_values:
        avg_r = sum(c[0] for c in rgb_values) // len(rgb_values)
        avg_g = sum(c[1] for c in rgb_values) // len(rgb_values)
        avg_b = sum(c[2] for c in rgb_values) // len(rgb_values)
        blobs.append({
            'color': '#{:02x}{:02x}{:02x}'.format(avg_r, avg_g, avg_b),
            'x': 0.5,
            'y': 0.55,
            'weight': 0.11,
        })

    return {
        'format': 'palette',
        'blobs': blobs,
        **corner_hexes,
    }


def _fetch_ultrablur_colors(rating_key: int) -> dict:
    """Fetch UltraBlurColors from Plex for a given ratingKey.

    Returns the palette answer (_palette_from_corners).
    """
    import time
    null_result = _make_null_palette_result()

    # Check cache — invalidate legacy entries missing 'format' key
    cached = _ultrablur_cache.get(rating_key)
    if cached and (time.time() - cached['ts']) < _ULTRABLUR_TTL:
        if cached['colors'].get('format') == 'palette':
            return cached['colors']
        # Legacy cached entry — fall through to re-fetch

    # Fetch via plex_service. Plex not answering is unknown, not "no colours": nothing is cached for it.
    root = plex_service._get(f'/library/metadata/{rating_key}')
    if root is None:
        return null_result

    ultrablur = root.find('.//UltraBlurColors')
    if ultrablur is None:
        _ultrablur_cache[rating_key] = {'colors': null_result, 'ts': time.time()}
        return null_result

    colors = _palette_from_corners(_corners_from(ultrablur))

    _ultrablur_cache[rating_key] = {'colors': colors, 'ts': time.time()}
    return colors


# Home's episode cards open their show, whose colours Plex's lists don't carry: the server reads them in the background,
# all in one batched Plex read (/library/metadata/<k1>,<k2>,...: about 100 ms for a Home's worth), so the next Home
# load has them on its cards (home_rails.with_colors). One worker; a key is asked for once at a time.
FILL_BATCH = 50
_fill_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ultrablur-fill')
_filling: set = set()


def _fresh(rating_key: int) -> bool:
    hit = _ultrablur_cache.get(rating_key)
    return bool(hit) and (time.time() - hit['ts']) < _ULTRABLUR_TTL


def fill_colors_later(rating_keys) -> None:
    """Read Plex's colours for these titles in the background, unless the server holds them or is reading them."""
    keys = [k for k in dict.fromkeys(int(k) for k in rating_keys if str(k).isdigit())
            if k not in _filling and not _fresh(k)][:FILL_BATCH]
    if not keys or not plex_service.is_configured:
        return
    _filling.update(keys)
    _fill_pool.submit(_fill_colors, keys)


def _fill_colors(keys: list) -> None:
    try:
        root = plex_service._get('/library/metadata/' + ','.join(str(k) for k in keys), timeout=20)
        if root is None:
            return                                           # Plex didn't answer: unknown, nothing stored
        for el in root:
            rk, ub = el.get('ratingKey', ''), el.find('UltraBlurColors')
            if rk.isdigit() and ub is not None:
                _cache_put(_ultrablur_cache, int(rk), {'colors': _palette_from_corners(_corners_from(ub)), 'ts': time.time()})
    except Exception:  # noqa: BLE001 - a background read; the cards just go without colours this time
        logger.exception('Background read of Plex colours failed')
    finally:
        _filling.difference_update(keys)


def _resolve_rating_key_by_guid(guid_type: str, guid_id: str):
    """Resolve a tmdb/imdb GUID to a Plex ratingKey by searching library sections."""
    import time
    cache_key = f'{guid_type}:{guid_id}'
    cached = _ultrablur_guid_cache.get(cache_key)
    if cached and (time.time() - cached['ts']) < _ULTRABLUR_TTL:
        return cached['rk']

    # Build the guid prefix Plex expects
    if guid_type == 'tmdb':
        plex_guid = f'tmdb://{guid_id}'
    elif guid_type == 'imdb':
        plex_guid = f'imdb://{guid_id}'
    else:
        return None

    # Search all movie library sections
    sections = plex_service.get_library_sections()
    for section in sections:
        if section.get('type') != 'movie':
            continue
        root = plex_service._get(
            f"/library/sections/{section['id']}/all",
            params={'type': 1, 'guid': plex_guid, 'includeGuids': 1},
        )
        if root is not None:
            video = root.find('.//Video')
            if video is not None:
                rk = int(video.get('ratingKey', 0))
                if rk:
                    _ultrablur_guid_cache[cache_key] = {'rk': rk, 'ts': time.time()}
                    return rk

    # Search all TV show library sections
    for section in sections:
        if section.get('type') != 'show':
            continue
        root = plex_service._get(
            f"/library/sections/{section['id']}/all",
            params={'type': 2, 'guid': plex_guid, 'includeGuids': 1},
        )
        if root is not None:
            directory = root.find('.//Directory')
            if directory is not None:
                rk = int(directory.get('ratingKey', 0))
                if rk:
                    _ultrablur_guid_cache[cache_key] = {'rk': rk, 'ts': time.time()}
                    return rk

    _ultrablur_guid_cache[cache_key] = {'rk': None, 'ts': time.time()}
    return None


@bp.route('/api/plex/ultrablur/<int:rating_key>')
def get_plex_ultrablur(rating_key):
    """Get UltraBlurColors from Plex API for gradient backgrounds.

    Returns palette format with blobs array plus legacy corner fields.
    """
    try:
        colors = _fetch_ultrablur_colors(rating_key)
        return jsonify(colors)
    except Exception as e:
        logger.error(f"Error fetching UltraBlurColors: {e}")
        return jsonify(_make_null_palette_result())


@bp.route('/api/plex/ultrablur/resolve')
def resolve_plex_ultrablur():
    """Resolve tmdb_id or imdb_id to ratingKey, then return UltraBlurColors.

    Returns palette format with blobs array plus legacy corner fields.
    """
    try:
        tmdb_id = request.args.get('tmdb_id')
        imdb_id = request.args.get('imdb_id')

        rating_key = None
        if tmdb_id:
            rating_key = _resolve_rating_key_by_guid('tmdb', tmdb_id)
        elif imdb_id:
            rating_key = _resolve_rating_key_by_guid('imdb', imdb_id)

        if not rating_key:
            return jsonify(_make_null_palette_result())

        colors = _fetch_ultrablur_colors(rating_key)
        return jsonify(colors)
    except Exception as e:
        logger.error(f"Error resolving UltraBlurColors: {e}")
        return jsonify(_make_null_palette_result())

_tmdb_colors_cache: dict = {}   # tmdb_id → {colors, ts}
_TMDB_COLORS_TTL = 24 * 3600   # 24 hours


def _make_null_palette_result() -> dict:
    """Return a null result in the new palette format."""
    return {
        'format': 'palette',
        'blobs': [],
        'topLeft': None,
        'topRight': None,
        'bottomRight': None,
        'bottomLeft': None,
    }


TMDB_COLORS_IMAGE = 'https://image.tmdb.org/t/p/w780'


def tmdb_colors_cached(media_type: str, tmdb_id) -> dict | None:
    """The colours /api/tmdb/colors already holds for a title (memory only, never a request), or None."""
    hit = _tmdb_colors_cache.get(f"{media_type}:{tmdb_id}")
    if hit and (time.time() - hit['ts']) < _TMDB_COLORS_TTL and hit['colors'].get('topLeft'):
        return hit['colors']
    return None


def tmdb_colors(media_type: str, tmdb_id) -> dict:
    """Plex's palette for a title's TMDb backdrop (Plex's /services/ultrablur/colors on the image), held 24 h: the
    palette answer (_palette_from_corners), or the null palette. Only a real "no image" is held as none; a TMDb or Plex
    failure is not held (unknown, not "none")."""
    null_result = _make_null_palette_result()
    cache_key = f"{media_type}:{tmdb_id}"
    cached = _tmdb_colors_cache.get(cache_key)
    if cached and (time.time() - cached['ts']) < _TMDB_COLORS_TTL:
        return cached['colors']
    tmdb_api_key = settings.get('apis.tmdb.api_key', '')
    if not tmdb_api_key:
        return null_result
    resp = requests.get(f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}",
                        params={'api_key': tmdb_api_key}, timeout=10)
    if resp.status_code != 200:
        return null_result
    data = resp.json()
    image_path = data.get('backdrop_path') or data.get('poster_path')
    if not image_path:
        _cache_put(_tmdb_colors_cache, cache_key, {'colors': null_result, 'ts': time.time()})
        return null_result
    root = plex_service._get('/services/ultrablur/colors', params={'url': TMDB_COLORS_IMAGE + image_path}, timeout=15)
    el = root.find('.//UltraBlurColors') if root is not None else None
    if el is None:
        return null_result
    colors = _palette_from_corners(_corners_from(el))
    _cache_put(_tmdb_colors_cache, cache_key, {'colors': colors, 'ts': time.time()})
    return colors


@bp.route('/api/tmdb/colors/<tmdb_id>')
def get_tmdb_colors(tmdb_id):
    """Plex's UltraBlurColors for a title's TMDb backdrop, for titles outside the Plex library: the same colours, and
    the same render, as a library title (tmdb_colors)."""
    try:
        return jsonify(tmdb_colors('tv' if request.args.get('type') == 'tv' else 'movie', tmdb_id))
    except Exception as e:
        logger.error(f"Error getting Plex colours for TMDb {tmdb_id}: {e}")
        return jsonify(_make_null_palette_result())


# Home's cards for titles outside the library (What you're missing, the watchlist) open on their TMDb backdrop's
# colours. Dec 16 (the owner's screen recording): a card the phone had not warmed opened on the plain dark sheet for
# most of a second, the blur arriving with the content, while a card whose colours the server held opened on its blur
# from the first frame. The server reads the missing ones in the background (the same one worker, one title at a time),
# so the next Home load carries them (home_rails.with_colors).
_tmdb_filling: set = set()


def fill_tmdb_colors_later(titles) -> None:
    """Read Plex's colours for these (media type, TMDb id) titles in the background, unless held or being read."""
    todo = [t for t in dict.fromkeys(titles) if t not in _tmdb_filling and tmdb_colors_cached(*t) is None
            and f"{t[0]}:{t[1]}" not in _tmdb_colors_cache][:FILL_BATCH]
    if not todo or not plex_service.is_configured or not settings.get('apis.tmdb.api_key', ''):
        return
    _tmdb_filling.update(todo)
    _fill_pool.submit(_fill_tmdb_colors, todo)


def _fill_tmdb_colors(titles: list) -> None:
    try:
        for media_type, tmdb_id in titles:
            try:
                tmdb_colors(media_type, tmdb_id)
            except Exception:  # noqa: BLE001 - a background read; that card just goes without colours this time
                logger.exception('Background read of TMDb colours failed for %s %s', media_type, tmdb_id)
    finally:
        _tmdb_filling.difference_update(titles)


# ---------------------------------------------------------------------------
# Plex's own render of the blur, for the popup's background
# ---------------------------------------------------------------------------
# Plex draws its corners non-linearly (the bottom corners overshoot, neighbours shift each other's hue), so the app
# shows Plex's render instead of drawing its own. Measured Dec 15, 2026: a 48x104 render enlarged to a phone screen
# is within 0.4 levels (of 255) of the full-size render on average, 5 at most; it is about 4 KB. Grain is added in
# the app (Plex's noise=1 adds +-6 levels, too fine to survive the enlargement).
BLUR_W, BLUR_H = 48, 104
_BLUR_CACHE_HEADERS = {'Cache-Control': 'public, max-age=31536000, immutable'}
_NO_STORE = {'Cache-Control': 'no-store'}


def _blur_dir():
    from app import paths
    d = paths.cache_dir() / 'ultrablur'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _blur_path(corners: list):
    return _blur_dir() / ('-'.join(c.lower() for c in corners) + '.png')


def blur_stored(corners: list) -> bool:
    return _blur_path(corners).is_file()


class BlurUnavailable(Exception):
    """Plex could not render the blur: `status` and `text` are the route's answer."""
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status, self.text = status, text


def blur_png(corners: list) -> bytes:
    """Plex's render of four rrggbb corners, from the disk copy or rendered by Plex and stored. Raises BlurUnavailable."""
    path = _blur_path(corners)
    if path.is_file():
        return path.read_bytes()
    if not plex_service.is_configured:
        raise BlurUnavailable(503, 'Plex not configured')
    try:
        resp = plex_service._session.get(
            f'{plex_service.plex_url}/services/ultrablur/image',
            params={'topLeft': corners[0], 'topRight': corners[1], 'bottomRight': corners[2], 'bottomLeft': corners[3],
                    'width': BLUR_W, 'height': BLUR_H, 'noise': 0},
            timeout=10)
    except requests.RequestException as e:
        logger.warning('Plex blur render failed: %s', e)
        raise BlurUnavailable(502, 'Plex unreachable') from e
    body = resp.content
    if resp.status_code != 200 or not body.startswith(b'\x89PNG') or len(body) > 200_000:
        logger.warning('Plex blur render refused: HTTP %s, %d bytes', resp.status_code, len(body))
        raise BlurUnavailable(502, 'Plex render failed')
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(body)
    tmp.replace(path)
    return body


def corners_of(el) -> list:
    """The four rrggbb corners (no '#') of a Plex list element's <UltraBlurColors>, or [] when it has none."""
    ub = el.find('UltraBlurColors') if el is not None else None
    if ub is None:
        return []
    out = [ub.get(k, '') for k in ('topLeft', 'topRight', 'bottomRight', 'bottomLeft')]
    return out if all(_HEX6.match(c) for c in out) else []


def remember_colors(rating_key: int, el) -> None:
    """Fills the colours cache for a title from a Plex list element that carries them (no Plex read)."""
    import time
    ub = el.find('UltraBlurColors') if el is not None else None
    if ub is not None:
        _cache_put(_ultrablur_cache, int(rating_key), {'colors': _palette_from_corners(_corners_from(ub)), 'ts': time.time()})


@bp.route('/api/plex/ultrablur/image')
def get_plex_ultrablur_image():
    """Plex's render of four corner colours (?topLeft=rrggbb&topRight=&bottomRight=&bottomLeft=), PNG, kept on disk."""
    from flask import Response
    corners = [request.args.get(k, '') for k in ('topLeft', 'topRight', 'bottomRight', 'bottomLeft')]
    if not all(_HEX6.match(c) for c in corners):
        return Response('Four rrggbb colours required', status=400, mimetype='text/plain', headers=_NO_STORE)
    try:
        body = blur_png(corners)
    except BlurUnavailable as e:
        return Response(e.text, status=e.status, mimetype='text/plain', headers=_NO_STORE)
    return Response(body, mimetype='image/png', headers=_BLUR_CACHE_HEADERS)
