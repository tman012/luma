"""Titles added to Plex get their popup ready within a minute or two, whoever is using Luma.

Dec 17, 2026. Before this a new title's artwork and details were prepared when someone loaded Home (its rails) or
opened it, else by the daily library pass (app/art_warm.py). Now, every POLL_S:

1. one read of /library/sections (about 16 ms): each library's change counter (contentChangedAt);
2. for a library whose counter moved (all of them every SWEEP_S), the titles Plex changed since the last look:
   /library/sections/<id>/all?updatedAt>=<cursor> per type (movies; shows, seasons, episodes). Plex answers with the
   TMDb id (Guid) and the blur colours, so no further read is needed for a movie or a show;
3. each new or changed title is prepared ahead of everything routine (PRIO_NEW in both queues): its card poster and
   popup art at the phone's sizes (app/art_warm.py), its TMDb details (app/meta_cache.py), its title logo (the logo
   warm-up Home uses), its blur colours and Plex's render of them (app/ultrablur_routes.py). A season or an episode
   prepares its show, whose TMDb details are fetched again (a new episode changes them). Changed art replaces the
   stored copy of the old version; a title gone from Plex has its images removed (diff of the ownership index).

Each title then stays "pending" until every part is stored, checked every CHECK_S; a part still missing at its retry
time is asked for again (re-reading the title from Plex, which may have matched it since), up to MAX_ATTEMPTS with a
doubling gap; past that the daily pass takes it. The cursor, the counters and the pending titles are kept in
library_watch.json in the cache folder, so a restart resumes where it stopped. Nothing here is in the way of the
library itself: Plex lists a title as soon as Plex has it; this only prepares what its popup will ask for.

Each ready title logs one line: `Library watch: movie 99414 'The Holdovers' ready 41 s after Plex added it (seen
after 18 s)`.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from app import art_cache, art_warm, meta_cache, paths

logger = logging.getLogger(__name__)

POLL_S = 30                 # how often Plex is asked what changed
CHECK_S = 5                 # how often pending titles are checked (local reads only)
SWEEP_S = 600               # every library is asked this often, whatever its counter says
OVERLAP_S = 120             # each look reaches this far before the last one (Plex's clock, a slow scan)
FIRST_LOOK_S = 3600         # on the very first start: how far back to look (the daily pass covers older titles)
MAX_PER_LOOK = 300          # titles taken from one look; the rest follow at the next (a large import)
SHOWS_PER_READ = 50         # shows read in one /library/metadata/<k1>,<k2>,... request
RETRY_S = 60                # first retry of a title still missing a part; doubles each time
MAX_ATTEMPTS = 5
SHOW_DETAILS_MAX_AGE_S = 3600   # a show with a new episode: TMDb details younger than this are current enough
INDEX_GAP_S = 120          # a library changed with no title updated (a removal): index refreshed at most this often
REMOVED_MAX_SHARE = 0.05    # more titles than this gone at once looks like a bad read, not a removal: nothing deleted
DONE_KEEP = 5000            # (rating key, version) pairs remembered as prepared, so the overlap is not redone
TIMINGS_KEEP = 200

_TYPES = {'movie': (1,), 'show': (2, 3, 4)}

_lock = threading.Lock()
_state: Dict[str, Any] = {}
_timings: List[Dict[str, Any]] = []
_started = False
_index_busy = threading.Event()
_index_asked = 0.0
_last_keys: Optional[set] = None    # every movie and show rating key in the last complete ownership index


def _state_path():
    return paths.cache_dir() / 'library_watch.json'


def _load() -> None:
    try:
        raw = paths.read_store(_state_path(), logger, valid=lambda r: isinstance(r, dict))
    except OSError as e:                     # can't be read now: start from now; the daily pass covers the gap
        logger.warning('Library watch: state unreadable (%s), starting fresh', type(e).__name__)
        raw = None
    raw = raw or {}
    _state.clear()
    _state.update(server=raw.get('server'), cursor=float(raw.get('cursor') or 0), counters=dict(raw.get('counters') or {}),
                  pending={str(k): v for k, v in (raw.get('pending') or {}).items()},
                  done=dict(raw.get('done') or {}), swept=0.0)


def _save() -> None:
    with _lock:
        data = {k: _state.get(k) for k in ('server', 'cursor', 'counters', 'pending', 'done')}
    try:
        paths.atomic_write_json(_state_path(), data)
    except OSError as e:
        logger.warning('Library watch: state not saved (%s)', type(e).__name__)


# -- what a title needs ---------------------------------------------------------------------------------------------

def _tmdb_of(el) -> Optional[int]:
    for g in el.findall('Guid'):
        gid = g.get('id') or ''
        if gid.startswith('tmdb://') and gid[7:].isdigit():
            return int(gid[7:])
    return None


def _item(el, kind: str, reason: str, plex_at: float, now: float) -> Dict[str, Any]:
    from app import ultrablur_routes
    return {'kind': kind, 'title': el.get('title') or '', 'tmdb': _tmdb_of(el), 'thumb': el.get('thumb'),
            'art': el.get('art'), 'corners': ultrablur_routes.corners_of(el), 'reason': reason,
            'version': el.get('updatedAt') or '', 'plex_at': plex_at, 'seen': now, 'attempts': 0,
            'next': now + RETRY_S}


def _plex_keys(plex, item) -> Dict[str, str]:
    from app import image_routes
    url, token = getattr(plex, 'plex_url', ''), getattr(plex, 'plex_token', '')
    out = {}
    for part, path, size in (('poster', item.get('thumb'), (art_warm.PHONE_PLEX_POSTER_W,)),
                             ('popup art', item.get('art'), art_warm.PHONE_PLEX_SHEET)):
        if path and image_routes._plex_image_path(path):
            out[part] = art_warm._plex_job(url, token, path, *size)
    return out


def _logo(item):
    from app import home_rails
    return (item['tmdb'], 'movie' if item['kind'] == 'movie' else 'tv'), home_rails._cfg.get('logo_cached'), \
        home_rails._cfg.get('logo_warm')


def _details_key(item) -> Optional[str]:
    return f"tmdb:{item['kind']}:{item['tmdb']}" if item.get('tmdb') else None


def prepare(plex, rk: str, item: Dict[str, Any]) -> None:
    """Queues everything the title's card and popup load, ahead of routine warming. Cheap: no Plex read here."""
    from app import detail_routes, ultrablur_routes
    jobs = list(_plex_keys(plex, item).values())
    if item.get('corners'):
        corners = item['corners']
        jobs.append(('blur|' + '-'.join(corners), lambda c=corners: ultrablur_routes.blur_png(c)))
    art_warm.enqueue(jobs, art_warm.PRIO_NEW)
    if item['reason'] == 'updated':          # new art: the old version's copies go now, not at eviction
        art_cache.store().drop_plex_title(rk, {k: p for k, p in (('thumb', item.get('thumb')), ('art', item.get('art'))) if p})
    if item.get('tmdb'):
        max_age = SHOW_DETAILS_MAX_AGE_S if item['reason'] == 'episode' else meta_cache.FRESH_S
        detail_routes.warm_titles([(item['kind'], item['tmdb'])], meta_cache.PRIO_NEW, max_age)
        pair, _cached, warm = _logo(item)
        if warm:
            warm([pair])


def missing(plex, item: Dict[str, Any]) -> List[str]:
    """The parts of the title's popup not stored yet (local reads only)."""
    from app import ultrablur_routes
    out = []
    store = art_cache.store()
    for part, (key, _work) in _plex_keys(plex, item).items():
        if not store.has(key):
            out.append(part)
    if not item.get('thumb'):
        out.append('poster (Plex has none yet)')
    if item.get('corners') and not ultrablur_routes.blur_stored(item['corners']):
        out.append('blur')
    if not item.get('tmdb'):
        out.append('TMDb match (Plex has none yet)')
        return out
    age = meta_cache.store().age(_details_key(item))
    if age is None or (item['reason'] == 'episode' and age > time.time() - item['seen'] + 1):
        out.append('details')
    pair, cached, _warm = _logo(item)
    if cached:
        known, path = cached(*pair)
        if not known:
            out.append('logo')
        elif path and not store.has(f'https://image.tmdb.org/t/p/{art_warm.PHONE_LOGO_SIZE}{path}'):
            out.append('logo image')
    return out


# -- looking at Plex ------------------------------------------------------------------------------------------------

def _changed_sections(plex, now: float) -> Optional[Dict[str, Any]]:
    """{section key: (kind, counter)} for the libraries to ask now; None when Plex can't be read."""
    root = plex._get('/library/sections', timeout=(2, 8))
    if root is None:
        return None
    sweep = now - _state.get('swept', 0) >= SWEEP_S
    out = {}
    for d in root.findall('Directory'):
        kind, key, counter = d.get('type'), d.get('key'), d.get('contentChangedAt')
        known = _state['counters'].get(key)
        if kind in _TYPES and key and (sweep or known != counter):
            out[key] = (kind, counter, known is not None and known != counter)
    if sweep:
        _state['swept'] = now
    return out


def _read_shows(plex, rks: List[str]) -> Dict[str, Any]:
    out = {}
    for i in range(0, len(rks), SHOWS_PER_READ):
        root = plex._get('/library/metadata/' + ','.join(rks[i:i + SHOWS_PER_READ]), params={'includeGuids': 1},
                         timeout=(2, 15))
        for el in (list(root) if root is not None else []):
            if el.get('ratingKey'):
                out[el.get('ratingKey')] = el
    return out


def look(plex, now: Optional[float] = None) -> Dict[str, int]:
    """One look at Plex: finds what changed since the cursor, queues it, records it as pending. Returns counts."""
    now = now or time.time()
    if _state.get('server') != getattr(plex, 'plex_url', None):     # another Plex server: start from now
        _state.update(server=getattr(plex, 'plex_url', None), cursor=now - FIRST_LOOK_S, counters={}, pending={},
                      done={})
    sections = _changed_sections(plex, now)
    if sections is None:
        return {'unreadable': 1}
    since = int(_state['cursor'] - OVERLAP_S)
    found: List[tuple] = []          # (updatedAt, type, element)
    read_ok = {}
    for key, (kind, counter, _moved) in sections.items():
        ok = True
        for t in _TYPES[kind]:
            root = plex._get(f'/library/sections/{key}/all',
                             params={'type': t, 'updatedAt>': since, 'includeGuids': 1}, timeout=(2, 30))
            if root is None:
                ok = False
                break
            found += [(float(el.get('updatedAt') or 0), t, el) for el in root if el.get('ratingKey')]
        if ok:
            read_ok[key] = counter
    found.sort(key=lambda f: f[0])
    capped = len(found) > MAX_PER_LOOK
    found = found[:MAX_PER_LOOK]
    items: Dict[str, Dict[str, Any]] = {}
    shows_for_children: Dict[str, tuple] = {}    # show -> (latest addedAt or updatedAt, any child newly added)
    for updated, t, el in found:
        rk = el.get('ratingKey')
        if t in (1, 2):
            if _state['done'].get(rk) == el.get('updatedAt'):
                continue
            added = float(el.get('addedAt') or 0)
            new = added >= since
            items[rk] = _item(el, 'movie' if t == 1 else 'tv', 'new' if new else 'updated', added if new else updated, now)
        else:
            show = el.get('parentRatingKey') if t == 3 else el.get('grandparentRatingKey')
            if show and _state['done'].get(f'{show}:{t}:{rk}') != el.get('updatedAt'):
                added = float(el.get('addedAt') or 0)
                at, any_new = shows_for_children.get(show, (0.0, False))
                shows_for_children[show] = (max(at, added if added >= since else updated), any_new or added >= since)
                _state['done'][f'{show}:{t}:{rk}'] = el.get('updatedAt')
    for show, el in _read_shows(plex, [s for s in shows_for_children if s not in items]).items():
        at, any_new = shows_for_children[show]
        items[show] = _item(el, 'tv', 'episode' if any_new else 'updated', at, now)
    with _lock:
        for rk, item in items.items():     # already pending (Plex changed it again, e.g. matched it): keep its clock
            old = _state['pending'].get(rk)
            if old:
                item.update(plex_at=min(old['plex_at'], item['plex_at']), seen=old['seen'],
                            reason=old['reason'] if old['reason'] != 'updated' else item['reason'])
    for rk, item in items.items():
        prepare(plex, rk, item)
        _state['done'][rk] = item['version']
        with _lock:
            _state['pending'][rk] = item
    if len(_state['done']) > DONE_KEEP:
        _state['done'] = dict(list(_state['done'].items())[-DONE_KEEP:])
    # The cursor moves only past what was read: a library that failed is asked again, from the same place.
    if found and capped:
        _state['cursor'] = found[-1][0]
    elif len(read_ok) == len(sections):
        _state['cursor'] = max(_state['cursor'], now)
    _state['counters'].update(read_ok)
    added = sum(1 for i in items.values() if i['reason'] != 'updated')
    if items:
        logger.info('Library watch: %d titles to prepare (%d new or with new episodes, %d changed)',
                    len(items), added, len(items) - added)
    global _index_asked
    moved_quietly = any(moved for _k, _c, moved in sections.values()) and not found
    if added or (moved_quietly and time.monotonic() - _index_asked >= INDEX_GAP_S):
        _index_asked = time.monotonic()
        _refresh_index(plex)          # something arrived, or a library changed with nothing updated (a removal)
    _save()
    return {'sections': len(sections), 'titles': len(items)}


def check(plex, now: Optional[float] = None) -> int:
    """Pending titles: logs the ready ones, asks again for parts still missing at their retry time. Returns how many
    are still pending."""
    now = now or time.time()
    with _lock:
        pending = list(_state['pending'].items())
    changed = False
    for rk, item in pending:
        miss = missing(plex, item)
        if not miss:
            took, seen = now - item['plex_at'], item['seen'] - item['plex_at']
            logger.info("Library watch: %s %s '%s' ready %.0f s after Plex %s it (seen after %.0f s)", item['kind'],
                        rk, item['title'], took, 'changed' if item['reason'] == 'updated' else 'added', seen)
            _timings.append({'rk': rk, 'kind': item['kind'], 'reason': item['reason'], 'plex_to_ready_s': round(took, 1),
                             'plex_to_seen_s': round(seen, 1), 'seen_to_ready_s': round(now - item['seen'], 1)})
            del _timings[:-TIMINGS_KEEP]
            with _lock:
                _state['pending'].pop(rk, None)
            changed = True
        elif now >= item['next']:
            item['attempts'] += 1
            if item['attempts'] > MAX_ATTEMPTS:
                logger.warning("Library watch: %s %s '%s' still missing %s; left to the daily pass", item['kind'], rk,
                               item['title'], ', '.join(miss))
                with _lock:
                    _state['pending'].pop(rk, None)
            else:
                _retry(plex, rk, item, miss)
                item['next'] = now + RETRY_S * 2 ** item['attempts']
            changed = True
    if changed:
        _save()
    with _lock:
        return len(_state['pending'])


def _retry(plex, rk: str, item: Dict[str, Any], miss: List[str]) -> None:
    """Reads the title again (Plex may have matched it or given it art since) and queues what is missing."""
    root = plex._get(f'/library/metadata/{rk}', params={'includeGuids': 1}, timeout=(2, 15))
    el = next(iter(root), None) if root is not None else None
    if el is None:
        logger.info("Library watch: %s %s '%s' not readable now (missing %s); trying again later", item['kind'], rk,
                    item['title'], ', '.join(miss))
        return
    fresh = _item(el, item['kind'], item['reason'], item['plex_at'], item['seen'])
    for k in ('tmdb', 'thumb', 'art', 'corners', 'title'):
        item[k] = fresh[k] or item[k]
    prepare(plex, rk, item)


# -- removals -------------------------------------------------------------------------------------------------------

def _index_keys(index) -> Optional[set]:
    if not index or not index.get('complete', True):
        return None
    keys = set()
    for name in ('movies_by_title', 'tv_by_title'):
        for entries in (index.get(name) or {}).values():
            for e in entries if isinstance(entries, list) else [entries]:
                rk = e.get('rating_key') if isinstance(e, dict) else None
                if rk:
                    keys.add(str(rk))
    return keys or None


def forget_removed(index) -> int:
    """Removes the stored images and colours of titles gone from the library since the last complete index."""
    global _last_keys
    from app import ultrablur_routes
    keys = _index_keys(index)
    if keys is None:
        return 0
    before, _last_keys = _last_keys, keys
    if before is None:
        return 0
    gone = before - keys
    if not gone:
        return 0
    if len(gone) > max(20, REMOVED_MAX_SHARE * len(before)):
        logger.warning('Library watch: %d of %d titles missing from the new index; not treated as removals',
                       len(gone), len(before))
        return 0
    store = art_cache.store()
    images = sum(store.drop_plex_title(rk) for rk in gone)
    for rk in gone:
        ultrablur_routes._ultrablur_cache.pop(int(rk), None)
        with _lock:
            _state.get('pending', {}).pop(rk, None)
    logger.info('Library watch: %d titles left Plex; %d stored images removed', len(gone), images)
    return len(gone)


def _refresh_index(plex) -> None:
    """Brings the ownership index up to date now (the regular refresh is every 10 minutes), on its own thread: a full
    read takes 10-16 s and must not hold up the checks. One at a time."""
    if _index_busy.is_set():
        return
    _index_busy.set()

    def run():
        try:
            forget_removed(plex.refresh_ownership_index())
        except Exception as e:  # noqa: BLE001 - the regular refresh covers it
            logger.warning('Library watch: index refresh failed (%s)', type(e).__name__)
        finally:
            _index_busy.clear()
    threading.Thread(target=run, name='library-watch-index', daemon=True).start()


# -- the thread -----------------------------------------------------------------------------------------------------

def stats() -> Dict[str, Any]:
    with _lock:
        pending = len(_state.get('pending') or {})
    t = sorted(x['plex_to_ready_s'] for x in _timings if x['reason'] != 'updated')
    return {'pending': pending, 'prepared': len(_timings),
            'plex_to_ready_p50_s': t[len(t) // 2] if t else None,
            'plex_to_ready_p95_s': t[min(len(t) - 1, int(0.95 * len(t)))] if t else None}


def start(get_plex: Callable[[], Any]) -> bool:
    """Start-up (app/art_warm.py's start, from start_services): the one watch thread."""
    global _started
    if _started:
        return False
    _started = True
    _load()

    def loop():
        global _last_keys
        last_look = 0.0
        while True:
            try:
                plex = get_plex()
                if plex is not None and getattr(plex, 'is_configured', False):
                    if _last_keys is None:          # the removals' baseline (held by now: start-up builds it)
                        _last_keys = _index_keys(plex.build_ownership_index())
                    if time.monotonic() - last_look >= POLL_S:
                        last_look = time.monotonic()
                        look(plex)
                    check(plex)
            except Exception:  # noqa: BLE001 - never ends the thread; the next round tries again
                logger.exception('Library watch: round failed')
            time.sleep(CHECK_S)
    threading.Thread(target=loop, name='library-watch', daemon=True).start()
    return True
