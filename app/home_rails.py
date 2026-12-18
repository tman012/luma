"""Home dashboard (#11): Continue Watching from the owner's Plex On Deck and
a recently-added rail for each selected library, plus the Libraries choice
(which libraries get a rail, in what order).

Once Trakt is connected (Settings > Connectors), prod's Trakt rails (Trending
Movies, Trending Shows, Anticipated Movies, Anticipated Shows) join the same
list: same switch, same drag order, one saved order/visibility for both.

Everything is fetched server-side with the owner's Plex token; the browser
only sees titles and proxied image paths (/api/img/plex, no token).
"""

from __future__ import annotations

import json
import re
import logging
import os
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote

from flask import Blueprint, jsonify, request

from app import art_warm, detail_routes, first_run
from app.paths import atomic_write_json, read_text

logger = logging.getLogger(__name__)
bp = Blueprint('home_rails', __name__)

RAIL_TYPES = ('movie', 'show')
RAIL_DEFAULT_SORT = 'addedAt:desc'
RAIL_SORTS = frozenset({
    'addedAt:desc',
    'audienceRating:desc',
    'originallyAvailableAt:desc',
    'titleSort:asc',
    'titleSort:desc',
    'lastViewedAt:desc',
    'viewCount:desc',
    'random',
})
CONTINUE_LIMIT = 20
RAIL_LIMIT = 20
POSTER_W = 300
WIDE_W = 480
# v251: /api/home answers within this budget (from the request's start) with every rail that is ready; a rail
# that fails or is still loading is left out, never held for. The phone gives up at 7 s (HomePage), so
# 6 s leaves a second for the response to reach it.
HOME_DEADLINE_S = 6.0
# Rail fetches run side by side, one worker each (with fewer workers, the network-bound Trakt rails queued
# behind the Plex rails and missed the 6 s budget); more rails than this share workers.
HOME_MAX_WORKERS = 12

_cfg: Dict[str, Any] = {}
_lock = threading.Lock()


# Prod's Trakt rails (exploreRails.ts): id, title, card type, prod endpoint.
TRAKT_RAILS = (
    ('trakt_movies', 'Trending Movies', 'movie', '/api/trakt/movies/trending'),
    ('trakt_shows', 'Trending Shows', 'show', '/api/trakt/shows/trending'),
    ('trakt_anticipated_movies', 'Anticipated Movies', 'movie', '/api/trakt/movies/anticipated'),
    ('trakt_anticipated_shows', 'Anticipated Shows', 'show', '/api/trakt/shows/anticipated'),
)
TRAKT_IDS = frozenset(r[0] for r in TRAKT_RAILS)
# v208: prod's Home Watchlist rail (homeRails.ts 'Watchlist'), from the native watchlist.
WATCHLIST_ID = 'watchlist'
# v254: What you're missing (app/daily_missing), a regular rail: same switch, same drag order, last by default.
WYM_ID = 'what_youre_missing'
WYM_TITLE = "What you're missing"
KEEP_IDS = TRAKT_IDS | {WATCHLIST_ID, WYM_ID}
WATCHLIST_LIMIT = 25  # prod useHomeRails: slice(0, 25)
TMDB_POSTER = 'https://image.tmdb.org/t/p/w342'


# The proxy's exact art pattern (main._PLEX_IMG_PATH, art only): anything else never reaches a card.
_ART_PATH = re.compile(r'/library/metadata/[0-9]+/art(?:/[0-9]+)?', re.ASCII)

def init(*, get_plex: Callable[[], Any], get_current_user: Callable[[], Optional[dict]],
         trakt_connected: Callable[[], bool] = lambda: False,
         fetch_trakt: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
         owned_lookup: Optional[Callable[[int, str], Optional[Dict[str, Any]]]] = None,
         logo_cached: Optional[Callable[[int, str], Any]] = None,
         logo_warm: Optional[Callable[..., Dict[Any, Any]]] = None,
         wl_annotate: Optional[Callable[..., None]] = None):
    _cfg.update(wl_annotate=wl_annotate, get_plex=get_plex, get_current_user=get_current_user,
                trakt_connected=trakt_connected, fetch_trakt=fetch_trakt,
                owned_lookup=owned_lookup, logo_cached=logo_cached, logo_warm=logo_warm)


# cw-logo: Continue Watching waits at most this long for logos it doesn't have cached yet (resolved in parallel by a
# bounded pool); every other rail takes only what is cached and warms the rest in the background for the next load.
CW_LOGO_BUDGET_S = 0.35
TMDB_LOGO_BASE = 'https://image.tmdb.org/t/p/original'


def _logo_target(card: Dict[str, Any]):
    tid = card.get('tmdb_hint') or card.get('tmdb_id')
    try:
        tid = int(tid) if tid else None
    except (TypeError, ValueError):
        tid = None
    if not tid:
        return None
    return tid, ('movie' if card.get('type') == 'movie' else 'tv')


def with_logos(cards: List[Dict[str, Any]], wait_s: float = 0.0) -> List[Dict[str, Any]]:
    """Copies of the cards with `clearlogo_url` (the TMDb logo the sheet would resolve) where it is known: from the
    server's logo cache, else from a background warm awaited at most `wait_s` in total. A card whose logo isn't known
    yet carries none (the sheet resolves it as before); a known 'no logo' carries `has_logo: False`."""
    cached, warm = _cfg.get('logo_cached'), _cfg.get('logo_warm')
    if not cached or not cards:
        return cards
    out, missing = [], {}
    for c in cards:
        t = _logo_target(c) if isinstance(c, dict) else None
        if not t:
            out.append(c); continue
        try:
            known, path = cached(*t)
        except Exception:  # noqa: BLE001
            known, path = False, None
        c = dict(c)
        if known:
            if path:
                c['clearlogo_url'] = TMDB_LOGO_BASE + path
            else:
                c['has_logo'] = False
        else:
            missing.setdefault(t, []).append(c)
        out.append(c)
    if missing and warm:
        try:
            futs = warm(list(missing))
        except Exception:  # noqa: BLE001
            futs = {}
        if wait_s > 0 and futs:
            from concurrent.futures import wait as _wait
            _wait(list(futs.values()), timeout=wait_s)
            for t, cs in missing.items():
                try:
                    known, path = cached(*t)
                except Exception:  # noqa: BLE001
                    known, path = False, None
                for c in cs:
                    if known and path:
                        c['clearlogo_url'] = TMDB_LOGO_BASE + path
                    elif known:
                        c['has_logo'] = False
    return out


def owned_card(card: Dict[str, Any]) -> Dict[str, Any]:
    """A TMDb-keyed card (Trakt, Watchlist, What you're missing) for a title in the Plex library, marked as owned at
    serve time: its Plex `rating_key` and `art_path` (the proxy's art pattern only; never a token or a full URL),
    so the popup opens by the Plex key on the Plex art from the tap, whatever the client's own checks did. A copy;
    the saved card is untouched (ownership is read fresh on every load)."""
    look = _cfg.get('owned_lookup')
    tid = card.get('tmdb_id') if isinstance(card, dict) else None
    if not look or not tid or str(card.get('key') or '').isdigit():
        return card
    try:
        hit = look(tid, 'movie' if card.get('type') == 'movie' else 'show')
    except Exception:  # noqa: BLE001 - ownership is a hint here; a failed lookup leaves the card as it was
        hit = None
    if not hit or not hit.get('rating_key'):
        return card
    rk = int(hit['rating_key'])
    art = str(hit.get('art') or '')
    art = art if _ART_PATH.fullmatch(art) else f'/library/metadata/{rk}/art'
    return {**card, 'rating_key': rk, 'owned': True, 'art_path': art}


def extra_rails() -> List[Dict[str, Any]]:
    """Trakt rails plus the native Watchlist rail and (v254) What you're missing, which comes last so
    a saved arrangement picks it up at the end without moving the other rails."""
    out = trakt_rails()
    out.append({'id': WATCHLIST_ID, 'title': 'Watchlist', 'type': 'movie', 'source': 'watchlist'})
    out.append({'id': WYM_ID, 'title': WYM_TITLE, 'type': 'movie', 'source': 'wym'})
    return out


def wym_items() -> List[Dict[str, Any]]:
    """Today's What you're missing slate as Home cards (the pool is built in the background, never here; the
    Plex ownership check uses its cached index so the rail fits the Home budget)."""
    try:
        from app import daily_missing
        rail = daily_missing.get_rail(cached_owned=True)
    except Exception as e:  # noqa: BLE001 - a rail failing must not break Home
        logger.warning("What you're missing rail failed: %s", type(e).__name__)
        return []
    out = []
    for m in rail.get('movies') or []:
        tid = m.get('tmdb_id')
        if not isinstance(tid, int) or tid <= 0:
            continue
        poster = m.get('poster_path')
        out.append({'key': f'missing-{tid}', 'type': 'movie', 'title': str(m.get('title') or ''),
                    'subtitle': str(m.get('year') or ''), 'tmdb_id': tid,
                    'poster': f'{TMDB_POSTER}{poster}' if isinstance(poster, str) and poster.startswith('/') else None})
    return out


def _can_dismiss() -> bool:
    """The rail's long-press dismiss is the signed-in owner's (the implicit LAN owner gets 401 from the route)."""
    try:
        from app import tv_settings
        return tv_settings._signed_in_owner() is None
    except Exception:  # noqa: BLE001
        return False


def watchlist_items() -> List[Dict[str, Any]]:
    """Prod's rail: soonest digital release first (none last), 25 max, the
    digital-date label under the poster. The date and the poster come from the digital release cache."""
    try:
        from app import movie_watchlist, digital_release_cache as drc
        rows = movie_watchlist.movies()
        drc.enrich_watchlist_items(rows)
    except Exception as e:  # noqa: BLE001 - a rail failing must not break Home
        logger.warning('Watchlist rail failed: %s', type(e).__name__)
        return []
    rows.sort(key=lambda m: (m.get('digital_release_date') is None, m.get('digital_release_date') or ''))
    out = []
    for m in rows[:WATCHLIST_LIMIT]:
        tid, poster = m.get('tmdb_id'), m.get('poster_path')
        out.append({'key': f'watchlist-{tid}', 'type': 'movie', 'title': str(m.get('title') or ''),
                    'subtitle': str(m.get('year') or ''), 'label': m.get('digital_release_label') or None, 'tmdb_id': tid,
                    'poster': f'{TMDB_POSTER}{poster}' if isinstance(poster, str) and poster.startswith('/') else None})
    wl = _cfg.get('wl_annotate')   # wl-images: the store follows the whole watchlist; each card gets `wl_images`
    if wl:
        wl('movie', out, sync_ids=[m.get('tmdb_id') for m in rows if m.get('tmdb_id')])
    return out


def trakt_rails() -> List[Dict[str, Any]]:
    """Trakt rails as list entries, only while Trakt is connected."""
    try:
        on = bool(_cfg.get('trakt_connected', lambda: False)())
    except Exception:
        on = False
    if not on:
        return []
    return [{'id': rid, 'title': title, 'type': kind, 'source': 'trakt'} for rid, title, kind, _ in TRAKT_RAILS]


# v263: each Trakt rail's cards live on disk (home_trakt_rails.json in the data dir), so a restart or a cold Trakt
# cache never starts Home from nothing. Fresh for RAIL_FRESH_S (prod's 15-minute Trakt cache); after that the
# saved cards are still served at once while one background refresh per rail fetches new ones. A rail with no
# saved cards yet is fetched in the background too: Home waits for it only up to its 6 s budget, and a fetch
# that misses the budget keeps going and fills the rail for the next load. Cards only; never the client ID.
RAIL_FRESH_S = 15 * 60
TRAKT_FILE = 'home_trakt_rails.json'
WARM_DELAY_S = 8                    # boot: the same startup delay as What you're missing's pool refresher

_trakt_saved: Dict[str, Dict[str, Any]] = {}       # rail id -> {'at': epoch seconds, 'cards': [...]}
_trakt_state = {'loaded': False, 'gen': 0, 'warm_started': False}
_trakt_inflight: Dict[str, Future] = {}


def _trakt_path():
    return first_run.data_dir() / TRAKT_FILE


def _load_trakt_locked() -> None:
    if _trakt_state['loaded']:
        return
    _trakt_state['loaded'] = True
    try:
        raw = json.loads(_trakt_path().read_text())
    except (FileNotFoundError, ValueError, OSError):
        return
    if not isinstance(raw, dict):
        return
    for rid, entry in raw.items():
        if rid not in TRAKT_IDS or not isinstance(entry, dict):
            continue
        cards, at = entry.get('cards'), entry.get('at')
        if isinstance(cards, list) and cards and isinstance(at, (int, float)):
            _trakt_saved[rid] = {'at': float(at), 'cards': [c for c in cards if isinstance(c, dict)]}


def _save_trakt_locked() -> None:
    p = _trakt_path()
    tmp = p.with_suffix('.tmp')
    try:
        tmp.write_text(json.dumps(_trakt_saved))
        os.chmod(tmp, 0o600)
        tmp.replace(p)
    except OSError as e:
        logger.warning('Home: Trakt rails not saved (%s)', type(e).__name__)


def clear_trakt_last() -> None:
    """A Connectors save or remove: no old cards survive a changed or removed client ID (memory and disk); a
    refresh still running for the old ID is discarded."""
    with _lock:
        _trakt_state['gen'] += 1
        _trakt_state['loaded'] = True
        _trakt_saved.clear()
        _trakt_inflight.clear()
        try:
            _trakt_path().unlink()
        except OSError:
            pass


def _entry(rail_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        _load_trakt_locked()
        got = _trakt_saved.get(rail_id)
        return {'at': got['at'], 'cards': list(got['cards'])} if got else None


def trakt_last(rail_id: str) -> Optional[List[Dict[str, Any]]]:
    got = _entry(rail_id)
    return got['cards'] if got else None


def _fetch_cards(rail_id: str) -> List[Dict[str, Any]]:
    """Cards for a Trakt rail from prod's endpoint output. Tapping one opens the TMDB detail popup (tmdb_id);
    no Plex rating key. Raises when the fetch fails."""
    fetch = _cfg.get('fetch_trakt')
    kind = next((k for rid, _, k, _ in TRAKT_RAILS if rid == rail_id), None)
    if not fetch or not kind:
        return []
    raw = fetch(rail_id) or []
    if not isinstance(raw, list):
        logger.warning('Trakt rail %s: unexpected answer (%s)', rail_id, type(raw).__name__)
        raw = []
    out = []
    for it in raw[:RAIL_LIMIT]:
        tmdb_id = it.get('tmdb_id') if isinstance(it, dict) else None
        if not isinstance(tmdb_id, int) or tmdb_id <= 0:
            continue
        poster = it.get('poster_path')
        out.append({'key': f'tmdb-{kind}-{tmdb_id}', 'type': kind, 'title': str(it.get('title') or ''),
                    'subtitle': str(it.get('year') or ''), 'tmdb_id': tmdb_id,
                    'poster': f'{TMDB_POSTER}{poster}' if isinstance(poster, str) and poster.startswith('/') else None})
    if not out and raw:
        logger.warning('Trakt rail %s: %d item(s), none with a TMDB id', rail_id, len(raw))
    return out


def refresh_trakt(rail_id: str) -> Future:
    """One background fetch per rail at a time (a second caller gets the same future). Good cards are saved
    (memory and disk); a failure is logged and keeps the saved cards. The future answers the new cards, or
    raises the fetch's error."""
    with _lock:
        running = _trakt_inflight.get(rail_id)
        if running is not None and not running.done():
            return running
        fut: Future = Future()
        _trakt_inflight[rail_id] = fut
        gen = _trakt_state['gen']

    def done() -> None:
        with _lock:
            if _trakt_inflight.get(rail_id) is fut:
                _trakt_inflight.pop(rail_id, None)

    def work():
        t0 = time.monotonic()
        try:
            cards = _fetch_cards(rail_id)
        except Exception as e:  # noqa: BLE001 - a rail failing must not break Home
            logger.debug('Trakt rail %s: fetch failed after %.0f ms (%s)', rail_id, (time.monotonic() - t0) * 1000,
                         type(e).__name__)
            last = trakt_last(rail_id)
            logger.warning('Trakt rail %s failed: %s%s', rail_id, type(e).__name__,
                           f'; showing its last {len(last)} cards' if last else '')
            done()
            fut.set_exception(e)
            return
        logger.debug('Trakt rail %s: fetched %d cards in %.0f ms', rail_id, len(cards), (time.monotonic() - t0) * 1000)
        if cards:
            with _lock:
                if _trakt_state['gen'] == gen:                  # not from a client ID removed meanwhile
                    _load_trakt_locked()
                    _trakt_saved[rail_id] = {'at': time.time(), 'cards': list(cards)}
                    _save_trakt_locked()
        done()
        fut.set_result(cards)

    threading.Thread(target=work, name=f'trakt-rail-{rail_id}', daemon=True).start()
    return fut


def trakt_for_home(rail_id: str):
    """(cards, None) when the rail has saved cards (a stale set also starts a background refresh), else
    (None, future) for the background fetch Home may wait on until its deadline."""
    got = _entry(rail_id)
    age = time.time() - got['at'] if got else None
    if got and age < RAIL_FRESH_S:
        logger.debug('Trakt rail %s: cache hit (%d cards, %.0f s old)', rail_id, len(got['cards']), age)
        return got['cards'], None
    fut = refresh_trakt(rail_id)
    if got:
        logger.debug('Trakt rail %s: cache stale (%d cards, %.0f s old); refreshing in the background',
                     rail_id, len(got['cards']), age)
        return got['cards'], None
    logger.debug('Trakt rail %s: cache miss; fetching', rail_id)
    return None, fut


def warm_trakt() -> List[str]:
    """Boot: start a background refresh for each shown Trakt rail with no fresh saved cards."""
    try:
        on = bool(_cfg.get('trakt_connected', lambda: False)())
    except Exception:  # noqa: BLE001
        on = False
    if not on or not _cfg.get('fetch_trakt'):
        return []
    hidden = set(load_prefs().get('hidden') or [])
    started = []
    for rid, _, _, _ in TRAKT_RAILS:
        got = _entry(rid)
        if rid in hidden or (got and time.time() - got['at'] < RAIL_FRESH_S):
            continue
        refresh_trakt(rid)
        started.append(rid)
    if started:
        logger.info('Home: warming Trakt rails %s', ', '.join(started))
    return started


def start_trakt_warm() -> bool:
    """Once per process, after WARM_DELAY_S: warm_trakt(). Reads Trakt, TMDb and OMDb and writes only its JSON
    in the data dir (instance.DATA_DIR_ONLY), like What you're missing's pool refresher."""
    from app import instance
    with _lock:
        if _trakt_state['warm_started'] or not instance.data_dir_only('home_trakt_rails'):
            return False
        _trakt_state['warm_started'] = True

    def run():
        time.sleep(WARM_DELAY_S)
        try:
            warm_trakt()
        except Exception as e:  # noqa: BLE001
            logger.warning('Home: Trakt warm-up failed: %s', type(e).__name__)
    threading.Thread(target=run, name='home-trakt-warm', daemon=True).start()
    return True


# ---------------------------------------------------------------------------
# Saved choice: {"order": [section ids], "hidden": [section ids]}
# ---------------------------------------------------------------------------

def _prefs_path():
    return first_run.data_dir() / 'home_libraries.json'


def load_prefs() -> Dict[str, Any]:
    try:
        raw = json.loads(read_text(_prefs_path()))
    except (OSError, ValueError):
        return {'order': [], 'hidden': []}
    if not isinstance(raw, dict):
        return {'order': [], 'hidden': []}
    clean = lambda v: [str(x) for x in v if isinstance(x, (str, int))] if isinstance(v, list) else []
    out: Dict[str, Any] = {'order': clean(raw.get('order')), 'hidden': clean(raw.get('hidden'))}
    raw_titles = raw.get('titles')
    if isinstance(raw_titles, dict):
        titles = {
            str(k)[:32]: v.strip()[:60]
            for k, v in raw_titles.items()
            if isinstance(k, (str, int)) and isinstance(v, str) and v.strip()
        }
        if titles:
            out['titles'] = titles
    raw_sorts = raw.get('sorts')
    if isinstance(raw_sorts, dict):
        sorts = {
            str(k)[:32]: v
            for k, v in raw_sorts.items()
            if isinstance(k, (str, int)) and isinstance(v, str) and v in RAIL_SORTS and v != RAIL_DEFAULT_SORT
        }
        if sorts:
            out['sorts'] = sorts
    return out


def save_prefs(prefs: Dict[str, Any]) -> None:
    atomic_write_json(_prefs_path(), prefs, mode=0o600, indent=2)


def arrange(sections: List[Dict[str, Any]], prefs: Dict[str, Any],
            extra: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Movie and show libraries plus any *extra* rails (Trakt) in one saved
    order (new ones last: Plex's order, then the extras), each with
    enabled = not hidden. All on by default. Custom rail titles from prefs['titles']
    override the displayed title while preserving default_title."""
    usable = [s for s in sections if s.get('type') in RAIL_TYPES] + list(extra or [])
    rank = {sid: i for i, sid in enumerate(prefs.get('order') or [])}
    hidden = set(prefs.get('hidden') or [])
    titles = prefs.get('titles') if isinstance(prefs.get('titles'), dict) else {}
    sorts = prefs.get('sorts') if isinstance(prefs.get('sorts'), dict) else {}
    indexed = list(enumerate(usable))
    indexed.sort(key=lambda t: (rank.get(str(t[1]['id']), len(rank) + t[0])))
    out: List[Dict[str, Any]] = []
    for _, s in indexed:
        sid = str(s['id'])
        source = s.get('source', 'plex')
        default_title = str(s.get('title', ''))
        custom = titles.get(sid) if isinstance(titles.get(sid), str) else None
        custom = custom.strip()[:60] if custom and custom.strip() else None
        sort = sorts.get(sid) if source == 'plex' and isinstance(sorts.get(sid), str) else None
        sort = sort if sort in RAIL_SORTS and sort != RAIL_DEFAULT_SORT else None
        row: Dict[str, Any] = {
            'id': sid,
            'title': custom or default_title,
            'default_title': default_title,
            'type': s['type'],
            'source': source,
            'enabled': sid not in hidden,
        }
        if custom:
            row['custom_title'] = custom
        if sort:
            row['sort'] = sort
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# Plex
# ---------------------------------------------------------------------------

def _img(path: Optional[str], width: int) -> Optional[str]:
    if not path or not str(path).startswith(('/library/', '/photo/')):
        return None
    # Full path under the URL base, so the browser can use it as is.
    from flask import current_app
    base = (current_app.config.get('URL_BASE') or '').rstrip('/')
    return f"{base}/api/img/plex?url={quote(path, safe='')}&w={width}"


def _sections(plex) -> List[Dict[str, Any]]:
    return _sections_or_none(plex) or []


# Connecting is quick on a LAN; only a switched-off or unplugged Plex machine never answers the connect. Without
# its own short limit every Home load waited the full 8 s there (Dec 2026), past the phone splash's 7 s cap. A Plex
# that is reachable but slow still gets the whole read time.
SECTIONS_TIMEOUT_S = (2, 8)     # (connect, read), as requests takes it


def _sections_or_none(plex) -> Optional[List[Dict[str, Any]]]:
    """None when Plex doesn't answer, so Home can say "Can't reach Plex"."""
    root = plex._get('/library/sections', timeout=SECTIONS_TIMEOUT_S)
    if root is None:
        return None
    return [{'id': d.get('key', ''), 'title': d.get('title', ''), 'type': d.get('type', '')}
            for d in root.findall('./Directory') if d.get('key')]


def _tmdb_hint(el: ET.Element, kind: str, show_key: Optional[str]) -> Optional[int]:
    """The TMDb id of the title a card opens: a movie's/show's own Guid tags (includeGuids) or legacy agent guid; an
    episode's or season's show from the TV index (show ratingKey -> ids) or its legacy grandparent/parent guid."""
    from app import tv_plex
    try:
        if kind in ('movie', 'show'):
            return tv_plex.show_ids(el.get('guid'), [g.get('id') for g in el.findall('Guid') if g.get('id')])[0]
        if kind in ('episode', 'season') and show_key:
            known = tv_plex._shows.get(str(show_key))
            if known and known[0]:
                return known[0]
            return tv_plex.show_ids(el.get('grandparentGuid') if kind == 'episode' else el.get('parentGuid'))[0]
    except Exception:  # noqa: BLE001 - a hint only; the sheet resolves the id itself
        return None
    return None


_UB_KEYS = ('topLeft', 'topRight', 'bottomRight', 'bottomLeft')


def _ultrablur_of(el: Optional[ET.Element]) -> Optional[Dict[str, str]]:
    """Plex's four corner colours ('#rrggbb') from an <UltraBlurColors> element, or None unless all four are valid."""
    if el is None:
        return None
    out = {}
    for k in _UB_KEYS:
        raw = el.get(k, '')
        if not re.fullmatch(r'[0-9a-fA-F]{6}', raw):
            return None
        out[k] = f'#{raw.lower()}'
    return out


def with_colors(card: Dict[str, Any]) -> Dict[str, Any]:
    """A card without Plex's colours gets the ones the server already holds for the title its tap opens (memory
    only, never a request): Plex's for a library title, Plex's render of the TMDb backdrop for any other."""
    if not isinstance(card, dict) or card.get('ultrablur'):
        return card
    from app import ultrablur_routes as ub
    colors = None
    rk = card.get('show_key') or card.get('rating_key') or (card.get('key') if str(card.get('key') or '').isdigit() else None)
    if rk and str(rk).isdigit():
        hit = ub._ultrablur_cache.get(int(rk))
        if hit and time.time() - hit['ts'] < ub._ULTRABLUR_TTL:
            colors = hit['colors']
    elif card.get('tmdb_id'):
        colors = ub.tmdb_colors_cached('movie' if card.get('type') == 'movie' else 'tv', card['tmdb_id'])
    if not colors or not all(isinstance(colors.get(k), str) and re.fullmatch(r'#[0-9a-fA-F]{6}', colors[k]) for k in _UB_KEYS):
        return card
    return {**card, 'ultrablur': {k: colors[k].lower() for k in _UB_KEYS}}


def _fill_missing_colors(cw_items: List[Dict[str, Any]], rails: List[Dict[str, Any]]) -> None:
    """Titles on Home whose colours the server doesn't hold (an episode's show, an owned TMDb card, a title outside the
    library): read in the background, for the next load."""
    from app import ultrablur_routes as ub
    keys, tmdb = [], []
    for c in [*cw_items, *(c for r in rails for c in r['items'])]:
        if isinstance(c, dict) and not c.get('ultrablur'):
            rk = c.get('show_key') or c.get('rating_key')
            if rk:
                keys.append(rk)
            elif not str(c.get('key') or '').isdigit() and isinstance(c.get('tmdb_id'), int) and c['tmdb_id'] > 0:
                tmdb.append(('movie' if c.get('type') == 'movie' else 'tv', c['tmdb_id']))
    ub.fill_colors_later(keys)
    ub.fill_tmdb_colors_later(tmdb)


def _card_phase1_meta(el: ET.Element, kind: str) -> Dict[str, Any]:
    """Basic Phase-1 modal metadata already present on a Plex <Video>/<Directory> element."""
    meta: Dict[str, Any] = {}
    cr = (el.get('contentRating') or '').strip()
    if cr:
        meta['content_rating'] = cr
    genres = [g.get('tag', '').strip() for g in el.findall('Genre') if (g.get('tag') or '').strip()]
    if genres:
        meta['genres'] = genres[:2]
    if kind == 'movie':
        dur = int(el.get('duration') or 0)
        if dur > 0:
            meta['duration_ms'] = dur
    else:
        studio = (el.get('studio') or '').strip()
        if studio:
            meta['network'] = studio
        cc = int(el.get('childCount') or 0)
        if cc > 0:
            meta['seasons_count'] = cc
    return meta


def _card(el: ET.Element, wide: bool = False) -> Optional[Dict[str, Any]]:
    """A rail card from a Plex <Video> or <Directory>."""
    kind = el.get('type', '')
    key = el.get('ratingKey')
    if not key:
        return None
    title = el.get('title', '')
    show_key = None
    subtitle = el.get('year', '') or ''
    poster = el.get('thumb')
    if kind == 'episode':
        title = el.get('grandparentTitle') or title
        s, e = el.get('parentIndex'), el.get('index')
        subtitle = f'S{s} E{e}' if s and e else el.get('title', '')
        poster = el.get('grandparentThumb') or el.get('parentThumb') or poster
        show_key = el.get('grandparentRatingKey')
    elif kind == 'season':
        title = el.get('parentTitle') or title
        subtitle = el.get('title', '')
        poster = el.get('parentThumb') or poster
        show_key = el.get('parentRatingKey')
    card: Dict[str, Any] = {
        'key': key, 'type': kind, 'title': title, 'subtitle': subtitle,
        'poster': _img(poster, POSTER_W),
    }
    # Tapping a card opens the detail popup: episodes and seasons open their show.
    if show_key:
        card['show_key'] = show_key
    # cw-logo: the TMDb id of what the tap opens (the movie, or the episode's/season's show), so the open starts the
    # clearlogo and TMDb details at the tap like a search row does (Plex's validated id still decides). Never an
    # episode's own id. None when Plex names no TMDb id (the sheet then resolves it from the Plex details as before).
    hint = _tmdb_hint(el, kind, show_key)
    if hint:
        card['tmdb_hint'] = hint
    if kind == 'episode' and el.get('parentIndex') and el.get('index'):
        card['season'], card['episode'] = int(el.get('parentIndex')), int(el.get('index'))
    # The sheet's Plex art (its raw path, as the detail answer names it): a tap starts loading it at once.
    art_path = el.get('grandparentArt') if kind == 'episode' else (el.get('parentArt') if kind == 'season' else el.get('art'))
    if art_path and _ART_PATH.fullmatch(str(art_path)):
        card['art_path'] = art_path
    # Plex's UltraBlurColors for the title the tap opens: the popup draws its blur from them on its first frame.
    # A movie's or show's own only: an episode's or season's are its own art's, not its show's.
    if kind in ('movie', 'show'):
        ub = _ultrablur_of(el.find('UltraBlurColors'))
        if ub:
            card['ultrablur'] = ub
        card.update(_card_phase1_meta(el, kind))
    if wide:
        card['art'] = _img(el.get('art') or el.get('grandparentArt'), WIDE_W)
        duration = int(el.get('duration') or 0)
        offset = int(el.get('viewOffset') or 0)
        card['progress'] = round(offset / duration, 3) if duration > 0 else 0
    return card


def _items(root: Optional[ET.Element], wide: bool = False) -> List[Dict[str, Any]]:
    if root is None:
        return []
    out = []
    for el in list(root):
        if el.tag in ('Video', 'Directory'):
            c = _card(el, wide)
            if c:
                out.append(c)
    return out


def continue_watching(plex) -> List[Dict[str, Any]]:
    return _items(plex._get('/library/onDeck', params={'X-Plex-Container-Start': 0, 'includeGuids': 1,
                                                       'X-Plex-Container-Size': CONTINUE_LIMIT}, timeout=10),
                  wide=True)


def _one_card_per_show(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Library TV rail: one card per show (newest first). Never one card per episode.

    Episodes group by show_key (grandparentRatingKey) if truthy, else title.
    Non-episode cards (movie / season / show) pass through uniquely by key.
    """
    out: List[Dict[str, Any]] = []
    seen = set()
    for c in items:
        if c.get('type') == 'episode':
            sk = c.get('show_key')
            title = (c.get('title') or '').strip()
            if sk:
                key = ('rk', str(sk))
            elif title:
                key = ('title', title.casefold())
            else:
                continue
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
        else:
            k = ('item', c.get('key'))
            if k in seen:
                continue
            seen.add(k)
            out.append(c)
        if len(out) >= RAIL_LIMIT:
            break
    return out


def recently_added(plex, section_id: str, section_type: str = '') -> List[Dict[str, Any]]:
    # Show libraries: pull a wider window then collapse to one card per show.
    size = 50 if section_type == 'show' else RAIL_LIMIT
    items = _items(plex._get(f'/library/sections/{quote(str(section_id), safe="")}/recentlyAdded',
                             params={'X-Plex-Container-Start': 0, 'X-Plex-Container-Size': size},
                             timeout=10))
    if section_type == 'show':
        return _one_card_per_show(items)
    return items[:RAIL_LIMIT]


def rail_items(plex, section_id: str, section_type: str = '', sort: Optional[str] = None) -> List[Dict[str, Any]]:
    """Items for one Plex library rail, using the saved sort or /recentlyAdded by default."""
    if not sort or sort == RAIL_DEFAULT_SORT or sort not in RAIL_SORTS:
        return recently_added(plex, section_id, section_type)
    params = {
        'type': 1 if section_type == 'movie' else 2,
        'sort': sort,
        'X-Plex-Container-Start': 0,
        'X-Plex-Container-Size': RAIL_LIMIT,
        'includeGuids': 1,
    }
    return _items(plex._get(f'/library/sections/{quote(str(section_id), safe="")}/all',
                            params=params, timeout=10))[:RAIL_LIMIT]


def _plex():
    plex = _cfg['get_plex']()
    if plex is None or not getattr(plex, 'is_configured', False):
        return None
    return plex


# ---------------------------------------------------------------------------
# Routes (sign-in required: the app's auth gate runs first; checked again here)
# ---------------------------------------------------------------------------

def _need_user():
    user = _cfg['get_current_user']()
    if not user:
        return None, (jsonify({'error': 'Authentication required', 'sign_in': True}), 401)
    return user, None


@bp.route('/api/home', methods=['GET'])
def home():
    _, err = _need_user()
    if err:
        return err
    start = time.monotonic()
    plex = _plex()
    sections = _sections_or_none(plex) if plex is not None else None
    if sections is None:
        return jsonify({'continue_watching': [], 'rails': [], 'plex': False})
    libs = [l for l in arrange(sections, load_prefs(), extra_rails()) if l['enabled']]
    from flask import current_app
    flask_app = current_app._get_current_object()

    def in_app(fn, *args):
        # Worker threads need the app context (image URLs read URL_BASE).
        with flask_app.app_context():
            return fn(*args)

    deadline = start + HOME_DEADLINE_S
    dropped: List[str] = []

    def take(rid: str, fut, source: str = 'plex'):
        try:
            return fut.result(timeout=max(0.0, deadline - time.monotonic()))
        except Exception as e:  # noqa: BLE001 - a failed or slow rail is dropped, never fails Home
            last = trakt_last(rid) if source == 'trakt' else None
            if source == 'trakt' and not isinstance(e, TimeoutError):
                return last or []                           # a failed Trakt fetch (logged): last cards or empty
            if last:                                        # a slow Trakt fetch: its last good cards
                logger.info('Home: rail %s still loading (%s); showing its last cards', rid, type(e).__name__ or 'error')
                return last
            dropped.append(rid)
            logger.info('Home: rail %s dropped (%s)', rid, type(e).__name__ or 'error')
            return None

    def _trakt_future(rid: str) -> Future:
        # v263: saved cards at once (a stale set refreshes in the background); none saved: the background
        # fetch, which keeps going past the deadline and fills the rail for the next load
        cards, fut = trakt_for_home(rid)
        if fut is None:
            fut = Future()
            fut.set_result(cards)
        return fut

    pool = ThreadPoolExecutor(max_workers=min(HOME_MAX_WORKERS, len(libs) + 1))
    try:
        cw = pool.submit(in_app, continue_watching, plex)
        rails = [(l, _trakt_future(l['id']) if l['source'] == 'trakt'
                  else pool.submit(in_app, watchlist_items) if l['source'] == 'watchlist'
                  else pool.submit(in_app, wym_items) if l['source'] == 'wym'
                  else pool.submit(in_app, rail_items, plex, l['id'], l.get('type') or '', l.get('sort'))) for l in libs]
        cw_items = take('continue_watching', cw)
        out_rails = []
        for l, f in rails:
            items = take(l['id'], f, l['source'])
            if items is not None:
                items = [with_colors(owned_card(c)) for c in items]
                rail = {'id': l['id'], 'title': l['title'], 'type': l['type'], 'items': items}
                if l['source'] == 'wym' and items and _can_dismiss():
                    rail['dismiss'] = True
                out_rails.append(rail)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)     # a slow Plex call finishes in the background
    logger.debug('Home: /api/home rails assembled in %.0f ms (%d rails, %d dropped%s)',
                 (time.monotonic() - start) * 1000, len(out_rails), len(dropped),
                 (': ' + ', '.join(dropped)) if dropped else '')
    if cw_items is None and not out_rails and dropped:
        return jsonify({'continue_watching': [], 'rails': [], 'plex': False})
    cw_items = with_meta(with_logos([with_colors(c) for c in cw_items or []], CW_LOGO_BUDGET_S))
    _fill_missing_colors(cw_items, out_rails)
    for r in out_rails:
        r['items'] = with_meta(with_logos(r['items']))
    resp = jsonify({
        'continue_watching': cw_items,
        'rails': out_rails,
        'pills': arrange_pills(load_pill_prefs()),
        'plex': True,
    })
    resp.headers['Cache-Control'] = 'no-store'
    art_warm.warm_home(cw_items, out_rails, plex)      # their images go to the disk cache in the background
    detail_routes.warm_titles(card_titles(cw_items + [i for r in out_rails for i in r.get('items') or []]))
    return resp


def _tmdb_cert(kind: str, data: Dict[str, Any]) -> Optional[str]:
    """US content rating from a cached TMDb movie/TV details dict (memory only)."""
    if kind == 'movie':
        results = (data.get('release_dates') or {}).get('results') or []
        us = next((r for r in results if isinstance(r, dict) and r.get('iso_3166_1') == 'US'), None)
        if us:
            for d in us.get('release_dates') or []:
                cert = (d.get('certification') or '').strip() if isinstance(d, dict) else ''
                if cert:
                    return cert
    else:
        results = (data.get('content_ratings') or {}).get('results') or []
        us = next((r for r in results if isinstance(r, dict) and r.get('iso_3166_1') == 'US'), None)
        if us and isinstance(us.get('rating'), str) and us['rating'].strip():
            return us['rating'].strip()
    return None


def _meta_extra(card: Dict[str, Any], kind: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Build missing Phase-1 metadata fields for one card from a cached TMDb details dict."""
    extra: Dict[str, Any] = {}
    if not card.get('genres'):
        gs = [g.get('name', '').strip() for g in (data.get('genres') or []) if isinstance(g, dict) and (g.get('name') or '').strip()]
        if gs:
            extra['genres'] = gs[:2]
    if not card.get('content_rating'):
        cert = _tmdb_cert(kind, data)
        if cert:
            extra['content_rating'] = cert
    if kind == 'movie':
        rt = data.get('runtime')
        if not card.get('duration_ms') and isinstance(rt, (int, float)) and rt > 0:
            extra['duration_ms'] = int(rt) * 60_000
    else:
        ns = data.get('number_of_seasons')
        if not card.get('seasons_count') and isinstance(ns, int) and ns > 0:
            extra['seasons_count'] = ns
        nets = data.get('networks') or []
        if not card.get('network') and nets and isinstance(nets[0], dict) and nets[0].get('name'):
            extra['network'] = str(nets[0]['name']).strip()
        sub = card.get('subtitle')
        fa = str(data.get('first_air_date') or '')
        if not card.get('year') and not (isinstance(sub, str) and len(sub) == 4 and sub.isdigit()) and len(fa) >= 4 and fa[:4].isdigit():
            extra['year'] = int(fa[:4])
    bp_path = data.get('backdrop_path')
    if not card.get('art_path') and not card.get('backdrop_path') and isinstance(bp_path, str) and bp_path.startswith('/'):
        extra['backdrop_path'] = bp_path
    return extra


def with_meta(cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Enrich Home cards with basic Phase-1 modal metadata from disk meta_cache (zero network, one SELECT)."""
    if not cards:
        return cards
    from app import meta_cache
    key_map = []
    for c in cards:
        tid = c.get('tmdb_id') or c.get('tmdb_hint') if isinstance(c, dict) else None
        if isinstance(tid, int) and tid > 0:
            kind = 'movie' if c.get('type') == 'movie' else 'tv'
            key_map.append((c, kind, f'tmdb:{kind}:{tid}'))
        else:
            key_map.append((c, None, None))
    keys = [k for _, _, k in key_map if k]
    if not keys:
        return cards
    try:
        cached = meta_cache.store().get_many(keys)
    except Exception:  # noqa: BLE001 - cache read failure must never fail Home
        return cards
    if not cached:
        return cards
    out: List[Dict[str, Any]] = []
    for c, kind, k in key_map:
        d = cached.get(k) if k else None
        if not d or not kind or not isinstance(c, dict):
            out.append(c)
            continue
        extra = _meta_extra(c, kind, d)
        out.append({**c, **extra} if extra else c)
    return out


def card_titles(cards):
    """(kind, TMDb id) of what each card's popup opens (the phone's cardIds: a movie card a movie, anything else its
    show), for the details warm-up."""
    out = []
    for c in cards:
        if not isinstance(c, dict):
            continue
        tid = c.get('tmdb_id') or c.get('tmdb_hint')
        if tid:
            out.append(('movie' if c.get('type') == 'movie' else 'tv', tid))
    return out


@bp.route('/api/home/libraries', methods=['GET'])
def libraries():
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    libs = arrange(_sections(plex) if plex else [], load_prefs(), extra_rails())
    return jsonify({'libraries': libs})


def _parse_library_row(r: Any) -> Optional[tuple[str, bool, Optional[str], Optional[str]]]:
    if not isinstance(r, dict) or not isinstance(r.get('id'), (str, int)) or not isinstance(r.get('enabled'), bool):
        return None
    raw_custom = r.get('custom_title')
    if raw_custom is not None and (not isinstance(raw_custom, str) or len(raw_custom) > 60):
        return None
    raw_sort = r.get('sort')
    if raw_sort is not None and (not isinstance(raw_sort, str) or (raw_sort != '' and raw_sort not in RAIL_SORTS)):
        return None
    sid = str(r['id'])[:32]
    custom = raw_custom.strip()[:60] if isinstance(raw_custom, str) and raw_custom.strip() else None
    sort = raw_sort if isinstance(raw_sort, str) and raw_sort in RAIL_SORTS and raw_sort != RAIL_DEFAULT_SORT else None
    return sid, r['enabled'], custom, sort


def _parse_libraries_put(rows: Any) -> Optional[tuple[List[str], List[str], Dict[str, str], Dict[str, str]]]:
    if not isinstance(rows, list) or len(rows) > 500:
        return None
    order: List[str] = []
    hidden: List[str] = []
    titles: Dict[str, str] = {}
    sorts: Dict[str, str] = {}
    for r in rows:
        parsed = _parse_library_row(r)
        if parsed is None:
            return None
        sid, enabled, custom, sort = parsed
        if sid in order:
            continue
        order.append(sid)
        if not enabled:
            hidden.append(sid)
        if custom:
            titles[sid] = custom
        if sort:
            sorts[sid] = sort
    return order, hidden, titles, sorts


@bp.route('/api/home/libraries', methods=['PUT'])
def save_libraries():
    user, err = _need_user()
    if err:
        return err
    if not user.get('is_admin'):
        return jsonify({'error': 'Admin access required'}), 403
    body = request.get_json(silent=True) or {}
    parsed = _parse_libraries_put(body.get('libraries'))
    if parsed is None:
        return jsonify({'error': 'Invalid libraries'}), 400
    order, hidden, titles, sorts = parsed
    plex = _plex()
    known = {l['id'] for l in arrange(_sections(plex), {'order': [], 'hidden': []})} if plex else set()
    if known:
        # Trakt rails keep their place while Trakt is disconnected; so does Watchlist.
        keep = known | KEEP_IDS
        order = [s for s in order if s in keep]
        hidden = [s for s in hidden if s in keep]
        titles = {s: t for s, t in titles.items() if s in keep}
        sorts = {s: v for s, v in sorts.items() if s in known}
    else:
        sorts = {s: v for s, v in sorts.items() if s not in KEEP_IDS}
    with _lock:
        prefs_out: Dict[str, Any] = {'order': order, 'hidden': hidden}
        if titles:
            prefs_out['titles'] = titles
        if sorts:
            prefs_out['sorts'] = sorts
        save_prefs(prefs_out)
    return jsonify({'libraries': arrange(_sections(plex) if plex else [], load_prefs(), extra_rails())})


# ---------------------------------------------------------------------------
# Home pills (buttons): editable order, visibility, and custom labels
# ---------------------------------------------------------------------------

DEFAULT_PILLS = (
    {'id': 'storage', 'title': 'Storage'},
    {'id': 'popcorn', 'title': 'Popcorn'},
    {'id': 'libraries', 'title': 'Libraries'},
    {'id': 'activity', 'title': 'Activity'},
    {'id': 'tv-calendar', 'title': 'TV Calendar'},
    {'id': 'rooms', 'title': 'Rooms'},
)
PILL_IDS = frozenset(p['id'] for p in DEFAULT_PILLS)


def _pill_prefs_path():
    return first_run.data_dir() / 'home_pills.json'


def load_pill_prefs() -> Dict[str, Any]:
    try:
        raw = json.loads(read_text(_pill_prefs_path()))
    except (OSError, ValueError):
        return {'order': [], 'hidden': []}
    if not isinstance(raw, dict):
        return {'order': [], 'hidden': []}
    clean = lambda v: [str(x) for x in v if isinstance(x, str) and x in PILL_IDS] if isinstance(v, list) else []
    out: Dict[str, Any] = {'order': clean(raw.get('order')), 'hidden': clean(raw.get('hidden'))}
    raw_titles = raw.get('titles')
    if isinstance(raw_titles, dict):
        titles = {
            str(k): v.strip()[:40]
            for k, v in raw_titles.items()
            if isinstance(k, str) and k in PILL_IDS and isinstance(v, str) and v.strip()
        }
        if titles:
            out['titles'] = titles
    return out


def save_pill_prefs(prefs: Dict[str, Any]) -> None:
    atomic_write_json(_pill_prefs_path(), prefs, mode=0o600, indent=2)


def arrange_pills(prefs: Dict[str, Any]) -> List[Dict[str, Any]]:
    rank = {pid: i for i, pid in enumerate(prefs.get('order') or [])}
    hidden = set(prefs.get('hidden') or [])
    titles = prefs.get('titles') if isinstance(prefs.get('titles'), dict) else {}
    indexed = list(enumerate(DEFAULT_PILLS))
    indexed.sort(key=lambda t: rank.get(t[1]['id'], len(rank) + t[0]))
    out: List[Dict[str, Any]] = []
    for _, p in indexed:
        pid = p['id']
        default_title = p['title']
        raw_custom = titles.get(pid)
        custom = raw_custom.strip()[:40] if isinstance(raw_custom, str) and raw_custom.strip() else None
        row: Dict[str, Any] = {
            'id': pid,
            'title': custom or default_title,
            'default_title': default_title,
            'enabled': pid not in hidden,
        }
        if custom:
            row['custom_title'] = custom
        out.append(row)
    return out


def _parse_pills_put(rows: Any) -> Optional[tuple[List[str], List[str], Dict[str, str]]]:
    if not isinstance(rows, list) or len(rows) > 50:
        return None
    order: List[str] = []
    hidden: List[str] = []
    titles: Dict[str, str] = {}
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get('id'), str) or not isinstance(r.get('enabled'), bool):
            return None
        raw_custom = r.get('custom_title')
        if raw_custom is not None and (not isinstance(raw_custom, str) or len(raw_custom) > 40):
            return None
        pid = r['id']
        if pid not in PILL_IDS or pid in order:
            continue
        order.append(pid)
        if not r['enabled']:
            hidden.append(pid)
        if isinstance(raw_custom, str) and raw_custom.strip():
            titles[pid] = raw_custom.strip()[:40]
    return order, hidden, titles


@bp.route('/api/home/pills', methods=['GET'])
def home_pills():
    _, err = _need_user()
    if err:
        return err
    return jsonify({'pills': arrange_pills(load_pill_prefs())})


@bp.route('/api/home/pills', methods=['PUT'])
def save_home_pills():
    user, err = _need_user()
    if err:
        return err
    if not user.get('is_admin'):
        return jsonify({'error': 'Admin access required'}), 403
    body = request.get_json(silent=True) or {}
    parsed = _parse_pills_put(body.get('pills'))
    if parsed is None:
        return jsonify({'error': 'Invalid pills'}), 400
    order, hidden, titles = parsed
    with _lock:
        prefs_out: Dict[str, Any] = {'order': order, 'hidden': hidden}
        if titles:
            prefs_out['titles'] = titles
        save_pill_prefs(prefs_out)
    return jsonify({'pills': arrange_pills(load_pill_prefs())})


BROWSE_SORTS = frozenset({
    'addedAt:desc',
    'titleSort:asc',
    'titleSort:desc',
    'originallyAvailableAt:desc',
    'year:desc',
    'audienceRating:desc',
    'rating:desc',
})
BROWSE_LIMIT_DEFAULT = 60
BROWSE_LIMIT_MAX = 100


def _browse_sections(plex) -> Optional[List[Dict[str, Any]]]:
    """Plex movie/show library sections ordered with enabled Home libraries first (raw Plex titles)."""
    raw = _sections_or_none(plex)
    if raw is None:
        return None
    arranged = [s for s in arrange(raw, load_prefs()) if s.get('type') in RAIL_TYPES]
    enabled = [s for s in arranged if s.get('enabled')]
    other = [s for s in arranged if not s.get('enabled')]
    return [{'id': str(s['id']), 'title': s.get('default_title') or s['title'], 'type': s['type'], 'enabled': bool(s.get('enabled'))}
            for s in (*enabled, *other)]


@bp.route('/api/library/sections', methods=['GET'])
def library_sections():
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    if not plex:
        return jsonify({'error': 'Plex not configured', 'sections': []}), 503
    sections = _browse_sections(plex)
    if sections is None:
        return jsonify({'error': "Can't reach Plex", 'sections': []}), 503
    return jsonify({'sections': sections})


def _browse_letters(plex, section_id: str, section_type: str) -> List[Dict[str, Any]]:
    """Plex's A-Z first-character index with cumulative offsets for instant A-Z jumping."""
    params = {'type': 1 if section_type == 'movie' else 2}
    root = plex._get(f'/library/sections/{quote(str(section_id), safe="")}/firstCharacter', params=params, timeout=8)
    if root is None:
        return []
    out: List[Dict[str, Any]] = []
    offset = 0
    for d in root.findall('./Directory'):
        label = (d.get('title') or '').strip().upper()
        if not label:
            continue
        try:
            count = max(0, int(d.get('size') or 0))
        except ValueError:
            count = 0
        if count <= 0:
            continue
        out.append({'letter': label, 'offset': offset, 'count': count})
        offset += count
    return out


def _csv_digits(raw: Optional[str], limit: int = 12, width: Optional[int] = None) -> List[str]:
    out: List[str] = []
    for part in str(raw or '').split(','):
        tok = part.strip()
        if not tok.isdigit() or (width is not None and len(tok) != width):
            continue
        if tok not in out:
            out.append(tok)
        if len(out) >= limit:
            break
    return out


def _parse_min_rating(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    if 1.0 <= v <= 9.5:
        return f'{v:g}'
    return None


def _parse_browse_args() -> Dict[str, Any]:
    sort = (request.args.get('sort') or 'addedAt:desc').strip()
    if sort not in BROWSE_SORTS:
        sort = 'addedAt:desc'
    try:
        offset = max(0, int(request.args.get('offset') or 0))
    except ValueError:
        offset = 0
    try:
        limit = max(1, min(BROWSE_LIMIT_MAX, int(request.args.get('limit') or BROWSE_LIMIT_DEFAULT)))
    except ValueError:
        limit = BROWSE_LIMIT_DEFAULT
    q = (request.args.get('q') or '').strip()[:80]
    genres = _csv_digits(request.args.get('genre'), limit=10)
    years = _csv_digits(request.args.get('year'), limit=12, width=4)
    decades = _csv_digits(request.args.get('decade'), limit=10, width=4)
    min_rating = _parse_min_rating(request.args.get('min_rating'))
    filtered = bool(q or genres or years or decades or min_rating)
    want_index = request.args.get('include_index') in ('1', 'true') and sort == 'titleSort:asc' and not filtered
    return {
        'sort': sort,
        'offset': offset,
        'limit': limit,
        'q': q,
        'genres': genres,
        'years': years,
        'decades': decades,
        'min_rating': min_rating,
        'want_index': want_index,
    }


def _browse_query_params(sec_type: str, args: Dict[str, Any]) -> List[tuple[str, Any]]:
    params: List[tuple[str, Any]] = [
        ('type', 1 if sec_type == 'movie' else 2),
        ('sort', args['sort']),
        ('X-Plex-Container-Start', args['offset']),
        ('X-Plex-Container-Size', args['limit']),
        ('includeGuids', 1),
    ]
    if args['q']:
        params.append(('title', args['q']))
    for g in args['genres']:
        params.append(('genre', g))
    if args['years']:
        params.append(('year', ','.join(args['years'])))
    if args['decades']:
        params.append(('decade', ','.join(args['decades'])))
    if args['min_rating']:
        params.append(('audienceRating>>', args['min_rating']))
    return params


@bp.route('/api/library/filters/<section_id>', methods=['GET'])
def library_filters(section_id: str):
    """Available genres and years for one Plex library section (for multi-select filter pickers)."""
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    if not plex:
        return jsonify({'error': 'Plex not configured'}), 503
    sections = _browse_sections(plex)
    if sections is None:
        return jsonify({'error': "Can't reach Plex"}), 503
    sec = next((s for s in sections if s['id'] == str(section_id)), None)
    if not sec:
        return jsonify({'error': 'Library not found'}), 404

    t_param = {'type': 1 if sec['type'] == 'movie' else 2}
    sid = quote(str(sec['id']), safe='')
    g_root = plex._get(f'/library/sections/{sid}/genre', params=t_param, timeout=8)
    y_root = plex._get(f'/library/sections/{sid}/year', params=t_param, timeout=8)
    genres = [
        {'id': str(d.get('key')), 'title': str(d.get('title'))}
        for d in (g_root.findall('./Directory') if g_root is not None else [])
        if d.get('key') and d.get('title')
    ]
    max_year = time.gmtime().tm_year + 5
    years = sorted(
        {int(d.get('key')) for d in (y_root.findall('./Directory') if y_root is not None else [])
         if (d.get('key') or '').isdigit() and 1880 <= int(d.get('key')) <= max_year},
        reverse=True,
    )
    return jsonify({'genres': genres, 'years': years})


@bp.route('/api/library/browse/<section_id>', methods=['GET'])
def library_browse(section_id: str):
    _, err = _need_user()
    if err:
        return err
    plex = _plex()
    if not plex:
        return jsonify({'error': 'Plex not configured'}), 503
    sections = _browse_sections(plex)
    if sections is None:
        return jsonify({'error': "Can't reach Plex"}), 503
    sec = next((s for s in sections if s['id'] == str(section_id)), None)
    if not sec:
        return jsonify({'error': 'Library not found'}), 404

    args = _parse_browse_args()
    params = _browse_query_params(sec['type'], args)
    root = plex._get(f'/library/sections/{quote(str(sec["id"]), safe="")}/all', params=params, timeout=12)
    if root is None:
        return jsonify({'error': "Can't reach Plex"}), 503

    try:
        total = int(root.get('totalSize') or 0)
    except ValueError:
        total = 0
    items = [with_colors(c) for c in _items(root)]
    has_more = (args['offset'] + len(items)) < total if total else len(items) == args['limit']
    resp: Dict[str, Any] = {
        'section': sec,
        'items': items,
        'total': total or len(items),
        'offset': args['offset'],
        'limit': args['limit'],
        'has_more': has_more,
    }
    if args['want_index']:
        resp['letters'] = _browse_letters(plex, sec['id'], sec['type'])
    return jsonify(resp)


@bp.route('/api/home/watchlist-ids', methods=['GET'])
def home_watchlist_ids():
    """Movie and TV watchlist TMDb IDs for blue orb badges on Trending / Anticipated rails."""
    _, err = _need_user()
    if err:
        return err
    movies: List[int] = []
    tv: List[int] = []
    try:
        from app import movie_watchlist
        movies = [int(x) for x in movie_watchlist.tmdb_ids() if x]
    except Exception:  # noqa: BLE001 - safe fallback when store isn't initialized
        movies = []
    try:
        from app import tv_store
        with tv_store.connect() as conn:
            tv = [int(r[0]) for r in conn.execute(
                'SELECT DISTINCT tmdb_id FROM series WHERE tmdb_id IS NOT NULL'
            ) if r[0]]
    except Exception:  # noqa: BLE001 - safe fallback when store isn't initialized
        tv = []
    return jsonify({'movies': movies, 'tv': tv})
