"""v202 the native movie watchlist (piece 2): Add to watchlist / In watchlist.

Store: the watchlist table in movies.db (movie_settings). Filled only from the owner's adds on the test
install; never seeded from, read from or written to Radarr. Always on, so
prod keeps its Radarr watchlist unchanged.

GET    /api/movies/watchlist/tmdb-ids      {tmdb_ids}
GET    /api/movies/watchlist                {movies: [{tmdb_id, title, year, profile_id, added_at}]}
POST   /api/movies/watchlist                {tmdb_id, title, year?, profile_id?}  (default profile when omitted)
DELETE /api/movies/watchlist/<tmdb_id>
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional

from flask import Blueprint, request

from app import movie_settings as ms

bp = Blueprint('movie_watchlist', __name__)
logger = logging.getLogger(__name__)
MAX_ID = 10 ** 9


def _guard_or_service(write: bool = False):
    """v300: as the owner's guard, but the service key (a trusted companion) is accepted too."""
    from app import start_flow
    if start_flow.service_key_request():
        return None
    return ms._guard(write)


def tmdb_ids() -> List[int]:
    with ms.connect() as conn:
        return [r['tmdb_id'] for r in conn.execute('SELECT tmdb_id FROM watchlist ORDER BY added_at')]


def movies() -> List[Dict[str, Any]]:
    with ms.connect() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM watchlist ORDER BY added_at DESC')]


def _int(v: Any, lo: int = 1, hi: int = MAX_ID) -> Optional[int]:
    return v if type(v) is int and lo <= v <= hi else None


def _reopen_deleted_grabs(conn, tid: int, ts: float) -> None:
    """When a movie is re-added to the watchlist after a prior copy was deleted (e.g. a bad/HC file),
    mark old 'imported' grabs as 'replaced' and blocklist their release titles so the scanner searches
    for a clean replacement instead of permanently skipping the movie."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'movie_grabs' not in tables:
        return
    old = conn.execute(
        "SELECT id, release_title, hash FROM movie_grabs WHERE tmdb_id = ? AND state = 'imported'",
        (tid,),
    ).fetchall()
    if not old:
        return
    conn.execute(
        "UPDATE movie_grabs SET state = 'replaced', updated_at = ? WHERE tmdb_id = ? AND state = 'imported'",
        (ts, tid),
    )
    if 'movie_blocklist' in tables:
        for r in old:
            title = str(r['release_title'] or '').strip()
            h = str(r['hash'] or '').strip() or None
            if title and not conn.execute(
                'SELECT 1 FROM movie_blocklist WHERE tmdb_id = ? AND release_title = ?',
                (tid, title),
            ).fetchone():
                conn.execute(
                    'INSERT INTO movie_blocklist (tmdb_id, release_title, info_hash, added_at) VALUES (?, ?, ?, ?)',
                    (tid, title, h, ts),
                )
    if 'movie_scan' in tables:
        conn.execute(
            'UPDATE movie_scan SET search_attempts = 0, next_search_at = NULL WHERE tmdb_id = ?',
            (tid,),
        )


def add(body: Any, now: Optional[float] = None) -> Dict[str, Any]:
    if not isinstance(body, dict) or set(body) - {'tmdb_id', 'title', 'year', 'profile_id'}:
        raise ms.Invalid({'_': 'Invalid'})
    errors: Dict[str, str] = {}
    tid = _int(body.get('tmdb_id'))
    title = body.get('title')
    year = body.get('year')
    if tid is None:
        errors['tmdb_id'] = 'Invalid'
    if not isinstance(title, str) or not title.strip() or len(title) > 300:
        errors['title'] = 'Invalid'
    if year is not None and _int(year, 1870, 2200) is None:
        errors['year'] = 'Invalid'
    ts = time.time() if now is None else now
    with ms.connect() as conn:
        pid = body.get('profile_id')
        if pid is None:
            r = conn.execute('SELECT id FROM profiles WHERE is_default = 1').fetchone()
            pid = r['id'] if r else None
        elif _int(pid) is None or not conn.execute('SELECT 1 FROM profiles WHERE id = ?', (pid,)).fetchone():
            errors['profile_id'] = 'Invalid'
        if errors:
            raise ms.Invalid(errors)
        existed = conn.execute('SELECT 1 FROM watchlist WHERE tmdb_id = ?', (tid,)).fetchone() is not None
        conn.execute('INSERT INTO watchlist (tmdb_id, title, year, profile_id, added_at) VALUES (?, ?, ?, ?, ?)'
                     ' ON CONFLICT(tmdb_id) DO UPDATE SET profile_id = excluded.profile_id',
                     (tid, title.strip(), year, pid, ts))
        if not existed:
            _reopen_deleted_grabs(conn, tid, ts)
        row = dict(conn.execute('SELECT * FROM watchlist WHERE tmdb_id = ?', (tid,)).fetchone())
    try:
        from app import movie_scanner as _sc
        _sc.on_watchlist_added(tid, now)
    except Exception:  # noqa: BLE001 - a kick never fails the add
        logger.exception('Movie scanner kick after watchlist add failed')
    return row


# wl-images: called with the tmdb id after a removal (main prunes the stored sheet images at once).
removed_hooks: List[Callable[[int], None]] = []
# wl-images: called with the listed movies before they are sent (main adds `wl_images`).
list_hooks: List[Callable[[List[Dict[str, Any]]], None]] = []


def remove(tid: int) -> bool:
    with ms.connect() as conn:
        gone = conn.execute('DELETE FROM watchlist WHERE tmdb_id = ?', (tid,)).rowcount > 0
    if gone:
        for h in removed_hooks:
            try:
                h(tid)
            except Exception:  # noqa: BLE001 - a hook never fails the removal
                pass
    return gone


@bp.route('/api/movies/watchlist/tmdb-ids', methods=['GET'])
def ids_get():
    return _guard_or_service() or ms._out({'tmdb_ids': tmdb_ids()})


@bp.route('/api/movies/watchlist/profiles', methods=['GET'])
def profiles_get():
    """v204: the Add to watchlist picker (MobileUpgradeSheet, and SmartHome's with the service key): ids and names only."""
    return _guard_or_service() or ms._out([{'id': p['id'], 'name': p['name']} for p in ms.picker_profiles()])


@bp.route('/api/movies/watchlist', methods=['GET'])
def list_get():
    err = ms._guard()
    if err:
        return err
    rows = movies()
    for h in list_hooks:
        try:
            h(rows)
        except Exception:  # noqa: BLE001
            pass
    return ms._out({'movies': rows})


@bp.route('/api/movies/watchlist', methods=['POST'])
def add_post():
    err = _guard_or_service(write=True)
    if err:
        return err
    try:
        return ms._out({'success': True, 'movie': add(request.get_json(silent=True))}, 201)
    except ms.Invalid as e:
        return ms._out({'success': False, 'error': 'Invalid', 'errors': e.errors}, 400)


@bp.route('/api/movies/watchlist/<int:tid>', methods=['DELETE'])
def remove_delete(tid: int):
    err = _guard_or_service(write=True)
    if err:
        return err
    if not remove(tid):
        return ms._out({'success': False, 'error': 'Not found'}, 404)
    return ms._out({'success': True})


# ------------------------------------------------------------------ v203 the movie page's searches

def _search_out(r):
    st = int(r.pop('status', 200) or 200)
    return ms._out(r, st)


@bp.route('/api/movies/watchlist/<int:tid>/search', methods=['POST'])
def search_post(tid: int):
    from app import movie_scanner
    return ms._guard(write=True) or _search_out(movie_scanner.manual(tid))


@bp.route('/api/movies/watchlist/<int:tid>/interactive', methods=['POST'])
def interactive_post(tid: int):
    from app import movie_scanner
    return ms._guard(write=True) or _search_out(movie_scanner.interactive(tid))


@bp.route('/api/movies/watchlist/<int:tid>/interactive/grab', methods=['POST'])
def interactive_grab_post(tid: int):
    from app import movie_scanner
    err = ms._guard(write=True)
    if err:
        return err
    r = movie_scanner.grab_release(tid, request.get_json(silent=True))
    if not r.get('ok') and 'status' not in r:
        r['status'] = 200                      # a refused grab is an answer, like TV's
    return _search_out(r)
