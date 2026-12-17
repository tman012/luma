"""Movie and TV details for the popups (/api/movie/<id>, /api/tv/<id>).

Moved out of app.main (Dec 17, 2026). The endpoints keep their names (movie_details, tv_details): app.main's
inline-ratings hook and log redaction key on them. app.main passes in the TMDb client, its library helpers and the
shared 30-minute detail cache (the seasons route reads and warms the same cache).

Under that memory cache, TMDb's answers are kept on disk (app/meta_cache.py: served stale while refreshed, kept across
restarts), and warm_titles / warm_library fetch them before anyone opens the title.
"""
import threading
import time
from typing import Any, Callable, Dict, Optional

from flask import jsonify

from app import meta_cache

_deps: Dict[str, Any] = {}


def init_app(app, *, tmdb: Callable[[], Any], with_plex_owned: Callable[..., Any], plex_details: Callable[..., Any],
             cache: Dict[str, tuple], lock: threading.Lock, ttl: float, evict: Callable[[], None]) -> None:
    _deps.update(tmdb=tmdb, with_plex_owned=with_plex_owned, plex_details=plex_details, cache=cache, lock=lock,
                 ttl=ttl, evict=evict)
    app.add_url_rule('/api/movie/<int:tmdb_id>', 'movie_details', movie_details)
    app.add_url_rule('/api/tv/<int:tmdb_id>', 'tv_details', tv_details)


def _cached(cache_key: str) -> Optional[Any]:
    _deps['evict']()
    with _deps['lock']:
        cached = _deps['cache'].get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _deps['ttl']:
            return data
    return None


def _store(cache_key: str, details: Any) -> None:
    with _deps['lock']:
        _deps['cache'][cache_key] = (time.time(), details)


def _tmdb_details(kind: str, tmdb_id: int) -> Optional[Dict[str, Any]]:
    """TMDb's details through the disk cache (None without a TMDb key, or when TMDb has none and none is stored)."""
    tmdb = _deps['tmdb']()
    if not tmdb.api_key:
        return None
    get = tmdb.get_movie_details if kind == 'movie' else tmdb.get_tv_details
    return meta_cache.store().fetch(f'tmdb:{kind}:{int(tmdb_id)}', lambda: get(tmdb_id))


def _warm_job(kind: str, tmdb_id: int):
    tmdb = _deps['tmdb']()
    get = tmdb.get_movie_details if kind == 'movie' else tmdb.get_tv_details
    return f'tmdb:{kind}:{int(tmdb_id)}', lambda: get(tmdb_id)


def warm_titles(titles, priority: int = meta_cache.PRIO_HOME, max_age: float = meta_cache.FRESH_S) -> int:
    """Queues TMDb details for (kind 'movie'|'tv', tmdb id) pairs not stored, or stored longer than max_age ago.
    Cheap (no network here)."""
    if not _deps or not _deps['tmdb']().api_key:
        return 0
    jobs = [_warm_job(k, int(i)) for k, i in titles if k in ('movie', 'tv') and str(i).isdigit() and int(i) > 0]
    return meta_cache.warm(jobs, priority, max_age)


def warm_library(plex) -> int:
    """Every owned movie and show's TMDb details (the daily library pass, app/art_warm.py)."""
    index = plex.build_ownership_index() or {}
    titles = [('movie', i) for i in (index.get('movies_by_tmdb') or {})]
    titles += [('tv', i) for i in (index.get('tv_by_tmdb') or {})]
    return warm_titles(titles, meta_cache.PRIO_LIBRARY)


def movie_details(tmdb_id):
    """Get detailed information about a specific movie (cached 30m)."""
    cache_key = f"movie:{tmdb_id}"
    data = _cached(cache_key)
    if data is not None:
        return jsonify(_deps['with_plex_owned'](data, 'movie', tmdb_id))

    details = _tmdb_details('movie', tmdb_id) or _deps['plex_details']('movie', tmdb_id)
    if not details:
        if not _deps['tmdb']().api_key:
            return jsonify({'error': 'TMDb not configured', 'needs_setup': 'tmdb'}), 404
        return jsonify({'error': 'Movie not found'}), 404

    _store(cache_key, details)
    return jsonify(_deps['with_plex_owned'](details, 'movie', tmdb_id))


def tv_details(tmdb_id):
    """Get detailed information about a specific TV show from TMDb (cached 30m)."""
    cache_key = f"tv:{tmdb_id}"
    data = _cached(cache_key)
    # Seasons light warm can populate this cache without credits — refetch
    # so Cast & Crew always gets TMDb tv credits when available.
    if isinstance(data, dict) and data.get("credits") is not None:
        return jsonify(_deps['with_plex_owned'](data, 'show', tmdb_id))

    details = _tmdb_details('tv', tmdb_id) or _deps['plex_details']('tv', tmdb_id)
    if not details:
        if not _deps['tmdb']().api_key:
            return jsonify({'error': 'TMDb not configured', 'needs_setup': 'tmdb'}), 404
        return jsonify({'error': 'TV show not found'}), 404

    _store(cache_key, details)
    return jsonify(_deps['with_plex_owned'](details, 'show', tmdb_id))
