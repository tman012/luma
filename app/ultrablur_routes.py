"""Detail-popup color blur: Plex's UltraBlurColors per title, and a palette from a TMDb backdrop.

GET /api/plex/ultrablur/<rating_key>   Plex's UltraBlurColors for a library title
GET /api/plex/ultrablur/resolve        the same by tmdb_id / imdb_id (outside clients use it: SmartHome)
GET /api/tmdb/colors/<tmdb_id>         a palette extracted from the TMDb backdrop (?type=tv for shows)

Moved out of app.main unchanged (Dec 15, 2026); app.main passes in the Plex service, the settings and its bounded
cache writer (init).
"""
import io
import logging
import re
import time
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


def _fetch_ultrablur_colors(rating_key: int) -> dict:
    """Fetch UltraBlurColors from Plex for a given ratingKey.

    Returns palette-format dict with blobs array and legacy corner fields.
    The 4 Plex corners are mapped to spatial positions, and a 5th center
    blob is synthesized by averaging the 4 corner colors.
    """
    import time
    null_result = _make_null_palette_result()

    # Check cache — invalidate legacy entries missing 'format' key
    cached = _ultrablur_cache.get(rating_key)
    if cached and (time.time() - cached['ts']) < _ULTRABLUR_TTL:
        if cached['colors'].get('format') == 'palette':
            return cached['colors']
        # Legacy cached entry — fall through to re-fetch

    # Fetch via plex_service
    root = plex_service._get(f'/library/metadata/{rating_key}')
    if root is None:
        _ultrablur_cache[rating_key] = {'colors': null_result, 'ts': time.time()}
        return null_result

    ultrablur = root.find('.//UltraBlurColors')
    if ultrablur is None:
        _ultrablur_cache[rating_key] = {'colors': null_result, 'ts': time.time()}
        return null_result

    # Parse the 4 corner hex values
    corner_hexes = {}
    for key in ('topLeft', 'topRight', 'bottomRight', 'bottomLeft'):
        raw = ultrablur.get(key, '')
        if _HEX6.match(raw):
            corner_hexes[key] = f'#{raw}'
        else:
            corner_hexes[key] = None

    # Build blobs from the 4 corners with spatial positions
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

    colors = {
        'format': 'palette',
        'blobs': blobs,
        **corner_hexes,
    }

    _ultrablur_cache[rating_key] = {'colors': colors, 'ts': time.time()}
    return colors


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


def _extract_colors_from_image(image_bytes: bytes) -> dict:  # noqa: C901
    """Extract dominant palette colors from image bytes using Pillow.

    Uses median-cut quantization with hue-diversity selection: quantize to
    many colors, group by hue family, then pick the most dominant color from
    each distinct hue group.  This ensures vivid greens, blues, and warm
    tones all get representation instead of 5 shades of the same hue.

    Returns dict with:
      - format: "palette"
      - blobs: list of {color, x, y, weight} dicts (up to 5)
      - topLeft/topRight/bottomRight/bottomLeft: legacy hex strings mapped
        from the blob closest to each corner
    """
    import colorsys
    from collections import Counter
    from PIL import Image
    null_result = _make_null_palette_result()
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert('RGB')
        quant_img = img.resize((120, 80), Image.LANCZOS)

        # --- Step 1: quantize to 24 colors for fine-grained hue coverage ---
        quantized = quant_img.quantize(colors=24, method=Image.Quantize.MEDIANCUT)
        palette_data = quantized.getpalette()
        if not palette_data:
            return null_result

        quant_pixels = list(quantized.getdata())
        counts = Counter(quant_pixels)
        qw, qh = 120, 80
        total_pixels = qw * qh

        # Build color records with HSV info
        colors = []
        for idx, cnt in counts.most_common(24):
            r = palette_data[idx * 3]
            g = palette_data[idx * 3 + 1]
            b = palette_data[idx * 3 + 2]
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            colors.append({
                'rgb': (r, g, b),
                'count': cnt,
                'idx': idx,
                'hue': h,        # 0..1
                'sat': s,        # 0..1
                'val': v,        # 0..1
                'pct': cnt / total_pixels,
            })

        # --- Step 2: group by hue family ---
        # 6 hue buckets: red, yellow, green, cyan, blue, magenta
        # Plus a neutral bucket for low-saturation colors (grays/browns)
        def hue_bucket(c):
            if c['sat'] < 0.15 or c['val'] < 0.10:
                return 'neutral'
            h = c['hue']
            if h < 0.05 or h >= 0.92:
                return 'red'
            elif h < 0.12:
                return 'orange'
            elif h < 0.19:
                return 'yellow'
            elif h < 0.44:
                return 'green'
            elif h < 0.56:
                return 'cyan'
            elif h < 0.73:
                return 'blue'
            elif h < 0.84:
                return 'purple'
            else:
                return 'magenta'

        buckets: dict = {}
        for c in colors:
            b = hue_bucket(c)
            if b not in buckets:
                buckets[b] = []
            buckets[b].append(c)

        # Within each bucket, pick the best representative:
        # score by pixel count boosted by saturation and brightness
        for bucket_colors in buckets.values():
            for c in bucket_colors:
                c['score'] = c['count'] * (1.0 + c['sat'] * 1.5) * (0.5 + c['val'] * 0.5)

        # --- Step 3: pick 5 colors with hue diversity ---
        # Sort buckets by total pixel coverage (biggest families first)
        bucket_list = []
        for name, bucket_colors in buckets.items():
            total = sum(c['count'] for c in bucket_colors)
            # Best candidate from this bucket (highest score)
            best = max(bucket_colors, key=lambda c: c['score'])
            bucket_list.append({
                'name': name,
                'total': total,
                'best': best,
                'colors': sorted(bucket_colors, key=lambda c: c['score'], reverse=True),
            })
        bucket_list.sort(key=lambda b: b['total'], reverse=True)

        # Pick one color per hue bucket (up to 5), largest buckets first
        picked = []
        for bucket in bucket_list:
            if len(picked) >= 5:
                break
            picked.append(bucket['best'])

        # If < 5, fill with second-best from largest buckets
        if len(picked) < 5:
            for bucket in bucket_list:
                if len(picked) >= 5:
                    break
                for c in bucket['colors']:
                    if c not in picked:
                        # Ensure it's visually distinct from already-picked
                        too_close = False
                        for existing in picked:
                            dist = sum((a - b) ** 2 for a, b in zip(c['rgb'], existing['rgb'])) ** 0.5
                            if dist < 40:
                                too_close = True
                                break
                        if not too_close:
                            picked.append(c)
                            break

        # --- Step 4: spatial position — find where each color lives ---
        weight = round(1.0 / max(len(picked), 1), 2)
        blobs = []
        for p in picked:
            cx_sum, cy_sum, match_count = 0.0, 0.0, 0
            for py_i in range(qh):
                for px_i in range(qw):
                    if quant_pixels[py_i * qw + px_i] == p['idx']:
                        cx_sum += px_i
                        cy_sum += py_i
                        match_count += 1
            if match_count > 0:
                bx = round((cx_sum / match_count) / qw, 2)
                by = round((cy_sum / match_count) / qh, 2)
            else:
                bx, by = 0.5, 0.5

            blobs.append({
                'color': '#{:02x}{:02x}{:02x}'.format(*p['rgb']),
                'x': bx,
                'y': by,
                'weight': weight,
            })

        legacy = _map_blobs_to_corners(blobs)
        return {
            'format': 'palette',
            'blobs': blobs,
            **legacy,
        }
    except Exception as e:
        logger.error(f"Color extraction error: {e}")
        return null_result


def _map_blobs_to_corners(blobs: list) -> dict:
    """Map blobs to legacy corner fields by finding closest blob to each corner."""
    corner_positions = {
        'topLeft': (0.0, 0.0),
        'topRight': (1.0, 0.0),
        'bottomRight': (1.0, 1.0),
        'bottomLeft': (0.0, 1.0),
    }
    result = {}
    for corner, (cx, cy) in corner_positions.items():
        best = None
        best_dist = float('inf')
        for blob in blobs:
            d = ((blob['x'] - cx) ** 2 + (blob['y'] - cy) ** 2) ** 0.5
            if d < best_dist:
                best_dist = d
                best = blob
        result[corner] = best['color'] if best else None
    return result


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


@bp.route('/api/tmdb/colors/<tmdb_id>')
def get_tmdb_colors(tmdb_id):
    """Extract dominant palette colors from a TMDb backdrop image.

    Returns palette format with blobs array plus legacy corner fields:
    {format, blobs: [{color, x, y, weight}], topLeft, topRight, bottomRight, bottomLeft}
    """
    null_result = _make_null_palette_result()
    try:
        media_type = request.args.get('type', 'movie')
        cache_key = f"{media_type}:{tmdb_id}"

        # Check cache — invalidate legacy entries missing 'format' key
        cached = _tmdb_colors_cache.get(cache_key)
        if cached and (time.time() - cached['ts']) < _TMDB_COLORS_TTL:
            if cached['colors'].get('format') == 'palette':
                return jsonify(cached['colors'])
            # Legacy cached entry — fall through to re-extract

        tmdb_api_key = settings.get('apis.tmdb.api_key', '')
        if not tmdb_api_key:
            return jsonify(null_result)

        # Fetch movie/TV details for backdrop_path
        url = f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}"
        resp = requests.get(url, params={'api_key': tmdb_api_key}, timeout=10)
        if resp.status_code != 200:
            return jsonify(null_result)

        data = resp.json()
        image_path = data.get('backdrop_path') or data.get('poster_path')
        if not image_path:
            _cache_put(_tmdb_colors_cache, cache_key, {'colors': null_result, 'ts': time.time()})
            return jsonify(null_result)

        # Fetch the image (w300 is plenty for color sampling — much faster to download)
        img_resp = requests.get(
            f"https://image.tmdb.org/t/p/w300{image_path}",
            timeout=10,
        )
        if img_resp.status_code != 200:
            return jsonify(null_result)

        colors = _extract_colors_from_image(img_resp.content)
        _cache_put(_tmdb_colors_cache, cache_key, {'colors': colors, 'ts': time.time()})
        return jsonify(colors)

    except Exception as e:
        logger.error(f"Error extracting TMDb colors: {e}")
        return jsonify(null_result)
