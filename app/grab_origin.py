"""grab_origin — who started each download, for the Activity feed badge.

Origin is decided server-side, per completed torrent, from real evidence:

1. Luma's own origin store (data/grab_origins.json), written at grab time by
   Luma itself and keyed by info-hash / release guid / download URL:
   Sources grabs ("manual"), Genre Roulette, request adds, and backfills.
2. Luma's own grab records (tv.db and movies.db).
3. Luma automation logs (Genre Roulette, Movie Night, Latest Feed, 4K Remux,
   Franchise Completer, Trending, Trending TV, Now Available, Anticipated),
   matched by tmdb id (or title + year) and time relative to the grab.

"Manual" is ONLY a release the user picked in Luma's Sources / Latest sheet /
All Sources. Anything that can't be attributed gets the neutral "Other".
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

LABELS = {
    'manual': 'Manual',
    'genre_roulette': 'Genre Roulette',      # v269 PM: ActivityFeed matches prod 1b4ea74 Title Case
    'movie_night': 'Movie night',
    'latest_feed': 'Latest feed',
    'upgrade_4k': '4K Remux',
    'franchise': 'Franchise completer',
    'trending': 'Trending',
    'trending_tv': 'Trending TV',
    'now_available': 'Now available',
    'anticipated': 'Anticipated',
    'requested': 'Requested',
    'upgrade': 'Upgrade',
    'auto': 'Auto',
    'tv_auto': 'TV Auto',
    'other': 'Other',
}

# Automations that pick a release and push it right away: their log row is
# written within minutes of the grab.
_PUSHERS = {'genre_roulette', 'movie_night', 'latest_feed', 'upgrade_4k', 'franchise'}
# Automations that only add a title (with search); the grab follows soon after.
_ADDERS = {'trending', 'trending_tv', 'now_available', 'anticipated'}
_ADDER_WINDOW = 3 * 86400

_lock = threading.Lock()
_cache: Dict[str, Any] = {}
_CACHE_TTL = 120


def _data_dir() -> Path:
    d = Path('/app/data')
    if d.is_dir():
        return d
    db = os.environ.get('DATABASE_PATH', '')
    if db:
        return Path(db).parent
    return Path(__file__).resolve().parent.parent / 'data'


def _store_path() -> Path:
    return _data_dir() / 'grab_origins.json'


def _read_json(name: str, default):
    try:
        p = _data_dir() / name
        if p.exists():
            with open(p) as f:
                return json.load(f)
    except Exception as e:  # noqa: BLE001
        logger.debug('grab_origin: could not read %s: %s', name, e)
    return default


def load_store() -> List[Dict[str, Any]]:
    d = _read_json('grab_origins.json', [])
    return d if isinstance(d, list) else []


def _app_category() -> str:
    """qBittorrent category used for downloads started from Luma."""
    try:
        from app.settings_manager import SettingsManager
        return ((SettingsManager().get('qbittorrent.app_category') or 'luma').strip() or 'luma').lower()
    except Exception:
        return 'luma'


def _norm_hash(h) -> str:
    h = (h or '').strip().lower()
    return h if re.fullmatch(r'[0-9a-f]{40}', h) else ''


def _btih(url: str) -> str:
    from app.magnet import btih            # v171+: the shared magnet parser
    return btih(url) or ''


def record(origin: str, *, info_hash: str = '', guid: str = '', download_url: str = '',
           tmdb_id=None, media_type: str = '', title: str = '', series_id=None,
           episode_ids=None, evidence: str = '', ts: Optional[float] = None,
           hash_only: bool = False) -> None:
    """Remember who started a grab. Never raises."""
    if origin not in LABELS:
        return
    try:
        entry = {
            'origin': origin,
            'hash': _norm_hash(info_hash) or _btih(download_url),
            'guid': (guid or '').strip(),
            'download_url': (download_url or '').strip(),
            'tmdb_id': int(tmdb_id) if str(tmdb_id or '').isdigit() else None,
            'media_type': media_type or '',
            'title': title or '',
            'series_id': series_id,
            'episode_ids': list(episode_ids or []),
            'ts': ts or time.time(),
        }
        if evidence:
            entry['evidence'] = evidence
        if hash_only:
            entry['hash_only'] = True
        with _lock:
            items = load_store()
            if entry['hash']:
                items = [x for x in items if x.get('hash') != entry['hash']]
            items.insert(0, entry)
            del items[3000:]
            p = _store_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix('.tmp')
            with open(tmp, 'w') as f:
                json.dump(items, f)
            os.replace(tmp, p)
            _cache.pop('ctx', None)
    except Exception as e:  # noqa: BLE001
        logger.warning('grab_origin: record failed: %s', e)


# ---------------------------------------------------------------------------
# Evidence gathering
# ---------------------------------------------------------------------------

def _to_ts(v) -> Optional[float]:
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e12 else float(v)
    try:
        s = str(v).replace('Z', '+00:00')
        d = datetime.fromisoformat(s)
        return d.timestamp()
    except Exception:  # noqa: BLE001
        return None


def _norm_title(t: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', (t or '').lower())


def _automation_events() -> Dict[str, list]:
    """{'by_tmdb': {tmdb: [(origin, ts)]}, 'by_title': {(title, year): [(origin, ts)]}}"""
    by_tmdb: Dict[int, list] = {}
    by_title: Dict[tuple, list] = {}

    def add(origin, tmdb, ts, title=None, year=None):
        ts = _to_ts(ts)
        if ts is None:
            return
        if tmdb:
            try:
                by_tmdb.setdefault(int(tmdb), []).append((origin, ts))
            except (TypeError, ValueError):
                pass
        if title:
            by_title.setdefault((_norm_title(title), str(year or '')), []).append((origin, ts))

    for name, origin, field in (
        ('latest_auto_grab_log.json', 'latest_feed', 'added_at'),
        ('upgrade_4k_auto_grab_log.json', 'upgrade_4k', 'added_at'),
        ('now_available_watchlist_log.json', 'now_available', 'added_at'),
        ('trending_watchlist_log.json', 'trending', 'added_at'),
        ('trending_tv_watchlist_log.json', 'trending_tv', 'added_at'),
        ('anticipated_watchlist_log.json', 'anticipated', 'added_at'),
    ):
        for e in _read_json(name, []) or []:
            if isinstance(e, dict):
                add(origin, e.get('tmdb_id'), e.get(field))
    for e in _read_json('movie_night_log.json', []) or []:
        if isinstance(e, dict) and e.get('tmdb_id') and e.get('outcome') in (None, 'grabbed'):
            add('movie_night', e.get('tmdb_id'), e.get('at'), e.get('title'), e.get('year'))
    for name, origin, key in (('genre_roulette_log.json', 'genre_roulette', 'titles'),
                              ('franchise_completer_log.json', 'franchise', 'picks')):
        for e in _read_json(name, []) or []:
            if not isinstance(e, dict):
                continue
            for t in e.get(key) or []:
                if isinstance(t, dict) and t.get('grabbed', True):
                    add(origin, t.get('tmdb_id'), e.get('at'), t.get('title'), t.get('year'))
    return {'by_tmdb': by_tmdb, 'by_title': by_title}


def _context() -> Dict[str, Any]:
    now = time.time()
    c = _cache.get('ctx')
    if c and now - c['at'] < _CACHE_TTL:
        return c
    store = load_store()
    by_hash, by_tmdb = {}, {}
    for e in store:
        if e.get('hash'):
            by_hash.setdefault(e['hash'], e)
        if e.get('tmdb_id') and not e.get('hash_only'):
            by_tmdb.setdefault(int(e['tmdb_id']), []).append(e)
    c = {
        'at': now,
        'store': {'hash': by_hash, 'tmdb': by_tmdb},
        'auto': _automation_events(),
    }
    _cache['ctx'] = c
    return c


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def _pick_automation(cands: list, grab_ts: float) -> Optional[str]:
    best = None
    for origin, ts in cands:
        if origin in _PUSHERS:
            ok = grab_ts - 6 * 3600 <= ts <= grab_ts + 3 * 3600
        else:
            ok = grab_ts - _ADDER_WINDOW <= ts <= grab_ts + 15 * 60
        if ok:
            d = abs(grab_ts - ts)
            if best is None or d < best[0]:
                best = (d, origin)
    return best[1] if best else None


def _added_by(table: str, col: str, val, grab_ts: float, extra: str = '') -> bool:
    """An automation.db log row (ttv_log / antic_log) for *val* added before *grab_ts* (adder window)."""
    from app.automation import gr_store
    try:
        with gr_store.connect() as conn:
            return bool(conn.execute(
                f'SELECT 1 FROM {table} WHERE {col} = ?{extra} AND added_at BETWEEN ? AND ? LIMIT 1',
                (val, grab_ts - _ADDER_WINDOW, grab_ts + 15 * 60)).fetchone())
    except Exception:  # noqa: BLE001 - no table yet
        return False


def _native(did: str, item: Dict[str, Any]) -> Optional[tuple]:
    """Luma's own grab rows (no Radarr/Sonarr): tv.db grabs.origin, movies.db movie_grabs."""
    if not did:
        return None
    try:
        from app import tv_store
        with tv_store.connect() as conn:
            r = conn.execute('SELECT series_id, origin, grabbed_at FROM grabs WHERE hash = ?', (did,)).fetchone()
    except Exception:  # noqa: BLE001
        r = None
    if r:
        if r['origin'] == 'manual':
            return 'manual', 'tv-grab:manual'
        if r['origin'] == 'upgrade':
            return 'upgrade', 'tv-grab:upgrade'
        ts = r['grabbed_at'] or 0
        if r['series_id'] is not None:
            if _added_by('ttv_log', 'series_id', r['series_id'], ts):
                return 'trending_tv', 'tv-grab:auto+ttv_log'
            if _added_by('antic_log', 'series_id', r['series_id'], ts):
                return 'anticipated', 'tv-grab:auto+antic_log'
        return 'tv_auto', 'tv-grab:auto'
    try:
        from app import movie_grabs
        m = movie_grabs.by_hash(did)
    except Exception:  # noqa: BLE001
        m = None
    if m:
        ts = m.get('grabbed_at') or 0
        if _added_by('antic_log', 'tmdb_id', m['tmdb_id'], ts, " AND kind = 'movies'"):
            return 'anticipated', 'movie-grab+antic_log'
    return None


def resolve_one(item: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, str]:
    did = _norm_hash(item.get('torrent_hash'))
    st = ctx['store']

    def out(origin, why):
        return {'origin': origin, 'origin_label': LABELS[origin], 'origin_evidence': why}

    hit = st['hash'].get(did) if did else None
    if hit:
        return out(hit['origin'], 'luma-store:hash')

    nat = _native(did, item)
    if nat:
        return out(*nat)

    grab_ts = item.get('completed_timestamp') or 0
    tmdb = item.get('tmdb_id')
    try:
        tmdb = int(tmdb) if tmdb else None
    except (TypeError, ValueError):
        tmdb = None

    # Luma's store, by tmdb id close to the grab (manual Sources grab whose
    # hash wasn't known at grab time, or a request add).
    if tmdb:
        best = None
        for e in st['tmdb'].get(tmdb, []):
            ts = e.get('ts') or 0
            if e['origin'] in _ADDERS | {'requested'}:
                win = 86400 if e.get('media_type') == 'tv' else 3 * 86400
            else:
                win = 30 * 60
            if grab_ts - win <= ts <= grab_ts + 15 * 60:
                d = abs(grab_ts - ts)
                if best is None or d < best[0]:
                    best = (d, e['origin'])
        if best:
            return out(best[1], 'luma-store:tmdb+time')

    # Automation logs.
    cands = list(ctx['auto']['by_tmdb'].get(tmdb, [])) if tmdb else []
    cands += ctx['auto']['by_title'].get((_norm_title(item.get('title')), str(item.get('year') or '')), [])
    auto = _pick_automation(cands, grab_ts) if grab_ts else None
    if auto:
        return out(auto, 'automation-log')

    if (item.get('qb_category') or '').lower() == _app_category():
        return out('manual', 'qbit-category')
    return out('other', 'no-grab-record')


def resolve(items: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    try:
        ctx = _context()
    except Exception as e:  # noqa: BLE001
        logger.warning('grab_origin: context failed: %s', e)
        return [{'origin': 'other', 'origin_label': LABELS['other'], 'origin_evidence': 'error'}
                for _ in items]
    res = []
    for it in items:
        try:
            res.append(resolve_one(it, ctx))
        except Exception as e:  # noqa: BLE001
            logger.debug('grab_origin: resolve failed for %s: %s', it.get('torrent_hash'), e)
            res.append({'origin': 'other', 'origin_label': LABELS['other'], 'origin_evidence': 'error'})
    return res
