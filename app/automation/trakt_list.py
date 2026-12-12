"""What Anticipated (antic) and Trending TV (ttv) share: reading a Trakt list, the choices and checks their settings have
in common, and their lookups in Luma and Plex. What each one adds and skips stays in its own module."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

TRAKT_TIMEOUT_S = 15
LANGUAGES = ('en', 'fr', 'es', 'de', 'it', 'ja', 'ko', 'zh', 'hi', 'sv', 'da', 'no', 'pt', 'ru')
BUSY = ('skip', 'retry')
HISTORY_KEPT = (50, 200, 500)
MONITOR = ('all', 'future', 'missing', 'first_season', 'last_season', 'none')     # the TV Add's options


class Busy(Exception):
    """Trakt asked to slow down (429)."""


def on_off(v: Any) -> Optional[bool]:
    return v if isinstance(v, bool) else None


def langs(v: Any) -> Optional[List[str]]:
    if not isinstance(v, list) or not all(isinstance(x, str) and x in LANGUAGES for x in v):
        return None
    return [x for x in LANGUAGES if x in v]


def rule(fn):
    def wrap(v: Any) -> Tuple[bool, Any]:
        got = fn(v)
        return got is not None, got
    return wrap


def trakt_client_id() -> str:
    from app import connectors
    try:
        return connectors._stored_trakt()
    except Exception:                               # noqa: BLE001
        return ''


def fetch(url: str, client_id: str, page: int, limit: int) -> List[Dict[str, Any]]:
    """The entries of the Trakt list at *url* (extended=full). Raises Busy on 429, RuntimeError on any other failure."""
    import requests
    from app import trakt_http                      # v255: Trakt's headers + User-Agent, a WARNING on any failure
    try:
        r = trakt_http.get(url, client_id, params={'page': str(page), 'limit': str(limit), 'extended': 'full'},
                           timeout=TRAKT_TIMEOUT_S)
    except requests.RequestException as e:
        raise RuntimeError(type(e).__name__) from None
    if r.status_code == 429:
        raise Busy()
    if r.status_code != 200:
        raise RuntimeError(f'HTTP {r.status_code}')
    data = r.json()
    return data if isinstance(data, list) else []


def plex_index() -> Dict[str, Any]:
    from app.plex_service import plex_service
    return plex_service.ownership_for_grabs()


def in_tv_db(tmdb: Optional[int], tvdb: Optional[int]) -> bool:
    from app import tv_store
    with tv_store.connect() as conn:
        return conn.execute('SELECT 1 FROM series WHERE tmdb_id = ? OR (tvdb_id IS NOT NULL AND tvdb_id = ?)',
                            (tmdb, tvdb)).fetchone() is not None


def libraries() -> List[Dict[str, Any]]:
    from app import tv_settings
    return [{'id': p['id'], 'name': p['name']} for p in tv_settings.libraries()]


def tv_profiles() -> List[Dict[str, Any]]:
    from app import tv_monitor
    return [{'id': p['id'], 'name': p['name'], 'default': p['default']} for p in tv_monitor.profiles()]
