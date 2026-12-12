"""Bot routes behind the MCP server's download, watchlist and recently-added tools (voice, Home Assistant).

POST /api/bot/download    {media_type: movie|tv, tmdb_id, title, year?, season?, episode?, quality_profile?}
GET  /api/bot/watchlist   {movies: [...], shows: [...]}  watchlisted films, and monitored shows that haven't premiered
GET  /api/bot/recent      ?media_type=&limit=            newest additions to Plex

A download is Luma's own: a film joins the native watchlist (the movie scanner searches it), a show joins Luma's TV
and its monitored episodes are searched. Owner or service key only; the orb lets only the owner ask (local_voice).
A request Luma understands but can't do answers 200 with success false and a sentence to read out.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)
bp = Blueprint('bot_requests', __name__)

RECENT_MAX = 50
SHOW_WINDOW = 200          # newest episodes read per show library, to find the newest shows


def _guard():
    from app import tv_settings
    return tv_settings._owner_or_service()


def _cannot(message: str):
    return jsonify({'success': False, 'message': message})


def _whole(v: Any, lo: int) -> bool:
    return type(v) is int and v >= lo


def _profile_id(name: Optional[str], profiles: List[Dict[str, Any]]) -> Optional[int]:
    """The profile called *name*; None when none was asked for (the default). ValueError names the choices."""
    if not name:
        return None
    for p in profiles:
        if str(p['name']).strip().casefold() == name.strip().casefold():
            return p['id']
    raise ValueError(f"there is no quality profile called {name}. Choose from: "
                     + ', '.join(str(p['name']) for p in profiles))


# ------------------------------------------------------------------ download

def _movie(tid: int, title: str, year: Optional[int], profile: Optional[str]) -> Dict[str, Any]:
    from app import movie_scanner, movie_settings, movie_watchlist
    pid = _profile_id(profile, movie_settings.picker_profiles())
    listed = tid in movie_watchlist.tmdb_ids()
    if listed and pid is None:                # adding again would put its profile back to the default
        movie_scanner.on_watchlist_added(tid)
    else:
        movie_watchlist.add({'tmdb_id': tid, 'title': title, 'year': year, 'profile_id': pid})
    said = f'{title} is already on the watchlist.' if listed else f'Added {title} to the watchlist.'
    return {'success': True, 'already_exists': listed,
            'message': f"{said} Luma downloads it as soon as it finds a good copy."}


def _what(title: str, season: Optional[int], episode: Optional[int]) -> str:
    return title + (f' season {season}' if season is not None else '') + (f' episode {episode}' if episode is not None else '')


def _missing(title: str, season: int, episode: Optional[int]) -> Dict[str, Any]:
    return {'success': False, 'message': f"{title} has no{_what('', season, episode)}"}


def _show(tid: int, title: str, season: Optional[int], episode: Optional[int], profile: Optional[str]) -> Dict[str, Any]:
    from app import tv_calendar, tv_monitor, tv_scan, tv_search, tv_store
    pid = _profile_id(profile, tv_monitor.profiles())
    with tv_store.connect() as conn:
        row = conn.execute('SELECT id FROM series WHERE tmdb_id = ? AND path_id IS NOT NULL', (tid,)).fetchone()
    known = row is not None
    if known:
        sid = row['id']
    else:
        if season is not None:                # asking for one that doesn't exist mustn't leave the show behind
            data = tv_scan.fetch_show(tid)
            if not data:
                return {'success': False, 'message': f"TMDb doesn't have {title}"}
            eps = (data['seasons'].get(season) or {}).get('episodes') or []
            if not eps or (episode is not None and episode not in [e.get('episode_number') for e in eps]):
                return _missing(title, season, episode)
        out = tv_calendar.add(tid, None, monitor='all' if season is None else 'none', profile_id=pid,
                              search=season is None)
        if not out['ok']:
            return {'success': False, 'message': out['error']}
        sid = out['series_id']
        if season is None:
            return {'success': True, 'already_exists': False,
                    'message': f'Added {title}. Luma is looking for its episodes.'}
    what = _what(title, season, episode)
    scope: Dict[str, Any] = {}
    with tv_store.write() as conn:
        if season is None:
            tv_monitor.apply(conn, sid, 'all')
        else:
            ids = [e['id'] for e in conn.execute('SELECT id, episode_number FROM episodes WHERE series_id = ? AND season_number = ?',
                                                 (sid, season)) if episode in (None, e['episode_number'])]
            if not ids:
                return _missing(title, season, episode)
            if episode is None:
                tv_monitor.set_season(conn, sid, season, True)
                scope = {'season': season}
            else:
                tv_monitor.set_episodes(conn, sid, ids, True)
                scope = {'episode_id': ids[0]}
    if known and pid is not None:
        tv_monitor.edit(sid, {'profile_id': pid})
    # A season or an episode was asked for by number; a whole show with many gaps is left to the nightly sweep.
    found = tv_search.monitor_search(sid, confirm=season is not None, **scope)
    if found.get('started'):
        said = f'Looking for {what} now.'
    elif found.get('confirm'):
        said = f"{what} is missing {found['confirm']} episodes. Luma will look for them over the next few nights."
    else:
        said = f'Nothing to download for {what} right now. Luma will watch for new episodes.'
    return {'success': True, 'already_exists': known, 'message': said}


@bp.route('/api/bot/download', methods=['POST'])
def download_post():
    err = _guard()
    if err:
        return err
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    kind, tid, title = body.get('media_type'), body.get('tmdb_id'), body.get('title')
    year, season, episode, profile = (body.get(k) for k in ('year', 'season', 'episode', 'quality_profile'))
    if (kind not in ('movie', 'tv') or not _whole(tid, 1) or not isinstance(title, str) or not title.strip()
            or (profile is not None and not isinstance(profile, str))
            or (season is not None and (kind != 'tv' or not _whole(season, 0)))
            or (episode is not None and (season is None or not _whole(episode, 1)))):
        return jsonify({'success': False, 'error': 'Invalid'}), 400
    title = title.strip()
    from app import movie_settings, tv_tmdb
    try:
        out = _movie(tid, title, year, profile) if kind == 'movie' else _show(tid, title, season, episode, profile)
    except movie_settings.Invalid as e:
        return jsonify({'success': False, 'error': 'Invalid', 'errors': e.errors}), 400
    except (ValueError, tv_tmdb.TmdbError) as e:
        return _cannot(str(e))
    if out['success']:
        logger.info('Bot download: %s %s (tmdb %s) season=%s episode=%s', kind, title, tid, season, episode)
    return jsonify(out)


# ------------------------------------------------------------------ watchlist

def unpremiered(today: Optional[str] = None) -> List[Dict[str, Any]]:
    """Monitored shows none of whose regular episodes has aired, soonest first (no date yet: last)."""
    from app import tv_store
    today = today or dt.date.today().isoformat()
    with tv_store.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            'SELECT s.tmdb_id, s.title, s.year, MIN(e.air_date) AS premiere_date FROM series s LEFT JOIN episodes e'
            ' ON e.series_id = s.id AND e.season_number > 0 WHERE s.monitored = 1 AND s.path_id IS NOT NULL'
            ' GROUP BY s.id HAVING premiere_date IS NULL OR premiere_date > ?', (today,))]
    return sorted(rows, key=lambda r: (r['premiere_date'] is None, r['premiere_date'] or '', r['title']))


@bp.route('/api/bot/watchlist', methods=['GET'])
def watchlist_get():
    err = _guard()
    if err:
        return err
    from app import digital_release_cache, movie_watchlist
    movies = movie_watchlist.movies()
    digital_release_cache.enrich_watchlist_items(movies)
    movies.sort(key=lambda m: (m['digital_release_date'] is None, m['digital_release_date'] or ''))
    keys = ('tmdb_id', 'title', 'year', 'digital_release_date', 'digital_release_label')
    return jsonify({'movies': [{k: m.get(k) for k in keys} for m in movies], 'shows': unpremiered()})


# ------------------------------------------------------------------ recently added

def recent(plex, media_type: Optional[str], limit: int) -> Optional[List[Dict[str, Any]]]:
    """The newest films and shows across Plex's libraries, one entry a title; None when Plex doesn't answer."""
    root = plex._get('/library/sections', timeout=8)
    if root is None:
        return None
    found: List[Dict[str, Any]] = []
    for d in root.findall('./Directory'):
        kind = {'movie': 'movie', 'show': 'tv'}.get(d.get('type') or '')
        if not kind or media_type not in (None, kind):
            continue
        got = plex._get(f'/library/sections/{quote(d.get("key") or "", safe="")}/all', timeout=15, params={
            'type': 1 if kind == 'movie' else 4, 'sort': 'addedAt:desc',
            'X-Plex-Container-Start': 0, 'X-Plex-Container-Size': RECENT_MAX if kind == 'movie' else SHOW_WINDOW})
        if got is None:
            return None
        for v in got.findall('./Video'):
            tv = kind == 'tv'
            year = v.get('year') if not tv else None          # an episode's year isn't its show's
            found.append({'title': v.get('grandparentTitle' if tv else 'title') or '', 'media_type': kind,
                          'year': int(year) if (year or '').isdigit() else None,
                          'rating_key': v.get('grandparentRatingKey' if tv else 'ratingKey'),
                          'library_name': d.get('title'), 'added': int(v.get('addedAt') or 0)})
    found.sort(key=lambda r: -r['added'])
    out, seen = [], set()
    for r in found:
        key = (r['media_type'], r['title'].casefold(), r['year'])         # the 4K and 1080p copies are one film
        if r['title'] and key not in seen:
            seen.add(key)
            added = r.pop('added')
            out.append({**r, 'added_at': time.strftime('%Y-%m-%d', time.localtime(added)) if added else None})
    return out[:limit]


@bp.route('/api/bot/recent', methods=['GET'])
def recent_get():
    """Signed in is enough (the app's sign-in gate runs first): Home shows everyone the same films."""
    kind = request.args.get('media_type') or None
    limit = request.args.get('limit', 20, type=int)
    if kind not in (None, 'movie', 'tv') or not 1 <= limit <= RECENT_MAX:
        return jsonify({'error': 'Invalid'}), 400
    from app.plex_service import plex_service
    items = recent(plex_service, kind, limit) if plex_service.is_configured else None
    if items is None:
        return jsonify({'error': "Plex isn't answering"}), 502
    return jsonify({'items': items})
