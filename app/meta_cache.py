"""The popups' metadata on the server's disk: TMDb's movie and TV details, kept across restarts.

Dec 17, 2026. Opening a title used to need a TMDb request whenever the process had not asked for it in the last 30
minutes (a memory cache, emptied by every restart or deploy): 110-180 ms more on the popup's critical path. Details
now live here, in a SQLite file beside the artwork cache:

- an answer younger than FRESH_S is served as is;
- an older one, up to KEEP_S, is served at once and refreshed in the background (stale-while-revalidate);
- a missing one is fetched once however many requests ask at the same moment (single flight); a failed fetch serves
  whatever older copy there is.

A background queue (warm) fetches titles before anyone opens them: Home's rails after each Home answer, and the whole
library once a day (app/art_warm.py). Bodies are JSON, zlib-compressed; past MAX_ENTRIES the least recently used go.
"""
import heapq
import itertools
import json
import logging
import os
import sqlite3
import threading
import time
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from app import paths

logger = logging.getLogger(__name__)

FRESH_S = 24 * 3600
KEEP_S = 30 * 24 * 3600
MAX_ENTRIES = 20000
TRIM_EVERY = 200                 # puts between two size checks
WARM_GAP_S = 0.25                # between two background fetches (TMDb's rate limit is far above 4/s)
WARM_QUEUE_MAX = 20000
PRIO_NEW, PRIO_HOME, PRIO_LIBRARY = -1, 0, 1     # PRIO_NEW: just added to Plex (app/library_watch.py)

Fetch = Callable[[], Optional[Dict[str, Any]]]


class MetaCache:
    def __init__(self, path: Path):
        self.path = path
        self._db: Optional[sqlite3.Connection] = None
        self._lock = threading.Lock()
        self._flights: Dict[str, threading.Event] = {}
        self._flight_lock = threading.Lock()
        self._refreshing: set = set()
        self._puts = 0
        self._stats = {'fresh': 0, 'stale': 0, 'miss': 0, 'fetched': 0, 'failed': 0, 'refreshed': 0, 'trimmed': 0}

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, body BLOB NOT NULL,'
                       ' fetched REAL NOT NULL, used REAL NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS meta_used ON meta(used)')
            db.commit()
            self._db = db
        return self._db

    # -- storage ------------------------------------------------------------------------------------------------------
    def get(self, key: str) -> Optional[Tuple[Dict[str, Any], float]]:
        """(data, age in seconds), or None. A corrupt row counts as missing."""
        with self._lock:
            row = self._conn().execute('SELECT body, fetched FROM meta WHERE key = ?', (key,)).fetchone()
            if row:
                self._conn().execute('UPDATE meta SET used = ? WHERE key = ?', (time.time(), key))
                self._conn().commit()
        if not row:
            return None
        try:
            return json.loads(zlib.decompress(row[0])), max(0.0, time.time() - row[1])
        except (zlib.error, ValueError) as e:
            logger.warning('Metadata cache: unreadable entry %s (%s), refetching', key, type(e).__name__)
            return None

    def get_many(self, keys: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        """Read-only batch lookup for Home card pre-hydration (one SELECT, zero writes)."""
        unique = list(dict.fromkeys(k for k in keys if k))
        if not unique:
            return {}
        placeholders = ','.join('?' for _ in unique)
        with self._lock:
            rows = self._conn().execute(
                f'SELECT key, body FROM meta WHERE key IN ({placeholders})', unique
            ).fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for k, blob in rows:
            try:
                data = json.loads(zlib.decompress(blob))
                if isinstance(data, dict):
                    out[k] = data
            except (zlib.error, ValueError):
                continue
        return out

    def put(self, key: str, data: Dict[str, Any]) -> None:
        body = zlib.compress(json.dumps(data, separators=(',', ':')).encode(), 6)
        now = time.time()
        with self._lock:
            self._conn().execute('INSERT OR REPLACE INTO meta (key, body, fetched, used) VALUES (?, ?, ?, ?)',
                                 (key, body, now, now))
            self._conn().commit()
            self._puts += 1
            due = self._puts % TRIM_EVERY == 0
        if due:
            self.trim()

    def trim(self, max_entries: int = MAX_ENTRIES) -> int:
        """Drops the least recently used entries past max_entries. Returns how many went."""
        with self._lock:
            db = self._conn()
            n = db.execute('SELECT COUNT(*) FROM meta').fetchone()[0]
            if n <= max_entries:
                return 0
            db.execute('DELETE FROM meta WHERE key IN (SELECT key FROM meta ORDER BY used LIMIT ?)', (n - max_entries,))
            db.commit()
            self._stats['trimmed'] += n - max_entries
            return n - max_entries

    def age(self, key: str) -> Optional[float]:
        """Seconds since key was fetched, None if it isn't stored (no use is recorded)."""
        with self._lock:
            row = self._conn().execute('SELECT fetched FROM meta WHERE key = ?', (key,)).fetchone()
        return None if not row else max(0.0, time.time() - row[0])

    # -- reading through ----------------------------------------------------------------------------------------------
    def fetch(self, key: str, fetch: Fetch) -> Optional[Dict[str, Any]]:
        """The stored answer for key (refreshed in the background once older than FRESH_S), else fetch() stored."""
        hit = self.get(key)
        if hit and hit[1] < FRESH_S:
            self._stats['fresh'] += 1
            return hit[0]
        if hit and hit[1] < KEEP_S:
            self._stats['stale'] += 1
            self._refresh_later(key, fetch)
            return hit[0]
        self._stats['miss'] += 1
        got = self._fetch_once(key, fetch)
        return got if got is not None else (hit[0] if hit else None)

    def _fetch_once(self, key: str, fetch: Fetch) -> Optional[Dict[str, Any]]:
        """One upstream fetch per key at a time; the others wait for it and read what it stored."""
        with self._flight_lock:
            ev = self._flights.get(key)
            lead = ev is None
            if lead:
                ev = self._flights[key] = threading.Event()
        if not lead:
            ev.wait(15)
            hit = self.get(key)
            return hit[0] if hit else None
        try:
            data = fetch()
            if data:
                self.put(key, data)
                self._stats['fetched'] += 1
                return data
            self._stats['failed'] += 1
            return None
        except Exception as e:  # noqa: BLE001 - an upstream failure is a miss; the caller has its own fallback
            self._stats['failed'] += 1
            logger.warning('Metadata cache: fetch for %s failed: %s', key, type(e).__name__)
            return None
        finally:
            with self._flight_lock:
                self._flights.pop(key, None)
            ev.set()

    def _refresh_later(self, key: str, fetch: Fetch) -> None:
        with self._flight_lock:
            if key in self._refreshing:
                return
            self._refreshing.add(key)

        def run():
            try:
                if self._fetch_once(key, fetch) is not None:
                    self._stats['refreshed'] += 1
            finally:
                with self._flight_lock:
                    self._refreshing.discard(key)
        threading.Thread(target=run, name='meta-refresh', daemon=True).start()

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            n = self._conn().execute('SELECT COUNT(*), COALESCE(SUM(LENGTH(body)), 0) FROM meta').fetchone()
        return {**self._stats, 'entries': n[0], 'bytes': n[1]}


def store_path() -> Path:
    explicit = os.environ.get('LUMA_META_CACHE_PATH')
    return Path(explicit) if explicit else paths.cache_dir() / 'meta.sqlite3'


_store: Optional[MetaCache] = None
_store_lock = threading.Lock()


def store() -> MetaCache:
    """The process's cache (re-made if LUMA_META_CACHE_PATH / LUMA_CACHE_DIR changed, as the tests do)."""
    global _store
    path = store_path()
    with _store_lock:
        if _store is None or _store.path != path:
            _store = MetaCache(path)
        return _store


# -- the background queue ---------------------------------------------------------------------------------------------

_heap: List[Tuple[int, int, str, Fetch]] = []
_queued: Dict[str, int] = {}     # key -> the priority it is queued at
_seq = itertools.count()
_cv = threading.Condition()
_worker_started = False


def warm(jobs: Iterable[Tuple[str, Fetch]], priority: int, max_age: float = FRESH_S) -> int:
    """Queues (key, fetch) for titles not stored or older than max_age (a show with a new episode asks for a younger
    copy than FRESH_S). Returns how many were queued. Cheap: no network here. A key queued at a lower priority (the
    daily pass) is queued again ahead; the copy that runs second finds it stored and skips it."""
    n = 0
    s = store()
    with _cv:
        for key, fetch in jobs:
            if (key in _queued and _queued[key] <= priority) or len(_heap) >= WARM_QUEUE_MAX:
                continue
            age = s.age(key)
            if age is not None and age < max_age:
                continue
            heapq.heappush(_heap, (priority, next(_seq), key, fetch, max_age))
            _queued[key] = priority
            n += 1
        if n:
            _cv.notify_all()
    return n


def run_next(block: bool = True) -> bool:
    """Runs the most urgent queued fetch. False when the queue was empty (block=False)."""
    with _cv:
        while not _heap:
            if not block:
                return False
            _cv.wait()
        _p, _n, key, fetch, max_age = heapq.heappop(_heap)
    try:
        age = store().age(key)
        if age is None or age >= max_age:
            store()._fetch_once(key, fetch)
    finally:
        with _cv:
            if _queued.get(key) == _p:
                del _queued[key]
    return True


def _reset_queue() -> None:
    """Tests: forget queued warms (they hold the test's own fetchers)."""
    with _cv:
        _heap.clear()
        _queued.clear()


def start() -> bool:
    """Start-up (app/art_warm.py's start, from start_services): the one warm thread. Queued work waits for it."""
    global _worker_started
    if _worker_started:
        return False
    _worker_started = True

    def loop():
        while True:
            try:
                run_next()
            except Exception as e:  # noqa: BLE001 - a warm only
                logger.debug('Metadata warm failed: %s', type(e).__name__)
            time.sleep(WARM_GAP_S)
    threading.Thread(target=loop, name='meta-warm', daemon=True).start()
    return True
