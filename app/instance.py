"""What Luma may change in the services it talks to.

Luma grabs, imports and cleans up through qBittorrent and its own libraries, and only ever touches the torrents
it added itself (qbit_owner: tag luma-movies, tv_downloads: luma-tv). It never writes to Radarr, Sonarr or
Prowlarr: every POST/PUT/DELETE to an *arr API (/api/v1|v3) is refused at the HTTP layer (install_write_guard),
and the two old Radarr automations (franchise_completer and the Radarr build of upgrade_4k) never run. Each
automation also has its own on/off switch in Settings; this module is only the hard floor under them.

v385: there is one Luma; no environment variable changes these rules.
"""
from __future__ import annotations

import logging
import re
import threading
from typing import Dict, FrozenSet, Optional
from urllib.parse import urlsplit

import requests

logger = logging.getLogger(__name__)

# v254 (Taylor): jobs that are not writers. Each only reads outside services and writes its own files in the data
# dir (never Radarr, Sonarr, qBittorrent or a library file). tests/test_v254_whats_missing.py holds daily_missing
# to that.
DATA_DIR_ONLY: Dict[str, str] = {
    'daily_missing': "What you're missing (reads Plex, IMDb's datasets and TMDb; writes only "
                     "what_youre_missing_*.json in the data dir)",
    'home_trakt_rails': "Home's Trakt rails warm-up (reads Trakt, TMDb and OMDb; writes only "
                        "home_trakt_rails.json in the data dir)",
}

#: Writes Luma never makes: Radarr/Sonarr/Prowlarr calls.
REFUSED: Dict[str, str] = {
    'arr': 'Radarr/Sonarr/Prowlarr write calls (add, delete, unmonitor, grab, command)',
}
#: The old Radarr automations. Their native builds (app.automation.remux4k for upgrade_4k) use native_allowed().
MOVIE_AUTOMATIONS: FrozenSet[str] = frozenset({'upgrade_4k', 'franchise_completer'})


def data_dir_only(job: str) -> bool:
    """True for a job in DATA_DIR_ONLY (not a writer)."""
    return str(job).casefold() in DATA_DIR_ONLY


class WritesBlocked(requests.RequestException):
    """A write Luma never makes (a RequestException, so callers' error paths handle it)."""


def native_allowed(job: str) -> bool:
    """Every job may write except the refused *arr writes."""
    return str(job).casefold() not in REFUSED


def writes_allowed(job: str) -> bool:
    """native_allowed, and the old Radarr automations stay off."""
    return native_allowed(job) and str(job).casefold() not in MOVIE_AUTOMATIONS


def require(job: str) -> None:
    if not writes_allowed(job):
        logger.info('Luma never runs %s', job)
        raise WritesBlocked(f'{job} is not available in Luma')


# ----------------------------------------------------------------- the write-call gate

# qBittorrent reads (everything else under /api/v2/torrents/ is a write)
_QBIT_READS = frozenset({'info', 'properties', 'trackers', 'webseeds', 'files', 'piecestates', 'piecehashes',
                         'categories', 'tags', 'count'})
_QBIT = re.compile(r'/api/v2/torrents/([A-Za-z]+)/?$')
_ARR = re.compile(r'/api/v[13]/')
_READ_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
_AVZ_AUTH = re.compile(r'^/api/v1/jackett/auth/?$')


def write_kind(method: str, url: str) -> Optional[str]:
    """'qbit' / 'arr' when this request would change qBittorrent or an *arr app, else None."""
    path = urlsplit(url or '').path or ''
    m = _QBIT.search(path)
    if m:
        return None if m.group(1).casefold() in _QBIT_READS else 'qbit'
    if (method or 'GET').upper() in _READ_METHODS:
        return None
    if _AVZ_AUTH.search(path):
        return None                                      # v203c (PM): the AvistaZ sites' token login, a read
    if _ARR.search(path):
        return 'arr'
    return None


class scoped_add:
    """Marks a qBittorrent add (or createCategory / addTrackers) as *job*'s, for callers that name their writes.
    The add itself carries Luma's category and tag (the callers set both)."""

    def __init__(self, job: str, name: str):
        self.job, self.name = job, name

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def allow_trackers(self, hashes) -> None:
        """Kept for callers: adding trackers to a torrent Luma just added is an ordinary qBittorrent write."""
        return None


class scoped_delete:
    """Marks a qBittorrent delete as *job*'s (Downloads Guard, the Storage pill)."""

    def __init__(self, job: str, hashes):
        self.job, self.hashes = job, frozenset(str(h).lower() for h in hashes)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_installed = {'on': False}
_ilock = threading.Lock()


def install_write_guard() -> bool:
    """Wrap requests.Session.send so a refused write (an *arr API write) never leaves the box. Idempotent."""
    with _ilock:
        if _installed['on']:
            return True
        orig = requests.Session.send

        def send(self, request, **kw):
            kind = write_kind(request.method, request.url)
            if kind and not native_allowed(kind):
                logger.warning('Blocked %s %s (Luma never makes %s writes)', request.method,
                               urlsplit(request.url).path, kind)
                raise WritesBlocked(f'Luma never makes {kind} writes')
            return orig(self, request, **kw)
        send._luma_orig = orig  # type: ignore[attr-defined]
        requests.Session.send = send
        _installed['on'] = True
        return True


def uninstall_write_guard() -> None:
    with _ilock:
        orig = getattr(requests.Session.send, '_luma_orig', None)
        if orig:
            requests.Session.send = orig
        _installed['on'] = False


# ----------------------------------------------------------------- manual endpoints

# POST/PUT/DELETE route prefix -> job
ENDPOINTS = (
    ('/api/movie-night/run', 'movie_night'), ('/api/genre-roulette/run', 'roulette'),
    ('/api/franchise-completer/run', 'franchise_completer'), ('/api/watchlist-digital-dates/run', 'watchlist_digital_dates'),
    ('/api/downloads-guard/run', 'downloads_guard'), ('/api/storage/downloads/cleanup', 'downloads_guard'),   # v260: one opt-in for the guard and the pill
    ('/api/collections/refresh', 'movie_collections'),   # v254: What you're missing's Refresh now is DATA_DIR_ONLY
    ('/api/upgrades/auto-grab', 'upgrade_4k'), ('/api/upgrades/batch', 'arr'), ('/api/upgrades/scheduler/trigger', 'upgrade_scheduler'),
    ('/api/automation/trending-watchlist/run', 'trending_watchlist'),
    ('/api/automation/trending-tv-watchlist/run', 'trending_tv_watchlist'),
    ('/api/automation/now-available-watchlist/run', 'now_available_watchlist'),
    ('/api/automation/anticipated-watchlist/run', 'anticipated_watchlist'),
    ('/api/automation/latest-auto-grab/run', 'latest_auto_grab'),
    ('/api/automation/upgrade-4k-auto-grab/run', 'upgrade_4k'),
    ('/api/radarr/movie/grab', 'arr'), ('/api/sonarr/add', 'arr'), ('/api/sonarr/monitor/', 'arr'),
    ('/api/sonarr/episode/download', 'arr'), ('/api/sonarr/search/', 'arr'),
    ('/api/watchlist', 'arr'), ('/api/tv/watchlist', 'arr'),
    ('/api/downloads/add', 'movie_grab'), ('/api/downloads/remove/', 'qbit'),
    ('/api/downloads/cancel/', 'qbit'),
)


def endpoint_job(method: str, path: str) -> Optional[str]:
    if (method or 'GET').upper() in _READ_METHODS:
        return None
    for prefix, job in ENDPOINTS:
        if path == prefix or (prefix.endswith('/') and path.startswith(prefix)) or path.startswith(prefix + '/'):
            return job
    return None


def init_app(app) -> None:
    """Boot: install the write guard and refuse the manual endpoints of jobs Luma never runs (403)."""
    install_write_guard()
    from flask import jsonify, request

    @app.before_request
    def _job_gate():
        job = endpoint_job(request.method, request.path)
        if job and not writes_allowed(job):
            logger.info('%s %s refused (%s)', request.method, request.path, job)
            return jsonify({'error': 'Not available in Luma', 'job': job}), 403
        return None
