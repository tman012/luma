"""Genre Roulette: choosing films. v380: What you're missing's list is the only source.

list_films takes the full list (automation/wym_full.py) at its default level (rated 7+ with 2,000+ votes) and
leaves out what the run must not grab: Plex ownership (owned: the Plex movie sections plus in-flight grabs; an
empty Plex answer refuses the run), recent roulette grabs and films parked for 30 days after no usable release.
details() reads a film's runtime for release ranking. The v252 genre wheel, TMDb discover walk, IMDb gate and
collection rules are gone.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, Optional

from app.automation import gr_store
from app.automation.gr_store import GENRES

logger = logging.getLogger(__name__)

TMDB_BASE = 'https://api.themoviedb.org/3'
RECHECK_DAYS = 30
DETAILS_CACHE_MAX = 8000
LIST_MIN_RATING, LIST_MIN_VOTES = 7.0, 2000     # What you're missing's default level (SmartHome's page shows the same)


# ------------------------------------------------------------------ outside services (mocked in tests)

def tmdb_key() -> str:
    from app.digital_release_cache import _api_key
    return _api_key()


def tmdb_get(path: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One TMDb GET; None on any failure."""
    import requests
    try:
        r = requests.get(f'{TMDB_BASE}{path}', params=params, timeout=20)
        r.raise_for_status()
        body = r.json()
        return body if isinstance(body, dict) else None
    except Exception as e:                       # noqa: BLE001
        logger.warning('Genre Roulette: TMDb %s failed: %s', path.split('?')[0], type(e).__name__)
        return None


def plex_index() -> Optional[Dict[str, Any]]:
    from app.plex_service import plex_service
    return plex_service.build_ownership_index()


def omdb_key_set() -> bool:
    from app import omdb
    return bool(omdb.api_key())


# ------------------------------------------------------------------ ownership

def active_parked(st: Dict[str, Any], today: Optional[date] = None) -> set:
    from datetime import timedelta
    cutoff = (today or date.today()) - timedelta(days=RECHECK_DAYS)
    out = set()
    for tid, when in (st.get('parked') or {}).items():
        try:
            if date.fromisoformat(str(when)[:10]) >= cutoff:
                out.add(int(tid))
        except (ValueError, TypeError):
            continue
    return out


def owned(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """{'ids', 'title_years', 'error'}: Plex movie sections (all, or the chosen ones) plus in-flight grabs."""
    try:
        index = plex_index() or {}
    except Exception as e:                       # noqa: BLE001
        logger.warning('Genre Roulette: Plex ownership unavailable: %s', type(e).__name__)
        index = {}
    sections = set(cfg.get('owned_sections') or [])
    ids, tys = set(), set()
    for entries in (index.get('movies_by_title') or {}).values():
        for e in entries or []:
            if sections and str(e.get('library_name') or '') not in sections:
                continue
            tid = e.get('tmdb_id')
            if tid is not None and str(tid).isdigit():
                ids.add(int(tid))
            if e.get('title') and str(e.get('year') or '').isdigit():
                tys.add((norm(e['title']), int(e['year'])))
    if not ids and not tys:
        return {'ids': set(), 'title_years': set(), 'error': 'Plex library unavailable'}
    ids |= in_flight()
    return {'ids': ids, 'title_years': tys, 'error': None}


def in_flight() -> set:
    """tmdb ids with an active movie grab (movies.db) or a movie in the grab_origin store."""
    out: set = set()
    try:
        from app import movie_grabs, movie_scanner
        with movie_grabs._Db() as conn:
            out |= {int(r['tmdb_id']) for r in conn.execute(
                f"SELECT tmdb_id FROM movie_grabs WHERE state IN ({','.join('?' * len(movie_scanner.ACTIVE))})",
                movie_scanner.ACTIVE)}
    except Exception as e:                       # noqa: BLE001
        logger.warning('Genre Roulette: movie grabs unreadable: %s', type(e).__name__)
    try:
        from app import grab_origin
        out |= {int(x['tmdb_id']) for x in grab_origin.load_store()
                if x.get('tmdb_id') and (x.get('media_type') or 'movie') == 'movie'}
    except Exception as e:                       # noqa: BLE001
        logger.warning('Genre Roulette: grab origins unreadable: %s', type(e).__name__)
    return out


def norm(title: str) -> str:
    from app import tv_match
    return tv_match.normalize(title)


# ------------------------------------------------------------------ details

def details(tid: int, cache: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{'imdb_id', 'collection', 'runtime'} from one TMDb /movie call (cached); None when TMDb failed."""
    k = str(int(tid))
    hit = cache.get(k)
    if isinstance(hit, dict):
        return hit
    body = tmdb_get(f'/movie/{int(tid)}', {'api_key': tmdb_key()})
    if body is None:
        return None
    col = body.get('belongs_to_collection')
    out = {'imdb_id': str(body.get('imdb_id') or '').strip(),
           'collection': int(col['id']) if isinstance(col, dict) and str(col.get('id') or '').isdigit() else 0,
           'runtime': int(body['runtime']) if isinstance(body.get('runtime'), int) and body['runtime'] > 0 else None}
    if len(cache) >= DETAILS_CACHE_MAX:
        cache.pop(next(iter(cache)))
    cache[k] = out
    return out


# ------------------------------------------------------------------ the list

def list_films(own: Dict[str, Any], st: Dict[str, Any]) -> Dict[str, Any]:
    """v380: tonight's candidates, What you're missing's full list (automation/wym_full.py) at its default level.

    The list already leaves out owned, downloading, watchlisted and dismissed films; this also leaves out the
    run's own Plex read (own), recent roulette grabs and films parked for having no usable release. Unordered:
    the run shuffles them. {'films', 'error', 'list_size'}.
    """
    from app.automation import wym_full
    r = wym_full.serve({'min_rating': LIST_MIN_RATING, 'min_votes': LIST_MIN_VOTES})
    if not r.get('pool_size'):
        return {'films': [], 'error': "What you're missing isn't ready yet" if not r.get('error') else str(r['error'])}
    if r.get('error'):
        return {'films': [], 'error': str(r['error'])}
    gone = set(own.get('ids') or set()) | gr_store.grabbed_ids() | active_parked(st) \
        | set(int(x) for x in (st.get('grabbed_tmdb_ids') or []) if str(x).lstrip('-').isdigit())
    tys = own.get('title_years') or set()
    by_id = {v: k for k, v in GENRES.items()}
    films = []
    for m in r.get('movies') or []:
        tid = int(m['tmdb_id'])
        year = m.get('year')
        if tid in gone or (m.get('title') and year and (norm(m['title']), int(year)) in tys):
            continue
        ids = m.get('genre_ids') or []
        films.append({'tmdb_id': tid, 'title': m.get('title') or '', 'year': year,
                      'genre': by_id.get(ids[0], '') if ids else '', 'poster_path': m.get('poster_path'),
                      'votes': int(m.get('tmdb_vote_count') or 0), 'rating': m.get('tmdb_vote_average')})
    return {'films': films, 'error': None, 'list_size': len(films)}
