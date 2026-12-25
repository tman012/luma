"""v204c (PM): pre-grab duplicate guard for movies. Before any movie grab (scanner automatic and manual),
the movie is skipped when
(a) the library already has it: a 'Title (Year)' folder (Luma's folder naming, matched like the importer's
    existing_folder) holding a video file, in any routed root (Video/4K, Full Rips, Recently Released,
    Movies: movie_import.ROUTE_FOLDERS, siblings of library_root) or library_root itself; or
(b) qBittorrent already has a torrent for it: GET /api/v2/torrents/info (every category and tag, Radarr's
    too) through Luma's own qBittorrent Web API session (library_mover._qbit_session, the one grabs use),
    each torrent name parsed with movie_scanner.parse and matched on normalized title and year. A torrent on
    the movie blocklist (it finished without a usable video), a release rejected by Luma's active movie
    release filters (e.g. SCREENER/CAM/TS), or an old completed seed (>24 h old when the movie is not in the
    library) doesn't count: it isn't a usable copy of the movie.
qBittorrent unreachable, or a bad answer: fail closed (skip; the scanner retries on its next pass).
Every skip is logged at INFO. Reads only."""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Dict, Optional

import requests

logger = logging.getLogger(__name__)

ON_DISK = 'already in the library'
IN_QBIT = 'already in qBittorrent'
NO_QBIT = "qBittorrent can't be reached to check for a duplicate"
NO_TITLE = 'no title to check for a duplicate'
VIDEO_EXTS = ('.mkv', '.mp4', '.avi', '.m4v', '.ts', '.m2ts', '.mov', '.wmv', '.mpg', '.mpeg', '.webm')
STALE_SEED_AGE_S = 86400


def _roots() -> list:
    from app import movie_import as mi
    lib = mi.root()
    if not lib:
        return []
    parent = os.path.dirname(os.path.normpath(lib))
    out = [os.path.join(parent, v) for v in mi.ROUTE_FOLDERS.values()]
    return out + ([lib] if os.path.normpath(lib) not in [os.path.normpath(p) for p in out] else [])


def _has_video(path: str) -> bool:
    for _, _, files in os.walk(path):
        if any(os.path.splitext(f)[1].lower() in VIDEO_EXTS for f in files):
            return True
    return False


def is_4k(name: Any) -> bool:
    """v359: a 2160p release or torrent name (file_management.classify)."""
    try:
        from app import file_management as fm
        return fm.classify(str(name or '')).get('resolution') == '2160p'
    except Exception:                                   # noqa: BLE001
        return False


def _roots_for(scope: Optional[str]) -> list:
    if scope != '4k':
        return _roots()
    from app import movie_import as mi
    lib = mi.root()
    if not lib:
        return []
    return [os.path.join(os.path.dirname(os.path.normpath(lib)), mi.ROUTE_FOLDERS['4k'])]


def on_disk(title: str, year: Any, scope: Optional[str] = None) -> Optional[str]:
    """The library folder already holding this movie (a video file inside), else None. v359: *scope* '4k':
    only the 4K folder counts."""
    from app import movie_import as mi
    folder = mi.render(mi.naming()['folder'], title, year, '', mi.naming())
    for r in _roots_for(scope):
        if not os.path.isdir(r):
            continue
        hit = mi.existing_folder(r, folder)
        if hit and _has_video(os.path.join(r, hit)):
            return os.path.join(r, hit)
    return None


def _blocklisted() -> set:
    """Hashes on the movie blocklist; empty when it can't be read (the torrent then counts as a duplicate)."""
    try:
        from app import movie_scanner, movie_settings as ms
        with ms.connect() as conn:
            movie_scanner.ensure(conn)
            return {str(r['info_hash']).lower() for r in
                    conn.execute('SELECT info_hash FROM movie_blocklist WHERE info_hash IS NOT NULL')}
    except Exception as e:                              # noqa: BLE001
        logger.warning('Movie duplicate check: blocklist unreadable (%s)', type(e).__name__)
        return set()


def _is_rejected_release(name: str, scope: Optional[str]) -> bool:
    """True when *name* fails active movie release filters (e.g. SCREENER, CAM, TS, HC)."""
    try:
        from app import movie_release_filters as rf
        ignore = ('reject_x265',) if scope == '4k' else ()
        return bool(rf.file_rejection_reasons((name,), ignore=ignore))
    except Exception:                                   # noqa: BLE001
        return False


def _is_stale_completed_seed(t: Any, now_ts: float) -> bool:
    """True for a completed seeding torrent that finished > STALE_SEED_AGE_S ago.

    Active downloads and recently completed torrents (which may still be importing)
    always return False; dicts missing progress/state/completion_on return False
    (conservative). Because check() already verified the movie is not on disk, an
    old orphaned seed (e.g. an unimported/deleted Radarr torrent) does not block
    a new watchlist grab.
    """
    if not isinstance(t, dict):
        return False
    from app import library_mover as mover
    try:
        prog = float(t.get('progress'))
    except (TypeError, ValueError):
        return False
    if prog < 1.0 or str(t.get('state') or '') not in mover.COMPLETED_STATES:
        return False
    try:
        comp = float(t.get('completion_on') or 0)
    except (TypeError, ValueError):
        return False
    return comp > 0 and (now_ts - comp) >= STALE_SEED_AGE_S


def in_qbit(title: str, year: Any, session_factory: Callable = requests.Session,
            now: Optional[float] = None, scope: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """{'hit': name or None} after asking qBittorrent; None when it can't be asked (fail closed). v359: *scope*
    '4k': only a 2160p torrent counts."""
    from app import library_mover as mover, movie_scanner, tv_match
    now_ts = time.time() if now is None else float(now)
    sess, url = mover._qbit_session(session_factory, now)
    if not sess:
        return None
    try:
        try:
            r = sess.get(f'{url}/api/v2/torrents/info', timeout=10, allow_redirects=False)
            got = r.json() if r.status_code == 200 else None
        except (requests.RequestException, ValueError):
            got = None
        if not isinstance(got, list):
            return None
        want = tv_match.normalize(title)
        y = int(year) if str(year or '').isdigit() else None
        bad = _blocklisted()
        for t in got:
            name = str((t or {}).get('name') or '') if isinstance(t, dict) else ''
            if bad and isinstance(t, dict) and str(t.get('hash') or '').lower() in bad:
                continue
            if scope == '4k' and not is_4k(name):
                continue
            if _is_rejected_release(name, scope):
                continue
            if _is_stale_completed_seed(t, now_ts):
                continue
            n, ty = movie_scanner.parse(name)
            if n and n == want and (y is None or (ty is not None and abs(ty - y) <= 1)):   # v208: ±1 as the scanner
                return {'hit': name}
        return {'hit': None}
    finally:
        mover._close(sess)


def check(title: str, year: Any, session_factory: Callable = requests.Session,
          now: Optional[float] = None, scope: Optional[str] = None) -> Optional[str]:
    """None: no duplicate, grab. Else the skip reason (logged at INFO). v206 (Reviewer): a missing or blank
    title can't be checked, so it fails closed too (skip)."""
    if not isinstance(title, str) or not title.strip():
        logger.info('Movie grab skipped: (%s): %s', year, NO_TITLE)
        return NO_TITLE
    where = on_disk(title, year, scope) if scope else on_disk(title, year)
    if where:
        logger.info('Movie grab skipped: %s (%s) %s (%s)', title, year, ON_DISK, where)
        return ON_DISK
    q = in_qbit(title, year, session_factory, now, scope) if scope else in_qbit(title, year, session_factory, now)
    if q is None:
        logger.info('Movie grab skipped: %s (%s): %s; retried later', title, year, NO_QBIT)
        return NO_QBIT
    if q['hit']:
        logger.info('Movie grab skipped: %s (%s) %s (%s)', title, year, IN_QBIT, q['hit'])
        return IN_QBIT
    return None
