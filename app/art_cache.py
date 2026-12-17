"""Persistent artwork cache: every poster, backdrop, logo, still and photo Luma proxies (Plex, TMDb, TheTVDB) is kept on
the server's local disk, so routine browsing is served by Luma itself instead of a round trip to the provider.

Where: $LUMA_ART_CACHE_DIR, else <LUMA_CACHE_DIR>/art (in production the `luma_cache` Docker volume, on the server's
own SSD: it survives restarts, rebuilds and deploys). Layout: index.sqlite3 (one row per URL), blobs/<2>/<sha256>
(one file per distinct image: two URLs with the same bytes share one file), tmp/ (writes in progress).

Bounded twice: LUMA_ART_CACHE_GB (default 30) of image bytes, and never below LUMA_ART_CACHE_MIN_FREE_GB (default 20)
free on that disk. Past either, the least valuable images go first: not in the Plex library before library art, and
among those the ones used least recently, each past use counting for an hour (`_SCORE_SQL`).

Safe by construction: a file is written to tmp/, checked (an image by its own first bytes, not by what the upstream
said), then renamed into place, so a crash or a failed download never leaves a partial image under a real name.
Start-up (reconcile) removes tmp/ leftovers, rows whose file is gone and files no row names. A failed upstream fetch
is never stored. A key that expires (an unversioned Plex path) is fetched again; if that fails, the stored copy is
served (an outage is not "no image").

Concurrent requests for one missing image make one upstream fetch (`fetch`). Foreground requests mark themselves
(`foreground`) so the background warmer (app/art_warm.py) waits for them.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Dict, Iterator, Optional, Tuple

from app import paths

logger = logging.getLogger(__name__)

DEFAULT_BUDGET_GB = 30
DEFAULT_MIN_FREE_GB = 20
MAX_IMAGE_BYTES = 25 * 1024 * 1024
# Evicting stops this far under the budget, so a full cache doesn't evict on every write.
LOW_WATER = 0.95
ACCESS_FLUSH_S = 30
_MAGIC = ((b'\xff\xd8\xff', 'image/jpeg'), (b'\x89PNG\r\n\x1a\n', 'image/png'), (b'GIF8', 'image/gif'))

# (status, content type, body) from an upstream fetch; a non-200 or an empty body is never stored.
Fetched = Tuple[int, str, bytes]
# Eviction order, lowest first: library art is kept two weeks longer, and every use (up to 30) buys an hour.
_SCORE_SQL = 'last_used + library * 1209600 + min(hits, 30) * 3600'


def sniff(body: bytes) -> Optional[str]:
    """The image type of these bytes by their signature, or None (not an image Luma serves)."""
    for sig, ctype in _MAGIC:
        if body.startswith(sig):
            return ctype
    if body[:4] == b'RIFF' and body[8:12] == b'WEBP':
        return 'image/webp'
    if body[4:12] in (b'ftypavif', b'ftypavis'):
        return 'image/avif'
    return None


def _gb_env(name: str, default: float) -> int:
    try:
        gb = float(os.environ.get(name) or default)
    except ValueError:
        gb = default
    return int(max(0.0, gb) * 1024 ** 3)


class ArtCache:
    def __init__(self, root: Path, budget_bytes: int, min_free_bytes: int):
        self.root = Path(root)
        self.budget = budget_bytes
        self.min_free = min_free_bytes
        self._lock = threading.Lock()
        self._db: Optional[sqlite3.Connection] = None
        self._pending: Dict[str, Tuple[float, int]] = {}     # key -> (last use, uses since the last flush)
        self._flights: Dict[str, threading.Event] = {}
        self._flight_lock = threading.Lock()
        self._fg = 0
        self._fg_lock = threading.Lock()
        self._stats = {'hits': 0, 'misses': 0, 'stale_served': 0, 'upstream_fetches': 0, 'upstream_failures': 0,
                       'stored': 0, 'refused': 0, 'evicted': 0}
        self._last_flush = time.monotonic()
        self._total: Optional[int] = None

    # -- storage --------------------------------------------------------------------------------------------------
    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            (self.root / 'blobs').mkdir(parents=True, exist_ok=True)
            (self.root / 'tmp').mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(str(self.root / 'index.sqlite3'), check_same_thread=False, timeout=10)
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('CREATE TABLE IF NOT EXISTS blobs (hash TEXT PRIMARY KEY, bytes INTEGER NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS entries (key TEXT PRIMARY KEY, blob TEXT NOT NULL, ctype TEXT NOT NULL,'
                       ' created REAL NOT NULL, last_used REAL NOT NULL, hits INTEGER NOT NULL DEFAULT 0,'
                       ' library INTEGER NOT NULL DEFAULT 0, expires REAL)')
            db.execute('CREATE INDEX IF NOT EXISTS entries_blob ON entries(blob)')
            db.commit()
            self._db = db
        return self._db

    def _blob_path(self, h: str) -> Path:
        return self.root / 'blobs' / h[:2] / h

    def total_bytes(self) -> int:
        with self._lock:
            return self._total_locked()

    def _total_locked(self) -> int:
        if self._total is None:
            self._total = int(self._conn().execute('SELECT COALESCE(SUM(bytes), 0) FROM blobs').fetchone()[0])
        return self._total

    def _free(self) -> int:
        try:
            return shutil.disk_usage(self.root).free
        except OSError:
            return 0

    # -- reads ----------------------------------------------------------------------------------------------------
    def get(self, key: str, allow_stale: bool = False) -> Optional[Tuple[str, bytes]]:
        """(content type, bytes) of a stored image, or None. An expired entry is a miss unless allow_stale."""
        with self._lock:
            row = self._conn().execute('SELECT blob, ctype, expires FROM entries WHERE key = ?', (key,)).fetchone()
        if not row:
            return None
        blob, ctype, expires = row
        if expires is not None and expires < time.time() and not allow_stale:
            return None
        try:
            body = self._blob_path(blob).read_bytes()
        except OSError:
            self._drop_key(key)          # the file went away (a disk problem, a manual delete): a miss, not an error
            return None
        if not body or sniff(body) is None:
            self._drop_key(key)
            return None
        self._note_use(key)
        return ctype, body

    def has(self, key: str) -> bool:
        """Whether an unexpired image is stored under `key` (no read of the image, no use counted)."""
        with self._lock:
            row = self._conn().execute('SELECT expires FROM entries WHERE key = ?', (key,)).fetchone()
        return bool(row) and (row[0] is None or row[0] >= time.time())

    def drop_plex_title(self, rating_key: str, current: Optional[Dict[str, str]] = None) -> int:
        """Removes a Plex title's stored images: every one when it left the library (current None), else only the
        versions Plex replaced: an image of a kind in `current` ({'thumb': its path now, ...}) whose path differs.
        Plex puts a version stamp in the path (/library/metadata/<key>/thumb/<stamp>), so new art is a new key and the
        old copy would otherwise wait for eviction. Returns how many entries went."""
        rk = str(rating_key)
        if not rk.isdigit():
            return 0
        prefix = f'/library/metadata/{rk}/'
        with self._lock:
            keys = [k for (k,) in self._conn().execute(
                "SELECT key FROM entries WHERE key LIKE ?", (f'plex|%|{prefix}%',)).fetchall()]
        gone = 0
        for key in keys:
            parts = key.split('|')
            path = parts[2] if len(parts) > 3 else ''
            if not path.startswith(prefix):
                continue
            kind = path[len(prefix):].split('/', 1)[0]
            if current is not None and (kind not in current or current[kind] == path):
                continue
            self._drop_key(key)
            gone += 1
        return gone

    def _note_use(self, key: str) -> None:
        with self._lock:
            _, n = self._pending.get(key, (0.0, 0))
            self._pending[key] = (time.time(), n + 1)
            due = time.monotonic() - self._last_flush > ACCESS_FLUSH_S
        if due:
            self.flush_uses()

    def flush_uses(self) -> None:
        with self._lock:
            pend, self._pending = self._pending, {}
            self._last_flush = time.monotonic()
            if not pend:
                return
            db = self._conn()
            db.executemany('UPDATE entries SET last_used = MAX(last_used, ?), hits = hits + ? WHERE key = ?',
                           [(ts, n, k) for k, (ts, n) in pend.items()])
            db.commit()

    # -- writes ---------------------------------------------------------------------------------------------------
    def put(self, key: str, body: bytes, library: bool = False, ttl_s: Optional[float] = None) -> bool:
        """Stores an image under `key` (atomically). False when it is refused: not an image, too big, or the disk
        floor would be crossed even after evicting."""
        ctype = sniff(body or b'')
        if ctype is None or len(body) > MAX_IMAGE_BYTES or self.budget <= 0:
            self._stats['refused'] += 1
            return False
        h = hashlib.sha256(body).hexdigest()
        final = self._blob_path(h)
        now = time.time()
        with self._lock:
            db = self._conn()
            have = db.execute('SELECT 1 FROM blobs WHERE hash = ?', (h,)).fetchone()
        if not have or not final.exists():
            if self._free() - len(body) < self.min_free:
                self.evict()
                if self._free() - len(body) < self.min_free:
                    self._stats['refused'] += 1
                    logger.warning('Art cache: not storing, under %d GB free on %s', self.min_free // 1024 ** 3, self.root)
                    return False
            final.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.root / 'tmp' / f'{h}.{uuid.uuid4().hex}'
            try:
                with open(tmp, 'wb') as f:
                    f.write(body)
                os.replace(tmp, final)
            except OSError as e:
                logger.warning('Art cache: write failed: %s', e)
                try:
                    tmp.unlink()
                except OSError:
                    pass
                self._stats['refused'] += 1
                return False
        with self._lock:
            db = self._conn()
            old = db.execute('SELECT blob FROM entries WHERE key = ?', (key,)).fetchone()
            if db.execute('INSERT OR IGNORE INTO blobs (hash, bytes) VALUES (?, ?)', (h, len(body))).rowcount \
                    and self._total is not None:
                self._total += len(body)
            db.execute('INSERT INTO entries (key, blob, ctype, created, last_used, hits, library, expires)'
                       ' VALUES (?, ?, ?, ?, ?, 0, ?, ?) ON CONFLICT(key) DO UPDATE SET blob = excluded.blob,'
                       ' ctype = excluded.ctype, last_used = excluded.last_used, expires = excluded.expires,'
                       ' library = MAX(entries.library, excluded.library)',
                       (key, h, ctype, now, now, 1 if library else 0, now + ttl_s if ttl_s else None))
            if old and old[0] != h:
                self._release_blob_locked(old[0])
            db.commit()
            over = self._total_locked() > self.budget
        self._stats['stored'] += 1
        if over:
            self.evict()
        return True

    def _drop_key(self, key: str) -> None:
        with self._lock:
            db = self._conn()
            row = db.execute('SELECT blob FROM entries WHERE key = ?', (key,)).fetchone()
            if row:
                db.execute('DELETE FROM entries WHERE key = ?', (key,))
                self._release_blob_locked(row[0])
                db.commit()

    def _release_blob_locked(self, h: str) -> None:
        """Deletes a blob (file and row) that no entry names any more."""
        db = self._conn()
        if db.execute('SELECT 1 FROM entries WHERE blob = ? LIMIT 1', (h,)).fetchone():
            return
        row = db.execute('SELECT bytes FROM blobs WHERE hash = ?', (h,)).fetchone()
        db.execute('DELETE FROM blobs WHERE hash = ?', (h,))
        if row and self._total is not None:
            self._total -= int(row[0])
        try:
            self._blob_path(h).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning('Art cache: could not delete %s: %s', h, e)

    def evict(self) -> int:
        """Brings the cache under its budget (to LOW_WATER of it) and the disk above its free floor. Returns the
        number of entries removed."""
        self.flush_uses()
        removed = 0
        while True:
            with self._lock:
                total = self._total_locked()
                need_budget = total > self.budget * LOW_WATER if total > self.budget or removed else False
                need_free = self._free() < self.min_free
                if not (need_budget or need_free):
                    break
                db = self._conn()
                rows = db.execute(f'SELECT key, blob FROM entries ORDER BY {_SCORE_SQL} ASC LIMIT 200').fetchall()
                if not rows:
                    break
                for key, blob in rows:
                    db.execute('DELETE FROM entries WHERE key = ?', (key,))
                    self._release_blob_locked(blob)
                    removed += 1
                    if self._total_locked() <= self.budget * LOW_WATER and self._free() >= self.min_free:
                        break
                db.commit()
        if removed:
            self._stats['evicted'] += removed
            logger.info('Art cache: evicted %d images (now %.1f GB of %.1f GB)', removed,
                        self.total_bytes() / 1024 ** 3, self.budget / 1024 ** 3)
        return removed

    def reconcile(self) -> dict:
        """Start-up repair: removes writes left in tmp/, rows whose file is missing or empty, and files no row names."""
        out = {'tmp_removed': 0, 'rows_removed': 0, 'orphans_removed': 0}
        tmp = self.root / 'tmp'
        with self._lock:
            db = self._conn()
            for p in tmp.iterdir() if tmp.exists() else []:
                try:
                    p.unlink()
                    out['tmp_removed'] += 1
                except OSError:
                    pass
            known = {}
            for h, n in db.execute('SELECT hash, bytes FROM blobs').fetchall():
                known[h] = n
            missing = []
            for h, n in known.items():
                p = self._blob_path(h)
                try:
                    if p.stat().st_size != n:
                        missing.append(h)
                except OSError:
                    missing.append(h)
            for h in missing:
                out['rows_removed'] += db.execute('DELETE FROM entries WHERE blob = ?', (h,)).rowcount
                db.execute('DELETE FROM blobs WHERE hash = ?', (h,))
                try:
                    self._blob_path(h).unlink()
                except OSError:
                    pass
            out['rows_removed'] += db.execute('DELETE FROM entries WHERE blob NOT IN (SELECT hash FROM blobs)').rowcount
            db.execute('DELETE FROM blobs WHERE hash NOT IN (SELECT DISTINCT blob FROM entries)')
            live = {r[0] for r in db.execute('SELECT hash FROM blobs').fetchall()}
            db.commit()
            self._total = None
            blobs = self.root / 'blobs'
            for sub in blobs.iterdir() if blobs.exists() else []:
                if not sub.is_dir():
                    continue
                for p in sub.iterdir():
                    if p.name not in live:
                        try:
                            p.unlink()
                            out['orphans_removed'] += 1
                        except OSError:
                            pass
        self.evict()
        return out

    # -- fetching -------------------------------------------------------------------------------------------------
    @contextmanager
    def foreground(self) -> Iterator[None]:
        """Marks a request a person is waiting for; the background warmer holds off while any is running."""
        with self._fg_lock:
            self._fg += 1
        try:
            yield
        finally:
            with self._fg_lock:
                self._fg -= 1

    def foreground_busy(self) -> bool:
        return self._fg > 0

    def fetch(self, key: str, upstream: Callable[[], Fetched], library: bool = False,
              ttl_s: Optional[float] = None) -> Tuple[Fetched, str]:
        """The image for `key`: from disk, else from `upstream` (stored when it is an image). Returns
        ((status, content type, body), source) with source 'hit', 'miss' or 'stale'. One upstream fetch per key at a
        time: callers that arrive while it runs wait for it and read its result from disk. `upstream` may raise; the
        exception reaches the caller (unless a stale copy can answer)."""
        hit = self.get(key)
        if hit:
            self._stats['hits'] += 1
            return (200, hit[0], hit[1]), 'hit'
        while True:
            with self._flight_lock:
                ev = self._flights.get(key)
                if ev is None:
                    ev = threading.Event()
                    self._flights[key] = ev
                    leader = True
                else:
                    leader = False
            if leader:
                break
            ev.wait(30)
            hit = self.get(key)
            if hit:
                self._stats['hits'] += 1
                return (200, hit[0], hit[1]), 'hit'
            # The leader failed: try ourselves (one at a time again).
        try:
            self._stats['misses'] += 1
            self._stats['upstream_fetches'] += 1
            try:
                status, ctype, body = upstream()
            except Exception:
                self._stats['upstream_failures'] += 1
                stale = self.get(key, allow_stale=True)
                if stale:
                    self._stats['stale_served'] += 1
                    return (200, stale[0], stale[1]), 'stale'
                raise
            if status == 200 and body:
                self.put(key, body, library=library, ttl_s=ttl_s)
            else:
                self._stats['upstream_failures'] += 1
                stale = self.get(key, allow_stale=True)
                if stale:
                    self._stats['stale_served'] += 1
                    return (200, stale[0], stale[1]), 'stale'
            return (status, ctype, body), 'miss'
        finally:
            with self._flight_lock:
                self._flights.pop(key, None)
            ev.set()

    def report(self) -> dict:
        """Measured state for Settings and the logs: bytes on disk, image count, limits, free space, counters."""
        self.flush_uses()
        with self._lock:
            db = self._conn()
            entries, library = db.execute('SELECT COUNT(*), COALESCE(SUM(library), 0) FROM entries').fetchone()
            blobs = db.execute('SELECT COUNT(*) FROM blobs').fetchone()[0]
            total = self._total_locked()
        served = self._stats['hits'] + self._stats['misses']
        return {'root': str(self.root), 'bytes': total, 'images': blobs, 'urls': entries, 'library_urls': library,
                'budget_bytes': self.budget, 'min_free_bytes': self.min_free, 'disk_free_bytes': self._free(),
                'hit_rate': round(self._stats['hits'] / served, 3) if served else None, **self._stats}


_store: Optional[ArtCache] = None
_store_lock = threading.Lock()


def store_root() -> Path:
    explicit = os.environ.get('LUMA_ART_CACHE_DIR')
    return Path(explicit) if explicit else paths.cache_dir() / 'art'


def store() -> ArtCache:
    """The process's cache (re-made if LUMA_ART_CACHE_DIR / LUMA_CACHE_DIR changed, as the tests do)."""
    global _store
    root = store_root()
    with _store_lock:
        if _store is None or _store.root != root:
            _store = ArtCache(root, _gb_env('LUMA_ART_CACHE_GB', DEFAULT_BUDGET_GB),
                              _gb_env('LUMA_ART_CACHE_MIN_FREE_GB', DEFAULT_MIN_FREE_GB))
        return _store
