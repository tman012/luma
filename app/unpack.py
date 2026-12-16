"""Unpacks RAR releases so they can be imported (Dec 2026).

Scene releases come as RAR volumes (name.rar + name.r00.., or name.part01.rar..) with the video stored inside. The
importers (library_mover, tv_downloads, movie_import) used to wait an hour for an outside unpacker that this server
doesn't have, then gave up with "no video files". Now, when a finished download holds RAR volumes and no video:

* the video members are unpacked into <downloads>/.luma-unpack/<torrent hash>/, beside the downloads, so the
  importers' downloads-folder checks and the remote mover's path map apply unchanged; the download itself is never
  touched and keeps seeding;
* in the background, one archive at a time (an 8 GB release reads and writes 8 GB), after a free-space check; each
  file is written to a temporary name and renamed when rarfile has checked its CRC;
* a finished folder carries DONE_MARK, so a restart doesn't unpack it again;
* stored archives (scene's -m0) rarfile reads itself; compressed ones go through unrar, installed in the image (the
  Docker build fails without it). A password-protected archive, a missing volume or a bad CRC fails with the reason,
  which the importer shows; a failure is retried after FAILED_HOLD_S (the importers' own retries);
* the folder goes once its import succeeded (remove()), and sweep() clears any left for SWEEP_AFTER_S.

rarfile (pure Python, ISC licence) reads the archives and checks every file's CRC; unrar (RARLAB's freeware, Debian
non-free) does the decompressing for it, the reference tool for RAR 4 and 5 and multi-volume sets.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import shutil
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import rarfile

logger = logging.getLogger(__name__)

DIR_NAME = '.luma-unpack'
DONE_MARK = '.done'
PARTIAL = '.luma-unpacking'
FAILED_HOLD_S = 600
SWEEP_AFTER_S = 2 * 86400
SPACE_MARGIN = 1 << 30           # leave 1 GB free on the downloads disk
CHUNK = 8 << 20

_lock = threading.Lock()
_queue: List[Tuple[str, str, List[str], Callable[[str], bool]]] = []
_running: Optional[str] = None
_failed: Dict[str, Tuple[float, str]] = {}
_worker: Optional[threading.Thread] = None
_active = False                  # a worker owns the queue; set and cleared under _lock only

_FIRST_NEW = re.compile(r'\.part0*1\.rar$', re.I)
_LATER_NEW = re.compile(r'\.part\d+\.rar$', re.I)


def is_volume(name: str) -> bool:
    """A RAR volume name: x.rar, x.r00.., x.partNN.rar."""
    n = name.lower()
    return n.endswith('.rar') or bool(re.search(r'\.r\d{2,3}$', n))


def first_volumes(paths: List[str]) -> List[str]:
    """The first volume of each archive among *paths* (any volumes of it): x.part01.rar, or x.rar for the old style."""
    out = []
    for p in sorted(set(paths)):
        n = os.path.basename(p)
        if _FIRST_NEW.search(n) or (n.lower().endswith('.rar') and not _LATER_NEW.search(n)):
            out.append(p)
    return out


_KEY = re.compile(r'^([0-9a-f]{40}|[0-9a-f]{64})$')


def folder(root: str, key: str) -> str:
    """<root>/.luma-unpack/<hash>. *key* must be a torrent hash: anything else raises ValueError."""
    key = (key or '').lower()
    if not _KEY.match(key):
        raise ValueError('not a torrent hash')
    return os.path.join(root, DIR_NAME, key)


def _safe_name(name: str) -> Optional[str]:
    base = name.replace('\\', '/').rsplit('/', 1)[-1]
    if not base or base in ('.', '..') or '\x00' in base or base.startswith('.'):
        return None
    return base


def _done_files(out: str) -> List[str]:
    return sorted(os.path.join(out, f) for f in os.listdir(out)
                  if not f.startswith('.') and os.path.isfile(os.path.join(out, f)))


def ensure(key: str, root: str, volumes: List[str], is_video: Callable[[str], bool],
           now: Optional[float] = None) -> Tuple[str, object]:
    """Where the unpacking of torrent *key* stands: ('done', [unpacked files]), ('running', None) or
    ('failed', reason). Starts it (in the background) when it hasn't been."""
    now = time.time() if now is None else now
    key = key.lower()
    try:
        out = folder(root, key)
    except ValueError:
        return 'failed', 'no torrent hash to unpack under'
    if os.path.isfile(os.path.join(out, DONE_MARK)):
        return 'done', _done_files(out)
    firsts = first_volumes(volumes)
    if not firsts:
        return 'failed', 'no first RAR volume'
    with _lock:
        if _running == key or any(q[0] == key for q in _queue):
            return 'running', None
        f = _failed.get(key)
        if f and now - f[0] < FAILED_HOLD_S:
            return 'failed', f[1]
        _failed.pop(key, None)
        _queue.append((key, root, firsts, is_video))
        start = not _active
        if start:
            _claim_worker()
    if start:
        _start_worker()
    return 'running', None


def _claim_worker() -> None:
    """Caller holds _lock: from now on a worker owns the queue. A worker that has said it is leaving never takes
    another item, so an item queued as it left always gets a new one (Dec 16: is_alive() let one sit forever)."""
    global _active
    _active = True


def _start_worker() -> None:
    global _worker
    _worker = threading.Thread(target=_work, name='luma-unpack', daemon=True)
    _worker.start()


def _work() -> None:
    global _running, _active
    while True:
        with _lock:
            if not _queue:
                _running = None
                _active = False
                return
            key, root, firsts, is_video = _queue.pop(0)
            _running = key
        try:
            unpack(key, root, firsts, is_video)
        except Exception as e:              # the reason is shown on the import; never kill the worker
            why = _reason(e)
            logger.warning('Unpack %s failed: %s', key[:8], why)
            with _lock:
                _failed[key] = (time.time(), why)


def _reason(e: Exception) -> str:
    if isinstance(e, Unusable):
        return str(e)
    if isinstance(e, rarfile.RarCannotExec):
        return 'compressed RAR archive and no unrar in this install (it comes in the Luma image)'
    if isinstance(e, rarfile.NeedFirstVolume):
        return 'first RAR volume missing'
    if isinstance(e, rarfile.BadRarFile):
        return f'damaged RAR archive ({e})'
    if isinstance(e, OSError) and e.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
        return f"can't write the {DIR_NAME} folder in the downloads folder (mount it writable: docs/file-management.md)"
    if isinstance(e, OSError):
        return f'unpack failed ({e.strerror or type(e).__name__})'
    return f'unpack failed ({type(e).__name__})'


class Unusable(Exception):
    """The archive can't give a video: the message says why."""


def unpack(key: str, root: str, firsts: List[str], is_video: Callable[[str], bool]) -> List[str]:
    """Unpacks the video members of the archives starting at *firsts* into folder(root, key) and marks it done.
    Runs in the worker; raises on any failure, leaving no partial file behind."""
    out = folder(root, key)
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):                       # a run cut short (restart): start that folder over
        if f.endswith(PARTIAL):
            os.unlink(os.path.join(out, f))
    plan = []
    for first in firsts:
        rf = rarfile.RarFile(first)
        if rf.needs_password():
            raise Unusable('password-protected RAR archive')
        for info in rf.infolist():
            name = _safe_name(info.filename)
            if info.is_dir() or not name or not is_video(name):
                continue
            if info.needs_password():
                raise Unusable('password-protected RAR archive')
            plan.append((rf, info, name))
    if not plan:
        raise Unusable('no video in the RAR archive')
    need = sum(i.file_size for _, i, n in plan if not os.path.exists(os.path.join(out, n)))
    st = os.statvfs(out)
    if need + SPACE_MARGIN > st.f_bavail * st.f_frsize:
        raise Unusable(f'not enough space in the downloads folder to unpack ({need >> 20} MB needed)')
    t0 = time.time()
    made = []
    for rf, info, name in plan:
        dest = os.path.join(out, name)
        if os.path.exists(dest):
            made.append(dest)
            continue
        tmp = dest + PARTIAL
        try:
            with rf.open(info) as src, open(tmp, 'xb') as dst:     # rarfile checks the CRC at the end
                shutil.copyfileobj(src, dst, CHUNK)
            os.rename(tmp, dest)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        made.append(dest)
    open(os.path.join(out, DONE_MARK), 'w').close()
    logger.info('Unpacked %s: %s (%d MB in %d s)', key[:8], ', '.join(os.path.basename(m) for m in made),
                need >> 20, time.time() - t0)
    return made


def remove(root: str, key: str) -> None:
    """The import of *key* succeeded: its unpacked copy goes (the library has its own)."""
    try:
        out = folder(root, key)
    except ValueError:
        return
    with _lock:
        if _running == key.lower():
            return
    if os.path.isdir(out):
        shutil.rmtree(out, ignore_errors=True)
        logger.info('Unpack %s: removed the unpacked copy', key[:8])


def sweep(root: str, now: Optional[float] = None) -> int:
    """Removes unpacked folders untouched for SWEEP_AFTER_S (an import that never finished). Returns how many."""
    now = time.time() if now is None else now
    base = os.path.join(root, DIR_NAME)
    n = 0
    try:
        names = os.listdir(base)
    except OSError:
        return 0
    for key in names:
        if not _KEY.match(key):
            continue                      # not one of ours
        p = os.path.join(base, key)
        with _lock:
            busy = _running == key or any(q[0] == key for q in _queue)
        try:
            old = now - os.lstat(p).st_mtime > SWEEP_AFTER_S
        except OSError:
            continue
        if not busy and old and os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
            n += 1
    if n:
        logger.info('Unpack: swept %d unpacked folder(s) left over', n)
    return n


def _reset() -> None:
    """Tests: forget the queue and failures."""
    global _running, _active
    with _lock:
        _queue.clear()
        _failed.clear()
        _running = None
        _active = False
