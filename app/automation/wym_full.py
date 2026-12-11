"""v379 What you're missing, full list: the acclaimed movies the library doesn't have, for a companion's own page.

The Home rail (daily_missing) shows a small daily slate from a broad, popularity-led pool. This is a second,
quality-led pool: TMDb Discover, decade by decade, most-voted first, keeping only well-rated films
(rating >= POOL_MIN_RATING with >= POOL_MIN_VOTES votes) that are already released. It is built in the
background once a day (and at start when there is none) into its own JSON in the data dir; it reuses the
rail's TMDb key, language and excluded-genre settings, Plex ownership, in-flight grabs, watchlist and
permanent dismissals, and changes nothing anywhere.

GET /api/rails/what-youre-missing/all?min_rating=7&min_votes=2000&genre=<tmdb id>&decade=1990&sort=rating|votes|year|popular
    -> {movies:[...], total, pool_size, built_at_iso, building}
The caller tightens the rules with min_rating / min_votes (never below the pool's floor). Ownership is
checked again at serve time from the cached Plex index, so a film that arrives leaves the list at once.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import daily_missing as dm
from app.automation import wym_store

logger = logging.getLogger(__name__)

POOL_MIN_RATING = 6.5          # the floor stored; the page asks for stricter (its default is 7.0 / 2,000)
POOL_MIN_VOTES = 1000
YEAR_FROM = 1970
DECADE_PAGES = 60              # 20 a page: up to 1,200 films a decade, most-voted first
REBUILD_S = 24 * 3600
RETRY_S = 1800
STARTUP_DELAY_S = 45           # after the rail's own first pass
SORTS = ('rating', 'votes', 'year', 'popular')
WEIGHT_VOTES, WEIGHT_MEAN = 10000, 6.9   # the Highest rated sort's weighting (see serve)
EXTRA_GENRES = {37: 'Western', 10752: 'War', 10402: 'Music', 99: 'Documentary'}  # TMDb ids the rail's settings don't list

_lock = threading.Lock()
_mem: Optional[Dict[str, Any]] = None
_state = {'building': False, 'last_error': None, 'failed_at': 0.0}
_thread_started = False


def _path() -> Path:
    return dm._data_dir() / 'what_youre_missing_full.json'


def queries(cfg: Dict[str, Any], today: Optional[date] = None) -> List[Dict[str, Any]]:
    """One Discover query per decade (the current one ends today: released films only)."""
    today = today or date.today()
    base = {'sort_by': 'vote_count.desc', 'include_adult': 'false', 'include_video': 'false',
            'with_original_language': '|'.join(cfg['languages']),
            'vote_average.gte': POOL_MIN_RATING, 'vote_count.gte': POOL_MIN_VOTES}
    out = []
    for y0 in range(YEAR_FROM, today.year + 1, 10):
        y1 = y0 + 9
        end = today.isoformat() if y1 >= today.year else f'{y1}-12-31'
        out.append({**base, 'primary_release_date.gte': f'{y0}-01-01', 'primary_release_date.lte': end})
    return out


def _slim(c: Dict[str, Any]) -> Dict[str, Any]:
    return {k: c.get(k) for k in ('tmdb_id', 'title', 'year', 'overview', 'poster_path', 'backdrop_path',
                                  'original_language', 'tmdb_vote_average', 'tmdb_vote_count', 'genre_ids', 'popularity')}


def build() -> Dict[str, Any]:
    """Fetch, gate and persist the pool. Raises dm.PoolError when it can't (the old pool stays)."""
    global _mem
    key = dm.tmdb_key()
    if not key:
        raise dm.PoolError('No TMDb key')
    cfg = wym_store.settings()
    by_id: Dict[int, Dict[str, Any]] = {}
    for q in queries(cfg):
        for c in dm._fetch_tmdb_list(key, '/discover/movie', DECADE_PAGES, q):
            by_id.setdefault(int(c['tmdb_id']), c)
    if not by_id:
        raise dm.PoolError('TMDb returned nothing')
    keep = [c for c in by_id.values() if dm.basic_ok(c, {**cfg, 'year_from': YEAR_FROM, 'year_to': None, 'require_poster': True})]
    now = time.time()
    payload = {'built_at': now, 'built_at_iso': datetime.fromtimestamp(now, dm.NY).isoformat(),
               'candidates': [_slim(c) for c in keep]}
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False))
    tmp.replace(path)
    with _lock:
        _mem = payload
    logger.info("What you're missing (full): pool ready, %d films", len(keep))
    return payload


def read() -> Optional[Dict[str, Any]]:
    global _mem
    with _lock:
        if _mem is not None:
            return _mem
    try:
        data = json.loads(_path().read_text())
    except FileNotFoundError:
        return None
    except Exception as e:                               # noqa: BLE001
        logger.warning("What you're missing (full): pool read failed: %s", type(e).__name__)
        return None
    if isinstance(data, dict) and isinstance(data.get('candidates'), list):
        with _lock:
            _mem = data
        return data
    return None


def due(now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    if _state['building'] or (_state['failed_at'] and now - _state['failed_at'] < RETRY_S):
        return False
    pool = read()
    return not pool or now - float(pool.get('built_at') or 0) >= REBUILD_S


def rebuild() -> None:
    if _state['building']:
        return
    _state['building'] = True
    try:
        build()
        _state['last_error'] = None
        _state['failed_at'] = 0.0
    except Exception as e:                               # noqa: BLE001
        _state['last_error'] = str(e) if isinstance(e, dm.PoolError) else type(e).__name__
        _state['failed_at'] = time.time()
        logger.warning("What you're missing (full): build failed: %s", _state['last_error'])
    finally:
        _state['building'] = False


def start_thread() -> bool:
    """Started by daily_missing.start_daily_missing_thread (its instance gate already passed)."""
    global _thread_started
    if _thread_started:
        return False
    _thread_started = True

    def loop():
        time.sleep(STARTUP_DELAY_S)
        while True:
            try:
                if due():
                    rebuild()
            except Exception:                            # noqa: BLE001
                logger.exception("What you're missing (full): scheduler pass failed")
            time.sleep(300)

    threading.Thread(target=loop, name='wym-full-pool', daemon=True).start()
    return True


def _num(raw: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v)) if v == v else default


def serve(args: Dict[str, Any]) -> Dict[str, Any]:
    """The list, filtered and sorted. Owned, in-flight, watchlisted and dismissed films are left out."""
    pool = read()
    if not pool and not _state['building']:
        threading.Thread(target=rebuild, name='wym-full-build', daemon=True).start()
    min_rating = _num(args.get('min_rating'), POOL_MIN_RATING, 9.5, 7.0)
    min_votes = int(_num(args.get('min_votes'), POOL_MIN_VOTES, 500000, 2000))
    genre = int(_num(args.get('genre'), 0, 1e9, 0))
    decade = int(_num(args.get('decade'), 0, 3000, 0)) // 10 * 10
    sort = args.get('sort') if args.get('sort') in SORTS else 'rating'
    cands = (pool or {}).get('candidates') or []
    own = dm._owned(cached_only=True)
    if not own['plex_ok']:                              # no warm index yet (just started): read Plex once, and never
        own = dm._owned()                               # hand out a list nothing was taken off
    if not own['plex_ok']:
        return {'movies': [], 'total': 0, 'pool_size': len(cands), 'genres': [], 'building': False,
                'built_at_iso': (pool or {}).get('built_at_iso'), 'error': "Can't reach Plex", 'plex_ok': False}
    gone = dm._read_dismissed()
    out = []
    genres: Dict[int, int] = {}
    for c in cands:
        if dm._is_owned(c, own) or int(c['tmdb_id']) in gone:
            continue
        if float(c.get('tmdb_vote_average') or 0) < min_rating or int(c.get('tmdb_vote_count') or 0) < min_votes:
            continue
        y = c.get('year') or 0
        if decade and not (decade <= y < decade + 10):
            continue
        for g in c.get('genre_ids') or []:
            genres[g] = genres.get(g, 0) + 1
        if genre and genre not in (c.get('genre_ids') or []):
            continue
        out.append(c)
    def score(c: Dict[str, Any]) -> float:
        # weighted rating (IMDb Top 250's formula): few votes pull a film toward the pool's mean, so a 7.9 from
        # 600,000 votes ranks above an 8.4 from 2,000
        v, r = int(c.get('tmdb_vote_count') or 0), float(c.get('tmdb_vote_average') or 0)
        return (v * r + WEIGHT_VOTES * WEIGHT_MEAN) / (v + WEIGHT_VOTES)
    keyf = {
        'rating': score,
        'votes': lambda c: int(c.get('tmdb_vote_count') or 0),
        'year': lambda c: (c.get('year') or 0, float(c.get('tmdb_vote_average') or 0)),
        'popular': lambda c: float(c.get('popularity') or 0),
    }[sort]
    out.sort(key=keyf, reverse=True)
    names = {**{v: k for k, v in wym_store.GENRES.items()}, **EXTRA_GENRES}
    return {
        'movies': out, 'total': len(out), 'pool_size': len(cands),
        'genres': [{'id': g, 'name': names.get(g, str(g)), 'count': n} for g, n in sorted(genres.items(), key=lambda x: -x[1]) if g in names],
        'built_at_iso': (pool or {}).get('built_at_iso'), 'building': bool(_state['building']),
        'error': _state['last_error'], 'rules': {'min_rating': min_rating, 'min_votes': min_votes, 'year_from': YEAR_FROM},
    }
