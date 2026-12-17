"""Background artwork preparation: puts the images a phone is about to ask for into the disk cache (app/art_cache.py)
before anyone taps, and keeps the cache within its limits.

What, in order (lower runs first):
 -1  titles Plex has just added or changed (app/library_watch.py)
  0  Continue Watching cards and the art of the popups they open
  1  the other Home rails: recently added per library, Trending, Anticipated, the Watchlist, What you're missing
  2  every other title in the Plex libraries (poster and popup art), once a day
Sizes are the ones the phone requests (PHONE_*): a warmed image the phone never asks for would be wasted work.

Never in the way: WORKERS threads, each waits while any image request from a person is running
(ArtCache.foreground_busy) and keeps to MIN_GAP_S between its own fetches; a key already queued or stored is skipped;
the queue is bounded (a full queue drops the newest low-priority work, which the next pass offers again). A failed
fetch is logged once per run and left for the next pass, never retried in a loop.

The maintenance pass (every MAINTAIN_S, and once at start-up after a reconcile) evicts to the limits and logs one
line: `Art cache: 3.2 GB of 30 GB, 41,250 images, 12.0 GB free, hit rate 0.94`.
"""
from __future__ import annotations

import heapq
import itertools
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from app import art_cache

logger = logging.getLogger(__name__)

# The phone's card requests (frontend/src/components/home/homeApi.ts cardSrcSet at CARD_MAX_DENSITY 2, checked against
# the live access log on Dec 17, 2026): a Plex poster card at w=500, a wide (Continue Watching) card at w=960, a TMDb
# card at w342. The popup (frontend/src/utils/image.ts): Plex art at 1280x720 (plexSheetArt), TMDb logos at w500.
PHONE_PLEX_POSTER_W = 500
PHONE_PLEX_WIDE_W = 960
PHONE_PLEX_SHEET = (1280, 720)
PHONE_LOGO_SIZE = 'w500'

PRIO_NEW, PRIO_CONTINUE, PRIO_HOME, PRIO_LIBRARY = -1, 0, 1, 2   # PRIO_NEW: just added to Plex (app/library_watch.py)
WORKERS = max(1, int(os.environ.get('LUMA_ART_WARM_WORKERS') or 3))
MIN_GAP_S = 0.05
QUEUE_MAX = 20000
MAINTAIN_S = 600
LIBRARY_EVERY_S = 86400
FG_WAIT_S = 0.05
START_DELAY_S = 60

Job = Tuple[str, Callable[[], Any]]          # (cache key, a call that stores it)

_heap: List[Tuple[int, int, str, Callable[[], Any]]] = []
_queued: Dict[str, int] = {}                 # key -> the priority it is queued at
_seq = itertools.count()
_cv = threading.Condition()
_started = False
_stats = {'warmed': 0, 'skipped': 0, 'failed': 0, 'dropped': 0}


def enqueue(jobs: Iterable[Job], priority: int) -> int:
    """Queues (key, work) pairs not already queued or stored. Returns how many were queued."""
    n = 0
    store = art_cache.store()
    with _cv:
        for key, work in jobs:
            if key in _queued and _queued[key] <= priority:
                continue
            # Queued at a lower priority (the daily pass), now more urgent (a title just added): queued again ahead;
            # whichever copy runs second finds the image stored and skips it.
            if store.get(key) is not None:
                _stats['skipped'] += 1
                continue
            if len(_heap) >= QUEUE_MAX:
                _stats['dropped'] += 1
                continue
            heapq.heappush(_heap, (priority, next(_seq), key, work))
            _queued[key] = priority
            n += 1
        if n:
            _cv.notify_all()
    return n


def run_next() -> None:
    """Takes the most urgent job (waiting for one) and runs it once nobody is waiting on an image."""
    store = art_cache.store
    with _cv:
        while not _heap:
            _cv.wait()
        _prio, _n, key, work = heapq.heappop(_heap)
    try:
        while store().foreground_busy():
            time.sleep(FG_WAIT_S)
        if store().get(key) is None:
            work()
            _stats['warmed'] += 1
    except Exception as e:  # noqa: BLE001 - a warm only; the next pass offers it again
        _stats['failed'] += 1
        logger.debug('Art warm: %s failed: %s', key.split('|')[0], type(e).__name__)
    finally:
        with _cv:
            _queued.pop(key, None)


def _worker() -> None:
    while True:
        run_next()
        time.sleep(MIN_GAP_S)


# -- what to warm ----------------------------------------------------------------------------------------------------

def _plex_job(plex_url: str, token: str, path: str, w: int, h: Optional[int] = None) -> Job:
    from app import image_routes
    return (f"plex|{plex_url.rstrip('/')}|{path}|{w or 0}x{h or 0}",
            lambda: image_routes.plex_image(plex_url, token, path, w, h))


def _tmdb_job(url: str) -> Job:
    from app import image_routes
    return url, lambda: image_routes.cached_image(url)


def _plex_path_of(proxy_url: Optional[str]) -> Optional[str]:
    """The Plex library path inside a card's /api/img/plex?url=... URL, or None."""
    if not proxy_url or '/api/img/plex' not in proxy_url:
        return None
    vals = parse_qs(urlsplit(proxy_url).query).get('url')
    return unquote(vals[0]) if vals else None


def card_jobs(cards: Iterable[Dict[str, Any]], plex_url: str, token: str) -> List[Job]:
    """The images a phone loads for these Home cards and the popups they open."""
    from app import image_routes
    jobs: List[Job] = []
    for c in cards:
        if not isinstance(c, dict):
            continue
        poster = c.get('poster')
        p = _plex_path_of(poster)
        if p and image_routes._plex_image_path(p):
            jobs.append(_plex_job(plex_url, token, p, PHONE_PLEX_POSTER_W))
        elif isinstance(poster, str) and poster.startswith('https://image.tmdb.org/t/p/'):
            jobs.append(_tmdb_job(poster))
        wide = _plex_path_of(c.get('art'))
        if wide and image_routes._plex_image_path(wide):
            jobs.append(_plex_job(plex_url, token, wide, PHONE_PLEX_WIDE_W))
        art = c.get('art_path')
        if isinstance(art, str) and image_routes._plex_image_path(art):
            jobs.append(_plex_job(plex_url, token, art, *PHONE_PLEX_SHEET))
        logo = c.get('clearlogo_url')
        if isinstance(logo, str) and logo.startswith('https://image.tmdb.org/t/p/original/'):
            jobs.append(_tmdb_job(logo.replace('/t/p/original/', f'/t/p/{PHONE_LOGO_SIZE}/')))
    return jobs


def warm_home(continue_watching: List[Dict[str, Any]], rails: List[Dict[str, Any]], plex) -> None:
    """After a Home answer: its cards' images, Continue Watching first. Cheap (no network here)."""
    if not _started or plex is None:
        return
    url, token = getattr(plex, 'plex_url', ''), getattr(plex, 'plex_token', '')
    if not url or not token:
        return
    enqueue(card_jobs(continue_watching or [], url, token), PRIO_CONTINUE)
    enqueue(card_jobs([i for r in rails or [] for i in r.get('items') or []], url, token), PRIO_HOME)


def library_jobs(plex) -> List[Job]:
    """Every movie and show in the Plex libraries: its card poster and its popup art (two Plex reads per library)."""
    url, token = getattr(plex, 'plex_url', ''), getattr(plex, 'plex_token', '')
    root = plex._get('/library/sections', timeout=(2, 8)) if url and token else None
    if root is None:
        return []
    jobs: List[Job] = []
    for d in root.findall('./Directory'):
        if d.get('type') not in ('movie', 'show') or not d.get('key'):
            continue
        items = plex._get(f"/library/sections/{d.get('key')}/all", timeout=(2, 60))
        if items is None:
            continue
        from app import image_routes
        for el in list(items):
            thumb, art = el.get('thumb'), el.get('art')
            if thumb and image_routes._plex_image_path(thumb):
                jobs.append(_plex_job(url, token, thumb, PHONE_PLEX_POSTER_W))
            if art and image_routes._plex_image_path(art):
                jobs.append(_plex_job(url, token, art, *PHONE_PLEX_SHEET))
    return jobs


# -- the threads -----------------------------------------------------------------------------------------------------

def maintain() -> dict:
    store = art_cache.store()
    store.evict()
    r = store.report()
    gb = 1024 ** 3
    logger.info('Art cache: %.2f GB of %.0f GB, %d images, %.1f GB free, hit rate %s, warmed %d, failed %d',
                r['bytes'] / gb, r['budget_bytes'] / gb, r['images'], r['disk_free_bytes'] / gb,
                r['hit_rate'] if r['hit_rate'] is not None else '-', _stats['warmed'], _stats['failed'])
    return r


def stats() -> dict:
    with _cv:
        return {**_stats, 'queued': len(_heap)}


def start(get_plex: Callable[[], Any]) -> bool:
    """Start-up: reconcile the cache, start the workers, the maintenance pass and the daily library pass."""
    global _started
    if _started:
        return False
    _started = True
    for i in range(WORKERS):
        threading.Thread(target=_worker, name=f'art-warm-{i}', daemon=True).start()
    from app import library_watch, meta_cache
    meta_cache.start()                      # the popups' details warm on their own thread (app/meta_cache.py)
    library_watch.start(get_plex)           # titles Plex adds or changes, prepared within a minute or two

    def loop():
        time.sleep(START_DELAY_S)          # after start-up's own work
        try:
            out = art_cache.store().reconcile()
            if any(out.values()):
                logger.info('Art cache start-up repair: %s', out)
        except Exception as e:  # noqa: BLE001
            logger.error('Art cache reconcile failed: %s', e)
        last_library = 0.0
        while True:
            try:
                maintain()
            except Exception as e:  # noqa: BLE001
                logger.error('Art cache maintenance failed: %s', e)
            if time.monotonic() - last_library > LIBRARY_EVERY_S or not last_library:
                try:
                    plex = get_plex()
                    if plex is not None and getattr(plex, 'is_configured', False):
                        n = enqueue(library_jobs(plex), PRIO_LIBRARY)
                        from app import detail_routes
                        d = detail_routes.warm_library(plex)       # and every owned title's popup details
                        logger.info('Art warm: library pass queued %d images, %d titles\' details', n, d)
                        last_library = time.monotonic()
                except Exception as e:  # noqa: BLE001
                    logger.warning('Art warm: library pass failed: %s', type(e).__name__)
            time.sleep(MAINTAIN_S)
    threading.Thread(target=loop, name='art-cache-maintain', daemon=True).start()
    return True
