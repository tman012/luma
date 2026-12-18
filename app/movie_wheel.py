"""Popcorn Movie Wheel: library-driven cinema roulette for mobile Home.

Adapted from SmartHome's Movie Night wheel (no Christmas default):
  GET /api/movie-wheel/libraries  -> Plex movie libraries (enabled Home libs first)
  GET /api/movie-wheel/options    -> genres & decades for the selected movie library
  GET /api/movie-wheel/actors     -> searchable actors for the selected library
  GET /api/movie-wheel/deal       -> random matching movies (4..16, default 12) for the wheel
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
import unicodedata
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

from flask import Blueprint, jsonify, request

from app import home_rails

logger = logging.getLogger(__name__)
bp = Blueprint('movie_wheel', __name__)

_cfg: Dict[str, Any] = {}
_lock = threading.Lock()
_rng = secrets.SystemRandom()

_POOL_TTL = 15 * 60
_ACTOR_TTL = 60 * 60
_ACTOR_MOVIES_TTL = 15 * 60

_pool_cache: Dict[str, tuple[float, List[Dict[str, Any]]]] = {}
_actor_cache: Dict[str, tuple[float, List[Dict[str, Any]]]] = {}
_actor_movies_cache: Dict[tuple[str, str], tuple[float, set[str]]] = {}

KIDS_RATINGS = frozenset({
    'G', 'PG', 'TV-Y', 'TV-Y7', 'TV-Y7-FV', 'TV-G', 'TV-PG', 'Approved', 'Passed',
})
TEENS_RATINGS = KIDS_RATINGS | frozenset({'PG-13', 'TV-14'})
_PEOPLE_URL_RE = re.compile(
    r'https://metadata-static\.plex\.tv/[0-9a-f]/people/[0-9a-f]{32}\.(?:jpe?g|png)',
    re.IGNORECASE,
)


def init(*, get_plex: Callable[[], Any], get_current_user: Callable[[], Optional[dict]]) -> None:
    _cfg.update(get_plex=get_plex, get_current_user=get_current_user)


def clear_cache() -> None:
    with _lock:
        _pool_cache.clear()
        _actor_cache.clear()
        _actor_movies_cache.clear()


def _fold(s: str) -> str:
    nfd = unicodedata.normalize('NFD', str(s or ''))
    return ''.join(ch for ch in nfd if unicodedata.category(ch) != 'Mn').lower()


def _need_user():
    fn = _cfg.get('get_current_user')
    user = fn() if fn else None
    if not user:
        return None, (jsonify({'error': 'Authentication required', 'sign_in': True}), 401)
    return user, None


def _plex():
    fn = _cfg.get('get_plex')
    plex = fn() if fn else None
    if plex is None or not getattr(plex, 'is_configured', False):
        return None
    return plex


def _movie_libraries(plex) -> Optional[List[Dict[str, Any]]]:
    raw = home_rails._browse_sections(plex)
    if raw is None:
        return None
    return [{'id': str(s['id']), 'title': s['title']} for s in raw if s.get('type') == 'movie']


def _people_img(raw_thumb: str) -> str:
    url = str(raw_thumb or '').strip()
    if not _PEOPLE_URL_RE.fullmatch(url):
        return ''
    from flask import current_app
    base = (current_app.config.get('URL_BASE') or '').rstrip('/')
    return f'{base}/api/img/plex?url={quote(url, safe="")}&w=150'


def _parse_rating(el) -> Optional[float]:
    for attr in ('audienceRating', 'rating'):
        raw = el.get(attr)
        if not raw:
            continue
        try:
            v = float(raw)
        except ValueError:
            continue
        if 0.0 < v <= 10.0:
            return round(v, 1)
    return None


def _load_pool(plex, section_id: str) -> Optional[List[Dict[str, Any]]]:
    now = time.monotonic()
    with _lock:
        hit = _pool_cache.get(section_id)
        if hit and now - hit[0] < _POOL_TTL:
            return hit[1]
    root = plex._get(f'/library/sections/{quote(section_id, safe="")}/all', params={'type': 1}, timeout=20)
    if root is None:
        return None
    max_year = time.gmtime().tm_year + 5
    items: List[Dict[str, Any]] = []
    for el in root.findall('./Video'):
        rk = el.get('ratingKey')
        if not rk or not rk.isdigit():
            continue
        raw_y = el.get('year') or ''
        year = int(raw_y) if raw_y.isdigit() and 1880 <= int(raw_y) <= max_year else None
        genres = [g.get('tag', '').strip() for g in el.findall('Genre') if (g.get('tag') or '').strip()]
        raw_art = str(el.get('art') or '')
        art_path = raw_art if home_rails._ART_PATH.fullmatch(raw_art) else ''
        try:
            dur = int(el.get('duration') or 0)
        except ValueError:
            dur = 0
        try:
            vc = int(el.get('viewCount') or 0)
        except ValueError:
            vc = 0
        items.append({
            'rk': rk,
            'title': str(el.get('title') or ''),
            'year': year,
            'thumb': str(el.get('thumb') or ''),
            'art_path': art_path,
            'cr': (el.get('contentRating') or '').strip(),
            'rating': _parse_rating(el),
            'genres': genres,
            'watched': vc > 0,
            'duration_ms': dur if dur > 0 else None,
            'ultrablur': home_rails._ultrablur_of(el.find('UltraBlurColors')),
        })
    with _lock:
        _pool_cache[section_id] = (time.monotonic(), items)
    return items


def _load_actors(plex, section_id: str) -> List[Dict[str, Any]]:
    now = time.monotonic()
    with _lock:
        hit = _actor_cache.get(section_id)
        if hit and now - hit[0] < _ACTOR_TTL:
            return hit[1]
    root = plex._get(f'/library/sections/{quote(section_id, safe="")}/actor', timeout=20)
    if root is None:
        return []
    out: List[Dict[str, Any]] = []
    for d in root.findall('./Directory'):
        key = str(d.get('key') or '')
        name = str(d.get('title') or '').strip()[:80]
        if not key.isdigit() or not name:
            continue
        out.append({'key': key, 'name': name, 'thumb': str(d.get('thumb') or '').strip()})
    with _lock:
        _actor_cache[section_id] = (time.monotonic(), out)
    return out


def _actor_rks(plex, section_id: str, actor_key: str) -> set[str]:
    ck = (section_id, actor_key)
    now = time.monotonic()
    with _lock:
        hit = _actor_movies_cache.get(ck)
        if hit and now - hit[0] < _ACTOR_MOVIES_TTL:
            return hit[1]
    root = plex._get(
        f'/library/sections/{quote(section_id, safe="")}/all',
        params={'type': 1, 'actor': actor_key, 'X-Plex-Container-Start': 0, 'X-Plex-Container-Size': 500},
        timeout=15,
    )
    if root is None:
        return set()
    rks = {str(el.get('ratingKey')) for el in root.findall('./Video') if (el.get('ratingKey') or '').isdigit()}
    with _lock:
        _actor_movies_cache[ck] = (time.monotonic(), rks)
    return rks


def _resolve_section(plex, requested_id: Optional[str]):
    libs = _movie_libraries(plex)
    if libs is None:
        return None, None, (jsonify({'error': "Can't reach Plex"}), 503)
    if not libs:
        return [], None, (jsonify({'error': 'No movie library in Plex', 'libraries': []}), 404)
    want = str(requested_id or '').strip()
    sec = next((s for s in libs if s['id'] == want), None) if want else None
    if want and sec is None:
        return libs, None, (jsonify({'error': 'Library not found'}), 404)
    if sec is None:
        sec = next((s for s in libs if s['title'] == 'Movies'), libs[0])
    return libs, sec, None


@bp.route('/api/movie-wheel/libraries', methods=['GET'])
def wheel_libraries():
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    if not plex:
        return jsonify({'error': 'Plex not configured', 'libraries': []}), 503
    libs = _movie_libraries(plex)
    if libs is None:
        return jsonify({'error': "Can't reach Plex", 'libraries': []}), 503
    return jsonify({'libraries': libs})


@bp.route('/api/movie-wheel/options', methods=['GET'])
def wheel_options():
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    if not plex:
        return jsonify({'error': 'Plex not configured'}), 503
    libs, sec, sec_err = _resolve_section(plex, request.args.get('section_id'))
    if sec_err:
        return sec_err
    pool = _load_pool(plex, sec['id'])
    if pool is None:
        return jsonify({'error': "Can't reach Plex"}), 503
    g_counts: Dict[str, int] = {}
    d_counts: Dict[int, int] = {}
    for it in pool:
        for g in it['genres']:
            g_counts[g] = g_counts.get(g, 0) + 1
        if it['year']:
            dec = (it['year'] // 10) * 10
            d_counts[dec] = d_counts.get(dec, 0) + 1
    min_dec = 1 if len(pool) < 80 else 2
    genres = [{'name': k, 'n': v} for k, v in sorted(g_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:30]]
    decades = [{'decade': k, 'n': v} for k, v in sorted(d_counts.items(), reverse=True) if v >= min_dec]
    return jsonify({
        'ok': True,
        'libraries': libs,
        'section_id': sec['id'],
        'library': sec['title'],
        'total': len(pool),
        'genres': genres,
        'decades': decades,
    })


@bp.route('/api/movie-wheel/actors', methods=['GET'])
def wheel_actors():
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    if not plex:
        return jsonify({'error': 'Plex not configured'}), 503
    _, sec, sec_err = _resolve_section(plex, request.args.get('section_id'))
    if sec_err:
        return sec_err
    query = _fold((request.args.get('q') or '').strip()[:60])
    if len(query) < 2:
        return jsonify({'ok': True, 'actors': []})
    actors = _load_actors(plex, sec['id'])
    hits: List[tuple[int, str, Dict[str, Any]]] = []
    for a in actors:
        folded = _fold(a['name'])
        idx = folded.find(query)
        if idx < 0:
            continue
        score = 0 if idx == 0 else (1 if folded[idx - 1] == ' ' else 2)
        hits.append((score, folded, a))
    hits.sort(key=lambda x: (x[0], x[1]))
    out = [{'key': a['key'], 'name': a['name'], 'photo': _people_img(a['thumb'])} for _, _, a in hits[:24]]
    return jsonify({'ok': True, 'actors': out})


def _filter_pool(pool: List[Dict[str, Any]], plex, section_id: str) -> List[Dict[str, Any]]:
    items = list(pool)
    genre = _fold((request.args.get('genre') or '').strip()[:40])
    if genre:
        items = [it for it in items if any(_fold(g) == genre for g in it['genres'])]
    raw_dec = (request.args.get('decade') or '').strip()
    if raw_dec.isdigit() and len(raw_dec) == 4:
        dec = int(raw_dec)
        items = [it for it in items if it['year'] is not None and dec <= it['year'] <= dec + 9]
    raw_min = (request.args.get('min_rating') or '').strip()
    if raw_min:
        try:
            min_r = float(raw_min)
        except ValueError:
            min_r = 0.0
        if 1.0 <= min_r <= 9.5:
            items = [it for it in items if it.get('rating') is not None and it['rating'] >= min_r]
    rated = (request.args.get('rated') or '').strip().lower()
    if rated == 'kids':
        items = [it for it in items if it['cr'] in KIDS_RATINGS]
    elif rated == 'teens':
        items = [it for it in items if it['cr'] in TEENS_RATINGS]
    if request.args.get('unwatched') in ('1', 'true', 'yes'):
        items = [it for it in items if not it['watched']]
    actor = (request.args.get('actor') or '').strip()
    if actor.isdigit() and len(actor) <= 12:
        rks = _actor_rks(plex, section_id, actor)
        items = [it for it in items if it['rk'] in rks]
    return items


@bp.route('/api/movie-wheel/deal', methods=['GET'])
def wheel_deal():
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    if not plex:
        return jsonify({'error': 'Plex not configured'}), 503
    _, sec, sec_err = _resolve_section(plex, request.args.get('section_id'))
    if sec_err:
        return sec_err
    pool = _load_pool(plex, sec['id'])
    if pool is None:
        return jsonify({'error': "Can't reach Plex"}), 503
    matched = _filter_pool(pool, plex, sec['id'])
    try:
        n = max(4, min(16, int(request.args.get('n') or 12)))
    except ValueError:
        n = 12
    picked = _rng.sample(matched, min(n, len(matched))) if matched else []
    movies = []
    for it in picked:
        card: Dict[str, Any] = {
            'rk': it['rk'],
            'title': it['title'],
            'year': it['year'],
            'poster': home_rails._img(it['thumb'], home_rails.POSTER_W),
            'cr': it['cr'],
            'genres': it['genres'][:2],
        }
        if it.get('rating') is not None:
            card['rating'] = it['rating']
        if it['duration_ms']:
            card['duration_ms'] = it['duration_ms']
        if it['art_path']:
            card['art_path'] = it['art_path']
        if it['ultrablur']:
            card['ultrablur'] = it['ultrablur']
        movies.append(card)
    return jsonify({
        'ok': True,
        'section_id': sec['id'],
        'library': sec['title'],
        'total': len(matched),
        'movies': movies,
    })
