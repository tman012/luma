"""What you're missing, full list: the well-rated movies the library doesn't have (SmartHome's page, Genre Roulette).

v381: built from IMDb's own datasets (https://datasets.imdbws.com, free for personal non-commercial use), not
TMDb Discover: IMDb's ratings carry far more votes. title.ratings (9 MB) is read every day; title.basics (230 MB)
once a week, streamed and cut down to the movies with enough votes (imdb_basics.json). Kept: feature films
(titleType movie) that pass the list's rules. Each is matched to TMDb once (/find by IMDb id; cached in
imdb_tmdb_map.json, a miss retried after a month) for its TMDb id (ownership, details, grabs), poster, overview,
genres and original language. Files live in the data dir; nothing else is written anywhere.

v382: the rules are settings (Settings > Automation > Missing movies list; what_youre_missing_list.json):
minimum IMDb rating and votes, earliest year, original languages (English only by default), documentaries and
anime (Japanese-language animation; both off by default). Genre Roulette and SmartHome
use the list as these rules make it. A change to rating, votes, year or documentaries rebuilds the pool in the
background (it is built at exactly those rules); languages and anime apply at once.

GET /api/rails/what-youre-missing/all?min_rating=7&min_votes=100000&genre=<tmdb id>&decade=1990
    &language=any|en|foreign&sort=rating|votes|year|popular
    -> {movies:[...], total, pool_size, genres, built_at_iso, building, error, rules, list_rules}
min_rating / min_votes (IMDb's) can only tighten the settings; leave them out for the list as set. Owned (Plex, by TMDb id, IMDb id or title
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
BASICS_MIN_VOTES = 3000        # the weekly title cut keeps some margin below the vote setting (lower when it is)
BASICS_VERSION = 2             # v382 keeps documentaries and every year in the cut
LIST_FILE = 'what_youre_missing_list.json'
# Original languages the settings offer (TMDb codes), in the order the page shows them.
LIST_LANGUAGES: Dict[str, str] = {
    'en': 'English', 'fr': 'French', 'es': 'Spanish', 'de': 'German', 'it': 'Italian', 'ja': 'Japanese',
    'ko': 'Korean', 'zh': 'Mandarin', 'cn': 'Cantonese', 'sv': 'Swedish', 'da': 'Danish', 'no': 'Norwegian',
    'fi': 'Finnish', 'is': 'Icelandic', 'nl': 'Dutch', 'pt': 'Portuguese', 'pl': 'Polish', 'ru': 'Russian',
    'fa': 'Persian', 'tr': 'Turkish', 'th': 'Thai', 'hi': 'Hindi', 'ta': 'Tamil', 'te': 'Telugu', 'ml': 'Malayalam',
}
LANG_ALIASES = {'nb': 'no', 'nn': 'no'}
# The defaults: English-language films, no anime (Japanese-language animation), no documentaries.
LIST_DEFAULTS: Dict[str, Any] = {
    'min_rating': 6.5, 'min_votes': 25000, 'year_from': 1970, 'documentaries': False, 'anime': False,
    'languages': ['en'],
}
ANIMATION = 16                 # TMDb's genre id
RATING_MIN, RATING_MAX = 1.0, 9.5
VOTES_MIN, VOTES_MAX = 1000, 2_000_000
YEAR_MIN = 1900
BUILD_KEYS = ('min_rating', 'min_votes', 'year_from', 'documentaries')   # what the pool is built at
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
               10749: 'Romance', 878: 'Science Fiction', 53: 'Thriller', 10752: 'War', 37: 'Western', 99: 'Documentary'}

_lock = threading.Lock()
_mem: Optional[Dict[str, Any]] = None
_state = {'building': False, 'last_error': None, 'failed_at': 0.0, 'again': False}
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


# ------------------------------------------------------------------ settings

class Invalid(Exception):
    def __init__(self, errors: Dict[str, str]):
        super().__init__('invalid')
        self.errors = errors


def _check_one(k: str, v: Any) -> Any:
    """The clean value, or None when it isn't valid."""
    if k in ('documentaries', 'anime'):
        return v if isinstance(v, bool) else None
    if k == 'languages':
        if not isinstance(v, list) or not v or any(not isinstance(x, str) or x not in LIST_LANGUAGES for x in v):
            return None
        return [x for x in LIST_LANGUAGES if x in v]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    if k == 'min_rating':
        r = round(float(v), 1)
        return r if RATING_MIN <= r <= RATING_MAX else None
    if v != int(v):
        return None
    if k == 'min_votes':
        return int(v) if VOTES_MIN <= v <= VOTES_MAX else None
    if k == 'year_from':
        return int(v) if YEAR_MIN <= v <= date.today().year else None
    return None


def list_settings() -> Dict[str, Any]:
    """Saved settings over the defaults; a bad saved value falls back to its default."""
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in LIST_DEFAULTS.items()}
    raw = _read_json(_dir() / LIST_FILE)
    for k, v in (raw if isinstance(raw, dict) else {}).items():
        if k in out:
            got = _check_one(k, v)
            if got is not None:
                out[k] = got
    return out


def save_list_settings(body: Any) -> Dict[str, Any]:
    """Apply a partial update. Raises Invalid. A change to what the pool is built at starts a rebuild."""
    if not isinstance(body, dict):
        raise Invalid({'_': 'Invalid'})
    with _lock:
        before = list_settings()
        new, errors = dict(before), {}
        for k, v in body.items():
            if k not in LIST_DEFAULTS:
                errors[k] = 'Unknown'
                continue
            got = _check_one(k, v)
            if got is None:
                errors[k] = 'Invalid'
            else:
                new[k] = got
        if errors:
            raise Invalid(errors)
        path = _dir() / LIST_FILE
        _write_json(path, new)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    if _build_rules(new) != _build_rules(before):
        rebuild_soon()
    return new


def _build_rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {k: cfg[k] for k in BUILD_KEYS}


def _lang(c: Dict[str, Any]) -> str:
    code = (c.get('original_language') or '').lower()
    return LANG_ALIASES.get(code, code)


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
    """tconst -> {title, year, runtime, genres} for feature films in keep, YEAR_MIN..year_to, not adult."""
    out: Dict[str, Dict[str, Any]] = {}
    it = iter(lines)
    next(it, None)
    for line in it:
        p = line.rstrip('\n').split('\t')
        if len(p) < 9 or p[1] != 'movie' or p[0] not in keep or p[4] == '1':
            continue
        if not p[5].isdigit() or not (YEAR_MIN <= int(p[5]) <= year_to):
            continue
        genres = [] if p[8] == '\\N' else p[8].split(',')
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

def _cut(min_votes: int) -> int:
    return min(BASICS_MIN_VOTES, int(min_votes))


def _basics(ratings: Dict[str, Tuple[float, int]], now: float, cut: int) -> Dict[str, Dict[str, Any]]:
    """The weekly title cut (imdb_basics.json): refreshed when older than a week, or when the vote setting goes
    below the votes it was cut at."""
    path = _dir() / 'imdb_basics.json'
    cached = _read_json(path)
    if (isinstance(cached, dict) and cached.get('v') == BASICS_VERSION and int(cached.get('cut') or 1e9) <= cut
            and now - float(cached.get('at') or 0) < BASICS_MAX_AGE_S and cached.get('titles')):
        return cached['titles']
    keep = {t for t, (_, v) in ratings.items() if v >= cut}
    titles = read_basics(imdb_lines('title.basics.tsv.gz'), keep, date.today().year)
    if not titles:
        raise dm.PoolError('IMDb titles came back empty')
    _write_json(path, {'at': now, 'v': BASICS_VERSION, 'cut': cut, 'titles': titles})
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
    cfg = list_settings()
    rules = _build_rules(cfg)
    cut = _cut(cfg['min_votes'])
    try:
        ratings = read_ratings(imdb_lines('title.ratings.tsv.gz'), cut)
        if not ratings:
            raise dm.PoolError('IMDb ratings came back empty')
        titles = _basics(ratings, now, cut)
    except dm.PoolError:
        raise
    except Exception as e:                               # noqa: BLE001
        raise dm.PoolError(f"Couldn't read IMDb's data ({type(e).__name__})") from e
    year_to = date.today().year
    pool_ids = [t for t, b in titles.items() if t in ratings
                and ratings[t][0] >= cfg['min_rating'] and ratings[t][1] >= cfg['min_votes']
                and cfg['year_from'] <= int(b.get('year') or 0) <= year_to
                and (cfg['documentaries'] or 'Documentary' not in (b.get('genres') or []))]
    cmap = _match(pool_ids, key, now)
    cands: List[Dict[str, Any]] = []
    for t in pool_ids:
        m = cmap.get(t) or {}
        if not m.get('tmdb_id') or not m.get('poster_path'):
            continue                                     # languages are kept here and filtered at serve time
        b, (rating, votes) = titles[t], ratings[t]
        cands.append({'tmdb_id': m['tmdb_id'], 'imdb_id': t, 'title': m.get('title') or b['title'], 'year': b['year'],
                      'overview': m.get('overview') or '', 'poster_path': m['poster_path'],
                      'backdrop_path': m.get('backdrop_path'), 'original_language': m['original_language'],
                      'genre_ids': m.get('genre_ids') or [], 'popularity': m.get('popularity'),
                      'imdb_rating': rating, 'imdb_votes': votes, 'runtime': b.get('runtime'),
                      'documentary': 'Documentary' in (b.get('genres') or [])})
    if not cands:
        raise dm.PoolError('No films matched')
    payload = {'built_at': now, 'built_at_iso': datetime.fromtimestamp(now, dm.NY).isoformat(), 'source': 'imdb',
               'rules': rules, 'candidates': cands}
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
    # a pool from before v381 (TMDb Discover), or built at other rules than the settings', is rebuilt at once
    return (not pool or pool.get('source') != 'imdb' or pool.get('rules') != _build_rules(list_settings())
            or now - float(pool.get('built_at') or 0) >= REBUILD_S)


def rebuild() -> None:
    if _state['building']:
        _state['again'] = True                           # a settings change during a build: build once more after
        return
    _state['building'] = True
    try:
        while True:
            _state['again'] = False
            try:
                build()
                _state['last_error'] = None
                _state['failed_at'] = 0.0
            except Exception as e:                       # noqa: BLE001
                _state['last_error'] = str(e) if isinstance(e, dm.PoolError) else type(e).__name__
                _state['failed_at'] = time.time()
                logger.warning("What you're missing (full): build failed: %s", _state['last_error'])
            if not _state['again']:
                break
    finally:
        _state['building'] = False


def rebuild_soon() -> bool:
    """Rebuild in the background now (Refresh now, a settings change). False when one is already running (it
    builds once more when it ends)."""
    _state['failed_at'] = 0.0
    if _state['building']:
        _state['again'] = True
        return False
    threading.Thread(target=rebuild, name='wym-full-build', daemon=True).start()
    return True


def status() -> Dict[str, Any]:
    pool = read() or {}
    return {'building': bool(_state['building']), 'error': _state['last_error'],
            'built_at_iso': pool.get('built_at_iso') if pool.get('source') == 'imdb' else None,
            'pending': pool.get('rules') != _build_rules(list_settings())}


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


def serve(args: Dict[str, Any], cached_only: bool = False) -> Dict[str, Any]:
    """The list, filtered and sorted. Owned, in-flight, watchlisted and dismissed films are left out.
    cached_only (v383, the Home rail): use the warm Plex index only and never read Plex inside the request."""
    pool = read()
    if (not pool or pool.get('source') != 'imdb') and not _state['building']:
        rebuild_soon()
    if pool and pool.get('source') != 'imdb':
        pool = None                                      # never serve the old TMDb pool against IMDb rules
    cfg = list_settings()
    min_rating = _num(args.get('min_rating'), cfg['min_rating'], RATING_MAX, cfg['min_rating'])
    min_votes = int(_num(args.get('min_votes'), cfg['min_votes'], 5_000_000, cfg['min_votes']))
    year_from = cfg['year_from']
    langs = set(cfg['languages'])
    genre = int(_num(args.get('genre'), 0, 1e9, 0))
    decade = int(_num(args.get('decade'), 0, 3000, 0)) // 10 * 10
    language = args.get('language') if args.get('language') in ('en', 'foreign') else 'any'
    sort = args.get('sort') if args.get('sort') in SORTS else 'rating'
    cands = (pool or {}).get('candidates') or []
    own = dm._owned(cached_only=True)
    imdb_own = _owned_imdb(True)
    if not own['plex_ok'] and not cached_only:          # no warm index yet (just started): read Plex once, and never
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
        lang = _lang(c)
        if lang not in langs or (language == 'en' and lang != 'en') or (language == 'foreign' and lang == 'en'):
            continue
        if c.get('documentary') and not cfg['documentaries']:
            continue
        if not cfg['anime'] and lang == 'ja' and ANIMATION in (c.get('genre_ids') or []):
            continue
        y = c.get('year') or 0
        if y < year_from or (decade and not (decade <= y < decade + 10)):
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
        'rules': {'min_rating': min_rating, 'min_votes': min_votes, 'year_from': year_from, 'language': language,
                  'source': 'imdb'},
        'list_rules': {k: cfg[k] for k in ('min_rating', 'min_votes', 'year_from', 'languages')},
    }
