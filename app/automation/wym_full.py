"""What you're missing, full list: the well-rated movies the library doesn't have (SmartHome's page, Genre Roulette).

v381: built from IMDb's own datasets (https://datasets.imdbws.com, free for personal non-commercial use), not
TMDb Discover: IMDb's ratings carry far more votes. title.ratings (9 MB) is read every day; title.basics (230 MB)
once a week, streamed and cut down to the movies with enough votes (imdb_basics.json). Kept: feature films
(titleType movie) from YEAR_FROM to this year, no documentaries, IMDb rating >= POOL_MIN_RATING with
>= POOL_MIN_VOTES votes. Each is matched to TMDb once (/find by IMDb id; cached in imdb_tmdb_map.json, a miss
retried after a month) for its TMDb id (ownership, details, grabs), poster, overview, genres and original
language; only LANGUAGES are kept (English and the major foreign-language cinemas, leaving out the ones where
IMDb scores are most often vote-brigaded). Files live in the data dir; nothing else is written anywhere.

GET /api/rails/what-youre-missing/all?min_rating=6.5&min_votes=25000&genre=<tmdb id>&decade=1990
    &language=any|en|foreign&sort=rating|votes|year|popular
    -> {movies:[...], total, pool_size, genres, built_at_iso, building, error, rules}
min_rating / min_votes are IMDb's (never below the pool's floor). Owned (Plex, by TMDb id, IMDb id or title
and year), downloading, watchlisted and dismissed films are left out at serve time; with Plex unreachable the
list is empty with an error, never unfiltered.
"""
from __future__ import annotations

import gzip
import io
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from app import daily_missing as dm

logger = logging.getLogger(__name__)

IMDB_BASE = 'https://datasets.imdbws.com'
POOL_MIN_RATING = 6.5          # IMDb: the floor stored; the default view asks 6.5 with 25,000 votes
POOL_MIN_VOTES = 10000
BASICS_MIN_VOTES = 3000        # the weekly title cut keeps some margin below the pool's vote floor
YEAR_FROM = 1970
LANGUAGES = frozenset({'en', 'fr', 'es', 'de', 'it', 'ja', 'ko', 'zh', 'cn', 'sv', 'da', 'no', 'nb', 'fi', 'is'})
REBUILD_S = 24 * 3600
BASICS_MAX_AGE_S = 7 * 24 * 3600
MISS_RETRY_S = 30 * 24 * 3600
RETRY_S = 1800
STARTUP_DELAY_S = 45
FIND_WORKERS = 8
SORTS = ('rating', 'votes', 'year', 'popular')
WEIGHT_VOTES, WEIGHT_MEAN = 25000, 6.9   # Highest rated: IMDb Top 250's weighting (see serve)
TMDB_GENRES = {28: 'Action', 12: 'Adventure', 16: 'Animation', 35: 'Comedy', 80: 'Crime', 18: 'Drama',
               10751: 'Family', 14: 'Fantasy', 36: 'History', 27: 'Horror', 10402: 'Music', 9648: 'Mystery',
               10749: 'Romance', 878: 'Science Fiction', 53: 'Thriller', 10752: 'War', 37: 'Western'}

_lock = threading.Lock()
_mem: Optional[Dict[str, Any]] = None
_state = {'building': False, 'last_error': None, 'failed_at': 0.0}
_thread_started = False


def _dir() -> Path:
    return dm._data_dir()


def _path() -> Path:
    return _dir() / 'what_youre_missing_full.json'


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except Exception as e:                               # noqa: BLE001
        logger.warning("What you're missing (full): %s unreadable: %s", path.name, type(e).__name__)
        return None


# ------------------------------------------------------------------ IMDb datasets and TMDb (mocked in tests)

def imdb_lines(name: str) -> Iterator[str]:
    """The lines of one IMDb dataset file (gzip TSV, header first), streamed."""
    import requests
    with requests.get(f'{IMDB_BASE}/{name}', stream=True, timeout=60) as r:
        r.raise_for_status()
        r.raw.decode_content = False
        with gzip.GzipFile(fileobj=r.raw) as gz:
            for line in io.TextIOWrapper(gz, encoding='utf-8'):
                yield line


def read_ratings(lines: Iterable[str], min_votes: int) -> Dict[str, Tuple[float, int]]:
    out: Dict[str, Tuple[float, int]] = {}
    it = iter(lines)
    next(it, None)
    for line in it:
        p = line.rstrip('\n').split('\t')
        if len(p) < 3:
            continue
        try:
            votes = int(p[2])
            if votes >= min_votes:
                out[p[0]] = (float(p[1]), votes)
        except ValueError:
            continue
    return out


def read_basics(lines: Iterable[str], keep: Set[str], year_to: int) -> Dict[str, Dict[str, Any]]:
    """tconst -> {title, year, runtime, genres} for feature films in keep, YEAR_FROM..year_to, not documentaries."""
    out: Dict[str, Dict[str, Any]] = {}
    it = iter(lines)
    next(it, None)
    for line in it:
        p = line.rstrip('\n').split('\t')
        if len(p) < 9 or p[1] != 'movie' or p[0] not in keep or p[4] == '1':
            continue
        if not p[5].isdigit() or not (YEAR_FROM <= int(p[5]) <= year_to):
            continue
        genres = [] if p[8] == '\\N' else p[8].split(',')
        if 'Documentary' in genres:
            continue
        out[p[0]] = {'title': p[2], 'year': int(p[5]), 'runtime': int(p[7]) if p[7].isdigit() else None, 'genres': genres}
    return out


def tmdb_find(imdb_id: str, key: str) -> Optional[Dict[str, Any]]:
    """TMDb's movie for an IMDb id: {} when TMDb has none, None when the lookup failed."""
    try:
        resp = dm.http_get(f'https://api.themoviedb.org/3/find/{imdb_id}',
                           {'api_key': key, 'external_source': 'imdb_id', 'language': 'en-US'}, None, 12)
        if not resp.ok:
            return None
        rows = (resp.json() or {}).get('movie_results') or []
    except Exception:                                    # noqa: BLE001
        return None
    if not rows:
        return {}
    m = rows[0]
    return {'tmdb_id': int(m['id']), 'title': m.get('title') or '', 'overview': m.get('overview') or '',
            'poster_path': m.get('poster_path'), 'backdrop_path': m.get('backdrop_path'),
            'original_language': (m.get('original_language') or '').lower(),
            'genre_ids': [int(g) for g in (m.get('genre_ids') or []) if isinstance(g, int)],
            'popularity': m.get('popularity'), 'release_date': m.get('release_date') or ''}


# ------------------------------------------------------------------ build

def _basics(ratings: Dict[str, Tuple[float, int]], now: float) -> Dict[str, Dict[str, Any]]:
    """The weekly title cut (imdb_basics.json), refreshed when older than a week."""
    path = _dir() / 'imdb_basics.json'
    cached = _read_json(path)
    if isinstance(cached, dict) and now - float(cached.get('at') or 0) < BASICS_MAX_AGE_S and cached.get('titles'):
        return cached['titles']
    keep = {t for t, (_, v) in ratings.items() if v >= BASICS_MIN_VOTES}
    titles = read_basics(imdb_lines('title.basics.tsv.gz'), keep, date.today().year)
    if not titles:
        raise dm.PoolError('IMDb titles came back empty')
    _write_json(path, {'at': now, 'titles': titles})
    return titles


def _match(ids: List[str], key: str, now: float) -> Dict[str, Dict[str, Any]]:
    """IMDb id -> TMDb match ({} = TMDb has none), from imdb_tmdb_map.json plus lookups for what's new."""
    path = _dir() / 'imdb_tmdb_map.json'
    cached = _read_json(path)
    cmap: Dict[str, Dict[str, Any]] = cached if isinstance(cached, dict) else {}
    todo = [t for t in ids if t not in cmap
            or (not cmap[t].get('tmdb_id') and now - float(cmap[t].get('at') or 0) > MISS_RETRY_S)]
    if todo:
        logger.info("What you're missing (full): matching %d IMDb ids on TMDb", len(todo))

        def one(t: str) -> Tuple[str, Optional[Dict[str, Any]]]:
            return t, tmdb_find(t, key)
        with ThreadPoolExecutor(max_workers=FIND_WORKERS) as pool:
            for t, hit in pool.map(one, todo):
                if hit is not None:                      # a failed lookup is retried next build
                    cmap[t] = {**hit, 'at': now}
        _write_json(path, cmap)
    return cmap


def build() -> Dict[str, Any]:
    """Fetch, match and persist the pool. Raises dm.PoolError when it can't (the old pool stays)."""
    global _mem
    key = dm.tmdb_key()
    if not key:
        raise dm.PoolError('No TMDb key')
    now = time.time()
    try:
        ratings = read_ratings(imdb_lines('title.ratings.tsv.gz'), BASICS_MIN_VOTES)
        if not ratings:
            raise dm.PoolError('IMDb ratings came back empty')
        titles = _basics(ratings, now)
    except dm.PoolError:
        raise
    except Exception as e:                               # noqa: BLE001
        raise dm.PoolError(f"Couldn't read IMDb's data ({type(e).__name__})") from e
    pool_ids = [t for t in titles if t in ratings and ratings[t][0] >= POOL_MIN_RATING and ratings[t][1] >= POOL_MIN_VOTES]
    cmap = _match(pool_ids, key, now)
    cands: List[Dict[str, Any]] = []
    for t in pool_ids:
        m = cmap.get(t) or {}
        if not m.get('tmdb_id') or not m.get('poster_path') or m.get('original_language') not in LANGUAGES:
            continue
        b, (rating, votes) = titles[t], ratings[t]
        cands.append({'tmdb_id': m['tmdb_id'], 'imdb_id': t, 'title': m.get('title') or b['title'], 'year': b['year'],
                      'overview': m.get('overview') or '', 'poster_path': m['poster_path'],
                      'backdrop_path': m.get('backdrop_path'), 'original_language': m['original_language'],
                      'genre_ids': m.get('genre_ids') or [], 'popularity': m.get('popularity'),
                      'imdb_rating': rating, 'imdb_votes': votes, 'runtime': b.get('runtime')})
    if not cands:
        raise dm.PoolError('No films matched')
    payload = {'built_at': now, 'built_at_iso': datetime.fromtimestamp(now, dm.NY).isoformat(), 'source': 'imdb',
               'candidates': cands}
    _write_json(_path(), payload)
    with _lock:
        _mem = payload
    logger.info("What you're missing (full): pool ready, %d films from IMDb", len(cands))
    return payload


def read() -> Optional[Dict[str, Any]]:
    global _mem
    with _lock:
        if _mem is not None:
            return _mem
    data = _read_json(_path())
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
    # a pool from before v381 (TMDb Discover) is rebuilt at once
    return not pool or pool.get('source') != 'imdb' or now - float(pool.get('built_at') or 0) >= REBUILD_S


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


# ------------------------------------------------------------------ serve

def _num(raw: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v)) if v == v else default


def _owned_imdb(cached_only: bool) -> Set[str]:
    try:
        index = dm.plex_index(cached_only) or {}
    except Exception:                                    # noqa: BLE001
        return set()
    out: Set[str] = set()
    for entries in (index.get('movies_by_title') or {}).values():
        for e in entries or []:
            if isinstance(e, dict) and e.get('imdb_id'):
                out.add(str(e['imdb_id']))
    return out


def _near_year(c: Dict[str, Any], own: Dict[str, Any]) -> bool:
    """Same title a year either side: IMDb dates a film by its festival year, Plex often by its release (Once,
    The Witch). Remakes are years apart, so they still show."""
    y, tys = c.get('year'), own.get('title_years') or set()
    if not isinstance(y, int) or not tys:
        return False
    t = dm._norm(c.get('title') or '')
    return (t, y - 1) in tys or (t, y + 1) in tys


def serve(args: Dict[str, Any]) -> Dict[str, Any]:
    """The list, filtered and sorted. Owned, in-flight, watchlisted and dismissed films are left out."""
    pool = read()
    if (not pool or pool.get('source') != 'imdb') and not _state['building']:
        threading.Thread(target=rebuild, name='wym-full-build', daemon=True).start()
    if pool and pool.get('source') != 'imdb':
        pool = None                                      # never serve the old TMDb pool against IMDb rules
    min_rating = _num(args.get('min_rating'), POOL_MIN_RATING, 9.5, POOL_MIN_RATING)
    min_votes = int(_num(args.get('min_votes'), POOL_MIN_VOTES, 5_000_000, 25000))
    genre = int(_num(args.get('genre'), 0, 1e9, 0))
    decade = int(_num(args.get('decade'), 0, 3000, 0)) // 10 * 10
    language = args.get('language') if args.get('language') in ('en', 'foreign') else 'any'
    sort = args.get('sort') if args.get('sort') in SORTS else 'rating'
    cands = (pool or {}).get('candidates') or []
    own = dm._owned(cached_only=True)
    imdb_own = _owned_imdb(True)
    if not own['plex_ok']:                               # no warm index yet (just started): read Plex once, and never
        own = dm._owned()                                # hand out a list nothing was taken off
        imdb_own = _owned_imdb(False)
    if not own['plex_ok']:
        return {'movies': [], 'total': 0, 'pool_size': len(cands), 'genres': [], 'building': bool(_state['building']),
                'built_at_iso': (pool or {}).get('built_at_iso'), 'error': "Can't reach Plex", 'plex_ok': False}
    gone = dm._read_dismissed()
    out = []
    genres: Dict[int, int] = {}
    for c in cands:
        if dm._is_owned(c, own) or c.get('imdb_id') in imdb_own or int(c['tmdb_id']) in gone or _near_year(c, own):
            continue
        if float(c.get('imdb_rating') or 0) < min_rating or int(c.get('imdb_votes') or 0) < min_votes:
            continue
        lang = c.get('original_language')
        if (language == 'en' and lang != 'en') or (language == 'foreign' and lang == 'en'):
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
        # weighted rating (IMDb Top 250's formula): few votes pull a film toward the mean, so an 8.0 from 900,000
        # votes ranks above an 8.6 from 26,000
        v, r = int(c.get('imdb_votes') or 0), float(c.get('imdb_rating') or 0)
        return (v * r + WEIGHT_VOTES * WEIGHT_MEAN) / (v + WEIGHT_VOTES)
    keyf = {
        'rating': score,
        'votes': lambda c: int(c.get('imdb_votes') or 0),
        'year': lambda c: (c.get('year') or 0, float(c.get('imdb_rating') or 0)),
        'popular': lambda c: float(c.get('popularity') or 0),
    }[sort]
    out.sort(key=keyf, reverse=True)
    return {
        'movies': out, 'total': len(out), 'pool_size': len(cands),
        'genres': [{'id': g, 'name': TMDB_GENRES[g], 'count': n} for g, n in sorted(genres.items(), key=lambda x: -x[1])
                   if g in TMDB_GENRES],
        'built_at_iso': (pool or {}).get('built_at_iso'), 'building': bool(_state['building']),
        'error': _state['last_error'] if not cands else None,
        'rules': {'min_rating': min_rating, 'min_votes': min_votes, 'year_from': YEAR_FROM, 'language': language,
                  'source': 'imdb'},
    }
