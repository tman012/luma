"""What you're missing: the Home rail of well-rated movies the library doesn't have, its dismissed films and its
served history.

Discovery only (NOT an auto-grabber). The rail is dealt from the Missing movies list (automation/wym_full, which
applies the list's rules and leaves out owned, in-flight, watchlisted and dismissed films): a slate that is stable
for the America/New_York calendar day and reshuffles the next morning, preferring titles not served in the last few
days. The rail's own settings (how many, repeats, genres left out, poster) are in automation/wym_store.
This module also holds the ownership and TMDb helpers wym_full shares. Ownership is the Plex movie sections,
in-flight grabs (movie_grabs and grab_origin) and the native movie watchlist.

Writes: only what_youre_missing_{dismissed,served,settings}.json in the data dir. It never adds,
grabs, moves or deletes anything, so it runs as an explicit exemption
(instance.DATA_DIR_ONLY), not through the writes gate.
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import requests

from app.automation import wym_store
from app.paths import atomic_write_json, read_store

logger = logging.getLogger(__name__)

NY = ZoneInfo('America/New_York')

RAIL_ID = 'what_youre_missing'
TITLE = "What you're missing"
TMDB_DETAIL_TIMEOUT_S = 6
SERVED_HISTORY_KEEP_DAYS = 14

_lock = threading.RLock()
_thread_started = False
_mem_key: Optional[Tuple[Any, ...]] = None
_mem_seed_ids: List[int] = []


def _data_dir() -> Path:
    return wym_store.data_dir()


def _dismissed_path() -> Path:
    return _data_dir() / 'what_youre_missing_dismissed.json'


def _served_path() -> Path:
    return _data_dir() / 'what_youre_missing_served.json'


def _today_ny() -> str:
    return datetime.now(NY).strftime('%Y-%m-%d')


def _settings():
    """v259: settings.json as on disk (SettingsFile): reading the connector keys never rewrites it."""
    from app.settings_manager import SettingsFile
    return SettingsFile()


# ------------------------------------------------------------------ outside services (mocked in tests)

def tmdb_key() -> str:
    """Settings > Connectors' TMDb key."""
    try:
        return str(_settings().get('apis.tmdb.api_key', '') or '').strip()
    except Exception:                                    # noqa: BLE001
        return ''


def http_get(url: str, params: Dict[str, Any], headers: Optional[Dict[str, str]] = None, timeout: float = 12):
    return requests.get(url, params=params, headers=headers, timeout=timeout)


def plex_index(cached_only: bool = False) -> Optional[Dict[str, Any]]:
    """Plex's ownership index (every movie section). cached_only: the last one built, never a fresh scan
    (the Home rail stays inside its time budget); a stale one is refreshed in the background."""
    from app.plex_service import plex_service
    if not cached_only:
        return plex_service.ownership_for_grabs()
    idx = getattr(plex_service, '_ownership_index', None)
    age = time.time() - float(getattr(plex_service, '_ownership_index_ts', 0) or 0)
    if not idx or age >= getattr(plex_service, '_OWNERSHIP_TTL', 300):
        _refresh_plex_index_async()
    return idx if idx and idx.get('complete', True) else None


_plex_refresh = {'on': False}


def _refresh_plex_index_async() -> None:
    with _lock:
        if _plex_refresh['on']:
            return
        _plex_refresh['on'] = True

    def go():
        try:
            from app.plex_service import plex_service
            plex_service.build_ownership_index()
        except Exception as e:                           # noqa: BLE001
            logger.warning("What you're missing: Plex index refresh failed: %s", type(e).__name__)
        finally:
            _plex_refresh['on'] = False
    threading.Thread(target=go, name='daily-missing-plex', daemon=True).start()


def in_flight() -> Set[int]:
    """tmdb ids with an active movie grab (movies.db) or a movie in the grab_origin store."""
    from app.automation import gr_select
    return gr_select.in_flight()


def watchlist_ids() -> Set[int]:
    """The native movie watchlist."""
    from app import movie_watchlist
    return {int(x) for x in movie_watchlist.tmdb_ids()}


def _norm(title: str) -> str:
    from app import tv_match
    return tv_match.normalize(title)


# ------------------------------------------------------------------ ownership

def _owned(cached_only: bool = False) -> Dict[str, Any]:
    """{'ids', 'title_years', 'plex_ok'}: every Plex movie section, plus in-flight grabs and the watchlist."""
    ids: Set[int] = set()
    tys: Set[Tuple[str, int]] = set()
    try:
        index = plex_index(cached_only) or {}
    except Exception as e:                               # noqa: BLE001
        logger.warning("What you're missing: Plex ownership unavailable: %s", type(e).__name__)
        index = {}

    def add(e: Any) -> None:
        if not isinstance(e, dict):
            return
        tid = e.get('tmdb_id')
        if tid is not None and str(tid).isdigit():
            ids.add(int(tid))
        if e.get('title') and str(e.get('year') or '').isdigit():
            tys.add((_norm(e['title']), int(e['year'])))

    for tid, e in (index.get('movies_by_tmdb') or {}).items():
        if str(tid).isdigit():
            ids.add(int(tid))
        add(e)
    for e in (index.get('movies') or {}).values():
        add(e)
    for entries in (index.get('movies_by_title') or {}).values():
        for e in entries or []:
            add(e)
    plex_ok = bool(ids or tys)
    for name, fn in (('in-flight grabs', in_flight), ('watchlist', watchlist_ids)):
        try:
            ids |= set(fn() or ())
        except Exception as e:                           # noqa: BLE001
            logger.warning("What you're missing: %s unreadable: %s", name, type(e).__name__)
    return {'ids': ids, 'title_years': tys, 'plex_ok': plex_ok}


def _is_owned(item: Dict[str, Any], own: Dict[str, Any]) -> bool:
    tid = item.get('tmdb_id')
    if tid is not None and int(tid) in own['ids']:
        return True
    y = item.get('year')
    return bool(own['title_years']) and isinstance(y, int) and (_norm(item.get('title') or ''), y) in own['title_years']


class PoolError(Exception):
    """wym_full can't build the Missing movies list; the old list stays."""


def rail_on() -> bool:
    """The one switch is Home screen settings (home_rails' show/hide)."""
    try:
        from app import home_rails
        return home_rails.WYM_ID not in set(home_rails.load_prefs().get('hidden') or [])
    except Exception:                                    # noqa: BLE001
        return True


def status() -> Dict[str, Any]:
    """v384: the rail deals from the Missing movies list, so its status is the list's (automation/wym_full):
    pool_size is how many films the rail can deal from today. next_rebuild stays for old clients (None)."""
    from app.automation import wym_full
    st = wym_full.status()
    size = 0
    try:
        listed = wym_full.serve({})                      # like the list's card: reads Plex once if the index is cold
        size = len([c for c in listed.get('movies') or [] if _rail_ok(c, wym_store.settings())])
    except Exception:                                    # noqa: BLE001
        logger.warning("What you're missing: list size unknown")
    return {
        'on_home': rail_on(),
        'building': bool(st.get('building')),
        'last_rebuilt': st.get('built_at_iso'),
        'pool_size': size,
        'next_rebuild': None,
        'error': st.get('error'),
    }


def start_daily_missing_thread() -> bool:
    """The Missing movies list's refresher (automation/wym_full), which the Home rail deals from. Runs on every
    instance, minimal builds included: it only reads Plex, IMDb's datasets and TMDb and writes its own JSON in the
    data dir (instance.DATA_DIR_ONLY)."""
    global _thread_started
    from app import instance
    if _thread_started or not instance.data_dir_only('daily_missing'):
        return False
    _thread_started = True
    try:
        from app.automation import wym_full
        wym_full.start_thread()
    except Exception:                                    # noqa: BLE001
        logger.exception("What you're missing (full): refresher didn't start")
    logger.info("What you're missing: list refresher started (Settings > Automation > Missing movies list)")
    return True


# ------------------------------------------------------------------ dismissed

def _dismissed_for_change() -> Dict[str, Any]:
    """The dismissed films. Raises OSError when they can't be read, so a change is never saved over them."""
    data = read_store(_dismissed_path(), logger, lambda raw: isinstance(raw, (dict, list)))
    if isinstance(data, list):                           # a bare list of ids
        data = {'tmdb_ids': data}
    data = data or {}
    ids, items = data.get('tmdb_ids'), data.get('items')
    return {'tmdb_ids': ids if isinstance(ids, list) else [], 'items': items if isinstance(items, dict) else {}}


def _read_dismissed_doc() -> Dict[str, Any]:
    """The dismissed films to show or filter by (none while the file can't be read)."""
    try:
        return _dismissed_for_change()
    except OSError as e:
        logger.warning("What you're missing: dismissed read failed: %s", type(e).__name__)
        return {'tmdb_ids': [], 'items': {}}


def _read_dismissed(doc: Optional[Dict[str, Any]] = None) -> Set[int]:
    """Permanent tmdb_id dismissals (survive restarts/rotation)."""
    out: Set[int] = set()
    for x in (doc or _read_dismissed_doc())['tmdb_ids']:
        try:
            tid = int(x)
        except (TypeError, ValueError):
            continue
        if tid > 0:
            out.add(tid)
    return out


def _write_dismissed(ids: Set[int], items: Dict[str, Any]) -> None:
    atomic_write_json(_dismissed_path(), {
        'tmdb_ids': sorted(int(x) for x in ids),
        'items': {k: v for k, v in items.items() if k.isdigit() and int(k) in ids},
        'updated_at_iso': datetime.now(NY).isoformat(),
    }, indent=2)


def _pool_item(tid: int) -> Optional[Dict[str, Any]]:
    from app.automation import wym_full
    pool = wym_full.read() or {}
    return next((c for c in pool.get('candidates') or [] if c.get('tmdb_id') == tid), None)


def dismiss(tmdb_id: int) -> Dict[str, Any]:
    """Permanently hide a title from What you're missing by tmdb_id."""
    global _mem_seed_ids
    tid = int(tmdb_id)
    if tid <= 0:
        raise ValueError('tmdb_id must be a positive int')
    with _lock:
        doc = _dismissed_for_change()
        ids = _read_dismissed(doc)
        already = tid in ids
        ids.add(tid)
        items = dict(doc['items'])
        meta = _pool_item(tid) or {}
        items.setdefault(str(tid), {'title': meta.get('title') or '', 'year': meta.get('year'),
                                    'poster_path': meta.get('poster_path'), 'at': time.time()})
        _write_dismissed(ids, items)
        if _mem_seed_ids:
            _mem_seed_ids = [x for x in _mem_seed_ids if x != tid]
    logger.info("What you're missing: dismissed tmdb_id=%s (already=%s, total=%d)", tid, already, len(ids))
    return {'ok': True, 'tmdb_id': tid, 'already': already, 'dismissed_count': len(ids)}


def restore(tmdb_id: int) -> Dict[str, Any]:
    """Undo a dismissal (Settings > Automation > Dismissed movies)."""
    global _mem_key
    tid = int(tmdb_id)
    if tid <= 0:
        raise ValueError('tmdb_id must be a positive int')
    with _lock:
        doc = _dismissed_for_change()
        ids = _read_dismissed(doc)
        was = tid in ids
        ids.discard(tid)
        items = {k: v for k, v in doc['items'].items() if k != str(tid)}
        _write_dismissed(ids, items)
        _mem_key = None                                  # it may come back in today's slate
    return {'ok': True, 'tmdb_id': tid, 'restored': was, 'dismissed_count': len(ids)}


def tmdb_title(tid: int) -> Dict[str, Any]:
    """Title, year and poster of a dismissed film the pool no longer has (TMDb)."""
    key = tmdb_key()
    if not key:
        return {}
    try:
        r = http_get(f'https://api.themoviedb.org/3/movie/{tid}', {'api_key': key}, None, TMDB_DETAIL_TIMEOUT_S)
        d = r.json() if r.ok else {}
    except Exception:                                    # noqa: BLE001
        return {}
    rd = str(d.get('release_date') or '')
    return {'title': d.get('title') or '', 'year': int(rd[:4]) if rd[:4].isdigit() else None,
            'poster_path': d.get('poster_path')}


def list_dismissed(lookups: int = 20) -> Dict[str, Any]:
    """Dismissed films, newest first, with title, year and poster."""
    doc = _read_dismissed_doc()
    ids = _read_dismissed(doc)
    out = []
    for tid in ids:
        meta = dict(doc['items'].get(str(tid)) or {})
        if not meta.get('title'):
            p = _pool_item(tid)
            if p:
                meta.update(title=p.get('title'), year=p.get('year'), poster_path=p.get('poster_path'))
            elif lookups > 0:
                lookups -= 1
                meta.update(tmdb_title(tid))
        out.append({'tmdb_id': tid, 'title': meta.get('title') or '', 'year': meta.get('year'),
                    'poster_path': meta.get('poster_path'), 'at': meta.get('at') or 0})
    out.sort(key=lambda m: (-(m['at'] or 0), m['tmdb_id']))
    return {'tmdb_ids': sorted(ids), 'count': len(ids), 'items': out}


# ------------------------------------------------------------------ served history and the slate

def _read_served_history() -> Dict[str, List[int]]:
    """NY-day -> list of tmdb_ids shown that day (persisted across restarts)."""
    path = _served_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        days = (data.get('days') if isinstance(data, dict) else None) or {}
        out: Dict[str, List[int]] = {}
        for day, ids in days.items():
            cleaned = [int(x) for x in (ids or []) if str(x).isdigit() and int(x) > 0]
            if cleaned:
                out[str(day)] = cleaned
        return out
    except Exception as e:                               # noqa: BLE001
        logger.warning("What you're missing: served history read failed: %s", type(e).__name__)
        return {}


def _write_served_history(days: Dict[str, List[int]]) -> None:
    path = _served_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        keep_after = (datetime.now(NY).date() - timedelta(days=SERVED_HISTORY_KEEP_DAYS)).isoformat()
        pruned = {d: ids for d, ids in days.items() if d >= keep_after}
        payload = {'days': pruned, 'updated_at_iso': datetime.now(NY).isoformat()}
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, indent=2) + chr(10))
        tmp.replace(path)
    except Exception as e:                               # noqa: BLE001
        logger.error("What you're missing: served history write failed: %s", type(e).__name__)


def _recent_served_ids(before_day: str, n_days: int) -> Set[int]:
    """Union of served ids for the n NY calendar days strictly before before_day."""
    if n_days <= 0:
        return set()
    try:
        anchor = datetime.strptime(before_day, '%Y-%m-%d').date()
    except ValueError:
        return set()
    wanted = {(anchor - timedelta(days=i)).isoformat() for i in range(1, n_days + 1)}
    hist = _read_served_history()
    return {int(t) for day in wanted for t in hist.get(day) or []}


def _record_served(day: str, ids: List[int]) -> None:
    if not ids:
        return
    with _lock:
        hist = _read_served_history()
        if hist.get(day) == [int(x) for x in ids]:
            return
        hist[day] = [int(x) for x in ids]
        _write_served_history(hist)


def _day_seed(day: str) -> int:
    digest = hashlib.sha256(f'what_youre_missing:{day}'.encode()).hexdigest()
    return int(digest[:16], 16)


def _daily_slice(candidates: List[Dict[str, Any]], day: str, banned: Set[int], limit: int,
                 exclude_ids: Optional[Set[int]] = None) -> List[Dict[str, Any]]:
    """Date-seeded shuffle. Prefer titles not in exclude_ids; fill from excluded if short."""
    exclude = set(exclude_ids or set()) - banned
    primary = [c for c in candidates if int(c.get('tmdb_id') or 0) not in banned | exclude]
    secondary = [c for c in candidates if int(c.get('tmdb_id') or 0) in exclude]
    rng = random.Random(_day_seed(day))
    order = list(primary)
    rng.shuffle(order)
    if len(order) < limit and secondary:
        fill = list(secondary)
        rng.shuffle(fill)
        order.extend(fill)
    return order[:limit]


def _empty(day: str, error: Optional[str] = None) -> Dict[str, Any]:
    out = {'rail_id': RAIL_ID, 'title': TITLE, 'day': day, 'movies': [], 'enabled': True, 'empty': True}
    if error:
        out['error'] = error
    return out


def get_rail(limit: Optional[int] = None, cached_owned: bool = False) -> Dict[str, Any]:
    """Today's What you're missing slate (TMDb-shaped, owned:false). v383: the list does the ownership check;
    cached_owned keeps it to the warm Plex index (Home)."""
    global _mem_key, _mem_seed_ids
    cfg = wym_store.settings()
    limit = int(limit or cfg['movies_shown'])
    day = _today_ny()
    if not rail_on():
        return {**_empty(day), 'enabled': False}
    # v383: the slate is dealt from the Missing movies list (automation/wym_full: IMDb rating and votes, years,
    # languages, anime and documentaries as set in Luma), which already leaves out owned, in-flight and dismissed
    # films. The old Trakt/TMDb pool gated on vote counts only, so a 4.8 on IMDb could reach Home.
    from app.automation import wym_full
    listed = wym_full.serve({}, cached_only=cached_owned)
    if not listed.get('movies'):
        return _empty(day, listed.get('error'))

    candidates = [c for c in listed['movies'] if c.get('tmdb_id') and _rail_ok(c, cfg)]
    dismissed = _read_dismissed()
    banned = set(dismissed)
    by_id = {int(c['tmdb_id']): c for c in candidates}
    exclude_ids = _recent_served_ids(day, int(cfg['no_repeat_days']))
    slate_key = (day, listed.get('built_at_iso'), wym_store.slate_sig(cfg), tuple(sorted(exclude_ids)))

    with _lock:
        if _mem_key != slate_key or not _mem_seed_ids:
            seeded = _daily_slice(candidates, day, banned, limit=len(candidates), exclude_ids=exclude_ids)
            _mem_seed_ids = [int(m['tmdb_id']) for m in seeded]
            _mem_key = slate_key
        movies: List[Dict[str, Any]] = []
        for tid in _mem_seed_ids:
            if tid in banned or tid not in by_id:
                continue
            movies.append(dict(by_id[tid]))
            if len(movies) >= limit:
                break

    try:
        _record_served(day, [int(m['tmdb_id']) for m in movies])
    except Exception as e:                               # noqa: BLE001
        logger.warning("What you're missing: record served failed: %s", type(e).__name__)

    for m in movies:
        m['owned'] = False
        m['media_type'] = 'movie'
        if m.get('imdb_rating') is not None:
            m['rating'] = m['imdb_rating']

    return {
        'rail_id': RAIL_ID,
        'title': TITLE,
        'subtitle': f"Well-rated films you don't have · refreshes {day}",
        'day': day,
        'movies': movies,
        'enabled': True,
        'empty': len(movies) == 0,
        'pool_size': len(candidates),
        'dismissed_count': len(dismissed),
        'excluded_recent': len(exclude_ids),
        'built_at_iso': listed.get('built_at_iso'),
        'source': 'imdb',
    }


def _rail_ok(item: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    """v383: the rail's own display settings on top of the list's rules: a poster, and the genres it leaves out."""
    if cfg['require_poster'] and not item.get('poster_path'):
        return False
    out = {wym_store.GENRES[g] for g in cfg['exclude_genres']}
    return not (out and out & set(item.get('genre_ids') or []))


def _forget_memory() -> None:
    """Tests: drop the in-memory slate."""
    global _mem_key, _mem_seed_ids
    with _lock:
        _mem_key, _mem_seed_ids = None, []
