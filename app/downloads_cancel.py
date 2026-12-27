"""POST /api/downloads/cancel/<hash>: stop a download that hasn't finished. The signed-in owner or Luma's service key.

SmartHome's phone app cancels with it. /api/downloads/remove/<hash>, which can remove finished downloads, stays with
the owner signed in to Luma (docs/file-management.md).

qBittorrent is read first and a download is cancelled only when all of these hold (409 otherwise):
  * it isn't complete and never was: progress under 1, no completion time, never seeded
  * its state is a downloading one (CANCELLABLE): not checking, moving or seeding
Its partial files go with it, unless another torrent uses the same data or it sits in a library folder: they stay then.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional

import requests
from flask import Blueprint, jsonify

logger = logging.getLogger(__name__)
bp = Blueprint('downloads_cancel', __name__)

CANCELLABLE = frozenset({'downloading', 'forcedDL', 'stalledDL', 'metaDL', 'forcedMetaDL', 'queuedDL', 'pausedDL',
                         'stoppedDL', 'error'})
_HASH = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
_on_cancel: List[Callable[[], None]] = []


def init(on_cancel: Callable[[], None]) -> None:
    """on_cancel() runs after a download is cancelled (main.py: the queue is read afresh)."""
    _on_cancel[:] = [on_cancel]


def unfinished(t: Dict[str, Any], now: float) -> bool:
    """True only when the torrent is certainly incomplete and always was; anything unreadable counts as finished."""
    try:
        progress = float(t['progress'])
        completed = float(t.get('completion_on') or 0)
        seeded = float(t.get('seeding_time') or 0)
    except (KeyError, TypeError, ValueError):
        return False
    # never completed is 0 or -1, or (older qBittorrent) an unsigned -1, far in the future
    return (0 <= progress < 1 and not 0 < completed <= now + 86400 and seeded <= 0
            and t.get('state') in CANCELLABLE)


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b.rstrip('/') + '/') or b.startswith(a.rstrip('/') + '/')


def may_delete_files(t: Dict[str, Any], torrents: List[Dict[str, Any]]) -> bool:
    """Whether the partial files belong to this torrent alone and are outside every library folder."""
    from app import file_management as fm

    def path_of(x: Dict[str, Any]) -> str:
        raw = str(x.get('content_path') or '').replace('\\', '/').rstrip('/')
        return os.path.normpath(raw) if raw else ''

    mine = path_of(t)
    if not mine:
        return False
    if any(_overlap(mine, p) for p in (path_of(x) for x in torrents if x.get('hash') != t.get('hash')) if p):
        return False
    store = fm.load()
    local = os.path.realpath(fm.map_path(mine, store.get('path_map') or []))
    return not any(_overlap(local, os.path.realpath(p['path']))
                   for p in store.get('paths') or [] if isinstance(p, dict) and p.get('path'))


def _delete(h: str, files: bool) -> bool:
    from app import library_mover, qbit_connector, storage_cleanup
    sess, url = storage_cleanup._session()
    if sess is None:
        return False
    try:
        r = sess.post(f'{url}/api/v2/torrents/delete', data={'hashes': h, 'deleteFiles': 'true' if files else 'false'},
                      timeout=15, allow_redirects=False)
        return qbit_connector.ok_status(r.status_code)
    except requests.RequestException as e:
        logger.warning('Cancel download: torrents/delete failed (%s)', type(e).__name__)
        return False
    finally:
        library_mover._close(sess)


def _access() -> Optional[Any]:
    from app import start_flow
    if start_flow.service_key_request():
        return None
    _user, err = start_flow.require_signed_in_owner()
    return err


def _out(body: Dict[str, Any], status: int = 200):
    r = jsonify(body)
    r.headers['Cache-Control'] = 'no-store'
    return r, status


@bp.route('/api/downloads/cancel/<torrent_hash>', methods=['POST'])
def cancel_download(torrent_hash: str):
    err = _access()
    if err is not None:
        return err
    from app import storage_cleanup
    h = torrent_hash.strip().lower()
    if not _HASH.fullmatch(h):
        return _out({'success': False, 'error': 'Invalid torrent hash'}, 400)
    torrents = storage_cleanup.fetch_torrents()
    if torrents is None:
        return _out({'success': False, 'error': "Can't reach qBittorrent, so nothing was cancelled"}, 502)
    torrents = [t for t in torrents if isinstance(t, dict)]
    t = next((t for t in torrents if str(t.get('hash') or '').lower() == h), None)
    if t is None:
        return _out({'success': False, 'error': 'That download is no longer in qBittorrent'}, 404)
    if not unfinished(t, time.time()):
        return _out({'success': False, 'error': 'That download has finished, so it was left alone'
                     if t.get('state') in CANCELLABLE or float(t.get('progress') or 0) >= 1
                     else "That download is being checked or moved, so it can't be cancelled now"}, 409)
    files = may_delete_files(t, torrents)
    if not _delete(h, files):
        return _out({'success': False, 'error': "qBittorrent didn't cancel the download"}, 502)
    logger.info('Cancelled unfinished download %s (partial files %s)', h[:12], 'deleted' if files else 'kept')
    for fn in _on_cancel:
        fn()
    return _out({'success': True, 'files_deleted': files})
