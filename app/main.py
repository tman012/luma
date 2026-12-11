#!/usr/bin/env python3
"""
Media Search Application - Clean and focused media search interface
"""

from app import safe_xml as _safe_xml   # v170 (Reviewer): every Plex XML parse is defused
import os
import sys
import re
import json
import io
import secrets
import sqlite3
import logging
import urllib.parse
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional, Any
from concurrent.futures import ThreadPoolExecutor, as_completed

from flask import Flask, request, jsonify, send_from_directory, send_file, redirect, g, make_response, Response
from dotenv import load_dotenv
import requests

# First-run bootstrap: install secrets in the data dir, and settings saved in
# the UI exported to the environment before modules that read it are imported.
from app import first_run
from app import access as _access
first_run.export_settings_to_env()
_INSTALL_SECRETS = first_run.load_or_create_secrets()

# Import explore cache
if __name__ == '__main__':
    # Fail fast (exit 1) before the cache modules below touch the disk, if
    # LUMA_DATA_DIR / LUMA_CACHE_DIR / HERO_CACHE_DIR or a database in them is
    # not writable (e.g. a populated read-only mount).
    # Under gunicorn the same check runs from gunicorn.conf.py on_starting.
    from app.paths import ensure_writable_or_exit
    ensure_writable_or_exit()
from app.explore_cache import explore_cache
from app.fast_search import fast_search_index
from app import search_correct


from app.upgrade_finder import UpgradeFinder, BATCH_SIZE

# Import library cache
from app.library_cache import library_cache
from app.cache_updater import initialize_caches, update_continue_watching_cache, update_library_browse_cache, update_recent_items_cache, update_recent_tv_episodes_cache, update_library_stats_cache, collapse_recent_tv_episodes

# Import RT scraper
from app.rt_scraper import rt_scraper

# Import hero cache
from app.hero_cache import hero_cache

# Import Plex service
from app.plex_service import plex_service
from app.imdb_ratings import enrich_imdb_ratings

# Import screensaver service
from app.screensaver_service import get_screensaver_service

# Import settings manager
from app.settings_manager import SettingsManager, SECRET_MASK
import app.user_auth as user_auth

# Import indexer API
from app.indexer_api import get_indexer_client

# Import tunnel service
from app.tunnel_service import (
    start_tunnel, stop_tunnel,
    get_status as get_tunnel_status,
    auto_start_if_enabled as tunnel_auto_start,
    get_cloudflared_version,
)

# Import tracker dedup helper (legacy PHD/BHD direct APIs removed — Prowlarr sweep covers all indexers)
from app.torrent_api import combine_and_dedupe_movies

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


from app.err_text import SECRET_QS as _SECRET_QS, SECRET_AUTH as _SECRET_AUTH, redact as _redact_secrets  # noqa: E402


_PUBLIC_ERROR = 'Something went wrong'


def _public_error(exc, message: str = _PUBLIC_ERROR) -> str:
    """Fixed text for an API error body. The exception detail (secrets redacted)
    goes to the server log only, never to the client."""
    try:
        logger.warning("API error (%s): %s", type(exc).__name__, _redact_secrets(exc))
    except Exception:
        pass
    if message == _PUBLIC_ERROR:
        try:
            if request.path.startswith(('/api/settings/test/', '/api/user/test/')):
                if isinstance(exc, requests.exceptions.SSLError):
                    return 'SSL certificate problem'
                if isinstance(exc, (requests.exceptions.InvalidURL, requests.exceptions.MissingSchema,
                                    requests.exceptions.InvalidSchema)):
                    return 'Invalid URL'
        except Exception:
            pass
    return message


class _RedactSecretsFilter(logging.Filter):
    def filter(self, record):
        try:
            msg = record.getMessage()
        except Exception:
            return True
        red = _redact_secrets(msg)
        if red != msg:
            record.msg, record.args = red, ()
        return True


for _h in logging.getLogger().handlers:
    _h.addFilter(_RedactSecretsFilter())

# Persist logs under /app/data/logs (10 MB x 5, 0600, old files scrubbed) as well as stdout; never fatal.
# Every handler redacts the whole formatted record, traceback included.
from app import log_files as _log_files  # noqa: E402
_log_files.install()
_log_files.redact_handlers()
_log_files.redact_gunicorn()
_log_files.attach(filters=[_RedactSecretsFilter()])
# v174 (Ops): settings migrations that ran during the imports above log now, at INFO, once.
from app.settings_manager import flush_migration_logs as _flush_migration_logs  # noqa: E402
_flush_migration_logs()

# Flask app setup
static_folder = os.environ.get('FLASK_STATIC_FOLDER') or '/app/static'
# static_url_path is pinned: Flask otherwise derives it from the folder's
# basename, so FLASK_STATIC_FOLDER=/x/assets would move /static/* to /assets/*.
app = Flask(__name__, static_folder=static_folder, static_url_path='/static')

# LUMA_INSTANCE=test: writer jobs off by default; the write-call gate and the
# manual-endpoint gate (app/instance.py). Prod: no-op.
from app import instance as _instance  # noqa: E402
_instance.init_app(app)


def _resolve_spa_dir(static_dir: str, image_spa_dir: str = '/app/spa') -> str:
    """Directory holding the built React SPA (index.html, assets/, fonts/, weather/).

    LUMA_SPA_DIR wins; else the image path /app/spa (outside ./static, so a
    bind-mounted ./static cannot hide it); else <static>/spa for dev builds.
    """
    explicit = os.environ.get('LUMA_SPA_DIR')
    if explicit:
        return explicit
    if os.path.isfile(os.path.join(image_spa_dir, 'index.html')):
        return image_spa_dir
    return os.path.join(static_dir, 'spa')


app.config['SPA_DIR'] = _resolve_spa_dir(static_folder)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or _INSTALL_SECRETS['flask_secret_key']
# HERO_CACHE_DIR is resolved once in HeroCache.__init__
app.config['HERO_CACHE_DIR'] = str(hero_cache.cache_dir)

# Initialize settings (needed for URL base resolution)
from app.settings_manager import SettingsManager
settings = SettingsManager()

# Resolve URL base once at startup and store in app.config
from app.server_config import get_url_base
_URL_BASE = get_url_base(settings)
app.config['URL_BASE'] = _URL_BASE

# Scheme and host come from X-Forwarded-Proto / X-Forwarded-Host only when the
# direct peer is a trusted proxy (read per request, so settings changes apply).
# REMOTE_ADDR is left alone; access.client_ip() resolves the client address.
app.wsgi_app = _access.TrustedProxyMiddleware(app.wsgi_app, lambda: settings)

# Background threads (caches, search index, automations) start from
# start_services(); tests and tools can turn them off with
# START_BACKGROUND_THREADS=False (read when start_services runs).
app.config['START_BACKGROUND_THREADS'] = not (
    os.environ.get('LUMA_SKIP_BACKGROUND_THREADS', '').strip().lower() in ('1', 'true', 'yes', 'on')
    or bool(settings.get('general.skip_background_threads'))
)

if _URL_BASE:
    from werkzeug.middleware.dispatcher import DispatcherMiddleware
    
    # Proper WSGI 404 app (not a lambda)
    def _404_app(environ, start_response):
        """WSGI app that returns 404 for requests outside the URL base."""
        status = '404 Not Found'
        headers = [('Content-Type', 'text/plain; charset=utf-8')]
        start_response(status, headers)
        return [b'Not Found']
    
    # Wrap the app so all routes are prefixed with URL base
    app.wsgi_app = DispatcherMiddleware(_404_app, {_URL_BASE: app.wsgi_app})

# Lazy import after constants are defined
def _register_bot_api():
    """Register bot API routes after AUTH_COOKIE and _INSTALL_SECRETS are available."""
    try:
        from app.bot_api import register_bot_routes
        register_bot_routes(app, AUTH_COOKIE, _INSTALL_SECRETS)
    except Exception as _bot_api_err:
        logger.error("Failed to register bot API routes: %s", _bot_api_err)

# ---------------------------------------------------------------------------
# Cache-Control headers for static files
# ---------------------------------------------------------------------------
# Flask's built-in static handler serves /static/ but sets no Cache-Control.
# Android WebView (Fully Kiosk) heuristic-caches files for days/weeks.
# This after_request hook ensures proper headers on ALL responses:
#   /static/images/*  → 5-min cache + revalidate (icons change without hash)
#   /static/*         → 5-min cache + revalidate (unhashed files)
#   /assets/*         → handled by spa_assets() route (immutable, 1yr)

# ---------------------------------------------------------------------------
# Auth middleware — read session cookie on every request
# ---------------------------------------------------------------------------

# The only session cookie Luma issues or accepts. The pre-2026 "luma_session"
# cookie is no longer read; any copy a browser still sends is expired by
# _expire_legacy_session_cookie (the one place that deletes it).
from app.auth_routes import AUTH_COOKIE, LEGACY_SESSION_COOKIE
from app import lan_hosts as _lan_hosts
# lan_hosts.json lives next to settings.json
from app.settings_manager import _infer_data_dir  # resolves via app.paths
_LAN_HOSTS_DIR = _infer_data_dir()
# Exact paths reachable without signing in. Request-portal API paths come from
# portal_guard's explicit allowlist (see _is_auth_exempt).
_AUTH_EXEMPT = {
    "/health", "/login", "/logout", "/request", "/request/",
    "/api/auth/login", "/api/auth/me", "/api/auth/register", "/api/auth/unlock",
    "/manifest.json", "/sw.js", "/ca.crt",
}
# Static files a signed-out browser needs: the sign-in page, PWA shell and
# request portal. Everything else under /static/ requires access.
_AUTH_EXEMPT_STATIC_PREFIXES = ("/static/request/", "/static/images/")
_AUTH_EXEMPT_STATIC = {"/static/manifest.json", "/static/sw.js"}

# Dev/test switch: when set, no automations, auto-grabs or scheduled jobs are
# started (read-only caches still run). See docker-compose.dev.yml.
_AUTOMATIONS_DISABLED = os.environ.get('LUMA_DISABLE_AUTOMATIONS', '').strip().lower() in ('1', 'true', 'yes', 'on')

# Service-to-service API key (used by companion apps)
_SERVICE_API_KEY = os.environ.get("SERVICE_API_KEY") or _INSTALL_SECRETS["service_api_key"]

# Register bot API now that constants are available
_register_bot_api()

from app import minimal as _minimal  # noqa: E402


def _note_lan_host():
    """Remember the host name of a request that just got implicit owner access
    (so: a LAN client on a known host, never remote, proxied-public or portal)."""
    try:
        _lan_hosts.record(request.host, _LAN_HOSTS_DIR)
    except Exception as exc:  # never let bookkeeping break a request
        logger.debug("lan host record failed: %s", exc)


@app.before_request
def minimal_mode_gate():
    """LUMA_MINIMAL=1: every route outside the core answers 404."""
    if not _minimal.path_allowed(request.path, request.method):
        from flask import abort
        abort(404)


@app.before_request
def load_current_user():
    """Attach the current user to g.current_user (or None if not logged in).
    Also accepts X-API-Key header for service-to-service auth (companion apps).
    """
    # Default g.implicit_user to False for all request types
    g.implicit_user = False
    
    # Check for API key first
    api_key = request.headers.get("X-API-Key")
    if api_key and _SERVICE_API_KEY and secrets.compare_digest(api_key, _SERVICE_API_KEY):
        g.current_user = {
            "id": 0, "name": "Service", "is_admin": 1, "created_at": None,
            "token": None, "expires_at": None,
        }
        return

    # Read session cookie
    token = request.cookies.get(AUTH_COOKIE)
    g.current_user = user_auth.validate_session(token) if token else None
    if g.current_user is None and not _access.should_authenticate(settings, request):
        # Implicit owner for local requests when auth_required=disabled_local
        owner = _access.owner(user_auth)
        if owner:
            g.current_user = {
                "id": owner["id"], "name": owner["name"], "is_admin": owner["is_admin"],
                "created_at": owner.get("created_at"), "token": None, "expires_at": None,
            }
            g.implicit_user = True
            _note_lan_host()


def _get_current_user() -> Optional[Dict]:
    """Return the validated user dict for the current request, or None."""
    return getattr(g, "current_user", None)


def _require_auth():
    """Return an error response if the request is not authenticated.
    Returns None if auth is OK."""
    if not _get_current_user():
        return jsonify({"error": "Authentication required", "sign_in": True}), 401
    return None


def _require_admin():
    """Return an error response if the current user is not admin."""
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Authentication required", "sign_in": True}), 401
    if not user.get("is_admin"):
        return jsonify({"error": "Admin access required"}), 403
    return None


def _signed_in_owner_only(fn):
    """Destructive file actions: start_flow.signed_in_owner_required, looked
    up per request (start_flow is set up further down this module)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return _start_flow.signed_in_owner_required(fn)(*args, **kwargs)
    return wrapper


def _json_object_body():
    """The request's JSON body as a dict: ({}, None) with no body, (body, None)
    for a JSON object, and (None, 400 {"error": "Invalid request"}) for any
    other body (a list, string, number, null, or text that isn't JSON)."""
    if not request.get_data(cache=True).strip():
        return {}, None
    body = request.get_json(silent=True, force=True)
    if isinstance(body, dict):
        return body, None
    return None, (jsonify({'error': 'Invalid request'}), 400)


# Local voice (luma_voice service, MCP-only): proxied for signed-in users.
from app import local_voice as _local_voice  # noqa: E402
_local_voice.register_local_voice_routes(app, _require_auth)


def get_plex_for_request():
    """Resolve the correct PlexService for the current request.

    Returns the user's personal PlexService if they have one configured,
    otherwise falls back to the global plex_service singleton.
    """
    from app.plex_service_registry import get_user_plex
    user = _get_current_user()
    if user:
        user_settings = user_auth.get_user_settings(user['id']) or {}
        plex_url = user_settings.get('plex_url')
        plex_token = user_settings.get('plex_token')
        if plex_url and plex_token:
            return get_user_plex(user['id'], plex_url, plex_token)
        # If user has shared access or is admin, use global
        if user_settings.get('use_shared_server') or user.get('is_admin'):
            return plex_service
    # Fallback to global
    return plex_service


def get_radarr_for_request():
    """Resolve the correct RadarrAPI for the current request.

    Returns the user's personal RadarrAPI if they have one configured,
    otherwise falls back to constructing one from global settings.
    Returns None if neither user nor global config exists.
    """
    from app.radarr_api import RadarrAPI
    from app.radarr_service_registry import get_user_radarr
    user = _get_current_user()
    if user:
        user_settings = user_auth.get_user_settings(user['id']) or {}
        radarr_url = user_settings.get('radarr_url')
        radarr_api_key = user_settings.get('radarr_api_key')
        if radarr_url and radarr_api_key:
            return get_user_radarr(user['id'], radarr_url, radarr_api_key)
    # Fallback to global settings
    url = settings.get('radarr.url')
    api_key = settings.get('radarr.api_key')
    if url and api_key:
        return RadarrAPI(url, api_key)
    return None


def get_sonarr_for_request():
    """Resolve the correct SonarrAPI for the current request.

    Returns the user's personal SonarrAPI if they have one configured,
    otherwise falls back to the global sonarr singleton.
    Returns None if neither user nor global config exists.
    """
    from app.sonarr_api import sonarr as global_sonarr
    from app.sonarr_service_registry import get_user_sonarr
    user = _get_current_user()
    if user:
        user_settings = user_auth.get_user_settings(user['id']) or {}
        sonarr_url = user_settings.get('sonarr_url')
        sonarr_api_key = user_settings.get('sonarr_api_key')
        if sonarr_url and sonarr_api_key:
            return get_user_sonarr(user['id'], sonarr_url, sonarr_api_key)
    # Fallback to global singleton
    if global_sonarr.enabled:
        return global_sonarr
    return None


def set_auth_cookie(resp, token, max_age=60 * 60 * 24 * 30):
    """Issue the session cookie: httponly, secure per scheme, scoped to the URL base."""
    resp.set_cookie(AUTH_COOKIE, token, max_age=max_age, httponly=True, samesite='Lax',
                    secure=request.is_secure, path=app.config.get('URL_BASE') or '/')
    return resp


def clear_auth_cookie(resp):
    resp.delete_cookie(AUTH_COOKIE, path=app.config.get('URL_BASE') or '/')
    return resp


@app.after_request
def _expire_legacy_session_cookie(response):
    """Expire the retired luma_session cookie whenever a browser still sends it."""
    if LEGACY_SESSION_COOKIE in request.cookies:
        response.delete_cookie(LEGACY_SESSION_COOKIE, path='/')
        base = app.config.get('URL_BASE') or ''
        if base:
            response.delete_cookie(LEGACY_SESSION_COOKIE, path=base)
    return response


_IMG_PREFIX = '/api/img/'


def _with_base_img(value, base):
    """Prefix root-relative /api/img/ strings in a JSON value with the URL base."""
    if isinstance(value, str):
        return base + value if value.startswith(_IMG_PREFIX) else value
    if isinstance(value, list):
        return [_with_base_img(v, base) for v in value]
    if isinstance(value, dict):
        return {k: _with_base_img(v, base) for k, v in value.items()}
    return value


@app.after_request
def _prefix_image_urls(response):
    """Image proxy URLs are built and cached root-relative ('/api/img/...').
    Under a URL base, prefix them in /api JSON responses at send time, so
    cached data stays base-independent. Already-prefixed URLs don't match."""
    base = request.script_root or app.config.get('URL_BASE') or ''
    if (not base or response.direct_passthrough or response.is_streamed
            or response.mimetype != 'application/json' or not request.path.startswith('/api/')):
        return response
    raw = response.get_data(as_text=True)
    if '"' + _IMG_PREFIX not in raw:
        return response
    try:
        payload = json.loads(raw)
    except ValueError:
        return response
    response.set_data(json.dumps(_with_base_img(payload, base), separators=(',', ':')))
    return response


_REDACT_BODY_MAX = 262144
# Movie/TV detail replies (credits, videos and inline ratings) can pass 256 KB; they are always checked.
_REDACT_BODY_MAX_DETAIL = 4 * 1024 * 1024
_REDACT_HINTS = ('KEY=', 'TOKEN=', 'AUTHORIZATION', 'API-KEY', 'PLEX-TOKEN')


@app.after_request
def _redact_api_error_bodies(response):
    """Backstop: no /api JSON reply carries a credential (apikey=, token=, X-Plex-Token,
    Authorization, X-Api-Key), whatever text a helper put in it. Cheap: bodies over
    256 KB are skipped, and a body is only rewritten when a pattern actually matches,
    so every other reply goes out byte for byte."""
    try:
        if (not request.path.startswith('/api/') or response.is_streamed
                or response.direct_passthrough or response.mimetype != 'application/json'):
            return response
        length = response.calculate_content_length()
        cap = _REDACT_BODY_MAX_DETAIL if (request.endpoint or '') in _INLINE_RATINGS_ROUTES else _REDACT_BODY_MAX
        if length is None or length > cap:
            return response
        body = response.get_data(as_text=True)
        upper = body.upper()
        if not any(h in upper for h in _REDACT_HINTS):
            return response
        red = _redact_secrets(body)
        if red != body:
            response.set_data(red)
    except Exception:
        pass
    return response


@app.after_request
def _auth_api_no_store(response):
    """Sign-in, sign-out and session responses are never cached."""
    if request.path.startswith('/api/auth/') or request.path in ('/login', '/logout'):
        response.headers['Cache-Control'] = 'no-store, max-age=0'
    return response


_LOGOUT_PATHS = ('/api/auth/logout', '/logout')


@app.after_request
def _signed_in_cache_hygiene(response):
    """Browser caching that depends on who is signed in.

    - A private, cacheable /api reply (signed-in images, reviews) varies by
      the session cookie, so a shared browser never serves one user's copy
      to the next account.
    - A successful sign-out tells the browser to drop its HTTP cache for the
      site (Clear-Site-Data; honored on HTTPS and localhost).
    """
    if request.path.startswith('/api/'):
        cc = (response.headers.get('Cache-Control') or '').lower()
        if 'private' in cc and 'no-store' not in cc:
            response.vary.add('Cookie')
    if (request.method == 'POST' and request.path in _LOGOUT_PATHS
            and response.status_code < 400):
        response.headers['Clear-Site-Data'] = '"cache"'
    return response


@app.after_request
def set_static_cache_headers(response):
    path = request.path
    if path == '/static/sw.js':
        response.headers['Cache-Control'] = 'no-cache'
    elif path.startswith('/static/'):
        # Don't override if a specific route already set Cache-Control
        # (e.g. sw.js sets max-age=0)
        if 'Cache-Control' not in response.headers or response.headers.get('Cache-Control') == 'no-cache':
            response.headers['Cache-Control'] = 'public, max-age=300, must-revalidate'
    return response


# JSON error handlers for API routes (prevent HTML error pages)
@app.errorhandler(404)
def handle_404(e):
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Not found', 'path': request.path}), 404
    return e  # Let non-API 404s fall through to default handler

@app.errorhandler(405)
def handle_405(e):
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Method not allowed', 'path': request.path, 'method': request.method}), 405
    return e

# Configuration

class Config:
    TMDB_API_KEY = os.environ.get('TMDB_API_KEY', '')
    OMDB_API_KEY = os.environ.get('OMDB_API_KEY', '')
    PLEX_URL = os.environ.get('PLEX_URL', '')
    PLEX_TOKEN = os.environ.get('PLEX_TOKEN', '')

    # qBittorrent settings
    QBITTORRENT_URL = os.environ.get('QBITTORRENT_URL', '')
    QBITTORRENT_USER = os.environ.get('QBITTORRENT_USER', '')
    QBITTORRENT_PASS = os.environ.get('QBITTORRENT_PASS', '')

    # Radarr settings
    RADARR_URL = os.environ.get('RADARR_URL', '')
    RADARR_API_KEY = os.environ.get('RADARR_API_KEY', '')


# No env TMDB key: only a key saved in Settings > Connectors counts (settings.get gates it),
# so TMDB stays off on a fresh install.
Config.TMDB_API_KEY = settings.get('apis.tmdb.api_key') or ''
import app.config as _legacy_config
_legacy_config.Config.TMDB_API_KEY = Config.TMDB_API_KEY
if Config.TMDB_API_KEY:
    os.environ['TMDB_API_KEY'] = Config.TMDB_API_KEY
else:
    os.environ.pop('TMDB_API_KEY', None)

config = Config()

# Note: Settings already initialized at startup for URL base resolution
logger.info(f"Settings loaded from {settings.path}")


def start_services(app_instance):
    """Initialize database, caches, and background services.
    
    Called from:
    - gunicorn.conf.py post_worker_init (production)
    - __main__ (development)
    """
    # Check if background threads should be skipped (for testing)
    # Read from app.config at call time, not import time
    skip_bg = not app_instance.config.get('START_BACKGROUND_THREADS', True)
    
    # Initialize database
    init_database()
    try:
        from app import tracker_search as _ts_migrate
        _ts_migrate.reset_bhd_id_backoffs_once()
    except Exception as e:      # a migration must never stop the app
        logger.warning('Tracker id-backoff reset skipped: %s', type(e).__name__)
    
    # Initialize user auth tables
    try:
        user_auth.init_db()
        logger.info("✅ User auth database initialized")
    except Exception as e:
        logger.error(f"❌ User auth DB init failed: {e}")
    
    # First run: generate the Web Push (VAPID) key pair up front
    try:
        from app.push_service import ensure_vapid_keys
        ensure_vapid_keys(settings)
    except Exception as e:
        logger.warning(f"VAPID key setup skipped: {e}")
    
    # The services Luma runs (v385: the only mode; the old full build's caches, automations and schedulers are gone).
    logger.info('Background services: search index, library mover, TV rescan, What you\'re missing, ownership warm-up, Trakt rails, Downloads guard')
    if not skip_bg:
        try:
            fast_search_index.start()
        except Exception as e:
            logger.error(f"Failed to start fast search index: {e}")
        # Files finished grabs into Settings > Library paths; idle (no
        # qBittorrent calls) until a path is saved.
        try:
            from app import library_mover
            library_mover.start()
        except Exception as e:
            logger.error(f"Failed to start the library mover: {type(e).__name__}")
        # Rescans the TV library paths every rescan_interval_h (read-only);
        # idle until a TV path is saved.
        try:
            from app import tv_scan
            tv_scan.start_scheduler()
        except Exception as e:
            logger.error(f"Failed to start the TV rescan: {type(e).__name__}")
        # v254: What you're missing's pool refresher. Reads Plex, Trakt, TMDb and OMDb, writes only its JSON
        # in the data dir (instance.DATA_DIR_ONLY); idle while the rail is hidden (Settings > Home screen).
        try:
            from app.daily_missing import start_daily_missing_thread
            start_daily_missing_thread()
        except Exception as e:
            logger.error(f"Failed to start What you're missing: {type(e).__name__}")
        # The Plex ownership index stays warm (built at startup, refreshed every 10 minutes): Home's rails never
        # wait on a 10-20 s rebuild (reads Plex only, nothing is written).
        try:
            from app.cache_updater import start_ownership_warm
            start_ownership_warm()
        except Exception as e:
            logger.error(f"Failed to start the ownership index warm-up: {type(e).__name__}")
        # v263: Home's Trakt rails warm up after the same startup delay (reads Trakt, TMDb and OMDb, writes
        # only home_trakt_rails.json in the data dir; instance.DATA_DIR_ONLY)
        try:
            from app import home_rails as _home_rails_warm
            _home_rails_warm.start_trakt_warm()
        except Exception as e:
            logger.error(f"Failed to start the Trakt rails warm-up: {type(e).__name__}")
        # v260 Downloads guard: the instance gate decides whether the scheduler runs at all
        # (LUMA_INSTANCE=test: off unless LUMA_TEST_ALLOW names downloads_guard); then each pass
        # does anything only while Settings > Automation > Downloads guard is on.
        try:
            from app.downloads_guard import startup_seed_and_log
            startup_seed_and_log()           # defaults (off) if new, then the never-delete INFO line
        except Exception as e:
            logger.error(f"Downloads guard seed failed: {type(e).__name__}")
        if not _AUTOMATIONS_DISABLED:
            try:
                from app.downloads_guard import start_downloads_guard_thread
                if _instance.writes_allowed('downloads_guard'):
                    start_downloads_guard_thread()
                    logger.info("✅ Downloads guard scheduler started")
            except Exception as e:
                logger.error(f"Failed to start the Downloads guard: {type(e).__name__}")


# Note: Background thread initialization moved to start_services()

# Re-initialise hero_cache with values from settings (it was created at
# module-import time before the settings object existed).
hero_cache.init_from_settings(settings)

# Initialize Plex service from settings
plex_service.update_config(
    settings.get('plex.url', ''),
    settings.get('plex.token', ''),
)

# Ownership cache - stores ownership check results to avoid slow network DB queries
# Cache entries expire after 5 minutes
_ownership_cache = {}
_ownership_cache_ttl = 300  # 5 minutes

def get_ownership_cache_key(title, year, tmdb_id=None, imdb_id=None):
    """Generate a cache key for ownership checks."""
    return f"{title.lower().strip()}|{year}|{tmdb_id}|{imdb_id}"

def get_cached_ownership(title, year, tmdb_id=None, imdb_id=None):
    """Get cached ownership data if available and not expired."""
    key = get_ownership_cache_key(title, year, tmdb_id, imdb_id)
    if key in _ownership_cache:
        cached_time, data = _ownership_cache[key]
        if time.time() - cached_time < _ownership_cache_ttl:
            return data
        else:
            # Expired, remove from cache
            del _ownership_cache[key]
    return None


# ---------------------------------------------------------------------------
# Hero popularity enrichment cache
# ---------------------------------------------------------------------------
# Key = "imdb:{imdb_id}" or "tmdb:{tmdb_id}", value = (timestamp, {votes, rating})
_hero_popularity_cache: Dict[str, tuple] = {}
_HERO_POPULARITY_TTL = 12 * 3600  # 12 hours


def _get_cached_popularity(key: str) -> Optional[Dict]:
    """Return cached popularity data if still valid, else None."""
    entry = _hero_popularity_cache.get(key)
    if entry:
        ts, data = entry
        if time.time() - ts < _HERO_POPULARITY_TTL:
            return data
        del _hero_popularity_cache[key]
    return None


_HERO_POPULARITY_MAX = 2000


def _set_cached_popularity(key: str, data: Dict):
    _hero_popularity_cache[key] = (time.time(), data)
    # Bound growth over long uptimes — evict the oldest entry when over cap.
    if len(_hero_popularity_cache) > _HERO_POPULARITY_MAX:
        oldest = min(_hero_popularity_cache.items(), key=lambda kv: kv[1][0])[0]
        del _hero_popularity_cache[oldest]


def enrich_hero_imdb(items: List[Dict]) -> List[Dict]:
    """Enrich Plex items with IMDb votes + rating via OMDb.

    For each item, adds '_pop_votes' (int) and '_pop_rating' (float).
    Uses in-memory cache with 12h TTL to avoid hammering OMDb.
    """
    import concurrent.futures

    omdb_key = settings.get('apis.omdb.api_key', '')
    if not omdb_key:
        logger.warning("Hero boost: No OMDb API key configured, all items get score 0")
        for item in items:
            item['_pop_votes'] = 0
            item['_pop_rating'] = 0.0
        return items

    # Separate cached vs uncached
    uncached = []
    for item in items:
        imdb_id = item.get('imdb_id')
        if imdb_id:
            cached = _get_cached_popularity(f"imdb:{imdb_id}")
            if cached:
                item['_pop_votes'] = cached['votes']
                item['_pop_rating'] = cached['rating']
                continue
        uncached.append(item)

    if not uncached:
        return items

    def _fetch_omdb(item):
        imdb_id = item.get('imdb_id')
        title = item.get('title', '')
        year = item.get('year', '')
        try:
            params = {'apikey': omdb_key}
            if imdb_id:
                params['i'] = imdb_id
            else:
                params['t'] = title
                if year:
                    params['y'] = str(year)
            resp = requests.get('https://www.omdbapi.com/', params=params, timeout=5)
            if resp.ok:
                data = resp.json()
                if data.get('Response') == 'True':
                    votes_str = data.get('imdbVotes', '0').replace(',', '')
                    votes = int(votes_str) if votes_str.isdigit() else 0
                    rating_str = data.get('imdbRating', '0')
                    try:
                        rating = float(rating_str)
                    except (ValueError, TypeError):
                        rating = 0.0
                    result = {'votes': votes, 'rating': rating}
                    cache_key = f"imdb:{imdb_id}" if imdb_id else f"imdb:{title}_{year}"
                    _set_cached_popularity(cache_key, result)
                    return result
        except Exception as e:
            logger.debug(f"Hero boost OMDb error for '{item.get('title')}': {e}")
        return {'votes': 0, 'rating': 0.0}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(_fetch_omdb, uncached))
    for item, result in zip(uncached, results):
        item['_pop_votes'] = result['votes']
        item['_pop_rating'] = result['rating']

    enriched_count = sum(1 for item in items if item.get('_pop_votes', 0) > 0)
    logger.info(f"Hero boost IMDb: enriched {enriched_count}/{len(items)} items with vote data")
    return items


def enrich_hero_tmdb(items: List[Dict]) -> List[Dict]:
    """Enrich Plex items with TMDb vote_count + vote_average.

    For each item, adds '_pop_votes' (int) and '_pop_rating' (float).
    Uses in-memory cache with 12h TTL.
    """
    tmdb_key = settings.get('apis.tmdb.api_key', '')
    if not tmdb_key:
        logger.warning("Hero boost: No TMDb API key configured, all items get score 0")
        for item in items:
            item['_pop_votes'] = 0
            item['_pop_rating'] = 0.0
        return items

    import concurrent.futures

    uncached = []
    for item in items:
        tmdb_id = item.get('tmdb_id')
        if tmdb_id:
            cached = _get_cached_popularity(f"tmdb:{tmdb_id}")
            if cached:
                item['_pop_votes'] = cached['votes']
                item['_pop_rating'] = cached['rating']
                continue
        uncached.append(item)

    if not uncached:
        return items

    def _fetch_tmdb(item):
        tmdb_id = item.get('tmdb_id')
        if not tmdb_id:
            return {'votes': 0, 'rating': 0.0}
        try:
            resp = requests.get(
                f"https://api.themoviedb.org/3/movie/{tmdb_id}",
                params={'api_key': tmdb_key},
                timeout=5,
            )
            if resp.ok:
                data = resp.json()
                votes = int(data.get('vote_count', 0) or 0)
                rating = float(data.get('vote_average', 0) or 0)
                result = {'votes': votes, 'rating': rating}
                _set_cached_popularity(f"tmdb:{tmdb_id}", result)
                return result
        except Exception as e:
            logger.debug(f"Hero boost TMDb error for '{item.get('title')}': {e}")
        return {'votes': 0, 'rating': 0.0}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(_fetch_tmdb, uncached))
    for item, result in zip(uncached, results):
        item['_pop_votes'] = result['votes']
        item['_pop_rating'] = result['rating']

    enriched_count = sum(1 for item in items if item.get('_pop_votes', 0) > 0)
    logger.info(f"Hero boost TMDb: enriched {enriched_count}/{len(items)} items with vote data")
    return items


def _database_file() -> Path:
    """The application database (app.paths.database_path; a saved
    media.database_path wins over the data-folder default)."""
    from app.paths import database_path
    return database_path(settings.get('media.database_path'))


# Database setup
def init_database():
    """Initialize the SQLite database with required tables."""
    db_file = _database_file()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_file))
    cursor = conn.cursor()

    # Create movies table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS movies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            year INTEGER,
            tmdb_id INTEGER,
            imdb_id TEXT,
            overview TEXT,
            poster_path TEXT,
            backdrop_path TEXT,
            rating REAL,
            runtime INTEGER,
            genres TEXT,
            file_path TEXT,
            quality TEXT,
            size INTEGER,
            date_added TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Create search history table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS search_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            query TEXT NOT NULL,
            results_count INTEGER,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Create indexes
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_movies_title ON movies(title)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_movies_year ON movies(year)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_movies_tmdb_id ON movies(tmdb_id)')

    conn.commit()
    conn.close()
    logger.info("Database initialized successfully")

def get_db_connection():
    """Get a connection to the SQLite database."""
    conn = sqlite3.connect(str(_database_file()))
    conn.row_factory = sqlite3.Row
    return conn

# Module-level helper for TMDb spelling correction logic
def _tmdb_needs_spelling_correction(results, query_str):
    """
    Check if TMDb results are weak enough to warrant spelling correction.
    Triggers on: 0-2 results OR no top-3 title contains/starts-with query.
    """
    if isinstance(results, dict):
        # For /search endpoint (dict with multi/movies/tv_shows)
        total = sum(len(results.get(k, [])) for k in ['multi', 'movies', 'tv_shows'])
        if total <= 2:
            return True
        query_lower = query_str.lower()
        for result_list in [results.get('multi', []), results.get('movies', []), results.get('tv_shows', [])]:
            for item in result_list[:3]:
                title = (item.get('title') or item.get('name', '')).lower()
                if query_lower in title or title.startswith(query_lower):
                    return False
        return True
    elif isinstance(results, list):
        # For /tmdb_match_search endpoint (list of results)
        if len(results) <= 2:
            return True
        query_lower = query_str.lower()
        for item in results[:3]:
            title = (item.get('title') or item.get('name', '')).lower()
            if query_lower in title or title.startswith(query_lower):
                return False
        return True
    return False

# TMDB API functions
def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _rank_image(img: Dict) -> tuple:
    return (_num(img.get('vote_average')), _num(img.get('vote_count')), _num(img.get('width')))


def _image_entries(value) -> List[Dict]:
    """TMDb image entries that are usable: dicts with a string file_path (anything else is skipped, never raised on)."""
    if not isinstance(value, list):
        return []
    return [e for e in value if isinstance(e, dict) and isinstance(e.get('file_path'), str) and e['file_path']]


def choose_backdrop(details: Optional[Dict]) -> Optional[Dict]:
    """Pick the detail backdrop to go with the title's clearlogo.

    TMDb's default backdrop_path is often a language backdrop with the title text baked in; with a clearlogo on top
    the title then shows twice. When the title has a logo (en or no-language, the pool /api/clearlogo picks from),
    use the best no-language (iso_639_1 null) backdrop; keep a language backdrop only when there is no logo or no
    text-free backdrop. Adds backdrop_textless / has_logo and, when swapped, backdrop_path_language. The raw image
    lists are dropped so the payload stays small. Malformed image data never breaks the details: it is skipped.
    """
    if not isinstance(details, dict):
        return details
    try:
        images = details.pop('images', None)
        images = images if isinstance(images, dict) else {}
        logos = [l for l in _image_entries(images.get('logos')) if l.get('iso_639_1') in ('en', None)]
        textless = sorted((b for b in _image_entries(images.get('backdrops')) if b.get('iso_639_1') is None),
                          key=_rank_image, reverse=True)
        current = details.get('backdrop_path')
        is_textless = bool(current) and any(b['file_path'] == current for b in textless)
        if logos and textless and not is_textless:
            details['backdrop_path_language'] = current
            details['backdrop_path'] = textless[0]['file_path']
            is_textless = True
        details['backdrop_textless'] = is_textless
        details['has_logo'] = bool(logos)
    except Exception as e:  # never drop the details over the image choice
        logger.warning(f"choose_backdrop skipped: {_redact_secrets(e)}")
    return details


class TMDBClient:
    """Client for interacting with TMDB API."""

    IMAGE_BASE_URL = "https://image.tmdb.org/t/p"

    @property
    def BASE_URL(self) -> str:  # noqa: N802 - kept for existing callers
        # LUMA_TMDB_BASE_URL override, shared with the Connectors Test.
        from app.connectors import tmdb_base_url
        return tmdb_base_url()

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search_movies(self, query: str, year: Optional[int] = None) -> List[Dict]:
        """Search for movies on TMDB."""
        if not self.api_key:
            logger.debug("TMDB API key not configured")
            return []

        params = {
            'api_key': self.api_key,
            'query': query,
            'include_adult': False
        }
        if year:
            params['primary_release_year'] = year

        if fast_search_index._is_tmdb_rate_limited():
            logger.info("TMDB search_movies skipped: rate limited (Retry-After active)")
            return []

        try:
            response = requests.get(f"{self.BASE_URL}/search/movie", params=params, timeout=10)
            if response.status_code == 429:
                logger.warning("TMDB search_movies hit rate limit")
                fast_search_index._handle_tmdb_429(response)
                return []
            response.raise_for_status()
            fast_search_index._reset_tmdb_backoff()
            data = response.json()
            return data.get('results', [])
        except Exception as e:
            logger.error(f"TMDB search error: {_redact_secrets(e)}")
            return []

    def search_tv(self, query: str, year: Optional[int] = None) -> List[Dict]:
        """Search for TV shows on TMDB."""
        if not self.api_key:
            logger.debug("TMDB API key not configured")
            return []

        params = {
            'api_key': self.api_key,
            'query': query,
            'include_adult': False
        }
        if year:
            params['first_air_date_year'] = year

        if fast_search_index._is_tmdb_rate_limited():
            logger.info("TMDB search_tv skipped: rate limited (Retry-After active)")
            return []

        try:
            response = requests.get(f"{self.BASE_URL}/search/tv", params=params, timeout=10)
            if response.status_code == 429:
                logger.warning("TMDB search_tv hit rate limit")
                fast_search_index._handle_tmdb_429(response)
                return []
            response.raise_for_status()
            fast_search_index._reset_tmdb_backoff()
            data = response.json()
            return data.get('results', [])
        except Exception as e:
            logger.error(f"TMDB TV search error: {_redact_secrets(e)}")
            return []

    def search_multi(self, query: str) -> List[Dict]:
        """Combined movie + TV + person search, ranked the way TMDb's own site
        ranks it.

        This is what /search/movie + /search/tv cannot reproduce: each of those
        ranks only WITHIN its own type, so merging them means every movie sorts
        ahead of every TV show regardless of how well it matches. Searching
        "Severance" put 12 movies above the show. /search/multi scores all types
        against each other in one ranking.

        Returns raw results, each carrying TMDb's own `media_type`.
        """
        if not self.api_key:
            logger.debug("TMDB API key not configured")
            return []

        params = {
            'api_key': self.api_key,
            'query': query,
            'include_adult': False,
        }
        if fast_search_index._is_tmdb_rate_limited():
            logger.info("TMDB search_multi skipped: rate limited (Retry-After active)")
            return []

        try:
            response = requests.get(f"{self.BASE_URL}/search/multi", params=params, timeout=10)
            if response.status_code == 429:
                logger.warning("TMDB search_multi hit rate limit")
                fast_search_index._handle_tmdb_429(response)
                return []
            response.raise_for_status()
            fast_search_index._reset_tmdb_backoff()
            return response.json().get('results', [])
        except Exception as e:
            logger.error(f"TMDB multi search error: {_redact_secrets(e)}")
            return []

    def search_people(self, query: str) -> List[Dict]:
        """Search for people (actors/directors) on TMDB.
        Fetches multiple pages in parallel for short queries so popular
        actors (Tom Hanks, Tom Cruise) appear even when searching just a first name.
        Results sorted by popularity DESC, people with profile images first."""
        import concurrent.futures

        if not self.api_key:
            logger.debug("TMDB API key not configured")
            return []

        def fetch_page(page: int) -> List[Dict]:
            # Every page request honors an active Retry-After window.
            if fast_search_index._is_tmdb_rate_limited():
                return []
            params = {
                'api_key': self.api_key,
                'query': query,
                'include_adult': False,
                'page': page,
            }
            resp = requests.get(f"{self.BASE_URL}/search/person", params=params, timeout=8)
            if resp.status_code == 429:
                logger.warning(f"TMDB search_people page {page} hit rate limit")
                fast_search_index._handle_tmdb_429(resp)
                return []
            resp.raise_for_status()
            fast_search_index._reset_tmdb_backoff()
            return resp.json().get('results', [])

        try:
            # For short queries (< 8 chars), fetch 3 pages in parallel to
            # capture popular actors beyond TMDb's exact-match first page.
            # For longer queries, 1 page is usually sufficient.
            max_pages = 3 if len(query.strip()) < 8 else 1

            all_results: List[Dict] = []
            seen_ids: set = set()

            if max_pages == 1:
                all_results = fetch_page(1)
            else:
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                    page_futures = {executor.submit(fetch_page, p): p for p in range(1, max_pages + 1)}
                    for future in concurrent.futures.as_completed(page_futures):
                        try:
                            page_results = future.result(timeout=8)
                            for person in page_results:
                                pid = person.get('id')
                                if pid and pid not in seen_ids:
                                    seen_ids.add(pid)
                                    all_results.append(person)
                        except Exception:
                            pass  # skip failed pages

            # Format results with profile URL
            for person in all_results:
                if person.get('profile_path'):
                    person['profile_url'] = f"{self.IMAGE_BASE_URL}/w185{person['profile_path']}"
                else:
                    person['profile_url'] = None

            # Sort: people with profile images first, then by popularity DESC
            all_results.sort(key=lambda p: (
                1 if p.get('profile_path') else 0,
                p.get('popularity', 0),
            ), reverse=True)
            return all_results
        except Exception as e:
            logger.error(f"TMDB people search error: {_redact_secrets(e)}")
            return []

    def get_movie_details(self, tmdb_id: int) -> Optional[Dict]:
        """Get detailed information about a movie."""
        if not self.api_key:
            return None

        try:
            response = requests.get(
                f"{self.BASE_URL}/movie/{tmdb_id}",
                params={'api_key': self.api_key, 'append_to_response': 'credits,videos,release_dates,images',
                        'include_image_language': 'en,null'},
                timeout=10
            )
            response.raise_for_status()
            return choose_backdrop(response.json())
        except Exception as e:
            logger.error(f"TMDB movie details error: {_redact_secrets(e)}")
            return None

    def get_movie_similar(self, tmdb_id: int) -> List[Dict]:
        """Movies to recommend alongside *tmdb_id*, best matches first.

        Merges two TMDb endpoints because neither alone is good enough:
        `/recommendations` is the curated, behaviour-driven list TMDb shows on
        its own site, but it thins out fast for obscure titles; `/similar` is
        purely keyword/genre derived, so it always returns something but is
        noisier. Recommendations lead, similar backfills, deduped by id.
        """
        if not self.api_key:
            return []

        def _fetch(kind: str) -> List[Dict]:
            try:
                response = requests.get(
                    f"{self.BASE_URL}/movie/{tmdb_id}/{kind}",
                    params={'api_key': self.api_key, 'page': 1},
                    timeout=10,
                )
                response.raise_for_status()
                return response.json().get('results', []) or []
            except Exception as e:
                logger.warning(f"TMDB movie {kind} error for {tmdb_id}: {_redact_secrets(e)}")
                return []

        with ThreadPoolExecutor(max_workers=2) as pool:
            recommended, similar = pool.map(_fetch, ('recommendations', 'similar'))

        merged: List[Dict] = []
        seen = {tmdb_id}
        for result in list(recommended) + list(similar):
            rid = result.get('id')
            if not rid or rid in seen:
                continue
            seen.add(rid)
            merged.append(result)
        return merged

    def get_tv_details(self, tmdb_id: int) -> Optional[Dict]:
        """Get detailed information about a TV show."""
        if not self.api_key:
            return None

        try:
            response = requests.get(
                f"{self.BASE_URL}/tv/{tmdb_id}",
                params={'api_key': self.api_key, 'append_to_response': 'credits,external_ids,content_ratings,videos,images',
                        'include_image_language': 'en,null'},
                timeout=10
            )
            response.raise_for_status()
            return choose_backdrop(response.json())
        except Exception as e:
            logger.error(f"TMDB TV details error: {_redact_secrets(e)}")
            return None

    def get_popular(self, page: int = 1) -> List[Dict]:
        """Get popular movies from TMDB."""
        if not self.api_key:
            return []

        try:
            response = requests.get(
                f"{self.BASE_URL}/movie/popular",
                params={'api_key': self.api_key, 'page': page},
                timeout=10
            )
            response.raise_for_status()
            data = response.json()
            return data.get('results', [])
        except Exception as e:
            logger.error(f"TMDB popular error: {_redact_secrets(e)}")
            return []

    def get_trending(self, media_type: str = 'movie', time_window: str = 'week') -> List[Dict]:
        """Get trending content from TMDB."""
        if not self.api_key:
            return []

        try:
            response = requests.get(
                f"{self.BASE_URL}/trending/{media_type}/{time_window}",
                params={'api_key': self.api_key},
                timeout=10
            )
            response.raise_for_status()
            data = response.json()
            return data.get('results', [])
        except Exception as e:
            logger.error(f"TMDB trending error: {_redact_secrets(e)}")
            return []

# Initialize TMDB client
tmdb = TMDBClient(settings.get('apis.tmdb.api_key'))

# Authentication routes
from app import auth_routes
auth_routes.init_app(app)

def _is_auth_exempt(path: str, method: str) -> bool:
    """True for the paths a signed-out visitor may reach (see _AUTH_EXEMPT)."""
    if path in _AUTH_EXEMPT or path in _AUTH_EXEMPT_STATIC:
        return True
    if path.startswith(_AUTH_EXEMPT_STATIC_PREFIXES):
        return True
    if path.startswith('/static/spa/'):
        return True  # SPA bundle (hashed assets, no data)
    if (path in _minimal.SIGNED_OUT_PATHS
                               or path.startswith(_minimal.SIGNED_OUT_PREFIXES)):
        # Minimal builds sign in everyone, LAN included, so the app shell,
        # its bundle and Get Started (whose endpoints check the setup state,
        # session and cookies themselves) must load signed out.
        return True
    if path == '/api/version' and method in ('GET', 'HEAD'):
        return True  # kiosks poll it to know when to reload; it holds no data
    return False


# Authentication guard (must run after portal guard and load_current_user)
@app.before_request
def _auth_guard():
    """Redirect to login if authentication is required and user not authenticated."""
    if _is_auth_exempt(request.path, request.method):
        return None

    if _access.should_authenticate(settings, request):
        # Check if user is authenticated (not implicit)
        if not getattr(g, 'current_user', None) or getattr(g, 'implicit_user', False):
            # For API calls, return 401
            if request.path.startswith('/api/'):
                return jsonify({"error": "Authentication required", "sign_in": True}), 401, {'Cache-Control': 'private, no-store'}
            # For HTML pages, redirect to login
            url_base = app.config.get('URL_BASE', '')
            from urllib.parse import quote
            target = request.path + (f'?{request.query_string.decode("latin-1")}' if request.query_string else '')
            return redirect(f'{url_base}/login?next={quote(target)}')

# CSRF protection for API state-changing requests (must run after load_current_user)
@app.before_request
def _csrf_api_guard():
    """Check Origin/Referer for cookie-authenticated POST/PUT/PATCH/DELETE on /api/*.
    
    Protects against CSRF attacks by validating same-origin on state-changing requests.
    When Origin or Referer is present, validates it even for implicit users.
    """
    # Only check API routes
    if not request.path.startswith('/api/'):
        return None

    # Implicit (no-cookie) LAN access must never be usable from another site,
    # reads included: a cross-site fetch or a foreign Origin is refused.
    if getattr(g, 'implicit_user', False):
        from app.auth_routes import is_same_origin as _same_origin
        if request.headers.get('Sec-Fetch-Site', '').lower() in ('cross-site', 'same-site'):
            return jsonify({"error": "Cross-site request refused"}), 403
        _origin = request.headers.get('Origin')
        if _origin and not _same_origin(_origin):
            return jsonify({"error": "CSRF validation failed: invalid Origin"}), 403

    # Only check state-changing methods
    if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
        return None
    
    # Skip if not authenticated (the route itself will refuse)
    if not getattr(g, 'current_user', None):
        return None
    
    # Skip if authenticated via a valid API key (not cookie-based)
    if g.current_user.get('id') == 0 and request.headers.get("X-API-Key"):
        return None
    
    # v184 (Tester): a browser that says the request is cross-site (or same-site, another origin) is refused
    # even when Origin/Referer claim this server (the two can't both be true).
    if request.headers.get('Sec-Fetch-Site', '').lower() in ('cross-site', 'same-site'):
        return jsonify({"error": "Cross-site request refused"}), 403

    origin = request.headers.get('Origin')
    referer = request.headers.get('Referer')
    
    # Scheme/host already reflect X-Forwarded-* only for trusted proxies.
    from app.auth_routes import is_same_origin
    
    # A cross-origin Origin or Referer is refused for everyone, including
    # implicit LAN-owner users.
    if origin and not is_same_origin(origin):
        return jsonify({"error": "CSRF validation failed: invalid Origin"}), 403
    if referer and not is_same_origin(referer):
        return jsonify({"error": "CSRF validation failed: invalid Referer"}), 403
    
    # Skip CSRF check for implicit users when no Origin/Referer (LAN direct access)
    if getattr(g, 'implicit_user', False):
        if not origin and not referer:
            return None
    
    # For explicit session users, require Origin or Referer
    if not origin and not referer:
        return jsonify({"error": "CSRF validation failed: missing Origin/Referer"}), 403
    
    return None
TV_JSON_MAX = 1 << 20   # 1 MiB; a TV settings body is a few hundred bytes


@app.before_request
def _tv_json_body_guard():
    """v184 (Tester): junk, too deeply nested or oversized JSON on a TV write route is a 400, never a 5xx.
    The body is parsed once here (Flask caches it for the route)."""
    p = request.path
    if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE') or not (p.startswith('/api/settings/tv') or p.startswith('/api/tv/')
                                                                 or p.startswith('/api/settings/movies') or p.startswith('/api/movies/')):
        return None
    if (request.content_length or 0) > TV_JSON_MAX:
        return jsonify({'error': 'Request too large'}), 400
    raw = request.get_data(cache=True)
    if len(raw) > TV_JSON_MAX:
        return jsonify({'error': 'Request too large'}), 400
    if not raw.strip():
        return None
    try:
        request.get_json(force=True, silent=False)
    except RecursionError:
        return jsonify({'error': 'Invalid JSON'}), 400
    except Exception:
        return jsonify({'error': 'Invalid JSON'}), 400
    return None


def _serve_spa():
    """Serve the React SPA index.html (from SPA_DIR) with runtime URL base injection."""
    spa_index = os.path.join(app.config['SPA_DIR'], 'index.html')
    if os.path.exists(spa_index):
        # Read the index.html
        with open(spa_index, 'r', encoding='utf-8') as f:
            html = f.read()
        
        # Inject URL base as a meta tag and inline script
        url_base = app.config.get('URL_BASE', '')
        injection = f'''
    <meta name="url-base" content="{url_base}">
    <script>window.__LUMA_URL_BASE__ = "{url_base}";</script>
'''
        injection += '    <script>window.__LUMA_MINIMAL__ = true;</script>\n'
        # Insert after <head> tag
        html = html.replace('<head>', f'<head>{injection}', 1)
        
        # The bundle is built with a relative base (./assets/...). Anchor it
        # to the URL base so deep links like /luma/library/1 still load it.
        for attr in ('src', 'href'):
            html = html.replace(f'{attr}="./assets/', f'{attr}="{url_base}/assets/')
            html = html.replace(f'{attr}="./manifest.json"', f'{attr}="{url_base}/manifest.json"')
            html = html.replace(f'{attr}="./static/', f'{attr}="{url_base}/static/')
        
        # Prefix root-relative paths with the URL base
        if url_base:
            # Fix manifest.json reference
            html = html.replace('href="/manifest.json"', f'href="{url_base}/manifest.json"')
            # Fix apple-touch-icon reference
            html = html.replace('href="/static/', f'href="{url_base}/static/')
            html = html.replace('src="/static/', f'src="{url_base}/static/')
        
        resp = Response(html, mimetype='text/html')
        # Marks the real app page: the only response the service worker may
        # keep as its offline copy.
        resp.headers['X-Luma-App-Shell'] = '1'
        resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'
        return resp
    # Dev fallback: redirect to Vite dev server
    return redirect('http://localhost:5173/')

@app.route('/')
@app.route('/settings')
@app.route('/start')
@app.route('/unlock')
@app.route('/settings/libraries')
def spa_route():
    """Serve React SPA for all frontend routes."""
    return _serve_spa()


@app.route('/settings/<path:section>')
def spa_settings_route(section):
    """Any Settings section (/settings/plex, /settings/connectors, a Plex
    sign-in returning in the same tab, ...) reloads into the SPA."""
    return _serve_spa()


# The pre-React Jinja pages were removed; keep their old URLs working for
# bookmarks by sending them to the SPA equivalent.
_LEGACY_PAGE_REDIRECTS = {
    '/activity': '/',
    '/browse_libraries': '/browse',
    '/browse_media': '/browse',
    '/legacy/explore': '/explore',
}


_radarr_wl_cache: Dict[str, tuple] = {}  # key → (timestamp, data)
_RADARR_WL_TTL = 120  # 2 minutes


_sonarr_wl_cache: Dict[str, tuple] = {}  # key → (timestamp, data)
_SONARR_WL_TTL = 120  # 2 minutes


@app.route('/api/sources/config')
def get_sources_config():
    """Return the effective movie sources provider for the frontend."""
    try:
        radarr_configured = bool(settings.get('radarr.api_key'))
        from app import tracker_sources as _tsrc
        return jsonify({
            'movie_provider': 'radarr',
            'radarr_configured': radarr_configured,
            # Trackers (Settings > Trackers) or a Prowlarr/Torznab connection.
            'indexer_configured': _tsrc.indexer_available(settings),
            # Raw tracker rows are added through qBittorrent: without it the
            # UI disables their Download up front.
            'download_client_configured': bool(settings.get('qbittorrent.url')),
        })
    except Exception as e:
        logger.error(f"Error getting sources config: {e}")
        return jsonify({'movie_provider': 'radarr', 'radarr_configured': False})


def _indexer_viewer_denied():
    """None when this request may make Luma search trackers or indexers;
    else the 401/403 response. Checked before any cache read or outbound
    call. With Luma's own trackers in use: the tracker member rule (a real
    sign-in, admin or approved). Otherwise a signed-in user who is neither
    admin nor approved gets 403. In-process jobs (latest_releases) pass."""
    if getattr(g, 'luma_internal', False):
        return None
    if _tracker_sources_mod().trackers_in_use():
        return _tracker_member_denied()
    user = _get_current_user()
    if user and not getattr(g, 'implicit_user', False) and not user.get('is_admin'):
        try:
            if user_auth.is_plex_approved(user):
                return None
        except Exception:
            pass
        return jsonify({'error': 'Access required'}), 403
    return None


# In-memory cache for raw "View all results" indexer searches.
_all_results_cache: Dict[tuple, tuple] = {}   # (media_type, title_lower, year, tmdb_id) → (timestamp, data)
_ALL_RESULTS_CACHE_TTL = 300                   # 5 minutes; only answers with releases are cached

# In-memory cache for TMDb manual-match searches.
_tmdb_match_cache: Dict[tuple, tuple] = {}     # (query, media_type) → (timestamp, data)
_TMDB_MATCH_CACHE_TTL = 600                    # 10 minutes


def _tracker_sources_mod():
    from app import tracker_sources
    return tracker_sources


def _tracker_member_denied():
    """None when this request may use Luma's trackers (a real sign-in, admin
    or approved user); else the 401/403 response. Implicit LAN access is
    anonymous here."""
    return _tracker_sources_mod().member_denied(
        _get_current_user, bool(getattr(g, 'implicit_user', False)), user_auth.is_plex_approved)


import hashlib as _hashlib_links
import threading as _threading_links

_SECRET_QUERY_KEYS = frozenset({
    'passkey', 'apikey', 'api_key', 'api-key', 'key', 'token', 'authkey', 'auth',
    'torrent_pass', 'rsskey', 'rss_key', 'pass', 'password', 'secret', 'sid', 'uid', 'hash_key',
})
_SECRETISH_SEGMENT = re.compile(r'^[A-Za-z0-9]{24,}$')


# Opaque links for indexer (Prowlarr/Torznab) download URLs that carry a key.
# The real URL stays here; /api/downloads/add swaps it back server-side.
SOURCE_LINK_PREFIX = '/api/sources/link/'
_SOURCE_LINK_TTL = 6 * 3600
_SOURCE_LINK_MAX = 20000
_source_links: Dict[str, tuple] = {}
_source_links_lock = _threading_links.Lock()


def _public_download_link(url: str) -> str:
    """*url* as the browser may see it. Luma's own opaque links (tracker
    release links, source links) are kept; EVERY other link (http(s), magnet,
    anything else) becomes an opaque source link, whatever it looks like, so
    no key or announce passkey ever leaves the server. downloads/add swaps it
    back and still runs every guard on the real link."""
    u = (url or '').strip()
    if not u:
        return ''
    base = (app.config.get('URL_BASE') or '').rstrip('/')
    bare = u[len(base):] if base and u.startswith(base + '/') else u
    if bare.startswith((SOURCE_LINK_PREFIX, _TRACKER_RELEASE_PREFIX)) and '://' not in bare:
        return u
    token = _hashlib_links.sha256(('luma-src:' + u).encode('utf-8')).hexdigest()[:32]
    now = time.time()
    with _source_links_lock:
        _source_links[token] = (now, u)
        if len(_source_links) > _SOURCE_LINK_MAX:
            for k, _ in sorted(_source_links.items(), key=lambda kv: kv[1][0])[:1000]:
                _source_links.pop(k, None)
    return SOURCE_LINK_PREFIX + token


_TRACKER_RELEASE_PREFIX = '/api/trackers/release/'


def _resolve_source_link(url: str):
    """(is_source_link, real_url_or_None) for a link from _public_download_link."""
    u = (url or '').strip()
    base = (app.config.get('URL_BASE') or '').rstrip('/')
    if base and u.startswith(base + SOURCE_LINK_PREFIX):
        u = u[len(base):]
    if not u.startswith(SOURCE_LINK_PREFIX):
        return False, None
    token = u[len(SOURCE_LINK_PREFIX):]
    with _source_links_lock:
        hit = _source_links.get(token)
    if not hit or time.time() - hit[0] > _SOURCE_LINK_TTL:
        return True, None
    return True, hit[1]


_RESULT_URL_FIELDS = ('guid', 'info_url', 'comments', 'details', 'link', 'url')
_LINKISH = re.compile(r'(?i)^\s*(?:[a-z][a-z0-9+.-]*:|//)|://')


def _opaque_id(value: str) -> str:
    return 'luma-link:' + _hashlib_links.sha256(value.strip().encode('utf-8')).hexdigest()[:24]


def _configured_indexer_keys() -> list:
    keys = []
    for k in ('indexer.api_key', 'prowlarr.api_key', 'jackett.api_key'):
        try:
            v = settings.get(k) or ''
        except Exception:
            v = ''
        if isinstance(v, str) and len(v.strip()) >= 6:
            keys.append(v.strip())
    return keys


def _scrub_keys(value, keys):
    if not isinstance(value, str) or not keys:
        return value
    for k in keys:
        if k in value:
            value = value.replace(k, '')
    return value


def _all_results_public(payload: dict) -> dict:
    """The all-results payload as sent to any viewer, owner included:
    - every download link is opaque (see _public_download_link);
    - every URL-ish field (guid, info/details/comments links, magnets, any
      scheme or '//' value) becomes a stable opaque id, never a URL;
    - the configured indexer API key is removed from every string field."""
    keys = _configured_indexer_keys()
    out = []
    for r in payload.get('releases') or []:
        r = dict(r)
        r['download_url'] = _public_download_link(r.get('download_url') or '')
        for k in _RESULT_URL_FIELDS:
            v = r.get(k)
            if isinstance(v, str) and v.strip() and not v.startswith(('luma-link:', 'luma-tracker:')) and _LINKISH.search(v):
                r[k] = _opaque_id(v)
        for k, v in list(r.items()):
            if k != 'download_url' and isinstance(v, str):
                r[k] = _scrub_keys(v, keys)
                if r[k] != v and k in _RESULT_URL_FIELDS:
                    r[k] = _opaque_id(v)
        out.append(r)
    return {**payload, 'releases': out}


@app.route('/api/sources/all-results')
def sources_all_results():
    """Raw, broad-category indexer search with NO quality filtering.

    Query params:
        title       – required. Torrent search title.
        media_type  – required. 'movie' | 'tv'.
        year        – optional int, appended to the search query.
        tmdb_id     – optional int (accepted; not required for the search).
    """
    try:
        from app.indexer_api import get_indexer_client

        title = (request.args.get('title', '') or '').strip()
        media_type = (request.args.get('media_type', '') or '').strip().lower()
        year = request.args.get('year', type=int)

        if not title or media_type not in ('movie', 'tv'):
            return jsonify({'error': 'title and media_type are required'}), 400

        client = get_indexer_client(settings)
        if not client:
            # No trackers and no Prowlarr/Torznab: nothing to search, not an error.
            return jsonify({'success': True, 'total': 0, 'releases': []})
        # Viewer check before any cache read or outbound call, on BOTH paths:
        # Luma's trackers (member rule) and Prowlarr/Torznab (admin or approved).
        denied = _indexer_viewer_denied()
        if denied:
            return denied

        # An explicit user retry (Retry, Override search, clear override) skips
        # every cache, the trackers' empty-answer cache included.
        refresh = (request.args.get('refresh') or '').lower() in ('1', 'true')
        tmdb_id = request.args.get('tmdb_id', type=int)
        tmdb_id = tmdb_id if tmdb_id and tmdb_id > 0 else None
        cache_key = (media_type, title.lower(), year, tmdb_id)
        cached = None if refresh else _all_results_cache.get(cache_key)
        if cached:
            ts, data = cached
            if time.time() - ts < _ALL_RESULTS_CACHE_TTL:
                return jsonify(_all_results_public(data))
            _all_results_cache.pop(cache_key, None)

        from app.tracker_search import LumaTrackersClient as _LTC
        statuses: list = []
        if isinstance(client, _LTC):
            raw = client.search_all(title, media_type, year, tmdb_id=tmdb_id, refresh=refresh, statuses=statuses)
        elif getattr(client, 'supports_ids', False):
            raw = client.search_all(title, media_type, year, tmdb_id=tmdb_id)
        else:
            raw = client.search_all(title, media_type, year)

        if media_type == 'movie' and year:
            # v208 (PM): only this movie's releases, on every indexer path. A release whose title (sequel
            # numbers included) or year (±1) doesn't match is dropped, so 'Shrek 5' never shows Shrek (2001);
            # an unreleased movie with no matching release shows nothing. A plain-text override (no year)
            # stays as typed.
            from app import movie_scanner as _ms
            _want = {'title': title, 'year': int(year)}
            _kept = [it for it in raw if _ms.matches(str(it.get('title') or ''), _want)]
            if len(_kept) != len(raw):
                logger.info('Sources: dropped %d releases of another movie', len(raw) - len(_kept))
            raw = _kept

        releases = []
        for item in raw:
            resolution = (item.get('resolution', '') or '').upper()
            source = (item.get('source', '') or '').upper()
            if source == 'REMUX' and resolution:
                quality_label = f"{resolution} Remux"
            elif source == 'WEB-DL' and resolution:
                quality_label = f"WEBDL-{resolution}"
            elif source and resolution:
                quality_label = f"{source}-{resolution}"
            elif resolution:
                quality_label = resolution
            elif source:
                quality_label = source
            else:
                quality_label = 'Unknown'

            releases.append({
                'guid': item.get('guid', '') or '',
                'indexer': item.get('indexer', '') or '',
                'indexer_id': item.get('indexer_id'),
                'title': item.get('title', '') or '',
                'size': int(item.get('size', 0) or 0),
                'seeders': item.get('seeders', 0) or 0,
                'leechers': item.get('leechers', 0) or 0,
                'quality': quality_label,
                'protocol': item.get('protocol', 'torrent') or 'torrent',
                'download_url': item.get('download_url', '') or '',
                'info_hash': item.get('info_hash', '') or '',
                'pub_date': item.get('pub_date', '') or '',
                'origin': 'indexer',
                'rejected': False,
                'rejection_reasons': [],
                'tracker_type': item.get('tracker_type', '') or '',
            })

        payload = {
            'success': True,
            'total': len(releases),
            'releases': releases,
            # Trackers that were not searched or failed: name + short status only.
            'trackers': [{'name': x['name'], 'status': x['status']} for x in statuses],
        }
        if releases:       # an empty answer is never cached: the next search asks again
            _all_results_cache[cache_key] = (time.time(), payload)
        return jsonify(_all_results_public(payload))

    except Exception as e:
        logger.error(f"Error in sources_all_results: {type(e).__name__}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'error': 'Search failed'}), 500


@app.route('/api/tmdb/match-search')
def tmdb_match_search():
    """TMDb multi-search for the manual-match picker.

    Query params:
        query       – required. Search text.
        media_type  – optional. 'movie' | 'tv'. Omit to search both.
    """
    try:
        query = (request.args.get('query', '') or '').strip()
        media_type = (request.args.get('media_type', '') or '').strip().lower()

        if not query:
            return jsonify({'error': 'query is required'}), 400

        api_key = settings.get('apis.tmdb.api_key')
        if not api_key:
            return jsonify({'error': 'TMDb not configured', 'needs_setup': 'tmdb'}), 503

        if media_type not in ('movie', 'tv'):
            media_type = ''  # search both

        cache_key = (query.lower(), media_type)
        cached = _tmdb_match_cache.get(cache_key)
        if cached:
            ts, data = cached
            if time.time() - ts < _TMDB_MATCH_CACHE_TTL:
                return jsonify(data)
            _tmdb_match_cache.pop(cache_key, None)

        tmdb_base = settings.get('apis.tmdb.base_url', '') or 'https://api.themoviedb.org/3'
        merged = []

        def _fetch(mtype, search_query=None):
            if search_query is None:
                search_query = query
            if fast_search_index._is_tmdb_rate_limited():
                return mtype, []  # honor active Retry-After
            endpoint = '/search/movie' if mtype == 'movie' else '/search/tv'
            try:
                resp = requests.get(
                    f'{tmdb_base}{endpoint}',
                    params={'api_key': api_key, 'query': search_query, 'language': 'en-US', 'page': 1},
                    timeout=10,
                )
                if resp.status_code == 200:
                    fast_search_index._reset_tmdb_backoff()
                    return mtype, resp.json().get('results', [])
                elif resp.status_code == 429:
                    logger.warning(f"tmdb_match_search {mtype} hit rate limit")
                    fast_search_index._handle_tmdb_429(resp)
            except Exception as e:
                logger.warning(f"tmdb_match_search {mtype} lookup failed: {e}")
            return mtype, []

        types = [media_type] if media_type else ['movie', 'tv']
        for mtype in types:
            _, items = _fetch(mtype)
            
            # If results are weak, try spelling correction (silent - no UI text)
            # Skip correction retry if we're currently rate limited
            if (len(query) > 3 and 
                not fast_search_index._is_tmdb_rate_limited() and 
                _tmdb_needs_spelling_correction(items, query)):
                try:
                    corrected = fast_search_index.find_spelling_correction(query, threshold=0.65)
                    if corrected and corrected.lower() != query.lower():
                        logger.info(f"tmdb_match_search: trying correction '{corrected}' for '{query}'")
                        _, corrected_items = _fetch(mtype, corrected)
                        # Merge: direct matches first, then dedupe corrected results after
                        existing_ids = {item.get('id') for item in items if item.get('id')}
                        for item in corrected_items:
                            if item.get('id') and item.get('id') not in existing_ids:
                                items.append(item)
                                existing_ids.add(item.get('id'))
                except Exception as e:
                    logger.warning(f"Spelling correction in tmdb_match_search failed: {e}")
            
            for it in items:
                if mtype == 'movie':
                    title = it.get('title', '') or ''
                    date = it.get('release_date', '') or ''
                else:
                    title = it.get('name', '') or ''
                    date = it.get('first_air_date', '') or ''
                merged.append({
                    'tmdb_id': it.get('id'),
                    'media_type': mtype,
                    'title': title,
                    'year': (date[:4] if date else ''),
                    'poster_path': it.get('poster_path'),
                    '_popularity': it.get('popularity', 0) or 0,
                })

        merged.sort(key=lambda x: x.get('_popularity', 0), reverse=True)
        results = []
        for m in merged[:20]:
            m.pop('_popularity', None)
            results.append(m)

        payload = {'results': results}
        _tmdb_match_cache[cache_key] = (time.time(), payload)
        return jsonify(payload)

    except Exception as e:
        logger.error(f"Error in tmdb_match_search: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'error': _public_error(e)}), 500


# Module-level caches for /api/indexer/latest.
# - results cache: keyed by sweep-mode, each value is {results, fetched_at}.
#   Default "browse" mode is the UI's fast empty-search. Other modes (e.g.
#   "remux2160p") are targeted Prowlarr keyword sweeps used by the 4K
#   auto-grab automation — a single browse misses these when high-volume
#   indexers (IPT) flood out the slower-moving remux uploads.
# - tmdb cache: per (title|year) → tmdb metadata, 24h TTL (titles don't move)
_LATEST_TORRENTS_CACHE: Dict[str, Dict[str, Any]] = {}
_LATEST_TORRENTS_TTL_SEC = 300

# Sweep query sets — defined here so they can be tuned without redeploying
# the daemon module. Each mode maps to a list of Prowlarr keyword searches.
_LATEST_SWEEP_QUERIES = {
    'remux2160p': [
        '2160p REMUX',
        'UHD REMUX',
        '2160p UHD BluRay REMUX',
        'REMUX HDR',
        'REMUX DV',
    ],
}
_LATEST_TMDB_CACHE: Dict[str, Any] = {}  # key → (timestamp, payload)
_LATEST_TMDB_TTL_SEC = 24 * 3600          # successful TMDb lookups
_LATEST_TMDB_NEG_TTL_SEC = 3600           # *negative* (empty) lookups — short
                                          # so transient TMDb hiccups self-heal

# Tracker-name normalization for the Latest sheet — mirrors the explore
# pipeline's mapping so users see compact, consistent indexer labels.
_LATEST_TRACKER_NORMALIZE = {
    'privatehd': 'PHD',
    'beyondhd': 'BHD',
    'beyond-hd': 'BHD',
    'iptorrents': 'IPT',
}

# Language tags that show up in scene/p2p release names. If any of these
# appear as their own word in the torrent name, we treat the release as
# non-English and drop it. 'MULTI' / 'DUAL' usually means a foreign track
# is included alongside English — also worth excluding from Latest.
_FOREIGN_LANG_TAGS = re.compile(
    r'\b(GERMAN|FRENCH|SPANISH|ITALIAN|RUSSIAN|POLISH|TURKISH|DUTCH|DANISH|'
    r'SWEDISH|NORWEGIAN|FINNISH|HINDI|TAMIL|TELUGU|BENGALI|MARATHI|PUNJABI|'
    r'ARABIC|JAPANESE|KOREAN|CHINESE|MANDARIN|CANTONESE|PORTUGUESE|HEBREW|'
    r'CZECH|HUNGARIAN|ROMANIAN|GREEK|UKRAINIAN|BULGARIAN|CROATIAN|SERBIAN|'
    r'SLOVAK|SLOVENIAN|MULTI|MULTi|DUAL|VOSTFR|TRUEFRENCH)\b',
    re.IGNORECASE,
)


def _normalize_latest_tracker(name: str) -> str:
    t = (name or '').strip()
    key = t.lower().replace(' ', '')
    return _LATEST_TRACKER_NORMALIZE.get(key, t)


def latest_releases(params=None) -> list:
    """The /api/indexer/latest results for in-process jobs (auto-grab).

    Runs the view function directly in a synthetic request context, so no
    HTTP request, auth check, Host or loopback trust is involved. Raises
    RuntimeError when the view reports an error.
    """
    with app.test_request_context('/api/indexer/latest', query_string=dict(params or {})):
        g.luma_internal = True
        rv = indexer_latest()
    status = 200
    if isinstance(rv, tuple):
        rv, status = rv[0], rv[1]
    resp = app.make_response(rv)
    if status >= 400 or resp.status_code >= 400:
        payload = resp.get_json(silent=True) or {}
        raise RuntimeError(payload.get('error') or f'status {max(status, resp.status_code)}')
    return (resp.get_json(silent=True) or {}).get('results') or []


def indexer_latest():
    """Return the most recently published torrents across all configured
    indexers, lightweight enough for the Latest sheet to open quickly.

    Query params:
        limit  – max results to return (default 200, max 600)
        sweep  – optional named sweep mode. Default is "browse" (single empty
                 search per indexer). Use "remux2160p" to run a targeted
                 keyword sweep that surfaces 2160p Remux uploads even when a
                 high-volume indexer floods the global browse window.

    Each result is enriched with a TMDb poster + tmdb_id when available.
    """
    denied = _indexer_viewer_denied()
    if denied:
        return denied
    try:
        import time as _time

        sweep_mode = (request.args.get('sweep') or 'browse').strip().lower()
        sweep_queries = _LATEST_SWEEP_QUERIES.get(sweep_mode)
        # The 4K sweep can produce 1000+ items across indexers, so allow a
        # higher cap when sweep mode is on. UI default stays at 300.
        max_limit = 600 if sweep_queries else 300
        default_limit = 200 if sweep_mode == 'browse' else max_limit
        limit = request.args.get('limit', default_limit, type=int)
        if limit < 1:
            limit = default_limit
        if limit > max_limit:
            limit = max_limit

        now = _time.time()
        cache_bucket = _LATEST_TORRENTS_CACHE.setdefault(sweep_mode, {})
        cached = cache_bucket.get('results')
        cached_at = cache_bucket.get('fetched_at', 0.0)
        cache_fresh = cached is not None and (now - cached_at) < _LATEST_TORRENTS_TTL_SEC

        if cache_fresh:
            results = cached[:limit]
            return jsonify({
                'success': True,
                'results': results,
                'total': len(results),
                'cached': True,
                'age_sec': int(now - cached_at),
                'sweep': sweep_mode,
            })

        client = get_indexer_client(settings)
        if not client:
            return jsonify({'error': 'No trackers are on. Turn one on in Settings > Trackers.'}), 503

        if sweep_queries:
            # Targeted Prowlarr sweep — runs the configured queries in
            # parallel, dedups by (indexer, guid). Slower (5–10s) but
            # comprehensive for low-volume verticals like 2160p Remux.
            raw = client.sweep_movies(
                categories=settings.get('tracker_search.movie_categories') or '2000',
                queries=sweep_queries,
                max_workers=3,
            )
        else:
            # search_movies issues a single empty browse per indexer — much
            # faster than sweep_movies, and Prowlarr orders newest-first.
            raw = client.search_movies(categories=settings.get('tracker_search.movie_categories') or '2000', limit=300)

        def _age_days(pub_date_str):
            if not pub_date_str:
                return None
            try:
                from datetime import timezone
                clean = pub_date_str.replace('Z', '+00:00')
                dt = datetime.fromisoformat(clean)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                delta = datetime.now(timezone.utc) - dt
                return max(0, delta.days)
            except Exception:
                return None

        def _pub_sort_key(pub_date_str):
            """Negative epoch seconds → newest first when sort=ASC.
            Items without a parseable date sink to the bottom."""
            if not pub_date_str:
                return float('inf')
            try:
                from datetime import timezone
                clean = pub_date_str.replace('Z', '+00:00')
                dt = datetime.fromisoformat(clean)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return -dt.timestamp()
            except Exception:
                return float('inf')

        normalized = []
        skipped_foreign = 0
        for item in raw:
            # Foreign-language filter — drop any release tagged with a non-
            # English language token. Operates on the raw torrent name so we
            # catch both naming conventions (`Title GERMAN 1080p` and
            # `[German Turkish] Title`).
            raw_name = item.get('torrent_name', '') or ''
            if _FOREIGN_LANG_TAGS.search(raw_name):
                skipped_foreign += 1
                continue

            resolution = (item.get('resolution', '') or '').upper()
            source = (item.get('source', '') or '').upper()
            if source == 'REMUX' and resolution:
                quality_label = f"{resolution} Remux"
            elif source == 'WEB-DL' and resolution:
                quality_label = f"WEBDL-{resolution}"
            elif source and resolution:
                quality_label = f"{source}-{resolution}"
            elif resolution:
                quality_label = resolution
            elif source:
                quality_label = source
            else:
                quality_label = 'Unknown'

            normalized.append({
                'title': item.get('title', ''),
                'year': item.get('year', ''),
                'torrent_name': item.get('torrent_name', ''),
                'quality': quality_label,
                'resolution': item.get('resolution', ''),
                'source': item.get('source', ''),
                'size_gb': item.get('size_gb', 0),
                'seeders': item.get('seeders', 0),
                'indexer': _normalize_latest_tracker(item.get('tracker', '')),
                'pub_date': item.get('pub_date', ''),
                'age_days': _age_days(item.get('pub_date')),
                'imdb_id': item.get('imdb_id', ''),
                # Identifiers needed to grab this specific release via Radarr.
                # download_url + info_hash let the backend fall back to matching
                # against Radarr's release cache when guids don't line up.
                'guid': item.get('guid', ''),
                'indexer_id': item.get('indexer_id'),
                'info_hash': item.get('info_hash', ''),
                'download_url': item.get('download_url', ''),
            })

        if skipped_foreign:
            logger.info(f"indexer_latest: dropped {skipped_foreign} items tagged as foreign-language")

        # Sort newest-first by full pub_date timestamp (not day granularity).
        normalized.sort(key=lambda x: _pub_sort_key(x.get('pub_date')))

        # ---------- TMDb enrichment (poster + tmdb_id) ----------
        # Three-stage resolver: imdb_id lookup (highest hit rate) → title+year
        # search → cleaned title fallback. Cache by a composite key so repeated
        # fetches across results dedupe correctly.
        tmdb_api_key = settings.get('apis.tmdb.api_key', '')

        def _normalize_imdb(raw) -> str:
            """Coerce Prowlarr's imdb value (sometimes int, sometimes 'tt...',
            sometimes bare digit string) to the tt0000000 form TMDb expects.
            Returns '' if the value is clearly invalid."""
            if raw is None:
                return ''
            s = str(raw).strip()
            if not s:
                return ''
            if s.startswith('tt'):
                return s
            if not s.isdigit():
                return ''
            n = int(s)
            # IDs < 100 are almost always garbage placeholders
            if n < 100:
                return ''
            return f'tt{s.zfill(7)}'

        def _clean_title(raw: str) -> str:
            """Strip noise that confuses TMDb search:
            - Leading bracket tags like '[English Turkish]' (language metadata)
            - 'AKA <alt title>' segments (foreign-language alternates)
            - Trailing parentheticals
            - Multiple internal spaces
            """
            import re as _re
            s = raw or ''
            # Strip leading [...] brackets (one or more)
            while True:
                stripped = _re.sub(r'^\s*\[[^\]]*\]\s*', '', s)
                if stripped == s:
                    break
                s = stripped
            # Cut at first 'AKA' (case-insensitive, word-boundary)
            s = _re.split(r'\s+aka\s+', s, maxsplit=1, flags=_re.IGNORECASE)[0]
            # Drop trailing parentheticals like "(2013)"
            s = _re.sub(r'\s*\([^)]*\)\s*$', '', s)
            # Collapse whitespace
            s = _re.sub(r'\s+', ' ', s).strip()
            return s

        if tmdb_api_key:
            # Build a stable per-item cache key from imdb (preferred) or title|year.
            def _key(item):
                imdb = _normalize_imdb(item.get('imdb_id', ''))
                if imdb:
                    return f"imdb:{imdb}"
                t = _clean_title(item.get('title') or '').lower()
                y = str(item.get('year') or '').strip()
                return f"q:{t}|{y}"

            unique_keys: Dict[str, Dict[str, str]] = {}
            for item in normalized[:limit]:  # only enrich what we'll return
                t = (item.get('title') or '').strip()
                if not t and not item.get('imdb_id'):
                    continue
                k = _key(item)
                if k not in unique_keys:
                    unique_keys[k] = {
                        'title': _clean_title(t),
                        'year': str(item.get('year') or '').strip(),
                        'imdb': _normalize_imdb(item.get('imdb_id', '')),
                    }

            # Drop cache hits from the fetch list. Use a shorter TTL for empty
            # (negative) results so a failed lookup retries after an hour
            # instead of being stuck for a day.
            resolved: Dict[str, Dict[str, Any]] = {}
            to_fetch: List[tuple] = []
            for k, meta in unique_keys.items():
                cached_tmdb = _LATEST_TMDB_CACHE.get(k)
                if cached_tmdb:
                    age = now - cached_tmdb[0]
                    had_hit = bool(cached_tmdb[1].get('tmdb_id'))
                    ttl = _LATEST_TMDB_TTL_SEC if had_hit else _LATEST_TMDB_NEG_TTL_SEC
                    if age < ttl:
                        resolved[k] = cached_tmdb[1]
                        continue
                to_fetch.append((k, meta['title'], meta['year'], meta['imdb']))

            def _resolve_tmdb(args):
                k, title, year, imdb = args
                payload = None

                # Strategy 1 — imdb lookup. Deterministic; handles every release
                # with a valid imdbId regardless of how mangled the title is.
                if imdb:
                    try:
                        resp = requests.get(
                            f'https://api.themoviedb.org/3/find/{imdb}',
                            params={'api_key': tmdb_api_key, 'external_source': 'imdb_id'},
                            timeout=5,
                        )
                        if resp.status_code == 200:
                            data = resp.json() or {}
                            mr = data.get('movie_results') or []
                            tr = data.get('tv_results') or []
                            if mr:
                                top = mr[0]
                                payload = {
                                    'tmdb_id': top.get('id'),
                                    'poster_path': top.get('poster_path'),
                                    'media_type': 'movie',
                                    'tmdb_title': top.get('title'),
                                    'tmdb_year': (top.get('release_date') or '')[:4],
                                    'original_language': top.get('original_language'),
                                }
                            elif tr:
                                top = tr[0]
                                payload = {
                                    'tmdb_id': top.get('id'),
                                    'poster_path': top.get('poster_path'),
                                    'media_type': 'tv',
                                    'tmdb_title': top.get('name'),
                                    'tmdb_year': (top.get('first_air_date') or '')[:4],
                                    'original_language': top.get('original_language'),
                                }
                    except Exception:
                        pass

                # Strategy 2 — cleaned title + year search.
                if not payload and title:
                    try:
                        params = {'api_key': tmdb_api_key, 'query': title, 'include_adult': 'false'}
                        if year and year.isdigit():
                            params['year'] = year
                        resp = requests.get(
                            'https://api.themoviedb.org/3/search/movie',
                            params=params,
                            timeout=5,
                        )
                        if resp.status_code == 200:
                            results = resp.json().get('results') or []
                            if results:
                                top = results[0]
                                payload = {
                                    'tmdb_id': top.get('id'),
                                    'poster_path': top.get('poster_path'),
                                    'media_type': 'movie',
                                    'tmdb_title': top.get('title'),
                                    'tmdb_year': (top.get('release_date') or '')[:4],
                                    'original_language': top.get('original_language'),
                                }
                    except Exception:
                        pass

                # Strategy 3 — title-only (drop the year). Catches releases where
                # the year on the torrent doesn't match TMDb's release_date (e.g.
                # late-festival releases dated the following year).
                if not payload and title and year:
                    try:
                        resp = requests.get(
                            'https://api.themoviedb.org/3/search/movie',
                            params={'api_key': tmdb_api_key, 'query': title, 'include_adult': 'false'},
                            timeout=5,
                        )
                        if resp.status_code == 200:
                            results = resp.json().get('results') or []
                            if results:
                                top = results[0]
                                payload = {
                                    'tmdb_id': top.get('id'),
                                    'poster_path': top.get('poster_path'),
                                    'media_type': 'movie',
                                    'tmdb_title': top.get('title'),
                                    'tmdb_year': (top.get('release_date') or '')[:4],
                                    'original_language': top.get('original_language'),
                                }
                    except Exception:
                        pass

                if not payload:
                    payload = {'tmdb_id': None, 'poster_path': None, 'media_type': None,
                               'tmdb_title': None, 'tmdb_year': None,
                               'original_language': None}
                _LATEST_TMDB_CACHE[k] = (now, payload)
                return k, payload

            if to_fetch:
                # 12 workers vs 8 — three sequential API calls per miss makes
                # the wall-clock dominated by the slowest item, so widen the pool.
                with ThreadPoolExecutor(max_workers=12) as pool:
                    for k, payload in pool.map(_resolve_tmdb, to_fetch):
                        resolved[k] = payload

            # Drop items whose resolved TMDb entry isn't English. We keep
            # unmatched items (no TMDb data) because we can't classify them —
            # they fall through to the gradient placeholder.
            filtered_normalized = []
            skipped_lang = 0
            for item in normalized:
                k = _key(item)
                meta = resolved.get(k)
                if meta:
                    olang = (meta.get('original_language') or '').lower()
                    if meta.get('tmdb_id') and olang and olang != 'en':
                        skipped_lang += 1
                        continue
                    item['tmdb_id'] = meta.get('tmdb_id')
                    item['poster_path'] = meta.get('poster_path')
                    item['media_type'] = meta.get('media_type')
                    if meta.get('tmdb_title'):
                        item['display_title'] = meta.get('tmdb_title')
                else:
                    item['tmdb_id'] = None
                    item['poster_path'] = None
                    item['media_type'] = None
                filtered_normalized.append(item)
            if skipped_lang:
                logger.info(f"indexer_latest: dropped {skipped_lang} non-English items by TMDb original_language")
            normalized = filtered_normalized

        cache_bucket['results'] = normalized
        cache_bucket['fetched_at'] = now

        results = normalized[:limit]
        return jsonify({
            'success': True,
            'results': results,
            'total': len(results),
            'cached': False,
            'sweep': sweep_mode,
        })

    except Exception as e:
        logger.error(f"Error in indexer_latest: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'error': _public_error(e)}), 500


# Cache qBit torrent data to avoid hammering qBit on rapid 1s polls
import threading
_qbit_cache = {'data': {}, 'ts': 0}
_qbit_cache_lock = threading.Lock()
# Cache movie metadata (title/year/poster) by hash so it persists after
# tracked_downloads is cleared at end of copy
_dl_meta_cache = {}  # lowercase hash → {title, year, tmdb_id, poster_path, _ts}
_dl_meta_cache_lock = threading.Lock()
_DL_META_CACHE_MAX = 500


_tv_watchlist_cache = {'ts': 0.0, 'data': None}
_TV_WATCHLIST_TTL = 120  # 2 minutes — matches the Sonarr watchlist-IDs cache


@app.route('/api/storage/downloads')
def get_downloads_storage():
    """Free/used/total bytes for the downloads filesystem (compact-home pill)."""
    try:
        from app.storage_cleanup import GIB, guard_settings, usage
        cfg = guard_settings()
        data = usage(cfg)
        # v260: the pill's amount and minimum age are Downloads guard settings (prod: 100 GB, 48 h)
        data['cleanup_target_bytes'] = int(cfg['pill_gb']) * GIB
        data['min_age_days'] = int(cfg['min_age_days'])
        data['min_age_hours'] = int(cfg['min_age_days']) * 24
        return jsonify(data)
    except Exception as e:
        logger.error(f"Error reading downloads storage: {e}")
        return jsonify({'available': False, 'error': _public_error(e)}), 500


@app.route('/api/storage/downloads/cleanup', methods=['POST'])
@_signed_in_owner_only
def cleanup_downloads_storage():
    """PERMANENTLY delete the oldest downloads until the target is freed.

    Body: {"target_bytes": <int>} — defaults to 100 GiB. Destructive and not
    undoable; the UI gates it behind an explicit confirm. Owner only, and
    nothing is deleted while qBittorrent can't be read (the test install's
    downloads in a shared client can't be told apart without it).

    A destructive file action (PM ruling): only the owner signed in with a
    session (start_flow.require_signed_in_owner). The implicit LAN owner, the
    service key (kiosk, companion apps) and no session get 401 with
    "sign_in": true; other admins and plain, guest or Plex-approved users 403.
    """
    try:
        from app.storage_cleanup import GIB, guard_settings, run_cleanup
        body, bad = _json_object_body()
        if bad is not None:
            return bad
        cfg = guard_settings()
        pill = int(cfg['pill_gb']) * GIB
        target = body.get('target_bytes') or pill
        try:
            target = int(target)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'target_bytes must be an integer'}), 400
        if target <= 0:
            return jsonify({'success': False, 'error': 'target_bytes must be positive'}), 400

        # v260: never more than the pill's setting. Prod's pill went oldest first with no tracker preference;
        # here it follows the guard's deletion order like every other path (Taylor via PM).
        result = run_cleanup(min(target, pill), cfg=cfg)
        return jsonify(result), (200 if result.get('success') else 500)
    except Exception as e:
        logger.error(f"Error cleaning up downloads storage: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': _public_error(e)}), 500


def _dg_read_guard():
    """v261 (PM): the Downloads guard's status, tracker and preview reads and its runs (dry or real) are the
    signed-in owner's on every build, full or minimal: the implicit LAN owner, the service key and no session
    get 401 with "sign_in": true; other admins and plain, guest or Plex-approved users 403."""
    _user, err = _start_flow.require_signed_in_owner()
    if err is not None:
        resp, status = err
        resp.headers['Cache-Control'] = 'no-store'
        return resp, status
    return None


@app.route('/api/downloads-guard/status')
def downloads_guard_status():
    """Current free space, the trigger verdict, and the run history."""
    err = _dg_read_guard()
    if err:
        return err
    from app import downloads_guard
    return jsonify({'status': downloads_guard.get_status(),
                    'log': downloads_guard.get_log()})


@app.route('/api/downloads-guard/trackers')
def downloads_guard_trackers():
    """Trackers present in qBittorrent, with the space behind each.

    Sizes are the point: they say whether a tracker-scoped cleanup has any
    runway left. `unknown_hosts` names announce hosts nothing could classify —
    a tracker that has moved domain shows up there rather than silently
    dropping out of its own row.
    """
    err = _dg_read_guard()
    if err:
        return err
    from app import storage_cleanup, tracker_files
    try:
        return jsonify(tracker_files.summarise(storage_cleanup.fetch_torrents))
    except Exception as e:
        logger.error(f'Downloads Guard tracker summary failed: {e}', exc_info=True)
        return jsonify({'available': False, 'trackers': [], 'error': _public_error(e)}), 500


@app.route('/api/downloads-guard/preview')
def downloads_guard_preview():
    """What a cleanup would delete right now. Deletes nothing."""
    err = _dg_read_guard()
    if err:
        return err
    from app import downloads_guard
    try:
        return jsonify(downloads_guard.preview())
    except Exception as e:
        logger.error(f'Downloads Guard preview failed: {e}', exc_info=True)
        return jsonify({'error': _public_error(e)}), 500


@app.route('/api/downloads-guard/run', methods=['POST'])
def downloads_guard_run():
    """Fire a run now, past the free-space floor.

    Defaults to dry_run — pass {"dry_run": false} to actually delete. The daily
    ceiling and every guard in storage_cleanup still apply either way. Any
    run needs the signed-in owner (start_flow.require_signed_in_owner). A body
    that isn't a JSON object gets 400 {"error": "Invalid request"}.
    """
    err = _dg_read_guard()
    if err:
        return err
    from app import downloads_guard
    body, bad = _json_object_body()
    if bad is not None:
        return bad
    dry = bool(body.get('dry_run', True))
    # Dry or real, only the owner signed in with a session gets here (_dg_read_guard, v261).
    downloads_guard.trigger_manual_run(dry_run=dry)
    return jsonify({'ok': True, 'dry_run': bool(dry)})


_queue_cache: dict = {'ts': 0.0, 'data': None}


def _mark_not_mapped(downloads, torrents, meta_by_hash, seen_hashes):
    """Activity: a waiting library-mover job flagged 'path not mapped' shows as
    status 'not_mapped' (its row, or a new one for a finished torrent)."""
    try:
        from app import file_management as _fm, library_mover as _lm
        jobs = _fm.load().get('jobs') or {}
    except Exception:
        return
    status_of = {_lm.PATH_NOT_MAPPED: 'not_mapped', _lm.NO_WRITABLE_DEST: 'no_writable'}   # v169: no_writable
    flagged = {h.lower(): j for h, j in jobs.items()
               if isinstance(j, dict) and j.get('state') == 'waiting' and j.get('status') in status_of}
    # v171 (Tester FF-4): an item the mover skipped because no rule matched and there is no fallback
    # says so on the item (for a day), instead of a read-only path being blamed.
    import time as _t
    for h, j in jobs.items():
        if isinstance(j, dict) and j.get('state') == 'skipped' and j.get('error') == _lm.NO_DESTINATION \
                and isinstance(j.get('finished'), (int, float)) and _t.time() - j['finished'] < 86400:
            flagged.setdefault(h.lower(), {**j, 'status': 'no destination'})
    status_of['no destination'] = 'no_destination'
    if not flagged:
        return
    rows = {d.get('hash'): d for d in downloads if d.get('hash')}
    by_hash = {(t.get('hash') or '').lower(): t for t in torrents}
    for h, job in flagged.items():
        st = status_of[job.get('status')]
        if h in rows:
            rows[h].update(status=st, state=st)
            continue
        t = by_hash.get(h) or {}
        meta = meta_by_hash.get(h, {})
        downloads.append({
            'title': meta.get('title') or job.get('title') or t.get('name') or 'Unknown',
            'name': t.get('name') or job.get('name') or '',
            'hash': h,
            'year': meta.get('year') or job.get('year') or 0,
            'tmdb_id': meta.get('tmdb_id') or job.get('tmdb_id'),
            'poster_path': meta.get('poster_path'),
            'media_type': meta.get('media_type') or 'movie',
            'progress': 1.0,
            'size_total': t.get('total_size', 0),
            'size_remaining': 0,
            'speed': 0,
            'eta': None,
            'status': st,
            'state': st,
            'tracker': _normalize_tracker_url(t.get('tracker', '')) if t else None,
            'queue_id': meta.get('queue_id'),
        })
_QUEUE_CACHE_TTL = 3   # seconds — collapse the burst of concurrent pollers


@app.route('/api/downloads/queue')
def get_downloads_queue():
    """Every currently-active torrent in qBittorrent, enriched with title /
    poster / tmdb where we can resolve it.

    Unlike /api/radarr/queue (which only lists what Radarr's queue knows about),
    this reads qBittorrent directly, so it also surfaces torrents added manually
    or by any client Radarr/Sonarr never saw. Unknown torrents fall back to
    their torrent name. Powers the "downloading now" section of the Activity
    feed. Sorted most-complete first.
    """
    import requests as req

    # Micro-cache: this endpoint is polled by several always-mounted components
    # every 3-5s and does 2+ upstream round-trips (qBit login+scan, Radarr queue,
    # 500-row history iteration) per call. A short shared cache collapses the
    # concurrent-poller burst into one real computation.
    if _queue_cache['data'] is not None and time.time() - _queue_cache['ts'] < _QUEUE_CACHE_TTL:
        return jsonify(_queue_cache['data'])

    # 1) Pull all torrents straight from qBittorrent.
    try:
        qbit_url = settings.get('qbittorrent.url')
        if not qbit_url:
            return jsonify({'downloads': []})
        qs = _qbit_new_session()  # no proxy, never follows a redirect
        lr = qs.post(f"{qbit_url}/api/v2/auth/login", data={
            'username': settings.get('qbittorrent.username'),
            'password': settings.get('qbittorrent.password'),
        }, timeout=8, allow_redirects=False)
        if not _qbit_login_ok(lr):
            return jsonify({'downloads': []})
        tr = qs.get(f"{qbit_url}/api/v2/torrents/info", timeout=8)
        if tr.status_code != 200:
            return jsonify({'downloads': []})
        torrents = tr.json()
    except Exception as e:
        logger.error(f"Error fetching qBittorrent queue: {e}")
        return jsonify({'downloads': []})

    # 2) Build a hash → metadata map so known items get nice titles/posters.
    meta_by_hash = {}
    try:
        radarr = get_radarr_for_request()
        if radarr:
            for item in radarr.get_queue(include_movie=True):
                h = (item.get('downloadId') or '').lower()
                if not h:
                    continue
                movie = item.get('movie') or {}
                poster_path = None
                for img in movie.get('images', []):
                    if img.get('coverType') == 'poster':
                        remote = img.get('remoteUrl', '')
                        if '/t/p/' in remote:
                            poster_path = '/' + remote.split('/t/p/')[1].split('/', 1)[-1]
                        break
                meta_by_hash[h] = {
                    'title': movie.get('title') or item.get('title', ''),
                    'year': movie.get('year', 0),
                    'tmdb_id': movie.get('tmdbId'),
                    'poster_path': poster_path,
                    'media_type': 'movie',
                    'queue_id': item.get('id'),
                }
    except Exception:
        pass

    # In-memory meta cache (populated by /api/radarr/queue polls + grab-to-library).
    try:
        with _dl_meta_cache_lock:
            for h, m in _dl_meta_cache.items():
                if h not in meta_by_hash:
                    meta_by_hash[h] = {
                        'title': m.get('title', ''), 'year': m.get('year', 0),
                        'tmdb_id': m.get('tmdb_id'), 'poster_path': m.get('poster_path'),
                        'media_type': m.get('media_type') or 'movie',
                    }
    except Exception:
        pass

    # auto_renamer tracking (covers Sonarr TV + the app's own grab-to-library)
    # AND the post-download copy-into-library progress.
    copy_data = {}
    managed_cats = set()     # qBit categories whose completed torrents WE copy into the library
    history_hashes = set()   # lowercase hashes already finished (in our history) — don't re-show
    try:
        from app.auto_rename import auto_renamer
        if auto_renamer:
            copy_data = auto_renamer.get_copy_progress() or {}
            managed_cats = {
                (settings.get('qbittorrent.radarr_category') or 'radarr').lower(),
                _qbit_app_category().lower(),
            }
            for hi in auto_renamer.get_history(500):
                hh = (hi.get('torrent_hash') or '').lower()
                if hh:
                    history_hashes.add(hh)
            for t_hash, info in auto_renamer.get_tracking_data().items():
                h = t_hash.lower()
                if h not in meta_by_hash and getattr(info, 'title', None):
                    yr = getattr(info, 'year', 0)
                    meta_by_hash[h] = {
                        'title': info.title,
                        'year': int(yr) if yr and str(yr).isdigit() else 0,
                        'tmdb_id': getattr(info, 'tmdb_id', None),
                        'poster_path': None,
                        'media_type': getattr(info, 'media_type', None) or 'movie',
                    }
    except Exception:
        pass

    # 3) Keep torrents that are still downloading (progress < 100%), skipping
    #    paused/errored ones. Everything actively working counts as "downloading".
    _SKIP_STATES = {'pausedDL', 'pausedUP', 'error', 'missingFiles'}
    downloads = []
    seen_hashes = set()
    for t in torrents:
        progress = t.get('progress', 0) or 0
        state = t.get('state', '')
        if progress >= 1.0:
            continue
        if state in _SKIP_STATES:
            continue
        h = (t.get('hash') or '').lower()
        # Only mark ACTIVE (still-downloading) torrents as seen. A completed
        # torrent that's now seeding stays in qBit at 100% — if we marked it
        # seen here, the copy-progress loop below would skip it and the
        # copy-into-library phase would never show.
        if h:
            seen_hashes.add(h)
        eta_secs = t.get('eta', 0)
        if eta_secs and eta_secs < 8640000:
            hv = eta_secs // 3600
            mv = (eta_secs % 3600) // 60
            eta_str = f"{hv}h {mv}m" if hv > 0 else f"{mv}m" if mv > 0 else "<1m"
        else:
            eta_str = None

        meta = meta_by_hash.get(h, {})
        category = (t.get('category') or '').lower()
        media_type = meta.get('media_type') or ('tv' if ('tv' in category or 'sonarr' in category) else 'movie')

        downloads.append({
            'title': meta.get('title') or t.get('name', 'Unknown'),
            'name': t.get('name', ''),
            'hash': h,
            'year': meta.get('year', 0),
            'tmdb_id': meta.get('tmdb_id'),
            'poster_path': meta.get('poster_path'),
            'media_type': media_type,
            'progress': round(progress, 3),
            'size_total': t.get('total_size', 0),
            'size_remaining': t.get('amount_left', 0),
            'speed': t.get('dlspeed', 0) or 0,
            'eta': eta_str,
            'status': 'stalled' if 'stalled' in state.lower() else 'downloading',
            'state': state,
            'tracker': _normalize_tracker_url(t.get('tracker', '')),
            'queue_id': meta.get('queue_id'),
        })

    # 4) File-copy-into-library items (post-download). These have left the qBit
    #    "downloading" set (progress 100%) and are now being copied by the
    #    auto-renamer — surface them with their copy progress so the user sees
    #    the move into the library, not a gap.
    copy_hashes = set()
    for cp_hash, cp in copy_data.items():
        h = cp_hash.lower()
        cp_pct = cp.get('progress', 0)
        if h in seen_hashes or cp_pct >= 100:
            continue
        copy_hashes.add(h)
        meta = meta_by_hash.get(h, {})
        cp_size = cp.get('size', 0) or 0
        downloads.append({
            'title': meta.get('title') or cp.get('torrent_name') or 'Unknown',
            'name': cp.get('torrent_name', ''),
            'hash': h,
            'year': meta.get('year', 0),
            'tmdb_id': meta.get('tmdb_id'),
            'poster_path': meta.get('poster_path'),
            'media_type': meta.get('media_type', 'movie'),
            'progress': round(cp_pct / 100, 3),
            'size_total': cp_size,
            'size_remaining': int(cp_size * (1 - cp_pct / 100)),
            'speed': 0,
            'eta': None,
            'status': 'copying',
            'state': 'copying',
            'tracker': None,
            'queue_id': None,
        })

    # 5) Bridge the gap: a torrent in one of OUR managed categories (Radarr /
    #    app grab-to-library) that JUST finished downloading but whose copy
    #    hasn't started yet (auto-renamer polls every 30s) — show it
    #    "Processing" so the file never disappears between download-complete and
    #    copy-start. Gated on RECENT completion (completion_on within the bridge
    #    window) so the whole seeding library isn't flagged. Stops once it lands
    #    in history (copy done → moves to the completed list) or copy begins.
    _GAP_WINDOW = 600  # seconds — a fresh completion still in the pre-copy gap
    _now = time.time()
    for t in torrents:
        if (t.get('progress', 0) or 0) < 1.0:
            continue
        if t.get('state', '') in _SKIP_STATES:
            continue
        if (t.get('category') or '').lower() not in managed_cats:
            continue
        completed_on = t.get('completion_on', 0) or 0
        if completed_on <= 0 or (_now - completed_on) > _GAP_WINDOW:
            continue
        h = (t.get('hash') or '').lower()
        if h in seen_hashes or h in copy_hashes or h in history_hashes:
            continue
        meta = meta_by_hash.get(h, {})
        downloads.append({
            'title': meta.get('title') or t.get('name', 'Unknown'),
            'name': t.get('name', ''),
            'hash': h,
            'year': meta.get('year', 0),
            'tmdb_id': meta.get('tmdb_id'),
            'poster_path': meta.get('poster_path'),
            'media_type': meta.get('media_type', 'movie'),
            'progress': 1.0,
            'size_total': t.get('total_size', 0),
            'size_remaining': 0,
            'speed': 0,
            'eta': None,
            'status': 'importing',
            'state': 'importing',
            'tracker': _normalize_tracker_url(t.get('tracker', '')),
            'queue_id': meta.get('queue_id'),
        })

    # 5b) Grabs whose qBit save path doesn't map under the downloads folder
    #     (LUMA_DOWNLOADS_ROOT, any path; the Library paths path map): say so
    #     instead of failing silently.
    _mark_not_mapped(downloads, torrents, meta_by_hash, seen_hashes)

    # 6) Poster backfill. The meta sources above only carry artwork while
    #    Radarr's live queue still knows the item — Radarr drops it the moment
    #    the download finishes, so copying/importing rows lose their poster.
    #    Sonarr TV and manual/app grabs come from auto_renamer tracking, which
    #    has no poster at all. Both render "No art" in the Activity feed without
    #    this. Resolve from TMDb here rather than at each meta source: it's
    #    bounded to the handful of rows we actually return, and
    #    _resolve_tmdb_info caches hits AND misses for an hour, so the 3-5s
    #    poll costs nothing after the first resolve.
    def _backfill_poster(d):
        title = (d.get('title') or '').strip()
        year = d.get('year') or ''
        media_type = d.get('media_type') or 'movie'
        # No metadata match — the title IS the raw release name, which TMDb
        # can't search on. Parse a real title/year/type out of it first.
        if not title or title == d.get('name'):
            # media_type already folds in the qBit category hint, and doubles
            # as the category arg so a TV item isn't downgraded to a movie
            # search when the name carries no SxxExx.
            parsed = _parse_torrent_name(d.get('name') or '', media_type)
            title = parsed.get('title') or title
            year = parsed.get('year') or year
            media_type = parsed.get('media_type') or media_type
        if not title:
            return
        try:
            info = _resolve_tmdb_info(title, str(year or ''), media_type)
        except Exception:
            return
        if info.get('poster_path'):
            d['poster_path'] = info['poster_path']
        # Backfill the id too so the row becomes tappable into the detail
        # modal. Title is intentionally left alone — the raw release name is
        # what the user is tracking.
        if not d.get('tmdb_id') and info.get('tmdb_id'):
            d['tmdb_id'] = info['tmdb_id']

    # Resolve in parallel: on a cold cache each miss is a TMDb round-trip, and
    # several concurrent downloads would otherwise stack them into one request.
    _needs_art = [d for d in downloads if not d.get('poster_path')]
    if _needs_art:
        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(6, len(_needs_art))) as ex:
                list(ex.map(_backfill_poster, _needs_art))
        except Exception:
            pass

    downloads.sort(key=lambda d: d['progress'], reverse=True)
    payload = {'downloads': downloads}
    _queue_cache['data'] = payload
    _queue_cache['ts'] = time.time()
    return jsonify(payload)

@app.route('/search')
def search():
    """Search endpoint for movies, TV shows, and people."""
    import concurrent.futures

    raw_query = request.args.get('q', '').strip()
    media_type = request.args.get('type', 'all')  # all, movie, tv, person

    if not raw_query:
        return jsonify({'error': 'No search query provided'}), 400

    # Extract a 4-digit year from the query (e.g. "Wrestlemania 2026" → year=2026)
    _year_match = re.search(r'\b((?:19|20)\d{2})\b', raw_query)
    search_year: Optional[int] = int(_year_match.group(1)) if _year_match else None
    # Strip the year from the search string so TMDb gets a clean title query
    query = re.sub(r'\s*\b(?:19|20)\d{2}\b\s*', ' ', raw_query).strip() if _year_match else raw_query

    results = {
        'movies': [],
        'tv_shows': [],
        'people': [],
        'query': raw_query,
        'timestamp': datetime.now().isoformat()
    }

    # Run TMDb searches in parallel for speed.
    #
    # `multi` supplies the RANKING (it scores movies and TV against each other,
    # which per-type search can't do); the per-type searches supply DEPTH (multi
    # returns 20 mixed results, per-type returns 20 each). Every item carries a
    # `relevance_rank` so the client can render one correctly-ordered list
    # instead of re-sorting and destroying the order.
    futures = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        want_movies = media_type in ['all', 'movie']
        want_tv = media_type in ['all', 'tv']
        if want_movies or want_tv:
            futures['multi'] = executor.submit(tmdb.search_multi, query)
        if want_movies:
            futures['movies'] = executor.submit(tmdb.search_movies, query, search_year)
        if want_tv:
            futures['tv_shows'] = executor.submit(tmdb.search_tv, query, search_year)
        if media_type in ['all', 'person']:
            futures['people'] = executor.submit(tmdb.search_people, query)

        raw = {}
        for key, future in futures.items():
            try:
                raw[key] = future.result(timeout=10)
            except Exception as e:
                logger.error(f"TMDb parallel search error for {key}: {e}")
                raw[key] = []

    results['people'] = raw.get('people', [])

    # Spelling correction fallback: retry only when results are weak
    # Skip correction retry if we're currently rate limited
    corrected_raw = {}
    corrected = None
    if (len(query) > 3 and 
        not fast_search_index._is_tmdb_rate_limited() and 
        _tmdb_needs_spelling_correction(raw, query)):
        try:
            corrected = fast_search_index.find_spelling_correction(query, threshold=0.65)
            if corrected and corrected.lower() != query.lower():
                logger.info(f"search: trying spelling correction '{corrected}' for '{query}'")
                # Retry TMDb searches with corrected query (silent correction - no UI text)
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                    corr_futures = {}
                    if want_movies or want_tv:
                        corr_futures['multi'] = executor.submit(tmdb.search_multi, corrected)
                    if want_movies:
                        corr_futures['movies'] = executor.submit(tmdb.search_movies, corrected, search_year)
                    if want_tv:
                        corr_futures['tv_shows'] = executor.submit(tmdb.search_tv, corrected, search_year)
                    
                    for key, future in corr_futures.items():
                        try:
                            corrected_raw[key] = future.result(timeout=10)
                            # Tag corrected items
                            for item in corrected_raw[key]:
                                item['_corrected'] = True
                        except Exception as e:
                            logger.warning(f"Spelling-corrected search for {key} failed: {e}")
                            corrected_raw[key] = []
        except Exception as e:
            logger.warning(f"Spelling correction failed: {e}")

    # Typo rescue (search_correct): TMDb's literal search returns The Bank Job
    # for 'the nit job', and The Nut Job isn't in the popular-titles
    # dictionary. When neither the direct nor the dictionary-corrected results
    # read like the query, try one-letter word variants and keep the one TMDb
    # answers with a title that reads exactly like it.
    direct_items = raw.get('multi', []) + raw.get('movies', []) + raw.get('tv_shows', [])
    corrected_items = corrected_raw.get('multi', []) + corrected_raw.get('movies', []) + corrected_raw.get('tv_shows', [])
    direct_strong = search_correct.strong(query, raw.get('people', [])) or \
        search_correct.strong(query, raw.get('multi', [])) or \
        search_correct.strong(query, raw.get('movies', [])) or search_correct.strong(query, raw.get('tv_shows', []))
    prefer_corrected = False
    if corrected_items and not direct_strong and search_correct.strong(corrected or '', corrected_items, top=5):
        prefer_corrected = True
    if (not direct_strong and not prefer_corrected and (want_movies or want_tv) and len(query) > 3
            and not fast_search_index._is_tmdb_rate_limited()):
        variants = search_correct.query_variants(query)
        if variants:
            found = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
                vf = {v: executor.submit(tmdb.search_multi, v) for v in variants}
                for v, f in vf.items():
                    try:
                        found[v] = [it for it in (f.result(timeout=10) or []) if isinstance(it, dict)]
                    except Exception as e:
                        logger.warning(f"Typo-variant search failed: {type(e).__name__}")
                        found[v] = []
            hit = search_correct.pick(found)
            if hit:
                corrected, items = hit
                logger.info("search: typo variant '%s' for '%s'", corrected, query)
                for it in items:
                    it['_corrected'] = True
                corrected_raw = {'multi': items}
                prefer_corrected = True

    ranked_movies, ranked_tv = [], []
    seen = {'movie': set(), 'tv': set()}
    _pos = 0

    def _take(mt, item):
        """Assign the next relevance rank, skipping ids already placed."""
        nonlocal _pos
        if not item.get('id') or item['id'] in seen[mt]:
            return
        seen[mt].add(item['id'])
        item['relevance_rank'] = _pos
        _pos += 1
        (ranked_movies if mt == 'movie' else ranked_tv).append(item)

    # Only keep the types the caller asked for — multi returns all of them, and
    # a type=movie query must not come back with TV shows in tv_shows.
    wanted_types = {t for t, ok in (('movie', want_movies), ('tv', want_tv)) if ok}
    
    # Separate direct and corrected results
    multi_direct = [(it['media_type'], it) for it in raw.get('multi', [])
                    if it.get('media_type') in wanted_types and it.get('id') and not it.get('_corrected')]
    multi_corrected = [(it['media_type'], it) for it in corrected_raw.get('multi', [])
                       if it.get('media_type') in wanted_types and it.get('id')]

    # Per-type results interleaved round-robin rather than movies-then-TV
    mv_direct = [it for it in raw.get('movies', []) if not it.get('_corrected')]
    tv_direct = [it for it in raw.get('tv_shows', []) if not it.get('_corrected')]
    mv_corrected = corrected_raw.get('movies', [])
    tv_corrected = corrected_raw.get('tv_shows', [])
    
    per_type_direct = []
    for i in range(max(len(mv_direct), len(tv_direct))):
        if i < len(mv_direct):
            per_type_direct.append(('movie', mv_direct[i]))
        if i < len(tv_direct):
            per_type_direct.append(('tv', tv_direct[i]))
    
    per_type_corrected = []
    for i in range(max(len(mv_corrected), len(tv_corrected))):
        if i < len(mv_corrected):
            per_type_corrected.append(('movie', mv_corrected[i]))
        if i < len(tv_corrected):
            per_type_corrected.append(('tv', tv_corrected[i]))

    # /search/multi takes no year parameter, and when the user typed one TMDb's
    # year-FILTERED per-type search is far more precise than anything we can
    # recover by re-sorting multi. So a year query leads with the filtered results.
    # Rank direct results first, then corrected results after ALL direct results.
    direct_order = (per_type_direct + multi_direct) if search_year else (multi_direct + per_type_direct)
    corrected_order = (per_type_corrected + multi_corrected) if search_year else (multi_corrected + per_type_corrected)
    
    # Direct results first, then corrected ones (deduped by _take), unless the
    # direct results don't read like the query and the corrected ones do.
    for mt, item in (corrected_order + direct_order) if prefer_corrected else (direct_order + corrected_order):
        _take(mt, item)

    results['movies'] = ranked_movies
    results['tv_shows'] = ranked_tv

    # Remove internal _corrected markers before returning
    for item in results['movies']:
        item.pop('_corrected', None)
    for item in results['tv_shows']:
        item.pop('_corrected', None)
    # Lets the UI say TMDb is busy instead of showing nothing (Tester e).
    results['rate_limited'] = bool(fast_search_index._is_tmdb_rate_limited())

    # Log search to history
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'INSERT INTO search_history (query, results_count) VALUES (?, ?)',
            (query, len(results['movies']) + len(results['tv_shows']) + len(results.get('people', [])))
        )
        conn.commit()
    except Exception as e:
        logger.warning(f"Failed to log search history: {e}")
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

    return jsonify(results)

# ---------------------------------------------------------------------------
# AI Natural Language Search
# ---------------------------------------------------------------------------

_natural_search_cache: Dict[str, tuple] = {}  # md5 → (timestamp, response_data)
_NATURAL_SEARCH_TTL = 5 * 60  # 5 minutes
_NATURAL_SEARCH_CACHE_MAX = 200


# ---------------------------------------------------------------------------
# Voice Assistant
# ---------------------------------------------------------------------------


_tmdb_detail_cache: Dict[str, tuple] = {}  # key → (timestamp, data)
_tmdb_detail_cache_lock = threading.Lock()
_TMDB_DETAIL_TTL = 30 * 60  # 30 minutes
_TMDB_DETAIL_CACHE_MAX = 500


# Guards against Plex guids that point to the wrong TMDb entity (e.g. a TV
# show tagged with a movie tmdb_id from a bad agent match). A 404 from TMDb
# for the expected type means the id does not exist there.
_tmdb_type_validation_cache: Dict[str, tuple] = {}  # "{type}:{id}" → (ts, bool)
_tmdb_type_validation_lock = threading.Lock()
_TMDB_TYPE_VALIDATION_TTL = 7 * 24 * 3600  # 7 days
_TMDB_TYPE_VALIDATION_MAX = 5000  # bounded: expired first, then oldest


def _store_tmdb_type_validation(cache_key: str, ts: float, result: bool) -> None:
    """Cache a definitive type check, keeping the cache bounded (lock held by caller)."""
    cache = _tmdb_type_validation_cache
    cache.pop(cache_key, None)
    cache[cache_key] = (ts, result)
    if len(cache) <= _TMDB_TYPE_VALIDATION_MAX:
        return
    for k in [k for k, (t, _) in cache.items() if ts - t >= _TMDB_TYPE_VALIDATION_TTL]:
        del cache[k]
    while len(cache) > _TMDB_TYPE_VALIDATION_MAX:
        del cache[next(iter(cache))]  # insertion order = oldest first


def _cached_tmdb_type(tmdb_id: Optional[int], expected_type: str) -> Optional[bool]:
    """The cached type check for tmdb_id, or None when unknown. Never hits TMDb."""
    if not tmdb_id:
        return None
    with _tmdb_type_validation_lock:
        cached = _tmdb_type_validation_cache.get(f"{expected_type}:{tmdb_id}")
    if cached and time.time() - cached[0] < _TMDB_TYPE_VALIDATION_TTL:
        return cached[1]
    return None


def _validate_tmdb_id_type(tmdb_id: Optional[int], expected_type: str) -> Optional[bool]:
    """Check that tmdb_id resolves to expected_type ('movie'|'tv') on TMDb.

    Returns True/False when we got a definitive answer, None when we can't
    tell (missing API key, transient network error) — callers should treat
    None as "trust what we have" to avoid punishing users for TMDb outages.
    """
    if not tmdb_id or expected_type not in ('movie', 'tv'):
        return None
    tmdb_api_key = settings.get('apis.tmdb.api_key', '') or Config.TMDB_API_KEY
    if not tmdb_api_key:
        return None

    cache_key = f"{expected_type}:{tmdb_id}"
    now = time.time()
    with _tmdb_type_validation_lock:
        cached = _tmdb_type_validation_cache.get(cache_key)
        if cached:
            ts, ok = cached
            if now - ts < _TMDB_TYPE_VALIDATION_TTL:
                return ok

    try:
        resp = requests.get(
            f'https://api.themoviedb.org/3/{expected_type}/{tmdb_id}',
            params={'api_key': tmdb_api_key},
            timeout=6,
        )
        if resp.status_code == 404:
            result = False
        elif resp.ok:
            result = True
        else:
            return None
    except Exception as exc:
        logger.warning('TMDb type validation %s/%s failed: %s',
                       expected_type, tmdb_id, exc)
        return None

    with _tmdb_type_validation_lock:
        _store_tmdb_type_validation(cache_key, now, result)
    return result


def _evict_tmdb_detail_cache():
    """Purge expired entries; if still over cap, drop oldest by insertion time."""
    now = time.time()
    with _tmdb_detail_cache_lock:
        # Remove expired
        expired_keys = [k for k, (ts, _) in _tmdb_detail_cache.items()
                        if now - ts >= _TMDB_DETAIL_TTL]
        for k in expired_keys:
            del _tmdb_detail_cache[k]
        # If still over cap, evict oldest
        if len(_tmdb_detail_cache) > _TMDB_DETAIL_CACHE_MAX:
            sorted_keys = sorted(_tmdb_detail_cache, key=lambda k: _tmdb_detail_cache[k][0])
            for k in sorted_keys[:len(_tmdb_detail_cache) - _TMDB_DETAIL_CACHE_MAX]:
                del _tmdb_detail_cache[k]

def _plex_img(path):
    return f'/api/img/plex?url={urllib.parse.quote(path, safe="/")}' if path else None


def _plex_details(kind: str, tmdb_id: int) -> Optional[Dict]:
    """TMDb-shaped details for an owned title, built only from Plex.

    Used when no TMDB key is set (or TMDb fails) so owned movies and shows
    still open with full artwork, cast and seasons.
    """
    try:
        index = plex_service.build_ownership_index() or {}
    except Exception as e:
        logger.debug(f"Plex details: ownership index unavailable: {e}")
        return None
    entry = (index.get('movies_by_tmdb' if kind == 'movie' else 'tv_by_tmdb') or {}).get(int(tmdb_id))
    rk = (entry or {}).get('rating_key')
    if not rk:
        return None
    meta = plex_service.get_metadata(int(rk))
    if not meta:
        return None
    date = meta.get('originallyAvailableAt') or (f"{meta['year']}" if meta.get('year') else '')
    rating = meta.get('audienceRating') or meta.get('rating')
    out: Dict[str, Any] = {
        'id': int(tmdb_id),
        'overview': meta.get('summary', ''),
        'tagline': meta.get('tagline', ''),
        'poster_path': _plex_img(meta.get('thumbPath')),
        'backdrop_path': _plex_img(meta.get('artPath')),
        'genres': [{'id': 0, 'name': g} for g in meta.get('genres') or []],
        'vote_average': rating or 0,
        'vote_count': 0,
        'imdb_id': meta.get('imdb_id'),
        'credits': {
            'cast': [{'id': c.get('actor_id') or 0, 'name': c.get('tag', ''), 'character': c.get('role', ''),
                      'profile_path': _plex_img(c.get('thumb')) if (c.get('thumb') or '').startswith('/') else c.get('thumb')}
                     for c in (meta.get('cast') or [])[:30]],
            'crew': [{'id': 0, 'name': d.get('name', ''), 'job': 'Director', 'department': 'Directing'}
                     for d in meta.get('directors') or []],
        },
        'videos': {'results': []},
        'production_companies': [{'id': 0, 'name': meta['studio']}] if meta.get('studio') else [],
        'plex_rating_key': int(rk),
        '_source': 'plex',
    }
    if kind == 'movie':
        out.update(title=meta.get('title', ''), release_date=date,
                   runtime=round((meta.get('duration_ms') or 0) / 60000) or None,
                   release_dates={'results': [{'iso_3166_1': 'US', 'release_dates': [
                       {'certification': meta.get('content_rating', ''), 'type': 3}]}]})
    else:
        seasons = []
        try:
            for se in plex_service.get_show_children(int(rk)):
                seasons.append({'season_number': se.get('index'), 'name': se.get('title', ''),
                                'episode_count': se.get('leafCount', 0),
                                'poster_path': _plex_img(se.get('thumbPath')), 'id': se.get('ratingKey')})
        except Exception:
            pass
        out.update(name=meta.get('title', ''), first_air_date=date,
                   number_of_seasons=len([x for x in seasons if x.get('season_number')]),
                   number_of_episodes=meta.get('leafCount') or sum(x.get('episode_count') or 0 for x in seasons),
                   seasons=seasons, episode_run_time=[],
                   external_ids={'tvdb_id': meta.get('tvdb_id'), 'imdb_id': meta.get('imdb_id')},
                   content_ratings={'results': [{'iso_3166_1': 'US', 'rating': meta.get('content_rating', '')}]})
    return out


from app.home_rails import _ART_PATH as _PLEX_ART_PATH_RE  # noqa: E402


def _with_plex_owned(details, kind: str, tmdb_id: int):
    """A TMDb detail answer plus, for a title in the Plex library, its Plex key and art path (plex_rating_key,
    plex_art_path: the proxy's art pattern only, never a token): the popup opened by a TMDb id shows it as owned,
    on its Plex art, from this answer (no ownership round trip). The cached TMDb answer is never modified."""
    if not isinstance(details, dict):
        return details
    try:
        hit = fast_search_index.find_by_tmdb(tmdb_id, kind)
    except Exception:  # noqa: BLE001 - a hint; the popup's own checks still run
        hit = None
    if not hit:
        return details
    from app.home_rails import _ART_PATH
    rk = int(hit['rating_key'])
    art = hit.get('art') or ''
    return {**details, 'plex_rating_key': rk,
            'plex_art_path': art if _ART_PATH.fullmatch(art) else f'/library/metadata/{rk}/art'}


@app.route('/api/movie/<int:tmdb_id>')
def movie_details(tmdb_id):
    """Get detailed information about a specific movie (cached 30m)."""
    cache_key = f"movie:{tmdb_id}"
    _evict_tmdb_detail_cache()
    with _tmdb_detail_cache_lock:
        cached = _tmdb_detail_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _TMDB_DETAIL_TTL:
            return jsonify(_with_plex_owned(data, 'movie', tmdb_id))

    details = tmdb.get_movie_details(tmdb_id) or _plex_details('movie', tmdb_id)
    if not details:
        if not tmdb.api_key:
            return jsonify({'error': 'TMDb not configured', 'needs_setup': 'tmdb'}), 404
        return jsonify({'error': 'Movie not found'}), 404

    with _tmdb_detail_cache_lock:
        _tmdb_detail_cache[cache_key] = (time.time(), details)
    return jsonify(_with_plex_owned(details, 'movie', tmdb_id))

@app.route('/api/movie/<int:tmdb_id>/similar')
def movie_similar(tmdb_id):
    """Similar movies split for the detail modal (cached 30m).

    Preferred UX:
      - owned  = Plex Related Movies hub (exact same list as the Plex app)
      - unowned = Trakt /movies/{id}/related, minus anything already owned
    TMDb recommendations+similar is only a fallback when Trakt fails/empty.

    Optional query params:
      rating_key — Plex ratingKey when the source title is in the library
      imdb_id    — preferred Trakt identifier (tt…)
      limit      — max items per section (default 24)
    """
    limit = request.args.get('limit', 24, type=int) or 24
    limit = max(1, min(limit, 40))
    rating_key_arg = request.args.get('rating_key', type=int)
    imdb_id_arg = (request.args.get('imdb_id') or '').strip() or None

    cache_key = (
        f"movie_similar_v2:{tmdb_id}:{rating_key_arg or 0}:"
        f"{imdb_id_arg or ''}:{limit}"
    )
    _evict_tmdb_detail_cache()
    with _tmdb_detail_cache_lock:
        cached = _tmdb_detail_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _TMDB_DETAIL_TTL:
            return jsonify(data)

    # --- resolve Plex ratingKey for owned Related Movies -----------------
    rating_key = rating_key_arg
    if not rating_key:
        # Ownership index first-wins can land on a 4K/secondary copy whose
        # Related Movies hub is junk. Prefer the primary "Movies" library
        # copy when the caller did not pass an explicit ratingKey.
        try:
            index_early = plex_service.build_ownership_index()
            by_tmdb = index_early.get('movies_by_tmdb') or {}
            entry = by_tmdb.get(int(tmdb_id))
            candidates = []
            if entry:
                title_key = (entry.get('title') or '').lower()
                candidates = list(
                    (index_early.get('movies_by_title') or {}).get(title_key) or []
                )
                if not candidates:
                    candidates = [entry]

            def _rk_score(c):
                name = (c.get('library_name') or '').lower()
                score = 0
                if name == 'movies':
                    score += 100
                if '4k' in name:
                    score -= 50
                if c.get('rating'):
                    score += 5
                return score

            candidates = [c for c in candidates if c.get('rating_key')]
            candidates.sort(key=_rk_score, reverse=True)
            if candidates:
                rating_key = int(candidates[0]['rating_key'])
        except Exception as e:
            logger.warning(
                'similar: ownership index resolve failed for tmdb=%s: %s', tmdb_id, e
            )
        if not rating_key:
            try:
                rating_key = _resolve_rating_key_by_guid('tmdb', str(tmdb_id))
            except Exception as e:
                logger.warning('similar: guid resolve failed for tmdb=%s: %s', tmdb_id, e)
                rating_key = None

    # --- owned: Plex Related Movies hub ----------------------------------
    owned_raw = []
    if rating_key:
        try:
            owned_raw = plex_service.get_related_movies(int(rating_key)) or []
        except Exception as e:
            logger.warning('similar: plex related failed rk=%s: %s', rating_key, e)
            owned_raw = []

    owned = []
    owned_tmdb_ids = {int(tmdb_id)}
    for item in owned_raw:
        tid = item.get('tmdb_id')
        if tid:
            try:
                owned_tmdb_ids.add(int(tid))
            except (TypeError, ValueError):
                pass
        rk = item.get('ratingKey') or item.get('rating_key')
        thumb = item.get('thumbPath')
        # Prefer Plex proxy poster so tiles render without a TMDb round-trip;
        # posterUrl() on the frontend passes /api/ paths through unchanged.
        poster_path = f'/api/img/plex?url={thumb}' if thumb else (
            f'/api/img/plex?url=/library/metadata/{rk}/thumb&r=2' if rk else None
        )
        art = item.get('artPath')
        backdrop_path = f'/api/img/plex?url={art}' if art else None
        owned.append({
            'tmdb_id': tid,
            'title': item.get('title') or '',
            'year': item.get('year'),
            'poster_path': poster_path,
            'backdrop_path': backdrop_path,
            'overview': item.get('summary') or '',
            'vote_average': item.get('rating'),
            'rating': item.get('rating'),
            'imdb_id': item.get('imdb_id'),
            'rating_key': rk,
            'owned': True,
            'media_type': 'movie',
            'source': 'plex',
        })

    # Also treat anything in the library ownership index as "owned" so Trakt
    # recommendations already on disk never land in the unowned rail.
    try:
        index = plex_service.build_ownership_index()
        lib_by_tmdb = index.get('movies_by_tmdb') or {}
        for tid in list(lib_by_tmdb.keys()):
            try:
                owned_tmdb_ids.add(int(tid))
            except (TypeError, ValueError):
                pass
    except Exception as e:
        logger.warning('similar: ownership index unavailable: %s', e)
        lib_by_tmdb = {}

    # --- resolve imdb id for Trakt ---------------------------------------
    imdb_id = imdb_id_arg
    if not imdb_id and rating_key:
        try:
            meta = plex_service.get_metadata(int(rating_key)) or {}
            imdb_id = meta.get('imdb_id') or None
        except Exception:
            pass
    if not imdb_id:
        try:
            details = tmdb.get_movie_details(int(tmdb_id)) or {}
            imdb_id = details.get('imdb_id') or None
            if not imdb_id:
                ext = details.get('external_ids') or {}
                if isinstance(ext, dict):
                    imdb_id = ext.get('imdb_id') or None
        except Exception as e:
            logger.warning('similar: tmdb details for imdb failed: %s', e)

    # --- unowned: Trakt related, TMDb fallback ---------------------------
    unowned = []
    unowned_source = None
    trakt_movies = _fetch_trakt_movie_related(imdb_id=imdb_id, tmdb_id=tmdb_id, limit=max(limit * 3, 40))
    if trakt_movies:
        unowned_source = 'trakt'
        unowned = _format_trakt_related_movies(
            trakt_movies, owned_tmdb_ids=owned_tmdb_ids, lib_by_tmdb=lib_by_tmdb, limit=limit,
        )
    if not unowned:
        unowned_source = 'tmdb'
        unowned = _format_tmdb_similar_as_unowned(
            tmdb_id, owned_tmdb_ids=owned_tmdb_ids, lib_by_tmdb=lib_by_tmdb, limit=limit,
        )

    # IMDb display scores for both rails
    enrich_imdb_ratings(owned, settings=settings, max_items=40,
                        replace_rating=True, rating_field='vote_average')
    for m in owned:
        m['rating'] = m.get('vote_average')
    enrich_imdb_ratings(unowned, settings=settings, max_items=40,
                        replace_rating=True, rating_field='vote_average')
    for m in unowned:
        m['rating'] = m.get('vote_average')

    payload = {
        'owned': owned[:limit],
        'unowned': unowned[:limit],
        'movies': (owned + unowned)[:limit],  # back-compat flat list
        'total_owned': len(owned),
        'total_unowned': len(unowned),
        'total': len(owned) + len(unowned),
        'sources': {
            'owned': 'plex' if owned else None,
            'unowned': unowned_source,
        },
        'rating_key': rating_key,
        'imdb_id': imdb_id,
    }
    with _tmdb_detail_cache_lock:
        _tmdb_detail_cache[cache_key] = (time.time(), payload)
    return jsonify(payload)


def _fetch_trakt_movie_related(imdb_id=None, tmdb_id=None, limit: int = 24):
    """Fetch Trakt related movies. Prefer imdb id; resolve via tmdb search else.

    Bare numeric ids are Trakt ids (wrong for TMDb 603 → French comedies), and
    ``tmdb:N`` / ``tmdb-N`` returned empty in practice, so we never pass a bare
    TMDb id straight to /related.
    """
    enabled = settings.get('apis.trakt.enabled', False)
    client_id = settings.get('apis.trakt.client_id', '')
    if not enabled or not client_id:
        return []

    ident = None
    if imdb_id:
        ident = imdb_id if str(imdb_id).startswith('tt') else f'tt{imdb_id}'
    elif tmdb_id:
        cache_key = f'trakt_resolve_tmdb:{tmdb_id}'
        cached = _trakt_cache.get(cache_key)
        if cached and time.time() - cached[0] < _TRAKT_CACHE_TTL:
            ident = cached[1]
        else:
            try:
                resp = _trakt_http.get(
                    f'https://api.trakt.tv/search/tmdb/{int(tmdb_id)}', client_id,
                    params={'type': 'movie'},
                    timeout=10,
                )
                if resp.status_code == 200:
                    results = resp.json() or []
                    if results:
                        ids = (results[0].get('movie') or {}).get('ids') or {}
                        ident = ids.get('imdb') or (
                            str(ids['trakt']) if ids.get('trakt') else None
                        )
                _set_trakt_cache(cache_key, ident)
            except Exception as e:
                logger.warning('similar: trakt tmdb search failed: %s', e)
                ident = None

    if not ident:
        return []

    cache_key = f'trakt_movie_related:{ident}:{limit}'
    cached = _trakt_cache.get(cache_key)
    if cached and time.time() - cached[0] < _TRAKT_CACHE_TTL:
        return cached[1]

    try:
        resp = _trakt_http.get(
            f'https://api.trakt.tv/movies/{ident}/related', client_id,
            params={'limit': limit, 'extended': 'full'},
            timeout=10,
        )
        if resp.status_code == 429:
            logger.warning('similar: trakt related rate-limited')
            return []
        resp.raise_for_status()
        data = resp.json() or []
        _set_trakt_cache(cache_key, data)
        return data
    except Exception as e:
        logger.warning('similar: trakt related failed for %s: %s', ident, e)
        return []


def _resolve_trakt_movie_images(tmdb_ids):
    """Map tmdb_id → (poster_path, backdrop_path) using the shared trakt image cache."""
    tmdb_api_key = settings.get('apis.tmdb.api_key', '')
    img_map = {}
    ids_to_fetch = []
    for tid in tmdb_ids:
        if not tid:
            continue
        tmdb_cache_key = f'trakt_tmdb_movie_img:{tid}'
        img_cached = _trakt_cache.get(tmdb_cache_key)
        if img_cached and time.time() - img_cached[0] < _TRAKT_CACHE_TTL:
            img_map[tid] = (
                img_cached[1].get('poster_path'),
                img_cached[1].get('backdrop_path'),
            )
        else:
            ids_to_fetch.append(tid)

    def _one(tid):
        if not tid or not tmdb_api_key:
            return tid, None, None
        try:
            tmdb_resp = requests.get(
                f'https://api.themoviedb.org/3/movie/{tid}',
                params={'api_key': tmdb_api_key},
                timeout=5,
            )
            if tmdb_resp.status_code == 200:
                tmdb_data = tmdb_resp.json()
                poster = tmdb_data.get('poster_path')
                backdrop = tmdb_data.get('backdrop_path')
                _set_trakt_cache(
                    f'trakt_tmdb_movie_img:{tid}',
                    {'poster_path': poster, 'backdrop_path': backdrop},
                )
                return tid, poster, backdrop
        except Exception:
            pass
        return tid, None, None

    if ids_to_fetch:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for tid, poster, backdrop in pool.map(_one, ids_to_fetch):
                if tid:
                    img_map[tid] = (poster, backdrop)
    return img_map


def _format_trakt_related_movies(raw_movies, owned_tmdb_ids, lib_by_tmdb, limit: int):
    """Shape Trakt related rows for the modal; drop owned / no-poster titles."""
    tmdb_ids = []
    for movie in raw_movies:
        ids = movie.get('ids') or {}
        tid = ids.get('tmdb')
        if tid:
            tmdb_ids.append(tid)
    img_map = _resolve_trakt_movie_images(tmdb_ids)

    out = []
    seen = set(owned_tmdb_ids)
    for movie in raw_movies:
        ids = movie.get('ids') or {}
        tid = ids.get('tmdb')
        if not tid:
            continue
        try:
            tid_i = int(tid)
        except (TypeError, ValueError):
            continue
        if tid_i in seen:
            continue
        # Double-check library membership (index may lag Guid parse)
        if tid_i in (lib_by_tmdb or {}):
            continue
        poster_path, backdrop_path = img_map.get(tid_i, (None, None))
        if not poster_path:
            continue
        seen.add(tid_i)
        out.append({
            'tmdb_id': tid_i,
            'title': movie.get('title') or '',
            'year': movie.get('year'),
            'poster_path': poster_path,
            'backdrop_path': backdrop_path,
            'overview': movie.get('overview') or '',
            'vote_average': movie.get('rating'),
            'rating': movie.get('rating'),
            'imdb_id': ids.get('imdb'),
            'trakt_id': ids.get('trakt'),
            'rating_key': None,
            'owned': False,
            'media_type': 'movie',
            'source': 'trakt',
        })
        if len(out) >= limit:
            break
    return out


def _format_tmdb_similar_as_unowned(tmdb_id, owned_tmdb_ids, lib_by_tmdb, limit: int):
    """TMDb recommendations+similar fallback shaped like the unowned rail."""
    results = tmdb.get_movie_similar(tmdb_id) or []
    out = []
    seen = set(owned_tmdb_ids)
    for r in results:
        rid = r.get('id')
        if not rid or not r.get('poster_path'):
            continue
        try:
            rid_i = int(rid)
        except (TypeError, ValueError):
            continue
        if rid_i in seen or rid_i in (lib_by_tmdb or {}):
            continue
        seen.add(rid_i)
        release = r.get('release_date') or ''
        out.append({
            'tmdb_id': rid_i,
            'title': r.get('title') or r.get('original_title') or '',
            'year': int(release[:4]) if release[:4].isdigit() else None,
            'poster_path': r.get('poster_path'),
            'backdrop_path': r.get('backdrop_path'),
            'overview': r.get('overview') or '',
            'vote_average': r.get('vote_average'),
            'rating': r.get('vote_average'),
            'vote_count': r.get('vote_count') or 0,
            'popularity': r.get('popularity') or 0.0,
            'rating_key': None,
            'owned': False,
            'media_type': 'movie',
            'source': 'tmdb',
        })
        if len(out) >= limit:
            break
    out.sort(key=lambda m: (m.get('popularity') or 0, m.get('vote_count') or 0), reverse=True)
    return out[:limit]


@app.route('/api/tv/<int:tmdb_id>')
def tv_details(tmdb_id):
    """Get detailed information about a specific TV show from TMDb (cached 30m)."""
    cache_key = f"tv:{tmdb_id}"
    _evict_tmdb_detail_cache()
    with _tmdb_detail_cache_lock:
        cached = _tmdb_detail_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _TMDB_DETAIL_TTL:
            # Seasons light warm can populate this cache without credits — refetch
            # so Cast & Crew always gets TMDb tv credits when available.
            if isinstance(data, dict) and data.get("credits") is not None:
                return jsonify(_with_plex_owned(data, 'show', tmdb_id))

    details = tmdb.get_tv_details(tmdb_id) or _plex_details('tv', tmdb_id)
    if not details:
        if not tmdb.api_key:
            return jsonify({'error': 'TMDb not configured', 'needs_setup': 'tmdb'}), 404
        return jsonify({'error': 'TV show not found'}), 404

    with _tmdb_detail_cache_lock:
        _tmdb_detail_cache[cache_key] = (time.time(), details)
    return jsonify(_with_plex_owned(details, 'show', tmdb_id))

@app.route('/api/plex/tv/<int:rating_key>/seasons')
def plex_tv_seasons(rating_key):
    """Get season children for a TV show from Plex."""
    try:
        seasons = plex_service.get_show_children(rating_key)
        return jsonify({'seasons': seasons})
    except Exception as e:
        logger.error(f"Error fetching Plex TV seasons for {rating_key}: {e}")
        return jsonify({'error': _public_error(e), 'seasons': []}), 500


@app.route('/api/plex/tv/<int:rating_key>')
def plex_tv_metadata(rating_key):
    """Get TV show metadata from Plex by rating key (includes guids for tmdb_id lookup).

    If the Plex agent doesn't embed a TMDb ID we attempt to resolve one via:
    1. TMDb Find API using the embedded TVDb ID
    2. TMDb search by title + year as a last resort
    """
    try:
        data = plex_service.get_metadata(rating_key)
        if not data:
            if plex_service.item_is_gone(rating_key):
                fast_search_index.drop_rating_key(rating_key)   # removed from Plex: stop offering it in search
            return jsonify({'error': 'Show not found'}), 404

        # Discard a Plex-supplied tmdb_id that points to the wrong media type
        # (e.g. a bad agent match where a show's guid resolves to a movie id).
        # Clearing it lets the fallback strategies below re-resolve correctly.
        plex_tmdb_id = data.get('tmdb_id')
        if plex_tmdb_id and _validate_tmdb_id_type(plex_tmdb_id, 'tv') is False:
            logger.warning(
                'Plex show ratingKey=%s has tmdb_id=%s that is not a TV show on TMDb — discarding',
                rating_key, plex_tmdb_id,
            )
            data['tmdb_id'] = None

        # Resolve missing tmdb_id for older Plex agents
        if not data.get('tmdb_id'):
            tmdb_api_key = settings.get('apis.tmdb.api_key', '') or Config.TMDB_API_KEY
            resolved = False

            # Strategy 1: TMDb Find by tvdb_id
            tvdb_id = data.get('tvdb_id')
            if tvdb_id and tmdb_api_key:
                try:
                    resp = requests.get(
                        f'https://api.themoviedb.org/3/find/{tvdb_id}',
                        params={'api_key': tmdb_api_key, 'external_source': 'tvdb_id'},
                        timeout=8,
                    )
                    if resp.ok:
                        find_data = resp.json()
                        tv_results = find_data.get('tv_results', [])
                        if tv_results:
                            data['tmdb_id'] = tv_results[0]['id']
                            resolved = True
                            logger.info('Resolved tmdb_id=%s for tvdb_id=%s via TMDb Find', data['tmdb_id'], tvdb_id)
                except Exception as exc:
                    logger.warning('TMDb Find by tvdb_id=%s failed: %s', tvdb_id, exc)

            # Strategy 2: TMDb search by title + year
            if not resolved and tmdb_api_key and data.get('title'):
                try:
                    params = {'api_key': tmdb_api_key, 'query': data['title']}
                    if data.get('year'):
                        params['first_air_date_year'] = data['year']
                    resp = requests.get(
                        'https://api.themoviedb.org/3/search/tv',
                        params=params,
                        timeout=8,
                    )
                    if resp.ok:
                        results = resp.json().get('results', [])
                        if results:
                            data['tmdb_id'] = results[0]['id']
                            logger.info('Resolved tmdb_id=%s for "%s" via TMDb search', data['tmdb_id'], data['title'])
                except Exception as exc:
                    logger.warning('TMDb search for "%s" failed: %s', data.get('title'), exc)

        return jsonify(data)
    except Exception as e:
        logger.error(f"Error fetching Plex TV metadata for {rating_key}: {e}")
        return jsonify({'error': _public_error(e)}), 500


# ---------------------------------------------------------------------------
# Plex episode metadata cache — short TTL because watch state can change
# ---------------------------------------------------------------------------
_plex_episode_cache: Dict[str, tuple] = {}   # key → (timestamp, data)
_PLEX_EPISODE_CACHE_TTL = 5 * 60             # 5 minutes
_PLEX_EPISODE_CACHE_MAX = 200                # max entries


@app.route('/api/plex/episode/<int:rating_key>')
def plex_episode_metadata(rating_key):
    """Get episode metadata from Plex by rating key.

    Returns episode details including title, summary, duration, ratings,
    watch state, season/episode numbers, and parent show information.
    All image URLs use the proxy format (no token exposure).
    Cached in-memory for 5 minutes (watch state can change).
    """
    cache_key = f"plex_ep:{rating_key}"

    # Check cache
    cached = _plex_episode_cache.get(cache_key)
    if cached:
        ts, cached_data = cached
        if time.time() - ts < _PLEX_EPISODE_CACHE_TTL:
            return jsonify(cached_data)
        del _plex_episode_cache[cache_key]

    try:
        data = plex_service.get_metadata(rating_key)
        if not data:
            return jsonify({'error': 'Episode not found'}), 404

        # Verify this is actually an episode
        if data.get('type') != 'episode':
            return jsonify({'error': 'Item is not an episode', 'type': data.get('type')}), 400

        response = {
            'title': data.get('title', ''),
            'summary': data.get('summary', ''),
            'duration': data.get('duration', 0),
            'rating': data.get('rating'),
            'audience_rating': data.get('audienceRating'),
            'content_rating': data.get('contentRating', ''),
            'originally_available_at': data.get('originallyAvailableAt'),
            'view_count': data.get('viewCount', 0),
            'view_offset': data.get('viewOffset', 0),
            'thumb_path': data.get('thumbPath'),
            'art_path': data.get('artPath'),
            'show_thumb_path': data.get('showThumbPath'),
            'season_number': data.get('season_number'),
            'episode_number': data.get('episode_number'),
            'show_title': data.get('show_title', ''),
            'show_rating_key': data.get('show_rating_key'),
            'rating_key': data.get('ratingKey'),
        }

        # Cache with max-size eviction
        _plex_episode_cache[cache_key] = (time.time(), response)
        if len(_plex_episode_cache) > _PLEX_EPISODE_CACHE_MAX:
            # Evict oldest entry
            oldest_key = min(_plex_episode_cache, key=lambda k: _plex_episode_cache[k][0])
            del _plex_episode_cache[oldest_key]

        return jsonify(response)

    except Exception as e:
        logger.error(f"Error fetching Plex episode metadata for {rating_key}: {e}")
        return jsonify({'error': _public_error(e)}), 500


# ---------------------------------------------------------------------------
# Trakt trending shows — cached proxy (keeps client_id server-side)
# ---------------------------------------------------------------------------
_trakt_cache: Dict[str, tuple] = {}   # key → (timestamp, data)
_TRAKT_CACHE_TTL = 15 * 60            # 15 minutes
_TRAKT_CACHE_MAX = 1000               # cap total entries (per-tmdb image keys never expire otherwise)


from app import trakt_http as _trakt_http  # noqa: E402  Trakt's headers (User-Agent) and failure logging


def _prefetch_imdb_ratings(raw_items, item_key: str):
    """v263: start the OMDb (IMDb rating) lookups for a Trakt list now, beside the TMDb poster lookups, rather
    than after them. Same enrich_imdb_ratings call (its own 8 workers and its cache) on the Trakt ids/title/year;
    the rail's later enrich_imdb_ratings then answers from that cache. Returns a future to wait on."""
    rows = []
    for entry in raw_items or []:
        obj = (entry or {}).get(item_key) or {}
        ids = obj.get('ids') or {}
        rows.append({'imdb_id': ids.get('imdb'), 'title': obj.get('title', ''), 'year': obj.get('year')})
    ex = ThreadPoolExecutor(max_workers=1)
    try:
        return ex.submit(enrich_imdb_ratings, rows, settings=settings, max_items=40, replace_rating=True)
    finally:
        ex.shutdown(wait=False)


def _await_prefetch(fut) -> None:
    try:
        fut.result()
    except Exception as e:                       # noqa: BLE001 - the rail's own enrich call still runs
        logger.debug('IMDb prefetch failed: %s', type(e).__name__)


def _set_trakt_cache(key: str, value) -> None:
    _trakt_cache[key] = (time.time(), value)
    if len(_trakt_cache) > _TRAKT_CACHE_MAX:
        oldest = min(_trakt_cache.items(), key=lambda kv: kv[1][0])[0]
        del _trakt_cache[oldest]


def trakt_trending_shows():
    """Proxy Trakt trending TV shows with in-memory caching + rate-limit handling."""
    # Gate on enabled + client_id
    enabled = settings.get('apis.trakt.enabled', False)
    client_id = settings.get('apis.trakt.client_id', '')
    if not enabled or not client_id:
        return jsonify({'shows': [], 'enabled': False})

    limit = request.args.get('limit', '20')
    page = request.args.get('page', '1')
    cache_key = f"trakt_trending_shows:{page}:{limit}"

    # Check cache
    cached = _trakt_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _TRAKT_CACHE_TTL:
            return jsonify(data)
        _trakt_cache.pop(cache_key, None)

    try:
        resp = _trakt_http.get(
            'https://api.trakt.tv/shows/trending', client_id,
            params={'page': page, 'limit': limit, 'extended': 'full'},
            timeout=10,
        )

        # Handle rate limiting (429)
        if resp.status_code == 429:
            retry_after = resp.headers.get('Retry-After', '30')
            logger.warning(f"Trakt 429 rate-limited, retry after {retry_after}s")
            return jsonify({
                'shows': [],
                'enabled': True,
                'error': f'Trakt rate limited — retry in {retry_after}s',
            }), 429

        resp.raise_for_status()
        raw_items = resp.json()  # list of {watchers, show: {...}}

        # Normalize to our rail shape, including tmdb_id for poster resolution
        tmdb_api_key = settings.get('apis.tmdb.api_key', '')

        # Resolve TMDb images in parallel (was serial — 20 sequential HTTP calls)
        def _resolve_show_images(tmdb_id):
            if not tmdb_id or not tmdb_api_key:
                return tmdb_id, None, None
            tmdb_cache_key = f"trakt_tmdb_img:{tmdb_id}"
            img_cached = _trakt_cache.get(tmdb_cache_key)
            if img_cached and time.time() - img_cached[0] < _TRAKT_CACHE_TTL:
                return tmdb_id, img_cached[1].get('poster_path'), img_cached[1].get('backdrop_path')
            try:
                tmdb_resp = requests.get(
                    f'https://api.themoviedb.org/3/tv/{tmdb_id}',
                    params={'api_key': tmdb_api_key},
                    timeout=5,
                )
                if tmdb_resp.status_code == 200:
                    tmdb_data = tmdb_resp.json()
                    poster = tmdb_data.get('poster_path')
                    backdrop = tmdb_data.get('backdrop_path')
                    _set_trakt_cache(tmdb_cache_key, {'poster_path': poster, 'backdrop_path': backdrop})
                    return tmdb_id, poster, backdrop
            except Exception:
                pass
            return tmdb_id, None, None

        _omdb = _prefetch_imdb_ratings(raw_items, 'show')     # v263: OMDb beside TMDb, not after
        # Collect IDs that need fetching, skip cache hits
        img_map = {}  # tmdb_id → (poster, backdrop)
        ids_to_fetch = []
        for entry in raw_items:
            tmdb_id = entry.get('show', {}).get('ids', {}).get('tmdb')
            if not tmdb_id or not tmdb_api_key:
                continue
            tmdb_cache_key = f"trakt_tmdb_img:{tmdb_id}"
            img_cached = _trakt_cache.get(tmdb_cache_key)
            if img_cached and time.time() - img_cached[0] < _TRAKT_CACHE_TTL:
                img_map[tmdb_id] = (img_cached[1].get('poster_path'), img_cached[1].get('backdrop_path'))
            else:
                ids_to_fetch.append(tmdb_id)

        if ids_to_fetch:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for tid, poster, backdrop in pool.map(_resolve_show_images, ids_to_fetch):
                    if tid:
                        img_map[tid] = (poster, backdrop)

        shows = []
        for entry in raw_items:
            show = entry.get('show', {})
            ids = show.get('ids', {})
            tmdb_id = ids.get('tmdb')
            poster_path, backdrop_path = img_map.get(tmdb_id, (None, None))

            shows.append({
                'title': show.get('title', ''),
                'year': show.get('year'),
                'overview': show.get('overview', ''),
                'trakt_id': ids.get('trakt'),
                'tmdb_id': tmdb_id,
                'imdb_id': ids.get('imdb'),
                'tvdb_id': ids.get('tvdb'),
                'poster_path': poster_path,
                'backdrop_path': backdrop_path,
                'watchers': entry.get('watchers', 0),
                'rating': show.get('rating'),
                'media_type': 'tv',
            })

        _await_prefetch(_omdb)
        enrich_imdb_ratings(shows, settings=settings, max_items=40, replace_rating=True)

        payload = {'shows': shows, 'enabled': True, 'total': len(shows)}
        _set_trakt_cache(cache_key, payload)
        return jsonify(payload)

    except requests.exceptions.Timeout:
        logger.error("Trakt API timed out (10s)")
        return jsonify({'shows': [], 'enabled': True, 'error': 'Trakt API timed out'}), 504
    except requests.exceptions.ConnectionError:
        logger.error("Could not connect to Trakt API")
        return jsonify({'shows': [], 'enabled': True, 'error': 'Could not connect to Trakt'}), 502
    except Exception as e:
        logger.error(f"Trakt trending error: {e}")
        return jsonify({'shows': [], 'enabled': True, 'error': _public_error(e)}), 500


# v254: What you're missing's routes live in app/automation/wym_routes.py (registered below).


def trakt_trending_movies():
    """Proxy Trakt trending movies with in-memory caching + rate-limit handling."""
    enabled = settings.get('apis.trakt.enabled', False)
    client_id = settings.get('apis.trakt.client_id', '')
    if not enabled or not client_id:
        return jsonify({'movies': [], 'enabled': False})

    limit = request.args.get('limit', '20')
    page = request.args.get('page', '1')
    cache_key = f"trakt_trending_movies:{page}:{limit}"

    cached = _trakt_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _TRAKT_CACHE_TTL:
            return jsonify(data)
        _trakt_cache.pop(cache_key, None)

    try:
        resp = _trakt_http.get(
            'https://api.trakt.tv/movies/trending', client_id,
            params={'page': page, 'limit': limit, 'extended': 'full'},
            timeout=10,
        )

        if resp.status_code == 429:
            retry_after = resp.headers.get('Retry-After', '30')
            logger.warning(f"Trakt movies 429 rate-limited, retry after {retry_after}s")
            return jsonify({
                'movies': [],
                'enabled': True,
                'error': f'Trakt rate limited — retry in {retry_after}s',
            }), 429

        resp.raise_for_status()
        raw_items = resp.json()  # list of {watchers, movie: {...}}

        tmdb_api_key = settings.get('apis.tmdb.api_key', '')

        # Resolve TMDb images in parallel (was serial — 20 sequential HTTP calls)
        def _resolve_movie_images(tmdb_id):
            if not tmdb_id or not tmdb_api_key:
                return tmdb_id, None, None
            tmdb_cache_key = f"trakt_tmdb_movie_img:{tmdb_id}"
            img_cached = _trakt_cache.get(tmdb_cache_key)
            if img_cached and time.time() - img_cached[0] < _TRAKT_CACHE_TTL:
                return tmdb_id, img_cached[1].get('poster_path'), img_cached[1].get('backdrop_path')
            try:
                tmdb_resp = requests.get(
                    f'https://api.themoviedb.org/3/movie/{tmdb_id}',
                    params={'api_key': tmdb_api_key},
                    timeout=5,
                )
                if tmdb_resp.status_code == 200:
                    tmdb_data = tmdb_resp.json()
                    poster = tmdb_data.get('poster_path')
                    backdrop = tmdb_data.get('backdrop_path')
                    _set_trakt_cache(tmdb_cache_key, {'poster_path': poster, 'backdrop_path': backdrop})
                    return tmdb_id, poster, backdrop
            except Exception:
                pass
            return tmdb_id, None, None

        _omdb = _prefetch_imdb_ratings(raw_items, 'movie')    # v263: OMDb beside TMDb, not after
        img_map = {}
        ids_to_fetch = []
        for entry in raw_items:
            tmdb_id = entry.get('movie', {}).get('ids', {}).get('tmdb')
            if not tmdb_id or not tmdb_api_key:
                continue
            tmdb_cache_key = f"trakt_tmdb_movie_img:{tmdb_id}"
            img_cached = _trakt_cache.get(tmdb_cache_key)
            if img_cached and time.time() - img_cached[0] < _TRAKT_CACHE_TTL:
                img_map[tmdb_id] = (img_cached[1].get('poster_path'), img_cached[1].get('backdrop_path'))
            else:
                ids_to_fetch.append(tmdb_id)

        if ids_to_fetch:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for tid, poster, backdrop in pool.map(_resolve_movie_images, ids_to_fetch):
                    if tid:
                        img_map[tid] = (poster, backdrop)

        movies = []
        for entry in raw_items:
            movie = entry.get('movie', {})
            ids = movie.get('ids', {})
            tmdb_id = ids.get('tmdb')
            poster_path, backdrop_path = img_map.get(tmdb_id, (None, None))

            movies.append({
                'title': movie.get('title', ''),
                'year': movie.get('year'),
                'overview': movie.get('overview', ''),
                'trakt_id': ids.get('trakt'),
                'tmdb_id': tmdb_id,
                'imdb_id': ids.get('imdb'),
                'poster_path': poster_path,
                'backdrop_path': backdrop_path,
                'watchers': entry.get('watchers', 0),
                'rating': movie.get('rating'),
                'media_type': 'movie',
            })

        _await_prefetch(_omdb)
        enrich_imdb_ratings(movies, settings=settings, max_items=40, replace_rating=True)

        payload = {'movies': movies, 'enabled': True, 'total': len(movies)}
        _set_trakt_cache(cache_key, payload)
        return jsonify(payload)

    except requests.exceptions.Timeout:
        logger.error("Trakt movies API timed out (10s)")
        return jsonify({'movies': [], 'enabled': True, 'error': 'Trakt API timed out'}), 504
    except requests.exceptions.ConnectionError:
        logger.error("Could not connect to Trakt API")
        return jsonify({'movies': [], 'enabled': True, 'error': 'Could not connect to Trakt'}), 502
    except Exception as e:
        logger.error(f"Trakt trending movies error: {e}")
        return jsonify({'movies': [], 'enabled': True, 'error': _public_error(e)}), 500


def _fetch_trakt_anticipated(media):
    """Shared implementation for Trakt anticipated movies/shows.

    `media` is 'movies' or 'shows'. Returns (payload_dict, status_code).
    Anticipated entries rank by `list_count` (how many users have it listed)
    rather than `watchers`, and cover unreleased titles.
    """
    key = media  # response key: 'movies' or 'shows'
    enabled = settings.get('apis.trakt.enabled', False)
    client_id = settings.get('apis.trakt.client_id', '')
    if not enabled or not client_id:
        return {key: [], 'enabled': False}, 200

    limit = request.args.get('limit', '20')
    page = request.args.get('page', '1')
    cache_key = f"trakt_anticipated_{media}:{page}:{limit}"

    cached = _trakt_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _TRAKT_CACHE_TTL:
            return data, 200
        _trakt_cache.pop(cache_key, None)

    item_key = 'show' if media == 'shows' else 'movie'
    tmdb_type = 'tv' if media == 'shows' else 'movie'
    mtype = 'tv' if media == 'shows' else 'movie'
    tmdb_api_key = settings.get('apis.tmdb.api_key', '')

    def _resolve_images(tmdb_id):
        if not tmdb_id or not tmdb_api_key:
            return tmdb_id, None, None
        tmdb_cache_key = f"trakt_tmdb_{tmdb_type}_img:{tmdb_id}"
        img_cached = _trakt_cache.get(tmdb_cache_key)
        if img_cached and time.time() - img_cached[0] < _TRAKT_CACHE_TTL:
            return tmdb_id, img_cached[1].get('poster_path'), img_cached[1].get('backdrop_path')
        try:
            tmdb_resp = requests.get(
                f'https://api.themoviedb.org/3/{tmdb_type}/{tmdb_id}',
                params={'api_key': tmdb_api_key},
                timeout=5,
            )
            if tmdb_resp.status_code == 200:
                tmdb_data = tmdb_resp.json()
                poster = tmdb_data.get('poster_path')
                backdrop = tmdb_data.get('backdrop_path')
                _set_trakt_cache(tmdb_cache_key, {'poster_path': poster, 'backdrop_path': backdrop})
                return tmdb_id, poster, backdrop
        except Exception:
            pass
        return tmdb_id, None, None

    try:
        resp = _trakt_http.get(
            f'https://api.trakt.tv/{media}/anticipated', client_id,
            params={'page': page, 'limit': limit, 'extended': 'full'},
            timeout=10,
        )
        if resp.status_code == 429:
            retry_after = resp.headers.get('Retry-After', '30')
            logger.warning(f"Trakt anticipated {media} 429 rate-limited, retry after {retry_after}s")
            return {key: [], 'enabled': True, 'error': f'Trakt rate limited — retry in {retry_after}s'}, 429

        resp.raise_for_status()
        raw_items = resp.json()  # [{list_count, movie/show: {...}}]

        _omdb = _prefetch_imdb_ratings(raw_items, item_key)   # v263: OMDb beside TMDb, not after
        # Resolve TMDb images in parallel, skipping cache hits
        img_map = {}
        ids_to_fetch = []
        for entry in raw_items:
            tmdb_id = entry.get(item_key, {}).get('ids', {}).get('tmdb')
            if not tmdb_id or not tmdb_api_key:
                continue
            tmdb_cache_key = f"trakt_tmdb_{tmdb_type}_img:{tmdb_id}"
            img_cached = _trakt_cache.get(tmdb_cache_key)
            if img_cached and time.time() - img_cached[0] < _TRAKT_CACHE_TTL:
                img_map[tmdb_id] = (img_cached[1].get('poster_path'), img_cached[1].get('backdrop_path'))
            else:
                ids_to_fetch.append(tmdb_id)

        if ids_to_fetch:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for tid, poster, backdrop in pool.map(_resolve_images, ids_to_fetch):
                    if tid:
                        img_map[tid] = (poster, backdrop)

        results = []
        for entry in raw_items:
            obj = entry.get(item_key, {})
            ids = obj.get('ids', {})
            tmdb_id = ids.get('tmdb')
            poster_path, backdrop_path = img_map.get(tmdb_id, (None, None))
            item = {
                'title': obj.get('title', ''),
                'year': obj.get('year'),
                'overview': obj.get('overview', ''),
                'trakt_id': ids.get('trakt'),
                'tmdb_id': tmdb_id,
                'imdb_id': ids.get('imdb'),
                'poster_path': poster_path,
                'backdrop_path': backdrop_path,
                'list_count': entry.get('list_count', 0),
                'watchers': 0,
                'rating': obj.get('rating'),
                'media_type': mtype,
            }
            if media == 'shows':
                item['tvdb_id'] = ids.get('tvdb')
            results.append(item)

        _await_prefetch(_omdb)
        enrich_imdb_ratings(results, settings=settings, max_items=40, replace_rating=True)

        payload = {key: results, 'enabled': True, 'total': len(results)}
        _set_trakt_cache(cache_key, payload)
        return payload, 200

    except requests.exceptions.Timeout:
        logger.error(f"Trakt anticipated {media} API timed out (10s)")
        return {key: [], 'enabled': True, 'error': 'Trakt API timed out'}, 504
    except requests.exceptions.ConnectionError:
        logger.error(f"Could not connect to Trakt API ({media} anticipated)")
        return {key: [], 'enabled': True, 'error': 'Could not connect to Trakt'}, 502
    except Exception as e:
        logger.error(f"Trakt anticipated {media} error: {e}")
        return {key: [], 'enabled': True, 'error': _public_error(e)}, 500


def trakt_anticipated_movies():
    """Proxy Trakt anticipated (unreleased) movies, ranked by list_count."""
    payload, code = _fetch_trakt_anticipated('movies')
    return jsonify(payload), code


def trakt_anticipated_shows():
    """Proxy Trakt anticipated (unreleased) shows, ranked by list_count."""
    payload, code = _fetch_trakt_anticipated('shows')
    return jsonify(payload), code


import threading as _threading
_explore_lock = _threading.Lock()


# ---------------------------------------------------------------------------
# Upgrade Finder endpoints
# ---------------------------------------------------------------------------

_upgrade_finder = None


_in_theaters_cache: Dict[str, tuple] = {}  # key → (timestamp, data)
_IN_THEATERS_TTL = 30 * 60  # 30 minutes
_IN_THEATERS_CACHE_MAX = 50


# ---------------------------------------------------------------------------
# Vibe Engine — full library index for mood-based browsing
# ---------------------------------------------------------------------------

_vibe_cache: dict = {}  # keyed by plex_url → {'data': ..., 'ts': float}
_VIBE_CACHE_TTL = 600  # 10 minutes


_VIBE_STALE_MAX = 24 * 3600  # serve a stale index (and refresh in background) for up to 24h
_vibe_refreshing: set = set()
_vibe_refresh_lock = threading.Lock()


def _vibe_build(plex, _vibe_key, now):
    """Walk every Plex section and (re)build the Vibe Engine index.

    Returns (payload, None) on success or (None, (error_body, status)).
    No Flask request/app context needed, so it can run in a background thread.
    """
    if not plex.is_configured:
        logger.warning('Vibe Engine: plex_service not configured')
        return None, ({'error': 'Plex not configured', 'items': [], 'total': 0}, 503)

    sections = plex.get_sections_lean()
    if not sections:
        logger.warning('Vibe Engine: no library sections returned from Plex')
        return None, ({'error': 'No Plex libraries found', 'items': [], 'total': 0}, 503)

    excluded_libraries = settings.get('ui.vibe_engine.excluded_libraries', []) or []

    # ----- helper: fetch all items for one section -----
    def _fetch_section(section):
        sec_id = section['id']
        sec_type = section['type']
        sec_title = section['title']
        section_items = []
        page_size = 500
        timeout = 30

        try:
            if sec_type == 'movie':
                offset = 0
                while True:
                    result = plex.get_all_movies(
                        section_id=sec_id, sort='titleSort:asc',
                        limit=page_size, offset=offset, timeout=timeout,
                    )
                    for m in result['movies']:
                        section_items.append({
                            'rating_key': m['ratingKey'],
                            'title': m['title'],
                            'year': m.get('year'),
                            'type': 'movie',
                            'runtime_minutes': round(m.get('duration', 0) / 60000),
                            'genres': m.get('genres', []),
                            'summary': m.get('summary', ''),
                            'content_rating': m.get('contentRating', ''),
                            'rating': m.get('rating'),
                            'audience_rating': m.get('audienceRating'),
                            'poster_url': f"/api/img/plex?url={m['thumbPath']}" if m.get('thumbPath') else None,
                            'backdrop_url': f"/api/img/plex?url={m['artPath']}" if m.get('artPath') else None,
                            'tmdb_id': m.get('tmdb_id'),
                            'imdb_id': m.get('imdb_id'),
                            'view_count': m.get('viewCount', 0),
                            'last_viewed_at': m.get('lastViewedAt', 0),
                            'added_at': m.get('addedAt', 0),
                            'library_name': sec_title,
                        })
                    if not result['has_more']:
                        break
                    offset += page_size

            elif sec_type == 'show':
                offset = 0
                while True:
                    result = plex.get_all_shows(
                        section_id=sec_id, sort='titleSort:asc',
                        limit=page_size, offset=offset, timeout=timeout,
                    )
                    for s in result['shows']:
                        section_items.append({
                            'rating_key': s['ratingKey'],
                            'title': s['title'],
                            'year': s.get('year'),
                            'type': 'tv',
                            'runtime_minutes': round(s.get('duration', 0) / 60000),
                            'genres': s.get('genres', []),
                            'summary': s.get('summary', ''),
                            'content_rating': s.get('contentRating', ''),
                            'rating': s.get('rating'),
                            'audience_rating': s.get('audienceRating'),
                            'poster_url': f"/api/img/plex?url={s['thumbPath']}" if s.get('thumbPath') else None,
                            'backdrop_url': f"/api/img/plex?url={s['artPath']}" if s.get('artPath') else None,
                            'tmdb_id': s.get('tmdb_id'),
                            'imdb_id': s.get('imdb_id'),
                            'view_count': s.get('viewCount', 0),
                            'last_viewed_at': s.get('lastViewedAt', 0),
                            'added_at': s.get('addedAt', 0),
                            'library_name': sec_title,
                        })
                    if not result['has_more']:
                        break
                    offset += page_size

        except Exception as exc:
            logger.error('Vibe Engine: failed to fetch section "%s" (id=%s): %s',
                         sec_title, sec_id, exc)

        if not section_items and sec_type in ('movie', 'show'):
            logger.warning('Vibe Engine: section "%s" (%s, id=%s) returned 0 items '
                           '— possible timeout or error', sec_title, sec_type, sec_id)
        else:
            logger.info('Vibe Engine: section "%s" (%s, id=%s) → %d items',
                        sec_title, sec_type, sec_id, len(section_items))

        return section_items

    # ----- filter sections and fetch in parallel -----
    from concurrent.futures import ThreadPoolExecutor, as_completed

    active_sections = [
        s for s in sections
        if s['title'] not in excluded_libraries and s['type'] in ('movie', 'show')
    ]
    for s in sections:
        if s['title'] in excluded_libraries:
            logger.debug('Vibe Engine: skipping excluded library "%s"', s['title'])

    items = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_fetch_section, s): s for s in active_sections}
        for future in as_completed(futures):
            items.extend(future.result())

    payload = {
        'items': items,
        'total': len(items),
        'cached_at': int(now),
    }

    # Only cache non-empty results so retries work when Plex was temporarily down.
    # An older (stale) entry is kept otherwise, so it can still be served.
    if items:
        _vibe_cache[_vibe_key] = {'data': payload, 'ts': now}

    logger.info('Vibe Engine: indexed %d items across %d sections',
                 len(items), len(active_sections))
    return payload, None


def _vibe_refresh_async(plex, _vibe_key):
    """Rebuild the index in the background (one refresh per key at a time)."""
    with _vibe_refresh_lock:
        if _vibe_key in _vibe_refreshing:
            return
        _vibe_refreshing.add(_vibe_key)

    def _run():
        try:
            _vibe_build(plex, _vibe_key, time.time())
        except Exception as exc:  # keep serving the stale copy
            logger.error(f"Vibe Engine background refresh error: {exc}")
        finally:
            with _vibe_refresh_lock:
                _vibe_refreshing.discard(_vibe_key)

    threading.Thread(target=_run, name='vibe-refresh', daemon=True).start()


_person_credits_cache: Dict[str, tuple] = {}  # person_id → (timestamp, data)
_PERSON_CREDITS_TTL = 10 * 60  # 10 minutes


@app.route('/api/tmdb/person_by_id/<int:tmdb_person_id>/credits')
def get_tmdb_person_credits_by_id(tmdb_person_id):
    """Get TMDB credits for an actor using their TMDB person ID directly."""
    # Check cache
    cache_key = str(tmdb_person_id)
    cached = _person_credits_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _PERSON_CREDITS_TTL:
            return jsonify(data)

    try:
        api_key = settings.get('apis.tmdb.api_key')

        # Parallelize the two TMDb API calls
        def fetch_person():
            return requests.get(
                f'https://api.themoviedb.org/3/person/{tmdb_person_id}',
                params={'api_key': api_key},
                timeout=10
            )

        def fetch_credits():
            return requests.get(
                f'https://api.themoviedb.org/3/person/{tmdb_person_id}/combined_credits',
                params={'api_key': api_key},
                timeout=10
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            person_future = pool.submit(fetch_person)
            credits_future = pool.submit(fetch_credits)
            person_response = person_future.result()
            credits_response = credits_future.result()

        person_name = None
        person_profile_path = None
        person_biography = None
        person_birthday = None
        person_deathday = None
        person_birthplace = None
        person_known_for = None
        if person_response.ok:
            person_data = person_response.json()
            person_name = person_data.get('name')
            person_profile_path = person_data.get('profile_path')
            person_biography = person_data.get('biography') or None
            person_birthday = person_data.get('birthday') or None
            person_deathday = person_data.get('deathday') or None
            person_birthplace = person_data.get('place_of_birth') or None
            person_known_for = person_data.get('known_for_department') or None

        if not credits_response.ok:
            return jsonify({'credits': []}), 500

        credits_data = credits_response.json()

        # Format the credits
        formatted_credits = []

        # Process cast and crew separately to tag the role
        cast_credits = [(c, 'cast') for c in credits_data.get('cast', [])]
        crew_credits = [(c, 'crew') for c in credits_data.get('crew', [])]
        all_tagged = cast_credits + crew_credits

        # Deduplicate by ID (prefer cast entry over crew)
        seen_ids = set()

        for credit, credit_type in all_tagged:
            credit_id = credit.get('id')
            if credit_id in seen_ids:
                continue
            seen_ids.add(credit_id)

            media_type = credit.get('media_type', 'movie')

            # Get title and year based on media type
            if media_type == 'movie':
                title = credit.get('title', credit.get('original_title', ''))
                release_date = credit.get('release_date', '')
                year = release_date[:4] if release_date else None
            else:  # TV show
                title = credit.get('name', credit.get('original_name', ''))
                first_air_date = credit.get('first_air_date', '')
                year = first_air_date[:4] if first_air_date else None

            if not title:
                continue

            poster_path = credit.get('poster_path')
            poster_url = f"https://image.tmdb.org/t/p/w185{poster_path}" if poster_path else None

            # Role info: character for cast, job for crew
            role = credit.get('character') or credit.get('job') or None
            department = credit.get('department') or ('Acting' if credit_type == 'cast' else None)

            formatted_credits.append({
                'tmdb_id': credit_id,
                'title': title,
                'year': int(year) if year else None,
                'rating': credit.get('vote_average'),
                'vote_count': credit.get('vote_count', 0),
                'poster_url': poster_url,
                'media_type': media_type,
                'imdb_id': credit.get('imdb_id', ''),
                'credit_type': credit_type,
                'department': department,
                'role': role,
            })

        # Display rating must be IMDb (not TMDb vote_average).
        enrich_imdb_ratings(formatted_credits, settings=settings, max_items=50, replace_rating=True)

        # Sort by TMDb vote_count descending, then title ascending
        formatted_credits.sort(key=lambda x: (-(x['vote_count'] or 0), x['title']))

        # Build person profile URL
        profile_url = f"https://image.tmdb.org/t/p/w185{person_profile_path}" if person_profile_path else None

        result = {
            'credits': formatted_credits,
            'person': {
                'name': person_name,
                'profile_url': profile_url,
                'biography': person_biography,
                'birthday': person_birthday,
                'deathday': person_deathday,
                'birthplace': person_birthplace,
                'known_for': person_known_for,
            }
        }

        # Cache the result
        _person_credits_cache[cache_key] = (time.time(), result)

        return jsonify(result)

    except Exception as e:
        logger.error(f"Error getting TMDB credits by ID: {e}")
        return jsonify({'credits': []}), 500


@app.route('/api/library/search/fast')
def library_search_fast():
    """Fast in-memory media search across all Plex sections (sub-millisecond after index load).

    Query params:
      q             - title substring search (case-insensitive)
      genre         - filter by genre tag (case-insensitive)
      content_rating - filter by content rating (e.g. PG-13)
      year          - filter by release year (integer)
      section       - filter by section id (integer)
      media_type    - filter by media type: 'movie' or 'show'
      limit         - max results (default 100)
    """
    try:
        import time as _time
        t0 = _time.monotonic()

        q = request.args.get('q', '').strip() or None
        genre = request.args.get('genre', '').strip() or None
        content_rating = request.args.get('content_rating', '').strip() or None
        year = request.args.get('year', type=int)
        section = request.args.get('section', type=int)
        media_type = request.args.get('media_type', '').strip() or None
        limit = request.args.get('limit', 100, type=int)

        results = fast_search_index.search(
            q=q,
            genre=genre,
            content_rating=content_rating,
            year=year,
            section=section,
            media_type=media_type,
            limit=limit,
        )

        elapsed_ms = round((_time.monotonic() - t0) * 1000, 2)
        status = fast_search_index.status()

        return jsonify({
            'results': results,
            'total': len(results),
            'elapsed_ms': elapsed_ms,
            'index_size': status['total_items'],
            'index_initialized': status['initialized'],
        })

    except Exception as e:
        logger.error(f"Error in fast search: {e}")
        return jsonify({'error': _public_error(e), 'results': []}), 500


@app.route('/api/library/search')
def library_search():
    """Search library for movies and TV shows with typo tolerance via fast_search index.
    Falls back to Plex API if index isn't ready."""
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'movies': [], 'tv_shows': []})

    try:
        # Try fast_search if index is initialized (typo-tolerant)
        status = fast_search_index.status()
        if status.get('initialized'):
            # Use fast search with fuzzy matching
            results = fast_search_index.search(q=query, limit=100, fuzzy=True)
            
            # Separate by media type and deduplicate across library sections
            all_movies = []
            all_tv = []
            seen_movies = {}  # key: (title_lower, year) -> item
            seen_tv = {}      # key: (title_lower, year) -> item
            
            # Build image proxy URLs relative to script root (for URL base support)
            script_root = request.script_root or ''
            
            for item in results:
                title_lower = item.get('title', '').lower()
                year = item.get('year')
                section_name = item.get('section_name', 'Library')
                key = (title_lower, year)
                
                # Format for frontend (matches Plex format)
                formatted = {
                    'title': item.get('title'),
                    'year': year,
                    'rating_key': item.get('rating_key'),
                    'library_name': section_name,
                    'libraries': [section_name],
                    'poster_url': f"{script_root}/api/img/plex?url={urllib.parse.quote(item['thumb'], safe='/')}" if item.get('thumb') else None,
                    'backdrop_url': f"{script_root}/api/img/plex?url={urllib.parse.quote(item['art'], safe='/')}" if item.get('art') else None,
                    'clearlogo_url': None,
                }
                _art = item.get('art') or ''
                if _PLEX_ART_PATH_RE.fullmatch(_art):
                    formatted['art_path'] = _art   # v341k: the sheet's Plex art, started at the tap (as Home's art_path)
                # Results carry their tmdb_id so the modal can start /api/movie
                # or /api/tv alongside /api/plex/* (which still validates it).
                # An id already known to be the wrong type is left out.
                tmdb_hint = item.get('tmdb_id')
                hint_type = {'movie': 'movie', 'show': 'tv'}.get(item.get('media_type'))
                if (hint_type and tmdb_hint
                        and _cached_tmdb_type(tmdb_hint, hint_type) is not False):
                    formatted['tmdb_id'] = tmdb_hint
                if item.get('added_at'):
                    formatted['added_date'] = datetime.fromtimestamp(item['added_at']).strftime('%Y-%m-%d')
                
                if item.get('media_type') == 'movie':
                    if key in seen_movies:
                        # Add library to existing entry
                        if section_name not in seen_movies[key]['libraries']:
                            seen_movies[key]['libraries'].append(section_name)
                    else:
                        seen_movies[key] = formatted
                        all_movies.append(formatted)
                elif item.get('media_type') == 'show':
                    if key in seen_tv:
                        # Add library to existing entry
                        if section_name not in seen_tv[key]['libraries']:
                            seen_tv[key]['libraries'].append(section_name)
                    else:
                        seen_tv[key] = formatted
                        all_tv.append(formatted)
            
            # v301: real title matches first; the typo-tolerant index also returns loose ones
            from app.search_rank import order_by_match
            return jsonify({'movies': order_by_match(query, all_movies), 'tv_shows': order_by_match(query, all_tv)})
        
        # Fallback to Plex API if index not ready
        plex = get_plex_for_request()
        sections = plex.get_library_sections()
        movie_sections = [s for s in sections if s['type'] == 'movie']
        tv_sections = [s for s in sections if s['type'] == 'show']

        # Search movies across all movie libraries
        all_movies = []
        seen_titles = set()
        for section in movie_sections:
            results = plex.search_library(query, section_id=section['id'], media_type=1, limit=30)
            for m in results:
                # Deduplicate by title+year
                key = f"{m['title'].lower()}_{m.get('year', '')}"
                if key not in seen_titles:
                    seen_titles.add(key)
                    m['library_name'] = section['title']
                    m['libraries'] = [section['title']]
                    m['poster_url'] = f"/api/img/plex?url={m['thumbPath']}" if m.get('thumbPath') else None
                    m['backdrop_url'] = f"/api/img/plex?url={m['artPath']}" if m.get('artPath') else None
                    m['clearlogo_url'] = f"/api/img/plex?url={m['clearLogoPath']}" if m.get('clearLogoPath') else None
                    if m.get('tmdb_id') and _cached_tmdb_type(m['tmdb_id'], 'movie') is False:
                        m['tmdb_id'] = None
                    if m.get('added_at'):
                        m['added_date'] = datetime.fromtimestamp(m['added_at']).strftime('%Y-%m-%d')
                    all_movies.append(m)
                else:
                    # Add library to existing entry
                    for existing in all_movies:
                        if f"{existing['title'].lower()}_{existing.get('year', '')}" == key:
                            if section['title'] not in existing.get('libraries', []):
                                existing['libraries'].append(section['title'])
                            break

        # Search TV shows
        all_tv = []
        seen_shows = set()
        for section in tv_sections:
            results = plex.search_library(query, section_id=section['id'], media_type=2, limit=30)
            for s in results:
                key = f"{s['title'].lower()}_{s.get('year', '')}"
                if key not in seen_shows:
                    seen_shows.add(key)
                    s['library_name'] = section['title']
                    s['libraries'] = [section['title']]
                    s['poster_url'] = f"/api/img/plex?url={s['thumbPath']}" if s.get('thumbPath') else None
                    if s.get('tmdb_id') and _cached_tmdb_type(s['tmdb_id'], 'tv') is False:
                        s['tmdb_id'] = None
                    all_tv.append(s)
                else:
                    for existing in all_tv:
                        if f"{existing['title'].lower()}_{existing.get('year', '')}" == key:
                            if section['title'] not in existing.get('libraries', []):
                                existing['libraries'].append(section['title'])
                            break

        # Search for people (actors/directors) -- Plex API doesn't have a direct people search,
        # so we skip this for now (was DB-only feature)
        people = []

        from app.search_rank import order_by_match
        return jsonify({
            'movies': order_by_match(query, all_movies)[:30],
            'tv_shows': order_by_match(query, all_tv)[:30],
            'people': people,
            'search_time': 'api',
        })

    except Exception as e:
        logger.error(f"Error searching library: {e}")
        return jsonify({'error': _public_error(e), 'movies': [], 'tv_shows': []}), 500


@app.route('/api/check-ownership-batch', methods=['POST'])
def check_ownership_batch():
    """Check ownership for multiple movies/TV shows at once (HTTP API based)."""
    data = request.get_json()
    if not data or ('movies' not in data and 'tv' not in data):
        return jsonify({'error': 'movies or tv array required'}), 400

    movies_to_check = data.get('movies', [])
    tv_to_check = data.get('tv', [])
    use_media_paths = data.get('use_media_paths', False)

    if not movies_to_check and not tv_to_check:
        return jsonify({'results': {}})

    # Build allowed library names from configured media.paths. The minimal
    # build ignores legacy media.paths (its libraries are the Library paths
    # store); the settings themselves are left as they are.
    allowed_libraries = None

    try:
        import re as _re_batch
        try:
            index = get_plex_for_request().build_ownership_index()
        except Exception as idx_err:
            # Plex unavailable — degrade gracefully: report everything as
            # not-owned (with namespaced keys) rather than 500-ing the whole
            # page and stripping every ownership badge at once.
            logger.warning(f"Ownership index unavailable, returning all-unowned: {idx_err}")
            degraded = {}
            for m in movies_to_check:
                degraded[f"movie:{(m.get('title') or '').lower()}_{m.get('year') or ''}"] = {'owned': False}
            for s in tv_to_check:
                degraded[f"tv:{(s.get('title') or '').lower()}_{s.get('year') or ''}"] = {'owned': False}
            return jsonify({'results': degraded, 'degraded': True})
        lib_movies = index['movies']
        lib_movies_by_title = index['movies_by_title']
        lib_movies_by_tmdb = index.get('movies_by_tmdb', {})
        tv_shows = index['tv']
        tv_by_title = index['tv_by_title']
        tv_by_tmdb = index['tv_by_tmdb']
        tv_by_tvdb = index['tv_by_tvdb']

        def _in_library(entry):
            """Check if entry belongs to a configured library."""
            if allowed_libraries is None:
                return True
            return entry.get('library_name', '').lower() in allowed_libraries

        def _clean(t):
            t = t.lower().strip()
            t = _re_batch.sub(r'[^\w\s]', '', t).strip()
            return _re_batch.sub(r'\s+', ' ', t)

        def _to_int(v):
            """Coerce to int or None — a single bad id/year must not 500 the batch."""
            try:
                return int(v)
            except (TypeError, ValueError):
                return None

        results = {}

        # ---- Match movies ----
        # Keys are namespaced by media type ("movie:"/"tv:") so a movie and a
        # show sharing title+year (reboots/adaptations) don't overwrite each other.
        for movie in movies_to_check:
            title = movie.get('title', '') or ''
            year = movie.get('year')
            year_i = _to_int(year)
            tmdb_i = _to_int(movie.get('tmdb_id'))
            movie_key = f"movie:{title.lower()}_{year or ''}"

            found = False
            lib_movie = None

            # TMDb ID match (most reliable)
            if not found and tmdb_i is not None and tmdb_i in lib_movies_by_tmdb and _in_library(lib_movies_by_tmdb[tmdb_i]):
                lib_movie = lib_movies_by_tmdb[tmdb_i]
                found = True

            # Exact title|year
            if not found:
                lookup_key = f"{title.lower()}|{year}" if year else title.lower()
                if lookup_key in lib_movies and _in_library(lib_movies[lookup_key]):
                    lib_movie = lib_movies[lookup_key]
                    found = True

            # Title-only with year tolerance
            if not found:
                candidates = lib_movies_by_title.get(title.lower(), [])
                for c in candidates:
                    if _in_library(c) and (year_i is None or not c['year'] or abs(year_i - c['year']) <= 1):
                        lib_movie = c
                        found = True
                        break

            # Cleaned title match (same year)
            if not found and year_i is not None:
                clean_search = _clean(title)
                for entries in lib_movies_by_title.values():
                    for c in entries:
                        if _in_library(c) and c.get('year') == year_i and _clean(c['title']) == clean_search:
                            lib_movie = c
                            found = True
                            break
                    if found:
                        break

            # Leading-article strip fallback (The X ↔ X), after existing strategies
            if not found and year_i is not None:
                bare = _re_batch.sub(r'^(the|a|an)\s+', '', _clean(title)).strip()
                if bare:
                    for entries in lib_movies_by_title.values():
                        for c in entries:
                            if not _in_library(c) or c.get('year') != year_i:
                                continue
                            if _re_batch.sub(r'^(the|a|an)\s+', '', _clean(c['title'])).strip() == bare:
                                lib_movie = c
                                found = True
                                break
                        if found:
                            break

            if found and lib_movie:
                results[movie_key] = {
                    'owned': True,
                    'rating_key': lib_movie['rating_key'],
                    'plex_rating': lib_movie.get('rating'),
                    'library_name': lib_movie['library_name']
                }
            else:
                results[movie_key] = {'owned': False}

        # ---- Match TV shows ----
        for show_item in tv_to_check:
            title = show_item.get('title', '') or ''
            year = show_item.get('year')
            year_i = _to_int(year)
            tmdb_i = _to_int(show_item.get('tmdb_id'))
            tvdb_i = _to_int(show_item.get('tvdb_id'))
            show_key = f"tv:{title.lower()}_{year or ''}"

            found = False
            lib_show = None

            # tmdb_id match
            if not found and tmdb_i is not None and tmdb_i in tv_by_tmdb and _in_library(tv_by_tmdb[tmdb_i]):
                lib_show = tv_by_tmdb[tmdb_i]
                found = True

            # tvdb_id match
            if not found and tvdb_i is not None and tvdb_i in tv_by_tvdb and _in_library(tv_by_tvdb[tvdb_i]):
                lib_show = tv_by_tvdb[tvdb_i]
                found = True

            # Exact title|year
            if not found:
                lookup_key = f"{title.lower()}|{year}" if year else title.lower()
                if lookup_key in tv_shows and _in_library(tv_shows[lookup_key]):
                    lib_show = tv_shows[lookup_key]
                    found = True

            # Title-only with year tolerance
            if not found:
                candidates = tv_by_title.get(title.lower(), [])
                for c in candidates:
                    if _in_library(c) and (year_i is None or not c['year'] or abs(year_i - c['year']) <= 1):
                        lib_show = c
                        found = True
                        break

            # Cleaned title match
            if not found and year_i is not None:
                clean_search = _clean(title)
                for entries in tv_by_title.values():
                    for c in entries:
                        if _in_library(c) and c.get('year') == year_i and _clean(c['title']) == clean_search:
                            lib_show = c
                            found = True
                            break
                    if found:
                        break

            if found and lib_show:
                results[show_key] = {
                    'owned': True,
                    'rating_key': lib_show['rating_key'],
                    'library_name': lib_show['library_name']
                }
            else:
                results[show_key] = {'owned': False}

        return jsonify({'results': results})

    except Exception as e:
        logger.error(f"Error in batch ownership check: {e}")
        return jsonify({'error': _public_error(e)}), 500


@app.route('/health')
def health():
    """Health check endpoint."""
    return jsonify({'status': 'healthy', 'timestamp': datetime.now().isoformat()})


# =============================================================================
# Auth API routes
# =============================================================================

@app.route('/api/auth/login', methods=['POST'])
def auth_login():
    """Authenticate with email/name + PIN. Sets a session cookie on success."""
    try:
        data = request.get_json(force=True) or {}
        email = (data.get('email') or '').strip()
        name = (data.get('name') or '').strip()
        pin = str(data.get('pin') or '')

        identifier = email or name
        if not identifier or not pin:
            return jsonify({'success': False, 'error': 'Enter your email or username and password'}), 400

        from app import login_limiter
        client_ip = _access.client_ip(request, settings) or (request.remote_addr or '')
        wait = login_limiter.retry_after(client_ip, identifier)
        if wait:
            mins = max(1, (wait + 59) // 60)
            return jsonify({'success': False, 'error': f'Too many attempts. Try again in {mins} min.',
                            'retry_after': wait}), 429

        # Check user status before full auth — try email first, then name
        # Password first; the account status is only revealed to its owner.
        user = user_auth.authenticate(identifier, pin, email=email, any_status=True)
        if user and user.get('status', 'active') == 'pending':
            return jsonify({'success': False, 'error': 'Your account is pending admin approval. Please try again later.'}), 403
        if user and user.get('status', 'active') == 'denied':
            return jsonify({'success': False, 'error': 'Your account request was denied.'}), 403
        if user and user.get('status', 'active') != 'active':
            user = None
        if not user:
            login_limiter.record_failure(client_ip, identifier)
            return jsonify({'success': False, 'error': 'Invalid email, username, or password'}), 401
        login_limiter.record_success(client_ip, identifier)

        token = user_auth.create_session(user['id'])

        resp = make_response(jsonify({
            'success': True,
            'user': {
                'id': user['id'],
                'name': user['name'],
                'is_admin': bool(user['is_admin']),
            }
        }))
        
        
        set_auth_cookie(resp, token)
        
        
        return resp

    except Exception as e:
        logger.error(f"auth_login error: {e}")
        return jsonify({'success': False, 'error': _public_error(e)}), 500


def _signup_open() -> bool:
    """Account requests: always from the local network, from elsewhere only
    are off (owner-only install)."""
    return False


MOVIE_GRAB_JOB = 'movie_grab'          # v171+: instance job for a movie add on the test instance
MOVIE_GRAB_OFF = 'Grabs are off on the test instance'


def _qbit_app_category() -> str:
    """qBittorrent category for downloads started from Luma (Settings → qBittorrent)."""
    return (settings.get('qbittorrent.app_category') or 'luma').strip() or 'luma'


def _qbit_add_fields() -> Dict[str, str]:
    """Form fields for every torrents/add Luma sends: the configured app
    category, and paused when Settings → qBittorrent → Add paused is on
    (qBit 4.x reads `paused`, 5.x reads `stopped`)."""
    fields = {'category': _qbit_app_category(), 'autoTMM': 'false'}
    if settings.get('qbittorrent.add_paused'):
        fields['paused'] = 'true'
        fields['stopped'] = 'true'
    return fields


def _qbit_new_session():
    """Session for any request carrying the qBit password or SID cookie:
    no environment proxy, never follows a redirect (see qbit_connector)."""
    from app.qbit_connector import new_session
    return new_session()


def _qbit_body(resp) -> str:
    """A qBittorrent answer as UTF-8 text. Its plain-text replies may carry
    no charset, and requests' guess can misread them (see qbit_connector)."""
    from app.qbit_connector import text_of
    return text_of(resp)


def _qbit_ok(resp) -> bool:
    """True for HTTP 2xx from qBittorrent (includes 204 No Content)."""
    from app.qbit_connector import ok_status
    return ok_status(getattr(resp, 'status_code', None))


def _qbit_login_ok(resp) -> bool:
    """True when auth/login succeeded (200+Ok. or 204)."""
    from app.qbit_connector import login_ok
    return login_ok(resp)


def _download_client_unavailable():
    """qBittorrent couldn't be reached. Generic on purpose: no host or port."""
    return jsonify({'error': 'Download client unavailable'}), 503


@app.route('/api/auth/logout', methods=['POST'])
def auth_logout():
    """Clear the session cookie and invalidate the session."""
    try:
        token = request.cookies.get(AUTH_COOKIE)
        if token:
            user_auth.delete_session(token)
        resp = make_response(jsonify({'success': True}))
        
        
        clear_auth_cookie(resp)
        return resp
    except Exception as e:
        logger.error(f"auth_logout error: {e}")
        return jsonify({'error': _public_error(e)}), 500


@app.route('/api/auth/me', methods=['GET'])
def auth_me():
    """Return current user info, or 401 if not logged in."""
    user = _get_current_user()
    if not user:
        return jsonify({
            'authenticated': False,
            'needs_start': _start_flow.needs_start(),
            'pin_unlock': _start_flow.created_by_start() and not _start_flow.password_set(),
            'signup': _signup_open(),
        # Minimal builds: being signed out is an expected state, not an error
        # (no red 401 in the browser console on every signed-out load).
        }), 200
    # Include user settings
    user_settings_data = user_auth.get_user_settings(user['id'])
    # Fetch full user record to get email
    full_user = user_auth.get_user_by_id(user['id'])
    # Non-admin users need setup if they have no usable Plex config yet.
    # "pending" with no own server also counts as needs_setup (waiting screen).
    is_admin = bool(user['is_admin'])
    has_shared = user_settings_data.get('use_shared_server') is True
    has_own = bool(user_settings_data.get('plex_url'))
    plex_pending = user_settings_data.get('plex_access_status') == 'pending'
    # Needs setup if: no approved shared access AND no own server configured
    needs_setup = not is_admin and not has_shared and not has_own
    plex_access_status = user_settings_data.get('plex_access_status', None)
    auth_required = (settings.get('security.auth_required') or 'disabled_local').strip()
    return jsonify({
        'authenticated': True,
        'user': {
            'id': user['id'],
            'name': user['name'],
            'is_admin': is_admin,
            'email': full_user.get('email') if full_user else None,
        },
        'user_settings': user_settings_data,
        'needs_setup': needs_setup,
        'plex_access_status': plex_access_status,
        'implicit': bool(getattr(g, 'implicit_user', False)),
        'auth_required': auth_required,
        'start_in_progress': _start_flow._in_progress(user),
    })


# ---------------------------------------------------------------------------
# Security: access mode and the owner PIN (Settings → Security)
# ---------------------------------------------------------------------------

def _pin_state() -> bool:
    """Whether a sign-in PIN exists (Start-flow installs begin without one)."""
    if not _start_flow.created_by_start():
        return True
    return bool(_start_flow._load_state().get('pin_set'))


@app.route('/api/auth/unlock', methods=['POST'])
def auth_unlock():
    """PIN-only sign-in for the owner of a single-account install."""
    from app import login_limiter
    if not _start_flow.created_by_start() or not _pin_state():
        return jsonify({'success': False, 'error': 'PIN sign-in is not available'}), 400
    pin = str((request.get_json(silent=True) or {}).get('pin') or '')
    if not pin:
        return jsonify({'success': False, 'error': 'Enter your PIN'}), 400
    ip = _access.client_ip(request, settings) or (request.remote_addr or "")
    wait = login_limiter.retry_after(ip, 'owner')
    if wait:
        mins = max(1, (wait + 59) // 60)
        return jsonify({'success': False, 'error': f'Too many attempts. Try again in {mins} min.',
                        'retry_after': wait}), 429
    owner = _access.owner(user_auth)
    user = user_auth.authenticate(owner['name'], pin) if owner and pin else None
    if not user:
        login_limiter.record_failure(ip, 'owner')
        return jsonify({'success': False, 'error': 'Wrong PIN'}), 401
    login_limiter.record_success(ip, 'owner')
    token = user_auth.create_session(user['id'])
    resp = make_response(jsonify({'success': True}))
    
    
    set_auth_cookie(resp, token)
    
    
    return resp


@app.route('/api/security', methods=['GET'])
def security_get():
    err = _require_admin()
    if err:
        return err
    auth_required = (settings.get('security.auth_required') or 'disabled_local').strip()
    return jsonify({
        'auth_required': auth_required,
        'pin_set': _pin_state() or _start_flow.password_set(),
        'password_set': _start_flow.password_set(),
        'single_account': _start_flow.created_by_start(),
        'local_request': not _access.should_authenticate(settings, request),
        'trusted_proxies': settings.get('security.trusted_proxies') or '',
        'hostnames': settings.get('security.hostnames') or '',
        # Names LAN clients used in the last 30 days that aren't listed yet
        'seen_hostnames': [n for n in _lan_hosts.recent(_LAN_HOSTS_DIR, 30)
                           if n not in _access.configured_hostnames(settings)],
        'allow_signup': bool(settings.get('security.allow_signup')),
    })


_HOSTNAME_RE = re.compile(r'^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*\.?$', re.I)


@app.route('/api/security', methods=['PUT'])
def security_put():
    err = _require_admin()
    if err:
        return err
    if (getattr(g, 'implicit_user', False) or not (g.current_user or {}).get('token')):
        return jsonify({'error': 'Sign in first'}), 401
    body = request.get_json(silent=True) or {}
    auth_required = str(body.get('auth_required') or '').strip()
    pin = str(body.get('pin') or '')
    
    # Validate auth_required
    if auth_required and auth_required not in ('enabled', 'disabled_local'):
        return jsonify({'error': 'Invalid auth_required value'}), 400
    
    # Validate PIN
    if pin and (len(pin) != 4 or not pin.isdigit()):
        return jsonify({'error': 'Enter 4 digits'}), 400
    if pin and 'confirm' in body and str(body.get('confirm') or '') != pin:
        return jsonify({'error': "PINs don't match"}), 400
    
    # Update trusted_proxies
    if 'trusted_proxies' in body:
        proxies = str(body.get('trusted_proxies') or '').strip()
        parts = [p.strip() for p in proxies.replace(';', ',').split(',') if p.strip()]
        for part in parts:
            problem = _access.proxy_range_problem(part)
            if problem:
                return jsonify({'error': problem}), 400
        for part in parts:
            if _access.is_public_range(part):
                logger.warning("[security] trusted proxy %s is a public address range", part)
        settings.update({'security': {'trusted_proxies': proxies}})

    if 'hostnames' in body:
        names = [n for n in re.split(r'[,;\s]+', str(body.get('hostnames') or '')) if n]
        bad = [n for n in names if not _HOSTNAME_RE.match(n)]
        if bad:
            return jsonify({'error': f'Not a host name: {bad[0]}'}), 400
        settings.update({'security': {'hostnames': ', '.join(n.lower() for n in names)}})

    if 'allow_signup' in body:
        settings.update({'security': {'allow_signup': body.get('allow_signup') is True}})
    
    user = _get_current_user()
    if not user or not user.get('id'):
        return jsonify({'error': 'Sign in first'}), 400
    
    # Require PIN to be set for enabled mode
    if auth_required == 'enabled' and not pin and not _pin_state() and not _start_flow.password_set():
        return jsonify({'error': 'Set a PIN first'}), 400
    
    # Update PIN if provided
    if pin:
        user_auth.update_pin(user['id'], pin)
        if _start_flow.created_by_start():
            st = _start_flow._load_state()
            st['pin_set'] = True
            _start_flow._save_state(st)
    
    # Update auth_required
    if auth_required:
        settings.update({'security': {'auth_required': auth_required}})
    
    resp = make_response(jsonify({'ok': True, 'auth_required': auth_required or (settings.get('security.auth_required') or 'disabled_local'), 'pin_set': _pin_state() or _start_flow.password_set()}))
    
    # Keep this browser signed in after enabling authentication
    if auth_required == 'enabled' and getattr(g, 'implicit_user', False):
        
        token = user_auth.create_session(user['id'])
        set_auth_cookie(resp, token)
        
    
    return resp


# ---------------------------------------------------------------------------
# Per-user settings (plex config, preferred room, etc.)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Admin routes
# ---------------------------------------------------------------------------


# ── App version endpoint (used by KioskHub wrapper for auto-reload) ──────────
_app_version = None

def _get_app_version():
    """Return a version string that changes on each deploy/build."""
    global _app_version
    if _app_version is None:
        # The build's git SHA (baked in or read from .git; never a subprocess)
        from app import build_info
        sha = build_info.git_sha()
        if sha != build_info.UNKNOWN:
            _app_version = sha[:7]
        # Fallback: use process start time as a stable build stamp
        if _app_version is None:
            _app_version = datetime.now().strftime('%Y%m%d%H%M%S')
    return _app_version

def _short_sha(value) -> str:
    return str(value or '')[:7]


def _build_info_sha():
    from app import build_info
    return build_info.git_sha()


@app.route('/api/version')
def api_version():
    """Lightweight version endpoint for KioskHub auto-reload.
    Returns a version that changes on each deploy/restart."""
    version = _get_app_version()
    if _get_current_user():
        resp = jsonify({
            'version': version,
            'git': _build_info_sha(),
            'built_at': datetime.now().isoformat()
        })
    else:
        # Signed out: only the short build id kiosks need to notice a deploy.
        resp = jsonify({'version': _short_sha(version)})
    resp.headers['Cache-Control'] = 'no-store'
    return resp

_omdb_ratings_cache: Dict[str, tuple] = {}   # "title:year" → (timestamp, response_dict)
_OMDB_RATINGS_CACHE_TTL = 3600               # 1 hour
_OMDB_RATINGS_CACHE_MAX = 500

def _omdb_title_ratings(title, year='', warm=None):
    """OMDb ratings by title and year: (payload, status). `warm`: the warm-up id of a background request
    (quota guarded), None for a user's open."""

    try:
        # Check cache
        now = time.time()
        cache_key = f"{title}:{year}"
        cached = _omdb_ratings_cache.get(cache_key)
        if cached and (now - cached[0]) < _OMDB_RATINGS_CACHE_TTL:
            return cached[1], 200

        from app import omdb as _omdb
        # A not-found blocks everyone for NEG_TTL_S; a recent error only holds back warm-ups (a tap asks again).
        if _omdb.negative_hit(cache_key, warm=bool(warm)):
            return {'error': 'Movie not found'}, 404
        # Query OMDB API (settings → env var fallback)
        omdb_key = _omdb.api_key()
        if not omdb_key:
            return {'error': 'No OMDb API key configured'}, 503
        # A background warm-up (not a user open) stays within its share of the daily quota and its load's cap.
        if warm and not _omdb.warm_allowed(warm):
            return {'error': 'Warm-up skipped'}, 429
        params = {'apikey': omdb_key, 't': title}
        if year:
            params['y'] = year
        _omdb.count_call()
        try:
            response = requests.get(_omdb.OMDB_URL, params=params, timeout=5)
        except Exception:
            _omdb.remember_miss(cache_key, error=True)
            raise

        if response.ok:
            data = response.json()

            if data.get('Response') == 'True':
                ratings_data = {
                    'imdb': None,
                    'rotten_tomatoes_critic': None,
                    'rotten_tomatoes_audience': None,
                    'metacritic': None,
                    'imdb_id': data.get('imdbID')
                }

                # Extract IMDB rating
                if data.get('imdbRating') and data.get('imdbRating') != 'N/A':
                    ratings_data['imdb'] = {
                        'score': data['imdbRating'],
                        'votes': data.get('imdbVotes', '0').replace(',', '')
                    }

                # Extract Metacritic rating
                if data.get('Metascore') and data.get('Metascore') != 'N/A':
                    ratings_data['metacritic'] = {
                        'score': int(data['Metascore'])
                    }

                # Extract Rotten Tomatoes ratings
                for rating in data.get('Ratings', []):
                    if rating['Source'] == 'Rotten Tomatoes':
                        # This is the critic score
                        score = int(rating['Value'].replace('%', ''))
                        ratings_data['rotten_tomatoes_critic'] = {
                            'score': score,
                            'fresh': score >= 60
                        }

                # Cache successful result
                if len(_omdb_ratings_cache) >= _OMDB_RATINGS_CACHE_MAX:
                    oldest_key = min(_omdb_ratings_cache, key=lambda k: _omdb_ratings_cache[k][0])
                    del _omdb_ratings_cache[oldest_key]
                _omdb_ratings_cache[cache_key] = (now, ratings_data)

                _omdb.forget_miss(cache_key)
                return ratings_data, 200
            elif _omdb.is_not_found(data):
                _omdb.remember_miss(cache_key)
                return {'error': 'Movie not found'}, 404
            else:
                # Request limit reached, invalid key, or anything else that isn't OMDb's verdict on the title.
                _omdb.remember_miss(cache_key, error=True)
                return {'error': 'Failed to fetch ratings'}, 500
        else:
            _omdb.remember_miss(cache_key, error=True)
            return {'error': 'Failed to fetch ratings'}, 500

    except Exception as e:
        # The exception text can hold the request URL (apikey included): never in the reply, redacted in the log.
        logger.error(f"Error fetching ratings from OMDB: {type(e).__name__}: {_redact_secrets(e)}")
        return {'error': _public_error(e)}, 500


def _parse_plex_ratings(rating_key):
    """Parse ratings from Plex metadata for a given ratingKey. Returns ratings dict or None on error."""

    url = f"{settings.get('plex.url')}/library/metadata/{rating_key}"
    headers = {'X-Plex-Token': settings.get('plex.token')}
    response = requests.get(url, headers=headers, timeout=10)

    if response.status_code != 200:
        return None

    root = _safe_xml.fromstring(response.content)
    # Check for both Video (movies) and Directory (TV shows) elements
    item = root.find('.//Video')
    if item is None:
        item = root.find('.//Directory')
    if item is None:
        return None

    ratings_data = {
        'imdb': None,
        'rotten_tomatoes_critic': None,
        'rotten_tomatoes_audience': None,
        'metacritic': None,
        'tmdb': None
    }

    for rating_elem in item.findall('.//Rating'):
        rating_image = rating_elem.get('image', '')
        rating_value = rating_elem.get('value', '')
        rating_type = rating_elem.get('type', '')

        if not rating_value:
            continue

        try:
            value_float = float(rating_value)
        except:
            continue

        if 'imdb' in rating_image.lower():
            ratings_data['imdb'] = {
                'score': round(value_float, 1)
            }
        elif 'rottentomatoes' in rating_image.lower() and rating_type == 'critic':
            score_percent = int(value_float * 10)
            ratings_data['rotten_tomatoes_critic'] = {
                'score': score_percent,
                'fresh': score_percent >= 60
            }
        elif 'rottentomatoes' in rating_image.lower() and rating_type == 'audience':
            score_percent = int(value_float * 10)
            ratings_data['rotten_tomatoes_audience'] = {
                'score': score_percent,
                'upright': score_percent >= 60
            }
        elif 'themoviedb' in rating_image.lower():
            ratings_data['tmdb'] = {
                'score': round(value_float, 1)
            }
        elif 'metacritic' in rating_image.lower():
            ratings_data['metacritic'] = {
                'score': int(value_float)
            }

    return ratings_data


_plex_ratings_cache: Dict[str, tuple] = {}   # rating_key → (timestamp, response_dict)
_PLEX_RATINGS_CACHE_TTL = 900                # 15 minutes
_PLEX_RATINGS_CACHE_MAX = 300

@app.route('/api/plex/ratings/<rating_key>')
def get_plex_ratings(rating_key):
    """Get ratings from Plex API for a movie or TV show by ratingKey."""
    try:
        # Check cache
        now = time.time()
        cached = _plex_ratings_cache.get(rating_key)
        if cached and (now - cached[0]) < _PLEX_RATINGS_CACHE_TTL:
            return jsonify(cached[1])

        ratings_data = _parse_plex_ratings(rating_key)
        if ratings_data is None:
            return jsonify({'error': 'Item not found in Plex'}), 404

        # Cache successful result
        if len(_plex_ratings_cache) >= _PLEX_RATINGS_CACHE_MAX:
            oldest_key = min(_plex_ratings_cache, key=lambda k: _plex_ratings_cache[k][0])
            del _plex_ratings_cache[oldest_key]
        _plex_ratings_cache[rating_key] = (now, ratings_data)

        return jsonify(ratings_data)

    except Exception as e:
        logger.error(f"Error fetching ratings from Plex API: {e}")
        return jsonify({'error': _public_error(e)}), 500


# ---------------------------------------------------------------------------
# Ratings inline with details: the movie/TV detail routes carry `ratings` (Plex, OMDb and RT asked in
# parallel). Whatever answers within RATINGS_BUDGET_S goes in; a source that misses it is left out and the
# reply says `ratings_partial`. Slow sources keep running and fill their caches for the next open.
# ---------------------------------------------------------------------------

RATINGS_BUDGET_S = 0.6
_ratings_pool = None
_ratings_pool_lock = threading.Lock()


RATINGS_POOL_WORKERS = 8
RATINGS_QUEUE_MAX = 64


class _RatingsPool:
    """The inline ratings workers with a bounded wait queue: when it is full the oldest queued warm-up is dropped
    (its future is cancelled); a user's open is never dropped."""

    def __init__(self, workers=RATINGS_POOL_WORKERS, max_queue=RATINGS_QUEUE_MAX):
        import collections
        self._q = collections.deque()
        self._cv = threading.Condition()
        self._max = max_queue
        for i in range(workers):
            threading.Thread(target=self._run, name=f'ratings-{i}', daemon=True).start()

    def submit(self, fn, *args, warm=False):
        from concurrent.futures import Future
        fut = Future()
        with self._cv:
            while len(self._q) >= self._max:
                idx = next((i for i, j in enumerate(self._q) if j[3]), None)
                if idx is None:
                    break                     # only taps queued: a tap always gets in
                dropped = self._q[idx]
                del self._q[idx]
                dropped[0].cancel()
            self._q.append((fut, fn, args, warm))
            self._cv.notify()
        return fut

    def queued(self):
        with self._cv:
            return len(self._q)

    def _run(self):
        while True:
            with self._cv:
                while not self._q:
                    self._cv.wait()
                fut, fn, args, _ = self._q.popleft()
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(*args))
            except BaseException as e:      # noqa: BLE001 - delivered through the future
                fut.set_exception(e)


def _ratings_executor():
    global _ratings_pool
    with _ratings_pool_lock:
        if _ratings_pool is None:
            _ratings_pool = _RatingsPool()
        return _ratings_pool


def _plex_ratings_cached(rating_key):
    now = time.time()
    key = str(rating_key)
    cached = _plex_ratings_cache.get(key)
    if cached and (now - cached[0]) < _PLEX_RATINGS_CACHE_TTL:
        return cached[1]
    data = _parse_plex_ratings(key)
    if data is not None:
        if len(_plex_ratings_cache) >= _PLEX_RATINGS_CACHE_MAX:
            del _plex_ratings_cache[min(_plex_ratings_cache, key=lambda k: _plex_ratings_cache[k][0])]
        _plex_ratings_cache[key] = (now, data)
    return data


def _rt_scores(title, year, media_type, warm=None):
    # A background warm-up scrapes RT only when the answer isn't cached and the warm cap/budget allow it.
    if warm:
        try:
            cached = rt_scraper._get_cached(rt_scraper.cache_key(title, year, 1, media_type, False))
        except Exception:
            cached = None
        from app import omdb as _omdb
        if cached is None and not _omdb.warm_allowed(warm, source='rt'):
            return None
    r = rt_scraper.get_reviews(title, year, 1, media_type, with_reviews=False) or {}
    return {'critic': r.get('critic_score'), 'audience': r.get('audience_score')} if r.get('success', True) else None


def _score(v):
    return v if isinstance(v, dict) and v.get('score') is not None else None


def inline_ratings(kind, title, year, rating_key=None, warm=None, budget=None):
    """(ratings, partial, skipped) for a detail reply. Never TMDb's vote average."""
    from concurrent.futures import wait
    pool = _ratings_executor()
    jobs = {}
    if rating_key:
        jobs['plex'] = pool.submit(_plex_ratings_cached, rating_key, warm=bool(warm))
    if title:
        jobs['omdb'] = pool.submit(_omdb_title_ratings, title, str(year or ''), warm, warm=bool(warm))
        jobs['rt'] = pool.submit(_rt_scores, title, year, 'tv' if kind == 'tv' else 'movie', warm, warm=bool(warm))
    done, _ = wait(list(jobs.values()), timeout=RATINGS_BUDGET_S if budget is None else budget)
    partial = any(f not in done for f in jobs.values())

    def result(name):
        f = jobs.get(name)
        if f is None or f not in done:
            return None
        try:
            return f.result()
        except Exception:
            return None
    plex = result('plex') or {}
    omdb_res = result('omdb')
    skipped = bool(omdb_res and omdb_res[1] == 429)
    omdb = omdb_res[0] if omdb_res and omdb_res[1] == 200 else {}
    rt = result('rt') or {}
    out = {}
    for k in ('imdb', 'rotten_tomatoes_critic', 'rotten_tomatoes_audience', 'metacritic'):
        out[k] = _score(plex.get(k)) or _score(omdb.get(k))
    if out['rotten_tomatoes_critic'] is None and rt.get('critic') is not None:
        out['rotten_tomatoes_critic'] = {'score': rt['critic'], 'fresh': rt['critic'] >= 60}
    if out['rotten_tomatoes_audience'] is None and rt.get('audience') is not None:
        out['rotten_tomatoes_audience'] = {'score': rt['audience']}
    out['tmdb'] = None
    return out, partial, skipped


_INLINE_RATINGS_ROUTES = {
    'movie_details': ('movie', 'title', 'release_date'),
    'tv_details': ('tv', 'name', 'first_air_date'),
    'plex_movie_metadata': ('movie', 'title', 'year'),
    'plex_tv_metadata': ('tv', 'title', 'year'),
}


@app.after_request
def _detail_ratings_inline(response):
    """Adds `ratings` (and `ratings_partial` / `ratings_skipped`) to a successful detail reply.
    Registered after the redaction backstop, so Flask (last registered runs first) adds the ratings before the
    backstop checks the final body."""
    spec = _INLINE_RATINGS_ROUTES.get(request.endpoint or '')
    if not spec or response.status_code != 200 or not response.is_json or response.direct_passthrough:
        return response
    try:
        data = response.get_json(silent=True)
        if not isinstance(data, dict):
            return response
        kind, tkey, ykey = spec
        title = data.get(tkey) or data.get('title') or data.get('name')
        yv = data.get(ykey)
        year = str(yv)[:4] if yv else ''
        rk = (request.view_args or {}).get('rating_key')
        from app import omdb as _omdb
        ratings, partial, skipped = inline_ratings(kind, title, year, rk, request.headers.get(_omdb.WARM_HEADER))
        data['ratings'] = ratings
        if partial:
            data['ratings_partial'] = True
        if skipped:
            data['ratings_skipped'] = True
        response.set_data(json.dumps(data, separators=(',', ':')))
    except Exception as e:             # noqa: BLE001 - a detail reply never fails on ratings
        logger.warning('inline ratings failed: %s', type(e).__name__)
    return response


@app.route('/api/plex/ratings/resolve')
def resolve_plex_ratings():
    """Resolve tmdb_id to a Plex ratingKey, then return ratings."""
    null_result = {
        'imdb': None,
        'rotten_tomatoes_critic': None,
        'rotten_tomatoes_audience': None,
        'metacritic': None,
        'tmdb': None
    }
    try:
        tmdb_id = request.args.get('tmdb_id')
        if not tmdb_id:
            return jsonify(null_result)

        rating_key = _resolve_rating_key_by_guid('tmdb', tmdb_id)
        if not rating_key:
            return jsonify(null_result)

        ratings_data = _parse_plex_ratings(rating_key)
        if ratings_data is None:
            return jsonify(null_result)

        logger.info(f"Plex ratings resolved for tmdb={tmdb_id} (rk={rating_key}): {ratings_data}")
        return jsonify(ratings_data)

    except Exception as e:
        logger.error(f"Error resolving Plex ratings: {e}")
        return jsonify(null_result)

@app.route('/api/rt/reviews')
def get_rt_reviews():
    """Get Rotten Tomatoes reviews for a movie or TV show."""
    try:
        title = request.args.get('title')
        if not title:
            return jsonify({'success': False, 'error': 'Title is required'}), 400

        year = request.args.get('year')
        if year:
            try:
                year = int(year)
            except ValueError:
                year = None

        limit = request.args.get('limit', 20)
        try:
            limit = int(limit)
            limit = max(1, min(limit, 100))  # Clamp between 1 and 100
        except ValueError:
            limit = 20

        media_type = request.args.get('media_type', 'movie')
        if media_type not in ('movie', 'tv'):
            media_type = 'movie'

        # Fetch reviews from RT scraper
        result = rt_scraper.get_reviews(title, year, limit, media_type)

        return jsonify(result)

    except Exception as e:
        logger.error(f"Error fetching RT reviews: {e}")
        return jsonify({'success': False, 'error': _public_error(e)}), 500

# ---------------------------------------------------------------------------
# UltraBlurColors — 6-hour memory cache
# ---------------------------------------------------------------------------
import re as _re_ultrablur
_ultrablur_cache: dict = {}          # ratingKey → {colors, ts}
_ultrablur_guid_cache: dict = {}     # "tmdb:123" / "imdb:tt123" → ratingKey
_ULTRABLUR_TTL = 6 * 3600           # 6 hours
_HEX6 = _re_ultrablur.compile(r'^[0-9a-fA-F]{6}$')


def _fetch_ultrablur_colors(rating_key: int) -> dict:
    """Fetch UltraBlurColors from Plex for a given ratingKey.

    Returns palette-format dict with blobs array and legacy corner fields.
    The 4 Plex corners are mapped to spatial positions, and a 5th center
    blob is synthesized by averaging the 4 corner colors.
    """
    import time
    null_result = _make_null_palette_result()

    # Check cache — invalidate legacy entries missing 'format' key
    cached = _ultrablur_cache.get(rating_key)
    if cached and (time.time() - cached['ts']) < _ULTRABLUR_TTL:
        if cached['colors'].get('format') == 'palette':
            return cached['colors']
        # Legacy cached entry — fall through to re-fetch

    # Fetch via plex_service
    root = plex_service._get(f'/library/metadata/{rating_key}')
    if root is None:
        _ultrablur_cache[rating_key] = {'colors': null_result, 'ts': time.time()}
        return null_result

    ultrablur = root.find('.//UltraBlurColors')
    if ultrablur is None:
        _ultrablur_cache[rating_key] = {'colors': null_result, 'ts': time.time()}
        return null_result

    # Parse the 4 corner hex values
    corner_hexes = {}
    for key in ('topLeft', 'topRight', 'bottomRight', 'bottomLeft'):
        raw = ultrablur.get(key, '')
        if _HEX6.match(raw):
            corner_hexes[key] = f'#{raw}'
        else:
            corner_hexes[key] = None

    # Build blobs from the 4 corners with spatial positions
    corner_positions = {
        'topLeft':     (0.1, 0.15),
        'topRight':    (0.9, 0.15),
        'bottomRight': (0.85, 0.85),
        'bottomLeft':  (0.15, 0.85),
    }
    blobs = []
    rgb_values = []
    for key, (bx, by) in corner_positions.items():
        hex_color = corner_hexes.get(key)
        if hex_color:
            r = int(hex_color[1:3], 16)
            g = int(hex_color[3:5], 16)
            b = int(hex_color[5:7], 16)
            rgb_values.append((r, g, b))
            blobs.append({
                'color': hex_color,
                'x': bx,
                'y': by,
                'weight': 0.11,
            })

    # Synthesize 5th center blob by averaging the corner colors
    if rgb_values:
        avg_r = sum(c[0] for c in rgb_values) // len(rgb_values)
        avg_g = sum(c[1] for c in rgb_values) // len(rgb_values)
        avg_b = sum(c[2] for c in rgb_values) // len(rgb_values)
        blobs.append({
            'color': '#{:02x}{:02x}{:02x}'.format(avg_r, avg_g, avg_b),
            'x': 0.5,
            'y': 0.55,
            'weight': 0.11,
        })

    colors = {
        'format': 'palette',
        'blobs': blobs,
        **corner_hexes,
    }

    _ultrablur_cache[rating_key] = {'colors': colors, 'ts': time.time()}
    return colors


def _resolve_rating_key_by_guid(guid_type: str, guid_id: str):
    """Resolve a tmdb/imdb GUID to a Plex ratingKey by searching library sections."""
    import time
    cache_key = f'{guid_type}:{guid_id}'
    cached = _ultrablur_guid_cache.get(cache_key)
    if cached and (time.time() - cached['ts']) < _ULTRABLUR_TTL:
        return cached['rk']

    # Build the guid prefix Plex expects
    if guid_type == 'tmdb':
        plex_guid = f'tmdb://{guid_id}'
    elif guid_type == 'imdb':
        plex_guid = f'imdb://{guid_id}'
    else:
        return None

    # Search all movie library sections
    sections = plex_service.get_library_sections()
    for section in sections:
        if section.get('type') != 'movie':
            continue
        root = plex_service._get(
            f"/library/sections/{section['id']}/all",
            params={'type': 1, 'guid': plex_guid, 'includeGuids': 1},
        )
        if root is not None:
            video = root.find('.//Video')
            if video is not None:
                rk = int(video.get('ratingKey', 0))
                if rk:
                    _ultrablur_guid_cache[cache_key] = {'rk': rk, 'ts': time.time()}
                    return rk

    # Search all TV show library sections
    for section in sections:
        if section.get('type') != 'show':
            continue
        root = plex_service._get(
            f"/library/sections/{section['id']}/all",
            params={'type': 2, 'guid': plex_guid, 'includeGuids': 1},
        )
        if root is not None:
            directory = root.find('.//Directory')
            if directory is not None:
                rk = int(directory.get('ratingKey', 0))
                if rk:
                    _ultrablur_guid_cache[cache_key] = {'rk': rk, 'ts': time.time()}
                    return rk

    _ultrablur_guid_cache[cache_key] = {'rk': None, 'ts': time.time()}
    return None


@app.route('/api/plex/ultrablur/<int:rating_key>')
def get_plex_ultrablur(rating_key):
    """Get UltraBlurColors from Plex API for gradient backgrounds.

    Returns palette format with blobs array plus legacy corner fields.
    """
    try:
        colors = _fetch_ultrablur_colors(rating_key)
        return jsonify(colors)
    except Exception as e:
        logger.error(f"Error fetching UltraBlurColors: {e}")
        return jsonify(_make_null_palette_result())


@app.route('/api/plex/ultrablur/resolve')
def resolve_plex_ultrablur():
    """Resolve tmdb_id or imdb_id to ratingKey, then return UltraBlurColors.

    Returns palette format with blobs array plus legacy corner fields.
    """
    try:
        tmdb_id = request.args.get('tmdb_id')
        imdb_id = request.args.get('imdb_id')

        rating_key = None
        if tmdb_id:
            rating_key = _resolve_rating_key_by_guid('tmdb', tmdb_id)
        elif imdb_id:
            rating_key = _resolve_rating_key_by_guid('imdb', imdb_id)

        if not rating_key:
            return jsonify(_make_null_palette_result())

        colors = _fetch_ultrablur_colors(rating_key)
        return jsonify(colors)
    except Exception as e:
        logger.error(f"Error resolving UltraBlurColors: {e}")
        return jsonify(_make_null_palette_result())

_tmdb_colors_cache: dict = {}   # tmdb_id → {colors, ts}
_TMDB_COLORS_TTL = 24 * 3600   # 24 hours


def _extract_colors_from_image(image_bytes: bytes) -> dict:
    """Extract dominant palette colors from image bytes using Pillow.

    Uses median-cut quantization with hue-diversity selection: quantize to
    many colors, group by hue family, then pick the most dominant color from
    each distinct hue group.  This ensures vivid greens, blues, and warm
    tones all get representation instead of 5 shades of the same hue.

    Returns dict with:
      - format: "palette"
      - blobs: list of {color, x, y, weight} dicts (up to 5)
      - topLeft/topRight/bottomRight/bottomLeft: legacy hex strings mapped
        from the blob closest to each corner
    """
    import colorsys
    from collections import Counter
    from PIL import Image
    null_result = _make_null_palette_result()
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert('RGB')
        quant_img = img.resize((120, 80), Image.LANCZOS)

        # --- Step 1: quantize to 24 colors for fine-grained hue coverage ---
        quantized = quant_img.quantize(colors=24, method=Image.Quantize.MEDIANCUT)
        palette_data = quantized.getpalette()
        if not palette_data:
            return null_result

        quant_pixels = list(quantized.getdata())
        counts = Counter(quant_pixels)
        qw, qh = 120, 80
        total_pixels = qw * qh

        # Build color records with HSV info
        colors = []
        for idx, cnt in counts.most_common(24):
            r = palette_data[idx * 3]
            g = palette_data[idx * 3 + 1]
            b = palette_data[idx * 3 + 2]
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            colors.append({
                'rgb': (r, g, b),
                'count': cnt,
                'idx': idx,
                'hue': h,        # 0..1
                'sat': s,        # 0..1
                'val': v,        # 0..1
                'pct': cnt / total_pixels,
            })

        # --- Step 2: group by hue family ---
        # 6 hue buckets: red, yellow, green, cyan, blue, magenta
        # Plus a neutral bucket for low-saturation colors (grays/browns)
        def hue_bucket(c):
            if c['sat'] < 0.15 or c['val'] < 0.10:
                return 'neutral'
            h = c['hue']
            if h < 0.05 or h >= 0.92:
                return 'red'
            elif h < 0.12:
                return 'orange'
            elif h < 0.19:
                return 'yellow'
            elif h < 0.44:
                return 'green'
            elif h < 0.56:
                return 'cyan'
            elif h < 0.73:
                return 'blue'
            elif h < 0.84:
                return 'purple'
            else:
                return 'magenta'

        buckets: dict = {}
        for c in colors:
            b = hue_bucket(c)
            if b not in buckets:
                buckets[b] = []
            buckets[b].append(c)

        # Within each bucket, pick the best representative:
        # score by pixel count boosted by saturation and brightness
        for bucket_colors in buckets.values():
            for c in bucket_colors:
                c['score'] = c['count'] * (1.0 + c['sat'] * 1.5) * (0.5 + c['val'] * 0.5)

        # --- Step 3: pick 5 colors with hue diversity ---
        # Sort buckets by total pixel coverage (biggest families first)
        bucket_list = []
        for name, bucket_colors in buckets.items():
            total = sum(c['count'] for c in bucket_colors)
            # Best candidate from this bucket (highest score)
            best = max(bucket_colors, key=lambda c: c['score'])
            bucket_list.append({
                'name': name,
                'total': total,
                'best': best,
                'colors': sorted(bucket_colors, key=lambda c: c['score'], reverse=True),
            })
        bucket_list.sort(key=lambda b: b['total'], reverse=True)

        # Pick one color per hue bucket (up to 5), largest buckets first
        picked = []
        for bucket in bucket_list:
            if len(picked) >= 5:
                break
            picked.append(bucket['best'])

        # If < 5, fill with second-best from largest buckets
        if len(picked) < 5:
            for bucket in bucket_list:
                if len(picked) >= 5:
                    break
                for c in bucket['colors']:
                    if c not in picked:
                        # Ensure it's visually distinct from already-picked
                        too_close = False
                        for existing in picked:
                            dist = sum((a - b) ** 2 for a, b in zip(c['rgb'], existing['rgb'])) ** 0.5
                            if dist < 40:
                                too_close = True
                                break
                        if not too_close:
                            picked.append(c)
                            break

        # --- Step 4: spatial position — find where each color lives ---
        weight = round(1.0 / max(len(picked), 1), 2)
        blobs = []
        for p in picked:
            cx_sum, cy_sum, match_count = 0.0, 0.0, 0
            for py_i in range(qh):
                for px_i in range(qw):
                    if quant_pixels[py_i * qw + px_i] == p['idx']:
                        cx_sum += px_i
                        cy_sum += py_i
                        match_count += 1
            if match_count > 0:
                bx = round((cx_sum / match_count) / qw, 2)
                by = round((cy_sum / match_count) / qh, 2)
            else:
                bx, by = 0.5, 0.5

            blobs.append({
                'color': '#{:02x}{:02x}{:02x}'.format(*p['rgb']),
                'x': bx,
                'y': by,
                'weight': weight,
            })

        legacy = _map_blobs_to_corners(blobs)
        return {
            'format': 'palette',
            'blobs': blobs,
            **legacy,
        }
    except Exception as e:
        logger.error(f"Color extraction error: {e}")
        return null_result


def _map_blobs_to_corners(blobs: list) -> dict:
    """Map blobs to legacy corner fields by finding closest blob to each corner."""
    corner_positions = {
        'topLeft': (0.0, 0.0),
        'topRight': (1.0, 0.0),
        'bottomRight': (1.0, 1.0),
        'bottomLeft': (0.0, 1.0),
    }
    result = {}
    for corner, (cx, cy) in corner_positions.items():
        best = None
        best_dist = float('inf')
        for blob in blobs:
            d = ((blob['x'] - cx) ** 2 + (blob['y'] - cy) ** 2) ** 0.5
            if d < best_dist:
                best_dist = d
                best = blob
        result[corner] = best['color'] if best else None
    return result


def _make_null_palette_result() -> dict:
    """Return a null result in the new palette format."""
    return {
        'format': 'palette',
        'blobs': [],
        'topLeft': None,
        'topRight': None,
        'bottomRight': None,
        'bottomLeft': None,
    }


@app.route('/api/tmdb/colors/<tmdb_id>')
def get_tmdb_colors(tmdb_id):
    """Extract dominant palette colors from a TMDb backdrop image.

    Returns palette format with blobs array plus legacy corner fields:
    {format, blobs: [{color, x, y, weight}], topLeft, topRight, bottomRight, bottomLeft}
    """
    null_result = _make_null_palette_result()
    try:
        media_type = request.args.get('type', 'movie')
        cache_key = f"{media_type}:{tmdb_id}"

        # Check cache — invalidate legacy entries missing 'format' key
        cached = _tmdb_colors_cache.get(cache_key)
        if cached and (time.time() - cached['ts']) < _TMDB_COLORS_TTL:
            if cached['colors'].get('format') == 'palette':
                return jsonify(cached['colors'])
            # Legacy cached entry — fall through to re-extract

        tmdb_api_key = settings.get('apis.tmdb.api_key', '')
        if not tmdb_api_key:
            return jsonify(null_result)

        # Fetch movie/TV details for backdrop_path
        url = f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}"
        resp = requests.get(url, params={'api_key': tmdb_api_key}, timeout=10)
        if resp.status_code != 200:
            return jsonify(null_result)

        data = resp.json()
        image_path = data.get('backdrop_path') or data.get('poster_path')
        if not image_path:
            _tmdb_colors_cache[cache_key] = {'colors': null_result, 'ts': time.time()}
            return jsonify(null_result)

        # Fetch the image (w300 is plenty for color sampling — much faster to download)
        img_resp = requests.get(
            f"https://image.tmdb.org/t/p/w300{image_path}",
            timeout=10,
        )
        if img_resp.status_code != 200:
            return jsonify(null_result)

        colors = _extract_colors_from_image(img_resp.content)
        _tmdb_colors_cache[cache_key] = {'colors': colors, 'ts': time.time()}
        return jsonify(colors)

    except Exception as e:
        logger.error(f"Error extracting TMDb colors: {e}")
        return jsonify(null_result)


_CLEARLOGO_NO_STORE = {'Cache-Control': 'no-store'}


@app.route('/api/clearlogo/<tmdb_id>')
def get_clearlogo(tmdb_id):
    """Fetch clearlogo from TMDB images API (uses shared 24h cache)."""
    try:
        # v345: only movie|tv reaches the TMDb path (anything else is a movie lookup, as the default was).
        media_type = request.args.get('type', 'movie')
        if media_type not in ('movie', 'tv'):
            media_type = 'movie'
        # v344: a title with no TMDb id (the client sent 'None', 'null', '' or junk) has no logo: answer that, no error.
        # v345: ASCII digits only (str.isdigit accepts '²' and other digits int() rejects: a 500).
        raw_id = str(tmdb_id or '').strip()
        if not (raw_id.isascii() and raw_id.isdigit()) or int(raw_id) <= 0:
            return jsonify({'clearlogo_url': None}), 200, _CLEARLOGO_NO_STORE
        tmdb_id_int = int(raw_id)
        logo_path = _fetch_one_logo(tmdb_id_int, media_type, raise_errors=True)
        # cw-logo: never cached by the browser (an empty answer must not outlive the server's own cache).
        if logo_path:
            clearlogo_url = f"https://image.tmdb.org/t/p/original{logo_path}"
            return jsonify({'clearlogo_url': clearlogo_url}), 200, _CLEARLOGO_NO_STORE
        return jsonify({'clearlogo_url': None}), 200, _CLEARLOGO_NO_STORE  # no logo isn't an error (no console 404)
    except Exception as e:
        logger.error(f"Error fetching clearlogo from TMDB: {e}")
        return jsonify({'clearlogo_url': None}), 500, _CLEARLOGO_NO_STORE


# ---------------------------------------------------------------------------
# Batch clearlogo endpoint — for Explore tiles
# ---------------------------------------------------------------------------

_logo_cache: Dict[str, Optional[str]] = {}
_logo_cache_ts: Dict[str, float] = {}
_LOGO_CACHE_TTL = 86400  # 24 hours
_LOGO_CACHE_MAX = 500


def _fetch_one_logo(tmdb_id: int, media_type: str, raise_errors: bool = False) -> Optional[str]:
    """Fetch best logo file_path for a single TMDb ID (with 24h cache)."""
    import time as _time
    cache_key = f"{media_type}:{tmdb_id}"
    now = _time.time()
    if cache_key in _logo_cache and (now - _logo_cache_ts.get(cache_key, 0)) < _LOGO_CACHE_TTL:
        return _logo_cache[cache_key]

    api_key = settings.get('apis.tmdb.api_key') or Config.TMDB_API_KEY
    if not api_key:
        return None
    try:
        resp = requests.get(
            f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}/images",
            params={'api_key': api_key, 'include_image_language': 'en,null'},
            timeout=8,
        )
        if resp.status_code == 404:
            resp_logos = []  # no such title: a real "no logo", cached
        else:
            resp.raise_for_status()
            resp_logos = resp.json().get('logos', [])
        logos = resp_logos

        # Prefer English PNG, then English any, then any PNG, then any
        en = [l for l in logos if l.get('iso_639_1') == 'en']
        pool = en if en else logos
        png = [l for l in pool if (l.get('file_path') or '').lower().endswith('.png')]
        png.sort(key=lambda x: x.get('vote_average', 0), reverse=True)
        others = [l for l in pool if not (l.get('file_path') or '').lower().endswith('.png')]
        others.sort(key=lambda x: x.get('vote_average', 0), reverse=True)
        best = (png + others)[0] if (png or others) else None
        path = best['file_path'] if best else None
    except Exception:
        # A failed lookup (timeout, TMDb 5xx) is not "no logo": never cached (a cached None hid the logo for 24h in
        # that worker, cw-logo). /api/clearlogo answers it as an error so the sheet retries; the batch gets None.
        if raise_errors:
            raise
        return None

    # Evict expired entries; enforce max size
    if len(_logo_cache) >= _LOGO_CACHE_MAX:
        expired = [k for k, ts in list(_logo_cache_ts.items()) if now - ts >= _LOGO_CACHE_TTL]
        for k in expired:
            _logo_cache.pop(k, None)
            _logo_cache_ts.pop(k, None)
        if len(_logo_cache) >= _LOGO_CACHE_MAX:
            oldest = sorted(_logo_cache_ts, key=_logo_cache_ts.get)
            for k in oldest[:len(_logo_cache) - _LOGO_CACHE_MAX + 1]:
                _logo_cache.pop(k, None)
                _logo_cache_ts.pop(k, None)
    _logo_cache[cache_key] = path
    _logo_cache_ts[cache_key] = now
    return path


def _cached_logo(tmdb_id: int, media_type: str):
    """(known, file_path) from the logo cache, no network: known False when it isn't cached (or expired)."""
    key = f"{media_type}:{tmdb_id}"
    if key in _logo_cache and (time.time() - _logo_cache_ts.get(key, 0)) < _LOGO_CACHE_TTL:
        return True, _logo_cache[key]
    return False, None


_LOGO_WARM_POOL = None
_LOGO_WARM_LOCK = threading.Lock()
_logo_warming: set = set()
LOGO_WARM_WORKERS = 4


def _warm_logos(pairs, logo_size: str = 'w300'):
    """Background: resolve these (tmdb_id, media_type) logos into the cache and pull their logo image into the
    small image LRU, a bounded pool, each id once at a time. Returns {pair: future}."""
    global _LOGO_WARM_POOL
    from concurrent.futures import ThreadPoolExecutor
    out = {}
    with _LOGO_WARM_LOCK:
        if _LOGO_WARM_POOL is None:
            _LOGO_WARM_POOL = ThreadPoolExecutor(max_workers=LOGO_WARM_WORKERS, thread_name_prefix='logo-warm')
        for tid, mtype in pairs:
            if (tid, mtype) in _logo_warming:
                continue
            _logo_warming.add((tid, mtype))

            def job(tid=tid, mtype=mtype):
                try:
                    path = _fetch_one_logo(tid, mtype)
                    if path:
                        for size in {logo_size, 'original'}:
                            url = f"https://image.tmdb.org/t/p/{size}{path}"
                            if not _tmdb_img_mem_get(url):
                                st, ct, body = _img_fetch(url)
                                if st == 200 and body:
                                    _tmdb_img_mem_put(url, ct, body)
                    return path
                except Exception:  # noqa: BLE001 - a warm only
                    return None
                finally:
                    with _LOGO_WARM_LOCK:
                        _logo_warming.discard((tid, mtype))
            out[(tid, mtype)] = _LOGO_WARM_POOL.submit(job)
    return out


# ---------------------------------------------------------------------------
# TMDb Discover — paginated discover proxy for Vibe Engine "Something New"
# ---------------------------------------------------------------------------
_tmdb_discover_cache: Dict[str, tuple] = {}   # cache_key → (timestamp, data)
_TMDB_DISCOVER_CACHE_TTL = 15 * 60            # 15 minutes


# Hero Content — shared logic
_hero_result_cache: dict = {}   # keyed by plex_url → {'movies': [...], 'boost': bool, 'ts': float}
_HERO_RESULT_TTL = 120          # 2-minute cache — Plex data doesn't change rapidly

def _build_hero_movies():
    """Core hero content logic — shared by /api/hero/content and screensaver.

    Returns (movies_list, boost_mode_bool).
    Raises on error (caller should catch).
    """
    # Read hero settings
    plex = get_plex_for_request()

    # Cache keyed by Plex server URL so different users' servers don't collide
    cache_key = getattr(plex, 'plex_url', '') or 'global'
    cached = _hero_result_cache.get(cache_key)
    if cached and (time.time() - cached['ts']) < _HERO_RESULT_TTL:
        return cached['movies'], cached['boost']
    section_id = settings.get('ui.hero.library_section_id', 0)
    limit = _hero_source.clamp_limit(settings.get('ui.hero.limit', 10))   # v237: 5-30
    boost = settings.get('ui.hero.boost_popular_titles', False)
    pop_source = settings.get('ui.hero.popularity_source', 'tmdb')

    # Minimal mode, nothing picked: the movie library with the most items
    # (Plex's "default" movie section can be a tiny one, e.g. '3D').
    if not section_id:
        section_id = _largest_movie_section_id(plex)

    # If no section configured, use default movie section
    if not section_id:
        health = plex.health_check()
        section_id = health.get('default_movie_section_id')
        if not section_id:
            return [], False

    # Parse excluded genres (comma/newline separated, case-insensitive)
    excluded_genres = {g.lower() for g in _hero_source.excluded(settings.get('ui.hero.excluded_genres', []))}   # v240
    if excluded_genres:
        logger.debug(f"Hero excluded genres: {excluded_genres}")

    # Max-age date filter (always applied)
    max_age_days = settings.get('ui.hero.max_age_days', 30)
    minimal_kiosk = True
    if minimal_kiosk:
        # Web kiosk (#12): the selected library's newest items, however old,
        # so a library with items never shows an empty screen.
        max_age_days = 0

    # Fetch from Plex — boost mode needs a larger pool
    if boost:
        fetch_limit = max(limit * 5, 100)
    else:
        fetch_limit = limit * 3 if (excluded_genres or max_age_days) else limit

    # v237: Settings > Home screen 'Most popular' (cached TMDb ranking, rebuilt daily).
    popular = _hero_source.current()['source'] == 'popular'
    if popular:
        limit = _hero_source.clamp_limit(limit)
        max_age_days, boost = 0, False
        keys = _hero_source.ranked_keys(str(section_id))
        items = []
        if keys:
            try:
                pool = (plex.get_all_movies(int(section_id), sort='titleSort', limit=_hero_source.POOL_MAX) or {}).get('movies') or []
            except Exception as e:
                logger.warning(f"Hero: popular lookup failed: {e}")
                pool = []
            by_key = {str(it.get('ratingKey') or it.get('rating_key') or ''): it for it in pool if it.get('artPath')}
            items = [by_key[k] for k in keys if k in by_key]
        if not items:
            popular = False   # no ranking yet: the newest movies until it's built
    if popular:
        pass
    elif minimal_kiosk:
        # Web kiosk (#12): the library's newest movies by date added. Plex's
        # /recentlyAdded applies its own recency window (it returned 2 items on
        # :5002, so the slideshow had almost nothing to rotate through). Only
        # items with backdrop art can be shown.
        fetch_limit = max(limit * 3, 30) if not excluded_genres else max(limit * 10, 200)   # v240: fill after exclusions
        try:
            items = (plex.get_all_movies(int(section_id), sort='addedAt:desc', limit=fetch_limit) or {}).get('movies') or []
        except Exception as e:
            logger.warning(f"Hero: newest movies lookup failed: {e}")
            items = []
        items = [it for it in items if it.get('artPath')]
    else:
        items = plex.get_recently_added(section_id=section_id, limit=fetch_limit)
    logger.debug(f"Hero fetched {len(items)} items from Plex (boost={boost})")

    # Date filter: only keep movies added within max_age_days
    if max_age_days and max_age_days > 0:
        cutoff = time.time() - (max_age_days * 24 * 3600)
        before_count = len(items)
        items = [it for it in items if (it.get('added_at') or it.get('addedAt') or 0) >= cutoff]
        logger.info(f"Hero {max_age_days}-day filter: {before_count} -> {len(items)}")

    # Filter out excluded genres (applies in both modes)
    if excluded_genres:
        tmdb_genres = _hero_source.cached_genres(str(section_id))
        filtered = []
        for item in items:
            # v240: Plex's genres plus the TMDb genres cached by the ranking build
            item_genres = {g.lower() for g in (item.get('genres') or [])} | {
                g.lower() for g in tmdb_genres.get(str(item.get('rating_key') or item.get('ratingKey') or ''), [])}
            matched = item_genres & excluded_genres
            if matched:
                logger.debug(f"Hero excluded: '{item['title']}' matched genre(s): {matched}")
                continue
            filtered.append(item)
        logger.info(f"Hero genre filter: {len(items)} -> {len(filtered)} after excluding {excluded_genres}")
        items = filtered

    # Boost mode: enrich + sort by popularity
    if boost and items:
        if pop_source == 'imdb':
            enrich_hero_imdb(items)
        else:
            enrich_hero_tmdb(items)

        items.sort(key=lambda it: (
            -(it.get('_pop_votes') or 0),
            -(it.get('_pop_rating') or 0),
            -(it.get('added_at') or it.get('addedAt') or 0),
            (it.get('title') or '').lower(),
        ))

        logger.info(f"Hero boost final pool ({pop_source}, {len(items)} candidates):")
        for i, it in enumerate(items[:limit]):
            logger.info(
                f"  #{i+1} {it['title']} ({it.get('year')}) — "
                f"votes={it.get('_pop_votes', 0)}, rating={it.get('_pop_rating', 0)}, "
                f"addedAt={it.get('added_at') or it.get('addedAt', 0)}"
            )

    # Trim to requested limit
    items = items[:limit]

    # Fetch TMDb backdrop paths for movies that have tmdb_ids (parallel)
    tmdb_api_key = settings.get('apis.tmdb.api_key', '')
    tmdb_backdrops = {}
    if tmdb_api_key:
        needs_fetch = []
        for item in items:
            tid = item.get('tmdb_id')
            if tid:
                pop_cached = _get_cached_popularity(f"tmdb:{tid}")
                if pop_cached and pop_cached.get('backdrop_path'):
                    tmdb_backdrops[tid] = pop_cached['backdrop_path']
                else:
                    needs_fetch.append(tid)

        def _fetch_tmdb_backdrop(tid):
            try:
                resp = requests.get(
                    f"https://api.themoviedb.org/3/movie/{tid}",
                    params={'api_key': tmdb_api_key},
                    timeout=5,
                )
                if resp.status_code == 200:
                    bp = resp.json().get('backdrop_path')
                    if bp:
                        return tid, bp
            except Exception:
                pass
            return tid, None

        if needs_fetch:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=5) as pool:
                for tid, bp in pool.map(_fetch_tmdb_backdrop, needs_fetch):
                    if bp:
                        tmdb_backdrops[tid] = bp

    # Build response with proxy image URLs
    movies = []
    for item in items:
        if item.get('type', 'movie') != 'movie' and not minimal_kiosk:
            continue
        movie = {
            'rating_key': item['rating_key'],
            'title': item['title'],
            'year': item.get('year'),
            'tmdb_id': item.get('tmdb_id'),
            'imdb_id': item.get('imdb_id'),
            'summary': item.get('summary', ''),
            'content_rating': item.get('content_rating', ''),
            'duration': item.get('duration', 0),
            'rating': item.get('rating'),
            'audience_rating': item.get('audienceRating'),
            'genres': item.get('genres', []),
            'added_at': item.get('added_at', 0),
            'poster_url': f"/api/img/plex?url={item['thumbPath']}" if item.get('thumbPath') else None,
            'backdrop_url': (f"/api/img/plex?url={item['artPath']}" + ('&w=1920' if minimal_kiosk else ''))
                            if item.get('artPath') else None,
            'clearlogo_url': f"/api/img/plex?url={item['clearLogoPath']}" if item.get('clearLogoPath') else None,
            'tmdb_backdrop_url': f"/api/img/tmdb?path={tmdb_backdrops[item.get('tmdb_id')]}&size=original" if item.get('tmdb_id') and item.get('tmdb_id') in tmdb_backdrops else None,
        }
        movies.append(movie)

    # Cache the result for subsequent requests (keyed by plex_url)
    _hero_result_cache[cache_key] = {'movies': movies, 'boost': boost, 'ts': time.time()}

    return movies, boost


_HERO_URL_FIELDS = ('poster_url', 'backdrop_url', 'clearlogo_url', 'tmdb_backdrop_url')


def _hero_movies_for_request(movies):
    """Copy hero movies with root-relative image URLs prefixed by request.script_root.

    _build_hero_movies() caches root-relative paths so the cache is request
    independent; the prefix is added per response so sub-path installs work.
    """
    root = (request.script_root or '').rstrip('/')
    out = []
    for m in movies:
        m = dict(m)
        for key in _HERO_URL_FIELDS:
            val = m.get(key)
            if isinstance(val, str) and val.startswith('/') and not val.startswith('//'):
                m[key] = f"{root}{val}"
        out.append(m)
    return out


_largest_section_cache: Dict[str, Any] = {}
_LARGEST_SECTION_TTL = 600


def _largest_movie_section_id(plex) -> int:
    """The id of the movie library with the most items (0 if none answers).
    Cached for 10 minutes per Plex server."""
    key = getattr(plex, 'plex_url', '') or 'global'
    hit = _largest_section_cache.get(key)
    if hit and time.time() - hit['ts'] < _LARGEST_SECTION_TTL:
        return hit['id']
    from app import home_rails as _hr
    best, best_n = 0, -1
    try:
        movie_secs = [sec for sec in (_hr._sections(plex) or []) if sec.get('type') == 'movie']
    except Exception as e:
        logger.warning(f"Hero: library list failed: {e}")
        movie_secs = []
    for sec in movie_secs:
        try:
            n = int((plex.get_all_movies(int(sec['id']), limit=1) or {}).get('total') or 0)
        except Exception:
            continue
        if n > best_n:
            best, best_n = int(sec['id']), n
    if best:
        _largest_section_cache[key] = {'id': best, 'ts': time.time()}
    return best


# Web kiosk library (Settings > Kiosk): which movie library the slideshow
# uses. Stored in prod's own setting (ui.hero.library_section_id).
@app.route('/api/home/kiosk', methods=['GET', 'PUT'])
def home_kiosk_library():
    err = _require_auth()
    if err:
        return err
    user = _get_current_user()
    if not user or not user.get('is_admin'):
        return jsonify({'error': 'Admin access required'}), 403
    from app import home_rails as _hr
    plex = get_plex_for_request()
    libs = []
    if plex is not None and getattr(plex, 'is_configured', False):
        libs = [{'id': str(s['id']), 'title': s.get('title', '')}
                for s in (_hr._sections(plex) or []) if s.get('type') == 'movie']
    if request.method == 'PUT':
        body = request.get_json(silent=True) or {}
        sid = str(body.get('id') or '').strip()[:32]
        if not sid or sid not in {l['id'] for l in libs}:
            return jsonify({'error': 'Choose a movie library'}), 400
        settings.update({'ui': {'hero': {'library_section_id': int(sid)}}})
        _hero_result_cache.clear()
    current = settings.get('ui.hero.library_section_id', 0) or 0
    if not current and libs:
        current = _largest_movie_section_id(plex)
    if not current and libs:
        try:
            current = (plex.health_check() or {}).get('default_movie_section_id') or 0
        except Exception:
            current = 0
    return jsonify({'id': str(current) if current else '', 'libraries': libs})


# Hero Content Endpoints
@app.route('/api/hero/content')
def get_hero_content():
    """Get hero content for the kiosk home page.
    
    Returns dynamic content from _build_hero_movies().
    Background refresh runs only from the scheduler, never from a request.
    """
    try:
        # Return dynamic content (no refresh or healing from request)
        movies, boost = _build_hero_movies()
        return jsonify({
            'success': True,
            'movies': _hero_movies_for_request(movies),
            'boost_mode': boost
        })
    except Exception as e:
        logger.error(f"Error building hero content: {e}")
        return jsonify({'success': False, 'error': _public_error(e)}), 500


# =============================================================================
# Kiosk Settings
# =============================================================================


# =============================================================================
# Weather API
# =============================================================================

_weather_cache: dict = {}  # {"data": ..., "ts": float}
_WEATHER_CACHE_TTL = 900   # 15 minutes


# =============================================================================
# Sports API (MLB Stats)
# =============================================================================

_sports_cache: dict = {}   # {cache_key: {"data": ..., "ts": float}}
_SPORTS_CACHE_TTL_IDLE = 900   # 15 min when no live game
_SPORTS_CACHE_TTL_LIVE = 10    # 10 seconds during a live game (teamtracker uses 5s)

# ESPN scoreboard API — same source HA TeamTracker uses. Free, no auth.
# Map user-facing league codes to the (sport, league) path segments used
# by the ESPN site API.
_ESPN_LEAGUE_MAP: dict = {
    'MLB':   ('baseball', 'mlb'),
    'NFL':   ('football', 'nfl'),
    'NBA':   ('basketball', 'nba'),
    'WNBA':  ('basketball', 'wnba'),
    'NHL':   ('hockey', 'nhl'),
    'NCAAF': ('football', 'college-football'),
    'NCAAM': ('basketball', 'mens-college-basketball'),
    'NCAAW': ('basketball', 'womens-college-basketball'),
    'MLS':   ('soccer', 'usa.1'),
    'EPL':   ('soccer', 'eng.1'),
    'UCL':   ('soccer', 'uefa.champions'),
}

_ESPN_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 11_6) AppleWebKit/605.1.15 '
    '(KHTML, like Gecko) Version/15.0 Safari/605.1.15'
)


# Teams-list cache: maps "{sport}:{league}" to a list of {id, abbr, slug, display}
# records pulled once from ESPN and reused forever.
_espn_teams_cache: dict = {}


# =============================================================================
# News API (RSS)
# =============================================================================

_news_cache: dict = {}   # {feed_url: {"data": ..., "ts": float}}
_NEWS_CACHE_TTL = 900    # 15 minutes


# =============================================================================
# Plex Health & Image Proxy
# =============================================================================


_PLEX_IMG_PATH = re.compile(
    r'/library/(?:metadata|collections)/[0-9]+/(?:thumb|art|clearLogo|banner|composite|poster)(?:/[0-9]+)?'
    r'|/library/sections/[0-9]+/composite/[0-9]+',
    re.ASCII)
_PLEX_NO_STORE = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'}
# A served image may be kept by this browser for a day (never by a shared
# cache), so the kiosk and the detail popup don't re-download every poster,
# backdrop and logo. Vary: Cookie so a browser never hands one account's copy
# to another. Errors and refusals stay no-store.
_PLEX_IMG_CACHE = {'Cache-Control': 'private, max-age=86400', 'X-Content-Type-Options': 'nosniff', 'Vary': 'Cookie'}
_PLEX_IMG_TYPES = frozenset({'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/avif'})
_PLEX_IMG_MAX_BYTES = 20 * 1024 * 1024


def _plex_image_path(raw: str):
    """The Plex library image path to fetch, or None. Anything with '..', a
    backslash or a leftover percent sign (encoded or double-encoded) is refused.
    A photo-transcode URL is accepted only when its inner url is itself a
    library image path."""
    from urllib.parse import parse_qs, urlsplit
    raw = raw or ''
    if raw.startswith('/photo/:/transcode?'):
        inner = parse_qs(urlsplit(raw).query).get('url', [''])
        if len(inner) != 1:
            return None
        raw = inner[0]
    if '..' in raw or '\\' in raw or '%' in raw:
        return None
    return raw if _PLEX_IMG_PATH.fullmatch(raw) else None


# Plex's own people photos: full-size originals (~0.3-0.5 MB each). Only this
# exact host and shape is accepted, and only as a small transcode through the
# user's Plex server (the token goes to that server only, never to plex.tv).
_PLEX_PEOPLE_URL = re.compile(r'https://metadata-static\.plex\.tv/[0-9a-f]/people/[0-9a-f]{32}\.(?:jpe?g|png)', re.I)
PEOPLE_THUMB_MAX = 400


@app.route('/api/img/plex')
def img_plex_proxy():
    """Secure proxy for Plex images. Never exposes PLEX_TOKEN to the browser.

    Usage: /api/img/plex?url=/library/metadata/12345/thumb/1234567890

    Optional w/h params request a resized copy via Plex's photo transcoder.
    Plex serves full-resolution originals (~1MB per poster) otherwise, which
    is wasteful for small thumbnails/grid cards — transcoded copies are ~15KB.
    """
    from flask import Response
    plex_path = request.args.get('url', '')

    if not plex_path:
        return Response('Missing url parameter', status=400, mimetype='text/plain', headers=_PLEX_NO_STORE)

    people = bool(_PLEX_PEOPLE_URL.fullmatch(plex_path.strip()))
    if people:
        plex_path = plex_path.strip()
    else:
        # Security: only Plex's own library image paths, never an outside URL.
        plex_path = _plex_image_path(plex_path)
        if not plex_path:
            return Response('Not a Plex image path', status=400, mimetype='text/plain', headers=_PLEX_NO_STORE)

    # Optional resize via Plex photo transcoder (clamped to sane bounds)
    def _clamp_dim(raw):
        try:
            v = int(raw)
        except (TypeError, ValueError):
            return None
        # 2560: the desktop sheet's art at DPR >= 2 (2560x1440, v341s); one side alone still fits a 2000 box.
        return max(16, min(v, 2560)) if v > 0 else None

    req_w = _clamp_dim(request.args.get('w'))
    req_h = _clamp_dim(request.args.get('h'))
    if people:
        # People photos only ever as a thumbnail, never the original.
        if not (req_w or req_h):
            return 'Size required', 400
        req_w = min(req_w, PEOPLE_THUMB_MAX) if req_w else None
        req_h = min(req_h, PEOPLE_THUMB_MAX) if req_h else None

    # Try user's Plex first, fall back to global
    _user_plex = get_plex_for_request()
    plex_url = _user_plex.plex_url if _user_plex else settings.get('plex.url')
    plex_token = _user_plex.plex_token if _user_plex else settings.get('plex.token')

    if not plex_url or not plex_token:
        return Response('Plex not configured', status=503, mimetype='text/plain', headers=_PLEX_NO_STORE)

    try:
        original_url = f"{plex_url}{plex_path}"
        if req_w or req_h:
            # Plex's photo transcoder needs both width and height. With only
            # one given, fit inside a box twice as long the other way
            # (minSize=0), so the requested side is the one that limits.
            from urllib.parse import quote
            fit = 0 if not (req_w and req_h) else 1
            w = req_w or min(2000, req_h * 2)
            h = req_h or min(2000, req_w * 2)
            full_url = (f"{plex_url}/photo/:/transcode?minSize={fit}&upscale=0"
                        f"&width={w}&height={h}&url={quote(plex_path, safe='')}")
        else:
            full_url = original_url
        resp = requests.get(
            full_url,
            headers={'X-Plex-Token': plex_token},
            timeout=15,
            stream=True,
            # Never follow a redirect: it would carry the Plex token to another host.
            allow_redirects=False,
        )
        if resp.status_code != 200 and full_url != original_url and not people:
            # Transcoder refused: serve the original rather than no image.
            resp.close()
            resp = requests.get(original_url, headers={'X-Plex-Token': plex_token}, timeout=15, stream=True,
                                allow_redirects=False)
        try:
            if 300 <= resp.status_code < 400:
                return Response('Redirect refused', status=502, mimetype='text/plain', headers=_PLEX_NO_STORE)

            if resp.status_code != 200:
                # Never cached: the reply can depend on who is signed in.
                return Response('Image not found', status=404, mimetype='text/plain', headers=_PLEX_NO_STORE)

            # Only ever answer with an image; anything else from upstream is refused.
            ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if ctype not in _PLEX_IMG_TYPES:
                return Response('Not an image', status=502, mimetype='text/plain', headers=_PLEX_NO_STORE)

            too_big = Response('Image too large', status=502, mimetype='text/plain', headers=_PLEX_NO_STORE)
            try:
                if int(resp.headers.get('Content-Length') or 0) > _PLEX_IMG_MAX_BYTES:
                    return too_big
            except ValueError:
                pass
            body = bytearray()
            for chunk in resp.iter_content(chunk_size=65536):
                body += chunk
                if len(body) > _PLEX_IMG_MAX_BYTES:
                    return too_big
            return Response(bytes(body), content_type=ctype, headers=_PLEX_IMG_CACHE)
        finally:
            resp.close()
    except requests.RequestException as e:
        logger.error(f"Plex image proxy error: {e}")
        return Response('Error fetching image', status=502, mimetype='text/plain', headers=_PLEX_NO_STORE)

_TVDB_ART = 'https://artworks.thetvdb.com'
IMG_PROXY_MAX_BYTES = 10 * 1024 * 1024          # one image through /api/img/tmdb, at most


class _ImgTooLarge(Exception):
    pass


# cw-logo: one pooled keep-alive session for upstream images (a new Session per image paid a TLS handshake on every
# first fetch), and a small in-memory LRU of small TMDb images (logos, ~10-60 KB) so a warmed logo is served at once.
from collections import OrderedDict  # noqa: E402
_IMG_SESSION_LOCAL = threading.local()
_TMDB_IMG_MEM: 'OrderedDict[str, tuple]' = OrderedDict()
_TMDB_IMG_MEM_LOCK = threading.Lock()
TMDB_IMG_MEM_ITEM_MAX = 256 * 1024
TMDB_IMG_MEM_TOTAL_MAX = 24 * 1024 * 1024


def _img_session() -> requests.Session:
    """This thread's pooled session (rebuilt if requests.Session itself was replaced, e.g. by a test double)."""
    held = getattr(_IMG_SESSION_LOCAL, 'held', None)
    if held is None or held[0] is not requests.Session:
        sess = requests.Session()
        sess.trust_env = False
        held = (requests.Session, sess)
        _IMG_SESSION_LOCAL.held = held
    return held[1]


def _tmdb_img_mem_get(url: str):
    with _TMDB_IMG_MEM_LOCK:
        hit = _TMDB_IMG_MEM.get(url)
        if hit:
            _TMDB_IMG_MEM.move_to_end(url)
        return hit


def _tmdb_img_mem_put(url: str, ctype: str, body: bytes) -> None:
    if not body or len(body) > TMDB_IMG_MEM_ITEM_MAX:
        return
    with _TMDB_IMG_MEM_LOCK:
        _TMDB_IMG_MEM[url] = (ctype, body)
        _TMDB_IMG_MEM.move_to_end(url)
        total = sum(len(b) for _, b in _TMDB_IMG_MEM.values())
        while total > TMDB_IMG_MEM_TOTAL_MAX and _TMDB_IMG_MEM:
            _, (_, b) = _TMDB_IMG_MEM.popitem(last=False)
            total -= len(b)


def _img_fetch(url: str):
    """(status, content type, body) for one upstream image: no proxy env, no redirects, streamed and
    capped at IMG_PROXY_MAX_BYTES (a bigger Content-Length is refused before reading; a body that runs
    past the cap is cut off). Raises _ImgTooLarge or requests.RequestException."""
    sess = _img_session()
    if sess is not None:
        resp = sess.get(url, timeout=15, allow_redirects=False, stream=True)
        try:
            ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if resp.status_code != 200 or not ctype.startswith('image/'):
                return resp.status_code, ctype, b''
            try:
                if int(resp.headers.get('Content-Length') or 0) > IMG_PROXY_MAX_BYTES:
                    raise _ImgTooLarge()
            except ValueError:
                pass
            buf, n = [], 0
            for chunk in resp.iter_content(chunk_size=65536):
                n += len(chunk)
                if n > IMG_PROXY_MAX_BYTES:
                    raise _ImgTooLarge()
                buf.append(chunk)
            return 200, ctype, b''.join(buf)
        finally:
            resp.close()


def _img_response(url: str, label: str):
    from flask import Response
    hit = _tmdb_img_mem_get(url) if label == 'TMDb' else None
    if hit:
        return Response(hit[1], content_type=hit[0], headers={'Cache-Control': 'public, max-age=604800'})
    try:
        status, ctype, body = _img_fetch(url)
    except _ImgTooLarge:
        logger.warning('%s image proxy: upstream image over %d bytes refused', label, IMG_PROXY_MAX_BYTES)
        return 'Image too large', 502
    except requests.RequestException as e:
        logger.error('%s image proxy error: %s', label, type(e).__name__)
        return 'Error fetching image', 502
    if status != 200 or not body:
        return 'Image not found', 404
    if label == 'TMDb':
        _tmdb_img_mem_put(url, ctype, body)
    return Response(body, content_type=ctype, headers={'Cache-Control': 'public, max-age=604800'})


def _img_tvdb(path: str):
    """One TheTVDB artwork image through the proxy: the host is fixed, the
    path is a plain image path (no '..', '//', query or odd characters), a
    redirect is not followed and only an image answer is passed on."""
    if ('..' in path or '//' in path or len(path) > 300
            or not re.fullmatch(r'/[A-Za-z0-9/_\-.]+', path)):
        return 'Invalid path', 400
    return _img_response(_TVDB_ART + path, 'TheTVDB')


@app.route('/api/img/tmdb')
def img_tmdb_proxy():
    """Proxy for TMDb images. Caches aggressively since TMDb images rarely change.

    Usage: /api/img/tmdb?path=/xYz123.jpg&size=w500
    TheTVDB episode images (TV Calendar): /api/img/tmdb?host=tvdb&path=/banners/....jpg
    (artworks.thetvdb.com only, same path rules; no redirects, images only).
    """
    tmdb_path = request.args.get('path', '')
    size = request.args.get('size', 'w500')

    if not tmdb_path:
        return 'Missing path parameter', 400

    # Security: only allow image-like paths
    if not tmdb_path.startswith('/') or not any(tmdb_path.lower().endswith(ext) for ext in ('.jpg', '.jpeg', '.png', '.webp')):
        return 'Invalid path', 400

    if request.args.get('host') == 'tvdb':
        return _img_tvdb(tmdb_path)

    # Validate size parameter
    # w45/w300: TMDb's logo sizes (phones ask for logos at w300; it fell back to w500 before, a bigger first fetch).
    valid_sizes = {'w45', 'w92', 'w154', 'w185', 'w300', 'w342', 'w500', 'w780', 'w1280', 'original'}
    if size not in valid_sizes:
        size = 'w500'

    if '..' in tmdb_path or '//' in tmdb_path or len(tmdb_path) > 300:
        return 'Invalid path', 400
    return _img_response(f"https://image.tmdb.org/t/p/{size}{tmdb_path}", 'TMDb')


# ---------------------------------------------------------------------------
# wl-images (trial): local copies of Watchlist items' sheet backdrop (original) and clearlogo (app/wl_images.py)
# ---------------------------------------------------------------------------
_wl_store_obj = None
_wl_store_lock = threading.Lock()


def _wl_resolve(type_: str, tmdb_id: int) -> dict:
    """The TMDb URLs of a title's sheet backdrop and clearlogo, both at original size (None: it has none). With a
    logo the backdrop is the textless one (no language, highest vote, then widest: the logo never sits over a second
    title); backdrop_path only when no textless image exists (v348, Designer). The bytes are stored as downloaded."""
    api_key = settings.get('apis.tmdb.api_key') or Config.TMDB_API_KEY
    if not api_key:
        raise RuntimeError('no TMDb key')
    base = (settings.get('apis.tmdb.base_url', '') or 'https://api.themoviedb.org/3').rstrip('/')
    r = requests.get(f"{base}/{type_}/{tmdb_id}", params={'api_key': api_key}, timeout=10)
    r.raise_for_status()
    bd = (r.json() or {}).get('backdrop_path')
    logo = _fetch_one_logo(tmdb_id, type_, raise_errors=True)
    textless = False
    if logo:
        ri = requests.get(f"{base}/{type_}/{tmdb_id}/images",
                          params={'api_key': api_key, 'include_image_language': 'null'}, timeout=10)
        ri.raise_for_status()
        pick = _wl_textless((ri.json() or {}).get('backdrops') or [])
        if pick:
            bd, textless = pick, True
    img = 'https://image.tmdb.org/t/p'
    return {'backdrop': f"{img}/original{bd}" if bd else None, 'logo': f"{img}/original{logo}" if logo else None,
            'backdrop_textless': textless}


def _wl_textless(backdrops: list) -> Optional[str]:
    """The textless backdrop (iso_639_1 null) with the highest vote, or None."""
    cands = [b for b in backdrops if b.get('iso_639_1') in (None, '') and b.get('file_path')]
    if not cands:
        return None
    cands.sort(key=lambda b: (b.get('vote_average') or 0, b.get('vote_count') or 0, b.get('width') or 0), reverse=True)
    return cands[0]['file_path']


def _wl_download(url: str) -> bytes:
    status, ctype, body = _img_fetch(url)
    if status != 200 or not body:
        raise RuntimeError(f'upstream {status}')
    return body


def _wl_store():
    global _wl_store_obj
    with _wl_store_lock:
        if _wl_store_obj is None:
            from app.wl_images import WlImageStore
            _wl_store_obj = WlImageStore(_wl_resolve, _wl_download)
            # v350: the reconcile (a directory walk and the cap) runs off the request path: the first sheet open after
            # a start never waits on it (Designer NO on ece4395c: a cold open's backdrop came 1.3 s late).
            obj = _wl_store_obj
            def _reconcile():
                try:
                    obj.reconcile()
                except Exception as e:
                    logger.warning(f"wl-images reconcile failed: {e}")
            threading.Thread(target=_reconcile, name='wl-images-reconcile', daemon=True).start()
        return _wl_store_obj


def _wl_url(type_: str, tmdb_id: int, kind: str) -> str:
    """The URL a client requests. `r` is the cache revision (app.wl_images.URL_REV): distinct from the unversioned
    v348–v350 URLs a browser may still hold as immutable. `w` is added by the client for a phone copy."""
    from app.wl_images import URL_REV
    base = (app.config.get('URL_BASE') or '').rstrip('/')
    return f"{base}/api/wl-image/{type_}/{tmdb_id}/{kind}?r={URL_REV}"


def _wl_enabled() -> bool:
    """LUMA_WL_IMAGES=0: the kill switch (no sync, no `wl_images`, the endpoint 404s). On in minimal mode too."""
    return os.environ.get('LUMA_WL_IMAGES', '1') != '0'


def _wl_sync_and_annotate(type_: str, items: list, sync_ids=None) -> None:
    """Never fails the watchlist: the store follows it and each item gets `wl_images` ({backdrop, logo}: a local
    URL when stored, else null). `sync_ids`: the whole watchlist when `items` is only part of it (the Home rail)."""
    if not _wl_enabled():
        return
    try:
        store = _wl_store()
        ids = sync_ids if sync_ids is not None else [i.get('tmdb_id') for i in items if i.get('tmdb_id')]
        store.sync(type_, ids)
        for i in items:
            tid = i.get('tmdb_id')
            if not tid:
                continue
            have = store.present((type_, int(tid)))
            i['wl_images'] = {k: (_wl_url(type_, int(tid), k) if have[k] else None) for k in ('backdrop', 'logo')}
            i['wl_images']['backdrop_textless'] = bool(have['backdrop'] and store.textless((type_, int(tid))))
    except Exception as e:
        logger.warning(f"wl-images sync failed: {e}")


def _wl_forget(type_: str, tmdb_id) -> None:
    if not _wl_enabled():
        return
    try:
        from app.wl_images import valid
        key = valid(type_, str(tmdb_id))
        if key:
            _wl_store().remove(key)
    except Exception as e:
        logger.warning(f"wl-images prune failed: {e}")


from app import movie_watchlist as _wl_native   # minimal mode's native movie watchlist
_wl_native.removed_hooks.append(lambda tid: _wl_forget('movie', tid))
_wl_native.list_hooks.append(lambda rows: _wl_sync_and_annotate('movie', rows))


@app.route('/api/wl-image/<type_>/<tmdb_id>/<kind>')
def wl_image(type_, tmdb_id, kind):
    """A Watchlist item's stored sheet image. A miss is a fast 404 (never fetched inline: the background worker
    fills the store). Sources and phone copies are Cache-Control: no-store (the service worker never caches /api/).
    No width: the original. ?w=: the phone copy, built from the original when it is not on disk yet — never the
    raw original bytes. ?r= is the client's cache revision and is ignored here; it does not change `w` parsing."""
    from app.wl_images import valid, CTYPES, VARIANTS, variant_servable, bytes_servable
    key = valid(type_, tmdb_id, kind)
    w = request.args.get('w')
    if not key or (w is not None and w != str(VARIANTS[kind])):
        return jsonify({'error': 'invalid'}), 400, {'Cache-Control': 'no-store'}
    if not _wl_enabled():
        return jsonify({'error': 'off'}), 404, {'Cache-Control': 'no-store'}
    store = _wl_store()
    if w:
        width = VARIANTS[kind]
        p = store.ensure_variant(key, kind)
        if p is None or not variant_servable(p, width):
            return jsonify({'error': 'not stored'}), 404, {'Cache-Control': 'no-store'}
    else:
        width = None
        p = store.path(key, kind)
        if p is None:
            return jsonify({'error': 'not stored'}), 404, {'Cache-Control': 'no-store'}
    store.touch(p)
    # Removed between the check and the read: a miss, not a 500. The bytes we send are checked again for `w`
    # so a phone response cannot be a wider file that landed in that slot.
    try:
        data = p.read_bytes()
    except FileNotFoundError:
        return jsonify({'error': 'not stored'}), 404, {'Cache-Control': 'no-store'}
    if width is not None and not bytes_servable(data, width):
        return jsonify({'error': 'not stored'}), 404, {'Cache-Control': 'no-store'}
    resp = Response(data, mimetype=CTYPES[p.suffix[1:]])
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers.pop('Expires', None)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


def _wl_startup_reconcile():
    """Startup: the store is reconciled (partials, cap) and follows the current watchlists once."""
    time.sleep(20)
    try:
        _wl_store()
        with app.test_request_context('/api/watchlist'):
            try:   # the native movie watchlist
                from app import movie_watchlist as _mw
                ids = _mw.tmdb_ids()
                if ids:
                    _wl_store().sync('movie', ids)
            except Exception as e:
                logger.info(f"wl-images startup native sync skipped: {e}")
    except Exception as e:
        logger.warning(f"wl-images startup reconcile failed: {e}")


# Reviewer #5: PYTEST_CURRENT_TEST is unset while tests import this module; pytest itself being loaded is the guard.
if 'pytest' not in sys.modules and not os.environ.get('PYTEST_CURRENT_TEST') and _wl_enabled():
    threading.Thread(target=_wl_startup_reconcile, name='wl-images-startup', daemon=True).start()


# Playback Endpoints
@app.route('/api/player/play', methods=['POST'])
def player_play():
    """Trigger Kodi playback on a room device.

    Resolves the target device + service from the v3 room hierarchy,
    wakes the device (ADB/WoL/Harmony), then plays via Kodi JSON-RPC.

    Admins may target any configured device or a player Plex lists; approved
    users only devices configured in Luma's rooms.
    """
    user = _get_current_user()
    if not user_auth.is_plex_approved(user):
        return jsonify({'error': 'Not allowed'}), 403
    is_admin = bool(user.get('is_admin'))
    try:
        data = request.get_json() or {}
        rating_key = data.get('rating_key')
        client_ip = data.get('client_ip')
        room_id = data.get('room_id')
        device_id = data.get('device_id')
        service_id = data.get('service_id')
        resume_offset = data.get('resume_offset', 0)
        play_queue_id = data.get('play_queue_id') or data.get('playQueueID') or None
        if play_queue_id is not None:
            try:
                play_queue_id = int(play_queue_id)
            except (TypeError, ValueError):
                play_queue_id = None

        # Auto-resolve resume offset from Plex viewOffset when resume=true
        if data.get('resume') and rating_key and not resume_offset:
            try:
                metadata = plex_service.get_metadata(rating_key)
                if metadata:
                    resume_offset = metadata.get('viewOffset', 0)
            except Exception as e:
                logger.warning(f"Failed to fetch viewOffset for resume: {e}")

        # ── Resolve room / device / service from v3 hierarchy ──
        room = None
        device = None
        service = None
        adb_port = settings.get_default_adb_port()

        if room_id:
            room = settings.get_room_by_id(room_id)

        if room and isinstance(room.get('devices'), list):
            # Find the specific device by ID
            for dev in room['devices']:
                if not isinstance(dev, dict):
                    continue
                if device_id and dev.get('id') == device_id:
                    device = dev
                    break
            if not device and room['devices']:
                # No device_id specified — prefer a device with a Plex service
                # (rating_key is always Plex content, so route to Plex when possible)
                for dev in room['devices']:
                    if not isinstance(dev, dict):
                        continue
                    for svc in (dev.get('services') or []):
                        if isinstance(svc, dict) and svc.get('type') == 'plex':
                            device = dev
                            break
                    if device:
                        break
                # Fall back to first device if no Plex service found
                if not device:
                    device = room['devices'][0] if isinstance(room['devices'][0], dict) else None

            if device:
                # Device host takes precedence over request body client_ip
                # (legacy UI may send wrong IP from first-device normalization)
                client_ip = device.get('host', '') or client_ip
                adb_port = device.get('connectPort', adb_port)

                # Find the specific service by ID, or prefer Plex service
                for svc in (device.get('services') or []):
                    if not isinstance(svc, dict):
                        continue
                    if service_id and svc.get('id') == service_id:
                        service = svc
                        break
                if not service and device.get('services'):
                    # Prefer Plex service since we're playing Plex content
                    for svc in (device.get('services') or []):
                        if isinstance(svc, dict) and svc.get('type') == 'plex':
                            service = svc
                            break
                    if not service:
                        service = device['services'][0] if isinstance(device['services'][0], dict) else None
        elif room:
            # Flat room fallback (no devices array)
            client_ip = client_ip or room.get('host') or room.get('ip', '')
            adb_port = room.get('connectPort') or room.get('adb_port', adb_port)

        if not rating_key or not client_ip:
            return jsonify({'error': 'rating_key and client_ip/room_id are required'}), 400
        if not is_admin:
            # Approved users: only a device configured in Luma's rooms.
            if _plex_norm_host(client_ip) not in {h for h, _ in _configured_plex_clients()}:
                return jsonify({'error': 'Unknown client'}), 403
        elif client_ip == data.get('client_ip') and not _plex_client_target(client_ip):
            # The address came from the caller, not from a configured device.
            return jsonify({'error': 'Unknown client'}), 400

        dev_name = device.get('name', '?') if device else 'none'
        dev_harmony = device.get('harmonyActivity', '') if device else ''
        logger.info(f"Triggering Kodi playback: rating_key={rating_key}, client={client_ip}:{adb_port}, "
                     f"device='{dev_name}', harmonyActivity='{dev_harmony}', "
                     f"room_useHarmony={room.get('useHarmonyHub') if room else False}, offset={resume_offset}ms")

        # ── Wake device (ADB, WoL, Harmony) ──
        from app.device_wake import ensure_device_ready
        wake = ensure_device_ready(device or {}, room or {})
        logger.info("Device wake result: ok=%s steps=%s", wake['ok'], wake['steps'])

        # ── Route to service-specific playback ──
        platform = device.get('platform', '') if device else ''
        room_name = room.get('name', room_id) if room else (room_id or 'unknown')
        svc_type = (service or {}).get('type', 'kodi')
        if svc_type == 'plex':
            return _play_via_plex(service or {}, rating_key, resume_offset, room_name, client_ip, adb_port, platform, play_queue_id=play_queue_id)
        return _play_via_kodi(service or {}, rating_key, resume_offset, room_name, client_ip, adb_port, platform)

    except Exception as e:
        logger.error(f"Error triggering playback: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'error': _public_error(e)}), 500


def _arp_ip_for_mac(mac):
    """Current LAN IP for *mac* from the host ARP table (Luma runs host-networked)."""
    mac = (mac or '').strip().lower().replace('-', ':')
    if not mac:
        return None
    try:
        with open('/proc/net/arp') as f:
            for line in f.read().splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[3].lower() == mac and parts[2] != '0x0':
                    return parts[0]
    except OSError:
        pass
    return None


def _kodi_rediscover(old_ip, port, user, password):
    """Kodi stopped answering at *old_ip*: if the device's MAC now maps to a
    different IP where Kodi answers a JSON-RPC ping, save that IP as the
    device host and return it."""
    from app.kodi_service import KodiService
    try:
        for room in settings.get('devices.rooms') or []:
            for dev in room.get('devices') or []:
                if dev.get('host') != old_ip or not dev.get('macAddress'):
                    continue
                if not any((sv or {}).get('type') == 'kodi' for sv in dev.get('services') or []):
                    continue
                new_ip = _arp_ip_for_mac(dev['macAddress'])
                if not new_ip or new_ip == old_ip:
                    return None
                if not KodiService(host=new_ip, port=port, username=user, password=password, timeout=3).ping():
                    return None
                settings.update_device(room.get('id'), dev.get('id'), {'host': new_ip})
                logger.warning("Kodi: %s moved %s -> %s (by MAC); device host updated",
                               dev.get('name'), old_ip, new_ip)
                return new_ip
    except Exception as e:  # noqa: BLE001
        logger.debug("Kodi rediscovery failed: %s", e)
    return None


def _play_via_kodi(service, rating_key, resume_offset, room_name, device_ip, adb_port, platform=''):
    """Handle playback via Kodi JSON-RPC using direct file URLs.

    If Kodi is already running, uses JSON-RPC directly (no splash screen).
    If Kodi is not running and ADB is available, launches Kodi with the
    file URL as an intent so it opens straight to playback (no splash).

    Device wake is handled by the caller via device_wake.ensure_device_ready().
    """
    from app.kodi_service import KodiService, resolve_kodi_file_url, kodi_url_for_nas_path, DEFAULT_NAS_BASE
    from app.plex_file_info import get_path_map, map_path
    from app.adb_utils import run_adb

    kodi_host = service.get('kodi_host') or device_ip
    kodi_port = int(service.get('kodi_port') or 8080)
    kodi_user = service.get('kodi_username', '')
    kodi_pass = service.get('kodi_password', '')
    mount_point = service.get('kodi_mount_point', '')  # V1 fallback only

    # Get metadata from Plex (including filePath)
    metadata = plex_service.get_metadata(rating_key)
    if not metadata:
        return jsonify({'success': False, 'message': 'Could not resolve metadata from Plex'}), 500

    file_path = metadata.get('filePath')
    title = metadata.get('title', '?')
    if not file_path:
        return jsonify({'success': False, 'message': f'No file path found in Plex metadata for "{title}"'}), 500

    # Send Kodi the file's real NAS location: Plex's container path
    # (/movies/Movies/...) → NAS share path (/Media/Video/Movies/...) via the
    # same map File Info uses, then onto one of Kodi's own sources (or the
    # NAS SMB share). The old Plex-synced Library Paths table is only a
    # fallback.
    kodi = KodiService(host=kodi_host, port=kodi_port, username=kodi_user, password=kodi_pass)
    probe = KodiService(host=kodi_host, port=kodi_port, username=kodi_user, password=kodi_pass, timeout=3)
    kodi_up = probe.ping()
    if not kodi_up and not service.get('kodi_host'):
        # DHCP may have moved the box: find it again by its MAC address.
        new_ip = _kodi_rediscover(device_ip, kodi_port, kodi_user, kodi_pass)
        if new_ip:
            kodi_host = device_ip = new_ip
            kodi = KodiService(host=kodi_host, port=kodi_port, username=kodi_user, password=kodi_pass)
            probe = KodiService(host=kodi_host, port=kodi_port, username=kodi_user, password=kodi_pass, timeout=3)
            kodi_up = probe.ping()
    nas_path = map_path(file_path, get_path_map(settings))
    sources = probe.get_video_sources() if kodi_up else []
    file_url = None
    if nas_path != file_path or nas_path.startswith('/Media/'):
        file_url = kodi_url_for_nas_path(nas_path, sources, settings.get('kodi.nas_base') or DEFAULT_NAS_BASE)
    if not file_url:
        file_url = resolve_kodi_file_url(file_path, settings.get('media.paths') or [], mount_point)
    if not file_url:
        logger.warning("Kodi: no URL for Plex path %s (nas path %s)", file_path, nas_path)
        return jsonify({'success': False, 'message': "Couldn't find this file on the NAS"}), 400

    logger.info("Kodi: playing '%s' via file URL: %s (kodi %s)", title,
                re.sub(r'://[^/@]+@', '://***@', file_url), 'up' if kodi_up else 'down')

    _ADB_PLATFORMS = {'android_tv', 'chromecast_gtv', ''}
    has_adb = device_ip and adb_port and platform in _ADB_PLATFORMS

    try:
        # Fast check: is Kodi already running?
        if kodi_up:
            # Kodi is up — play via JSON-RPC (supports resume, no splash)
            logger.info("Kodi: JSON-RPC already responsive, playing via JSON-RPC")
            kodi.play_file(file_url, resume_offset_ms=resume_offset)
            logger.info(f"Kodi: playback started for '{title}'")
            return jsonify({
                'success': True,
                'message': f'Kodi playback initiated in {room_name}',
                'rating_key': rating_key,
                'resume_offset': resume_offset
            })

        # Kodi not running — launch via ADB intent with file URL (straight to playback)
        if has_adb:
            logger.info("Kodi: not running, launching via ADB intent with file URL")
            target = _adb_target(device_ip, adb_port)
            if not target:
                return jsonify({'success': False, 'message': 'Unknown device'}), 400
            launch = run_adb(_kodi_launch_args(target, file_url), timeout=5)
            logger.info(f"Kodi ADB intent: ok={launch['ok']}, "
                        f"out={launch['stdout'].strip()}, err={launch['stderr'].strip()}")

            if launch['ok']:
                # Give Kodi a moment to start, then try JSON-RPC for resume if needed
                if resume_offset > 0:
                    import time as _t
                    for attempt in range(15):
                        _t.sleep(1)
                        if kodi.ping():
                            logger.info(f"Kodi: JSON-RPC ready after {attempt + 1}s, seeking to resume point")
                            try:
                                kodi.seek_to(resume_offset)
                            except Exception:
                                logger.warning("Kodi: resume seek failed, playback continues from start")
                            break

                return jsonify({
                    'success': True,
                    'message': f'Kodi playback initiated via ADB intent in {room_name}',
                    'rating_key': rating_key,
                    'resume_offset': resume_offset
                })

        if has_adb:
            return jsonify({'success': False, 'message': f"Couldn't start Kodi in {room_name}"}), 409
        logger.warning("Kodi: not responding at %s:%s and no ADB to launch it", kodi_host, kodi_port)
        return jsonify({'success': False, 'message': f"Kodi isn't responding in {room_name} ({kodi_host}:{kodi_port})"}), 409

    except Exception as e:
        logger.error(f"Kodi playback failed: {e}")
        return jsonify({'success': False, 'message': _public_error(e, 'Kodi playback error')}), 500


def _resolve_playqueue_start(play_queue_id, fallback_rating_key):
    """Return (episode_rating_key, play_queue_id) for shuffle/play-queue playback.

    Plex playMedia requires key= to point at a playable Video (episode), not a
    show/season. The shuffled order lives in containerKey=/playQueues/{id}.
    """
    if not play_queue_id:
        return fallback_rating_key, None

    plex_url = settings.get('plex.url')
    plex_token = settings.get('plex.token')
    if not plex_url or not plex_token:
        return fallback_rating_key, play_queue_id

    try:
        resp = requests.get(
            f"{plex_url}/playQueues/{play_queue_id}",
            params={'window': 500, 'own': 0},
            headers={'X-Plex-Token': plex_token, 'Accept': 'application/xml'},
            timeout=5,
        )
        if resp.status_code != 200:
            logger.warning("playQueue %s fetch failed: %s", play_queue_id, resp.status_code)
            return fallback_rating_key, play_queue_id

        root = _safe_xml.fromstring(resp.content)
        # Prefer the selected item (shuffled start), else first Video
        selected_id = root.get('playQueueSelectedItemID')
        first = None
        for video in root.findall('.//Video'):
            if first is None:
                first = video
            if selected_id and video.get('playQueueItemID') == str(selected_id):
                first = video
                break
        if first is not None:
            ep_rk = first.get('ratingKey') or fallback_rating_key
            logger.info(
                "Shuffle: playQueue %s -> start episode rk=%s (title=%r)",
                play_queue_id, ep_rk, first.get('title'),
            )
            return ep_rk, play_queue_id
        logger.warning("playQueue %s had no Video items", play_queue_id)
    except Exception as e:
        logger.warning("Could not resolve playQueue %s: %s", play_queue_id, e)

    return fallback_rating_key, play_queue_id


def _play_via_plex(service, rating_key, resume_offset, room_name, device_ip, adb_port, platform='', play_queue_id=None):
    """Handle Plex playback via platform-specific method.

    Shield (android_tv):  HTTP Client API at port 32500 (has player capability).
    Google TV (chromecast_gtv):  ADB intent with plex://server:// URI.

    When play_queue_id is set (series/season Shuffle), playback uses the
    shuffled Plex playQueue (containerKey) — not the show/season metadata key
    which would start at S01E01.
    """
    from app.adb_utils import run_adb
    import time as _t
    from urllib.parse import quote, urlparse  # noqa: F401 — kept for parity / callers

    _ADB_PLATFORMS = {'android_tv', 'chromecast_gtv', ''}
    has_adb = device_ip and adb_port and platform in _ADB_PLATFORMS

    if not has_adb:
        return jsonify({'success': False, 'message': 'Plex playback requires ADB (Android TV / Chromecast GTV device)'}), 400

    # Resolve Plex machine ID
    machine_id = settings.get('plex.machine_id') or ''
    if not machine_id:
        try:
            root = plex_service._get('/')
            if root is not None:
                machine_id = root.get('machineIdentifier', '')
                if machine_id:
                    settings.update({'plex': {'machine_id': machine_id}})
                    logger.info(f"Auto-saved Plex machine_id: {machine_id}")
        except Exception as mid_err:
            logger.warning(f"Could not fetch Plex machine_id: {mid_err}")

    if not machine_id:
        return jsonify({'success': False, 'message': 'Plex machine_id not configured and could not be auto-detected'}), 500

    play_rk, play_queue_id = _resolve_playqueue_start(play_queue_id, rating_key)

    metadata = plex_service.get_metadata(play_rk)
    title = metadata.get('title', '?') if metadata else '?'
    offset_ms = int(resume_offset) if resume_offset else 0
    target = _adb_target(device_ip, adb_port)
    if not target:
        return jsonify({'success': False, 'message': 'Unknown device'}), 400

    logger.info(
        f"Plex play: '{title}' (rk={play_rk}, source_rk={rating_key}, pq={play_queue_id}) "
        f"on {target}, platform={platform}, offset={offset_ms}ms"
    )

    try:
        # Plex for Android TV 2026.x ("New Plex Experience") removed the
        # Companion receiver: nothing listens on :32500 and the app never
        # appears in PMS /clients, so HTTP playMedia (direct or PMS-proxied)
        # cannot work. Only use the legacy HTTP path when :32500 is actually
        # open (older app build); otherwise start playback with an ADB deep link.
        # Plezy (com.edde746.plezy) is the player when the TV has it: a plezy://play link
        # opens the exact item there. Without Plezy the Plex app paths below are used.
        if _plezy_wanted():
            plezy = _plezy_play_deeplink(
                run_adb, target, device_ip, machine_id, play_rk, room_name,
                play_queue_id=play_queue_id, source_rating_key=rating_key,
            )
            if plezy is not None:
                return plezy
        client_port = int(service.get('plex_client_port') or settings.get('plex.client_port', 32500) or 32500)
        legacy_http = platform != 'chromecast_gtv' and _tcp_port_open(device_ip, client_port)
        logger.info(
            "Plex play route: %s (platform=%s, :%s %s)",
            'legacy_http' if legacy_http else 'adb_deeplink', platform or '?',
            client_port, 'open' if legacy_http else 'closed',
        )
        if legacy_http:
            return _plex_play_shield(
                run_adb, _t, target, device_ip, machine_id, play_rk, offset_ms, room_name, service,
                play_queue_id=play_queue_id, source_rating_key=rating_key,
            )
        return _plex_play_deeplink(
            run_adb, target, device_ip, machine_id, play_rk, offset_ms, room_name,
            play_queue_id=play_queue_id, source_rating_key=rating_key,
        )

    except Exception as e:
        logger.error(f"Plex playback failed: {e}")
        return jsonify({'success': False, 'message': _public_error(e, 'Plex playback error')}), 500


PLEZY_PACKAGE = 'com.edde746.plezy'


def _plezy_wanted():
    """Room playback uses Plezy unless plex.player_app is set to 'plex'."""
    return str(settings.get('plex.player_app') or 'plezy').strip().lower() != 'plex'


def _plezy_link(machine_id, rating_key, shuffle=False):
    """plezy://play link for one item on one server (Plex machineIdentifier + ratingKey).
    shuffle: the item is a show or season, played shuffled by Plezy."""
    from urllib.parse import urlencode
    q = {'server': machine_id, 'id': str(rating_key)}
    if shuffle:
        q['mode'] = 'shuffle'
    return 'plezy://play?' + urlencode(q)


def _plezy_installed(run_adb, target):
    from app.adb_utils import shell_command
    res = run_adb(['adb', '-s', target, 'shell', shell_command('pm', 'path', PLEZY_PACKAGE)], timeout=5)
    return bool(res.get('ok')) and 'package:' in (res.get('stdout') or '')


# FLAG_ACTIVITY_NEW_TASK | FLAG_ACTIVITY_CLEAR_TOP. Older Android TV `am`
# rejects the long options --activity-new-task / --activity-clear-top
# (IllegalArgumentException: Unknown option) and never starts Plezy.
_PLEZY_START_FLAGS = "0x14000000"


def _plezy_unknown_am_option(out):
    low = (out or "").lower()
    return "unknown option" in low or "illegalargumentexception" in low


def _plezy_start_intent(run_adb, target, uri, force_stop_first=False, with_activity_flags=True):
    """Launch a plezy://play link so it loads even if Plezy is already in front.

    ``am start`` without -S only brings the existing task forward and leaves
    the previous item playing. ``-S`` force-stops Plezy first. Activity flags
    are passed as ``-f 0x14000000`` (NEW_TASK|CLEAR_TOP), not the long options
    that older Android TV builds reject.
    """
    import time as _t
    from app.adb_utils import shell_command

    if force_stop_first:
        run_adb(["adb", "-s", target, "shell",
                 shell_command("am", "force-stop", PLEZY_PACKAGE)], timeout=5)
        _t.sleep(0.3)
    def _run(with_flags):
        args = ["am", "start", "-S"]
        if with_flags:
            args += ["-f", _PLEZY_START_FLAGS]
        args += ["-a", "android.intent.action.VIEW", "-d", uri, PLEZY_PACKAGE]
        return run_adb(["adb", "-s", target, "shell", shell_command(*args)], timeout=15)

    result = _run(with_activity_flags)
    out = _plezy_launch_output(result)
    if with_activity_flags and _plezy_unknown_am_option(out):
        logger.info("Plezy am start flags not supported on %s — retrying without -f", target)
        result = _run(False)
    return result


def _plezy_launch_output(result):
    return ((result.get("stdout") or "") + (result.get("stderr") or "")).strip().replace("\n", " | ")


def _playqueue_lineage(play_queue_id):
    """Rating keys and the show key from a Plex playQueue. Never logs the token."""
    keys = set()
    show = ""
    if not play_queue_id:
        return keys, show
    plex_url = (settings.get("plex.url") or "").rstrip("/")
    plex_token = settings.get("plex.token") or ""
    if not plex_url or not plex_token:
        return keys, show
    import requests as _req
    for own in (1, 0):
        try:
            resp = _req.get(
                f"{plex_url}/playQueues/{play_queue_id}",
                params={"own": own, "window": 50},
                headers={"X-Plex-Token": plex_token, "Accept": "application/xml"},
                timeout=8,
            )
            if resp.status_code != 200:
                continue
            root = _safe_xml.fromstring(resp.content)
            for v in root.findall("Video"):
                rk = v.get("ratingKey")
                if rk:
                    keys.add(str(rk))
                show = show or str(v.get("grandparentRatingKey") or "")
            if keys or show:
                return keys, show
        except Exception as e:
            logger.debug("playQueue keys lookup: %s", e)
    return keys, show


def _playqueue_rating_keys(play_queue_id):
    """Rating keys in a Plex playQueue, or an empty set. Never logs the token."""
    return _playqueue_lineage(play_queue_id)[0]


def _metadata_show_rating_key(rating_key):
    """The show rating key for a show, season, or episode, or '' if unknown."""
    if not rating_key:
        return ""
    try:
        meta = plex_service.get_metadata(int(rating_key)) or {}
    except Exception as e:
        logger.debug("show key lookup: %s", e)
        return ""
    typ = str(meta.get("type") or meta.get("librarySectionType") or "").lower()
    rk = str(meta.get("ratingKey") or rating_key)
    parent = str(meta.get("parentRatingKey") or "")
    grand = str(meta.get("grandparentRatingKey") or "")
    if typ == "show" or (not typ and not parent and not grand):
        return rk
    if typ == "season" or (parent and not grand):
        return parent
    return grand or parent or rk


def _requested_show_rating_key(rating_key=None, play_queue_id=None, source_rating_key=None):
    """Show rating key of a shuffle request, from the play queue or item metadata."""
    show = _playqueue_lineage(play_queue_id)[1]
    if show:
        return show
    return _metadata_show_rating_key(source_rating_key or rating_key)


def _plex_session_matches(session, rating_key, play_queue_id=None, source_rating_key=None):
    """True when *session* is the requested item, or — for a shuffle — any
    episode of the same show. Plezy's mode=shuffle on a season key shuffles
    the whole show, so a different season of that show is still a success.
    """
    if not session or session.get("state") not in ("playing", "buffering", "paused"):
        return False
    rk = str(session.get("ratingKey") or "")
    want = str(rating_key or "")
    source = str(source_rating_key or "")
    parent = str(session.get("parentRatingKey") or "")
    grand = str(session.get("grandparentRatingKey") or "")
    if want and rk == want:
        return True
    if source and source in (rk, parent, grand):
        return True
    shuffle = bool(play_queue_id or source_rating_key)
    if shuffle:
        keys, queue_show = _playqueue_lineage(play_queue_id)
        if rk and rk in keys:
            return True
        show = queue_show or _requested_show_rating_key(
            rating_key=rating_key, play_queue_id=play_queue_id, source_rating_key=source_rating_key,
        )
        sess_show = grand or (parent if source and source == grand else "")
        # Episode sessions carry the show as grandparentRatingKey. A show-level
        # session would use ratingKey. Season-level would use parentRatingKey.
        if show and show in (rk, parent, grand):
            return True
        if show and sess_show and show == sess_show:
            return True
    elif play_queue_id and rk in _playqueue_rating_keys(play_queue_id):
        return True
    return False


def _plezy_play_deeplink(run_adb, target, device_ip, machine_id, rating_key, room_name,
                         play_queue_id=None, source_rating_key=None):
    """Play on a room TV in Plezy via an ADB VIEW intent with a plezy://play link.

    Returns None when the TV doesn't have Plezy (the caller then uses Plex).
    Plezy resumes from the Plex watch state itself; a shuffle (play_queue_id)
    sends the show/season with mode=shuffle. Plezy shuffles the whole show even
    when the id is a season, so success is a PMS session of that show (not a
    strict season match). Bringing an already-running task to the front is not
    enough.
    """
    import time as _t

    report_rk = source_rating_key or rating_key
    run_adb(["adb", "connect", target], timeout=5)
    shell_ready = False
    for probe_attempt in range(5):
        probe = run_adb(["adb", "-s", target, "shell", "echo", "ok"], timeout=3)
        if probe.get('ok') and 'ok' in (probe.get('stdout') or ''):
            shell_ready = True
            break
        logger.info("Plezy readiness probe %d: %s — reconnecting",
                    probe_attempt + 1, (probe.get('stderr') or '').strip())
        run_adb(["adb", "disconnect", target], timeout=3)
        _t.sleep(1)
        run_adb(["adb", "connect", target], timeout=3)
        _t.sleep(2)
    if not shell_ready:
        return jsonify({
            'success': False,
            'message': f"The TV in {room_name} didn't come online in time",
            'rating_key': report_rk,
        }), 409

    if not _plezy_installed(run_adb, target):
        logger.info("Plezy not installed on %s — using Plex", target)
        return None

    shuffle = bool(play_queue_id)
    link_rk = str(source_rating_key or rating_key) if shuffle else str(rating_key)
    uri = _plezy_link(machine_id, link_rk, shuffle=shuffle)
    before = _plex_session_on(device_ip)
    before_rk = str((before or {}).get("ratingKey") or "")

    # Stop the Plex app so nothing keeps playing there.
    run_adb(["adb", "-s", target, "shell", "am", "force-stop", "com.plexapp.android"], timeout=5)
    _t.sleep(0.3)
    result = _plezy_start_intent(run_adb, target, uri)
    out = _plezy_launch_output(result)
    logger.info("Plezy link on %s: ok=%s %s (%s)", target, result.get('ok'), out[:200], uri)
    brought_forward = "current task has been brought to the front" in out.lower()
    if (not result.get("ok") or "Error:" in out or brought_forward):
        if brought_forward or (result.get("ok") and "Error:" not in out):
            logger.info("Plezy did not take the new link on %s — force-stop and relaunch", target)
            result = _plezy_start_intent(run_adb, target, uri, force_stop_first=True)
            out = _plezy_launch_output(result)
            logger.info("Plezy relaunch on %s: ok=%s %s", target, result.get("ok"), out[:200])
        if not result.get("ok") or "Error:" in out:
            return jsonify({
                "success": False,
                "message": f"Plezy playback failed in {room_name}",
                "rating_key": report_rk,
                "method": "plezy",
                "error": out[:300],
            }), 409

    session = None
    for _ in range(35):
        _t.sleep(1)
        seen = _plex_session_on(device_ip)
        if not _plex_session_matches(
            seen, rating_key, play_queue_id=play_queue_id, source_rating_key=source_rating_key,
        ):
            continue
        # A pre-existing session for a *different* queue must not count; if the
        # same episode is still playing after the launch, keep waiting unless
        # it is actually the requested item and we have no prior session.
        if before_rk and str(seen.get("ratingKey") or "") == before_rk and not _plex_session_matches(
            before, rating_key, play_queue_id=play_queue_id, source_rating_key=source_rating_key,
        ):
            continue
        if before_rk and str(seen.get("ratingKey") or "") == before_rk:
            # Already playing something in the requested season/show — wait
            # for a change so we know the new link landed. If it never
            # changes, this is not a confirmed new play.
            continue
        session = seen
        break

    if not session:
        logger.error("Plezy: nothing started rk=%s pq=%s on %s", link_rk, play_queue_id, device_ip)
        return jsonify({
            "success": False,
            "message": f"Plezy playback failed in {room_name}",
            "rating_key": report_rk,
            "play_queue_id": play_queue_id,
            "method": "plezy",
        }), 409

    logger.info("Plezy OK (session) rk=%s pq=%s on %s session=%s", link_rk, play_queue_id, device_ip, session)
    return jsonify({
        "success": True,
        "message": f"{'Shuffling' if shuffle else 'Playing'} in {room_name}",
        "rating_key": report_rk,
        "play_queue_id": play_queue_id,
        "method": "plezy",
        "verified": "session",
        "start_rating_key": session.get("ratingKey") or link_rk,
        "start_title": session.get("title"),
    })


def _tcp_port_open(host, port, timeout=0.8):
    import socket
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _plex_session_on(device_ip):
    """Return the Plex session dict playing on device_ip (by Player address), or None."""
    plex_url = (settings.get('plex.url') or '').rstrip('/')
    plex_token = settings.get('plex.token') or ''
    try:
        resp = requests.get(
            f"{plex_url}/status/sessions",
            headers={'X-Plex-Token': plex_token, 'Accept': 'application/xml'},
            timeout=5,
        )
        if resp.status_code != 200:
            return None
        root = _safe_xml.fromstring(resp.content)
        for v in root.findall('Video'):
            p = v.find('Player')
            if p is None or p.get('address') != device_ip:
                continue
            return {
                'title': v.get('title'),
                'grandparentTitle': v.get('grandparentTitle'),
                'parentTitle': v.get('parentTitle'),
                'ratingKey': v.get('ratingKey'),
                'parentRatingKey': v.get('parentRatingKey'),
                'grandparentRatingKey': v.get('grandparentRatingKey'),
                'state': p.get('state'),
                'viewOffset': int(v.get('viewOffset') or 0),
            }
    except Exception as e:
        logger.debug("Plex session poll: %s", e)
    return None


def _plex_playqueue_start(play_queue_id, default_rk):
    """(ratingKey, title) of the playQueue's selected item."""
    plex_url = (settings.get('plex.url') or '').rstrip('/')
    plex_token = settings.get('plex.token') or ''
    for own in (1, 0):
        try:
            resp = requests.get(
                f"{plex_url}/playQueues/{play_queue_id}",
                params={'own': own, 'window': 10},
                headers={'X-Plex-Token': plex_token, 'Accept': 'application/xml'},
                timeout=8,
            )
            if resp.status_code != 200:
                continue
            root = _safe_xml.fromstring(resp.content)
            videos = root.findall('Video')
            sel = root.get('playQueueSelectedItemID')
            chosen = next((v for v in videos if sel and v.get('playQueueItemID') == sel), None)
            if chosen is None and videos:
                chosen = videos[0]
            if chosen is not None:
                return str(chosen.get('ratingKey') or default_rk), chosen.get('title')
        except Exception as e:
            logger.debug("playQueue start lookup: %s", e)
    return str(default_rk), None


def _plex_deeplink_candidates(machine_id, rating_key, offset_ms, play_queue_id=None):
    """Deep links for Plex for Android TV, current format first.

    Plex 2026.x: plex://watch/video?uri=<server:// item or playQueue>&autoPlay=1
    with resume as &offset=<seconds> (viewOffset/autoPlay on the legacy
    plex://server:// form are ignored by the new app). The legacy form is
    kept last for TVs still on an older Plex build.
    Each entry: (label, uri, start_playback_extra).
    """
    from urllib.parse import quote
    lib = f"server://{machine_id}/com.plexapp.plugins.library"
    target = f"{lib}/playQueues/{play_queue_id}" if play_queue_id else f"{lib}/library/metadata/{rating_key}"
    offset_s = int(offset_ms // 1000) if (offset_ms and offset_ms > 0 and not play_queue_id) else 0
    watch = f"plex://watch/video?uri={quote(target, safe='')}&autoPlay=1"
    if offset_s:
        watch += f"&offset={offset_s}"
    if play_queue_id:
        legacy = f"plex://{target}?own=1&window=200&autoPlay=1"
    else:
        legacy = f"plex://{target}?autoPlay=1" + (f"&viewOffset={int(offset_ms)}" if offset_s else '')
    return [('watch', watch, False), ('watch_retry', watch, False), ('legacy', legacy, True)]


def _plex_play_deeplink(run_adb, target, device_ip, machine_id, rating_key, offset_ms, room_name,
                        play_queue_id=None, source_rating_key=None):
    """Plex for Android TV (Shield + Google TV) via ADB deep link.

    Plex 2026.x dropped the Companion HTTP receiver, so playback is started
    with a VIEW intent. The app must already be running and connected to the
    server (a cold-start deep link shows "Can't Reach Server"), so Plex is
    restarted, given a few seconds to connect, then sent the link. Success is
    confirmed through PMS /status/sessions.
    """
    import time as _t

    report_rk = source_rating_key or rating_key

    run_adb(["adb", "connect", target], timeout=5)
    shell_ready = False
    for probe_attempt in range(5):
        probe = run_adb(["adb", "-s", target, "shell", "echo", "ok"], timeout=3)
        if probe.get('ok') and 'ok' in (probe.get('stdout') or ''):
            shell_ready = True
            break
        logger.info("Plex deep-link readiness probe %d: %s — reconnecting",
                    probe_attempt + 1, (probe.get('stderr') or '').strip())
        run_adb(["adb", "disconnect", target], timeout=3)
        _t.sleep(1)
        run_adb(["adb", "connect", target], timeout=3)
        _t.sleep(2)
    if not shell_ready:
        return jsonify({
            'success': False,
            'message': f"The TV in {room_name} didn't come online in time",
            'rating_key': report_rk,
        }), 409

    start_rk, start_title = str(rating_key), None
    if play_queue_id:
        start_rk, start_title = _plex_playqueue_start(play_queue_id, rating_key)

    # Restart Plex so whatever was on screen is closed and the app reconnects
    # to the server, then wait for it to be ready for a deep link.
    logger.info("Plex deep-link: home → force-stop → launch Plex on %s", target)
    run_adb(["adb", "-s", target, "shell", "input", "keyevent", "KEYCODE_HOME"], timeout=3)
    _t.sleep(0.3)
    run_adb(["adb", "-s", target, "shell", "am", "force-stop", "com.plexapp.android"], timeout=5)
    _t.sleep(0.3)
    run_adb(["adb", "-s", target, "shell", "monkey", "-p", "com.plexapp.android",
             "-c", "android.intent.category.LAUNCHER", "1"], timeout=8)
    _t.sleep(float(settings.get('plex.deeplink_warmup_s', 8) or 8))

    attempts = []
    session = None
    used = None
    for label, uri, extra in _plex_deeplink_candidates(machine_id, start_rk, offset_ms, play_queue_id):
        result = run_adb(_plex_deeplink_args(target, uri, extra), timeout=15)
        out = ((result.get('stdout') or '') + (result.get('stderr') or '')).strip().replace('\n', ' | ')
        logger.info("Plex deep-link %s on %s: ok=%s %s", label, target, result.get('ok'), out[:200])
        if not result.get('ok') or 'Error:' in out:
            attempts.append(f'{label}: am start failed')
            _t.sleep(2)
            continue
        seen = None
        for _ in range(16):
            _t.sleep(1)
            seen = _plex_session_on(device_ip)
            if seen and str(seen.get('ratingKey')) == str(start_rk) and seen.get('state') in ('playing', 'buffering', 'paused'):
                session = seen
                break
        if session:
            used = label
            break
        attempts.append(f'{label}: no session (saw {seen})')
        logger.warning("Plex deep-link %s did not start rk=%s on %s (saw %s)", label, start_rk, device_ip, seen)

    if not session:
        logger.error("Plex deep-link: nothing started rk=%s pq=%s on %s: %s", start_rk, play_queue_id, device_ip, attempts)
        return jsonify({
            'success': False,
            'message': f'Plex playback failed in {room_name}',
            'rating_key': report_rk,
            'play_queue_id': play_queue_id,
            'method': 'adb_deeplink',
            'error': '; '.join(attempts)[:500],
        }), 409

    resume_applied = None
    if offset_ms > 0 and not play_queue_id:
        resume_applied = int(session.get('viewOffset') or 0) >= offset_ms - 30000
        if not resume_applied:
            _t.sleep(4)
            now = _plex_session_on(device_ip) or session
            resume_applied = int(now.get('viewOffset') or 0) >= offset_ms - 30000
        logger.info("Plex deep-link resume: wanted %sms, applied=%s", offset_ms, resume_applied)

    logger.info("Plex deep-link OK via %s rk=%s pq=%s on %s session=%s", used, start_rk, play_queue_id, device_ip, session)
    return jsonify({
        'success': True,
        'message': f'Plex {"shuffle" if play_queue_id else "playback"} started in {room_name}',
        'rating_key': report_rk,
        'play_queue_id': play_queue_id,
        'resume_offset': 0 if play_queue_id else offset_ms,
        'resume_applied': resume_applied,
        'method': 'adb_deeplink',
        'deeplink_format': used,
        'start_rating_key': start_rk,
        'start_title': start_title or session.get('title'),
    })

def _plex_play_shield(run_adb, _t, target, device_ip, machine_id, rating_key, offset_ms, room_name, service,
                      play_queue_id=None, source_rating_key=None):
    """Shield (android_tv): HTTP Client API at port 32500.

    Shuffle uses containerKey=/playQueues/{id} so Plex plays the shuffled
    queue (not S01E01 from the show/season key). key= must be the start
    episode inside that queue.
    """
    from urllib.parse import quote, urlparse

    report_rk = source_rating_key or rating_key
    plex_token = settings.get('plex.token') or ''
    client_port = service.get('plex_client_port') or settings.get('plex.client_port', 32500)

    plex_url = settings.get('plex.url') or ''
    parsed = urlparse(plex_url) if plex_url else None
    server_protocol = parsed.scheme if parsed else 'http'
    server_address = parsed.hostname if parsed else ''
    server_port = parsed.port or (443 if server_protocol == 'https' else 32400) if parsed else 32400

    # Send to home screen first so the user doesn't see the underlying app flash,
    # then force-stop Plex and cold-launch it
    logger.info("Shield: home → force-stop Plex → relaunch")
    run_adb(["adb", "-s", target, "shell", "input", "keyevent", "KEYCODE_HOME"], timeout=3)
    _t.sleep(0.3)
    run_adb(["adb", "-s", target, "shell", "am", "force-stop", "com.plexapp.android"], timeout=5)
    _t.sleep(0.3)
    run_adb(["adb", "-s", target, "shell",
             "monkey", "-p", "com.plexapp.android",
             "-c", "android.intent.category.LAUNCHER", "1"], timeout=5)
    _t.sleep(5)

    # HTTP playMedia with retries
    key = quote(f"/library/metadata/{rating_key}")
    container = ''
    if play_queue_id:
        container = quote(f"/playQueues/{play_queue_id}?own=1&window=200", safe='')
    url = (
        f"http://{device_ip}:{client_port}/player/playback/playMedia"
        f"?key={key}"
        f"&offset={0 if play_queue_id else offset_ms}"
        f"&machineIdentifier={machine_id}"
        f"&address={server_address}"
        f"&port={server_port}"
        f"&protocol={server_protocol}"
        f"&type=video"
    )
    if container:
        url += f"&containerKey={container}"

    # For play queues, avoid re-sending playMedia after success-ish start —
    # re-POSTing containerKey restarts the shuffled queue mid-play.
    max_attempts = 1 if play_queue_id else 3
    for attempt in range(max_attempts):
        try:
            resp = requests.get(url, headers={'X-Plex-Token': plex_token}, timeout=5, allow_redirects=False)
            logger.info(f"Plex playMedia: status={resp.status_code} pq={play_queue_id}")
            if resp.status_code == 200:
                logger.info(f"Plex playMedia succeeded on attempt {attempt + 1}")
                return jsonify({
                    'success': True,
                    'message': f'Plex {"shuffle" if play_queue_id else "playback"} started in {room_name}',
                    'rating_key': report_rk,
                    'play_queue_id': play_queue_id,
                    'resume_offset': 0 if play_queue_id else offset_ms,
                })
        except Exception as e:
            logger.debug(f"Plex playMedia failed: {e}")
        if play_queue_id:
            break
        _t.sleep(2)

    if play_queue_id:
        # One 200 was enough historically even when status poll lagged; if we
        # never got 200, still report failure.
        logger.warning("Plex playMedia playQueue attempt finished without confirmed 200")
    else:
        logger.warning("Plex playMedia retries exhausted")
    return jsonify({
        'success': False,
        'message': f'Plex playback failed in {room_name}',
        'rating_key': report_rk,
    }), 500


# ---------------------------------------------------------------------------
# Kodi now-playing helpers (for sessions endpoint)
# ---------------------------------------------------------------------------
_kodi_poster_cache: dict = {}  # key: "title:year" → {"url": str|None, "art": str|None, "ts": float}
_KODI_POSTER_TTL = 3600  # 1 hour


def _lookup_kodi_artwork(title: str, year: int | None = None) -> dict:
    """Look up poster and backdrop artwork for a Kodi-playing title.

    First tries to match against the local Plex library (fast in-memory search)
    for best-quality artwork.  Falls back to TMDb poster search.

    Returns ``{'thumb': str|None, 'art': str|None}``
    """
    import time
    cache_key = f"{title}:{year or ''}"
    cached = _kodi_poster_cache.get(cache_key)
    if cached and (time.time() - cached['ts']) < _KODI_POSTER_TTL:
        return {'thumb': cached.get('url'), 'art': cached.get('art')}

    thumb = None
    art = None

    # --- Strategy 1: match against Plex library (best artwork) ---
    try:
        results = fast_search_index.search(q=title, limit=5)
        matched_key = None
        for r in results:
            r_title = (r.get('title') or '').lower().strip()
            r_year = r.get('year')
            if r_title == title.lower().strip():
                # Year match (if available) for extra confidence
                if year and r_year and str(r_year) != str(year):
                    continue
                if r.get('thumb'):
                    thumb = f"/api/img/plex?url={r['thumb']}"
                    matched_key = r.get('rating_key')
                    break
        # If exact match failed, accept first result with matching title (ignore year)
        if not thumb:
            for r in results:
                r_title = (r.get('title') or '').lower().strip()
                if r_title == title.lower().strip() and r.get('thumb'):
                    thumb = f"/api/img/plex?url={r['thumb']}"
                    matched_key = r.get('rating_key')
                    break
        # Fetch backdrop art from Plex metadata (not in fast search index)
        if matched_key:
            plex_url = settings.get('plex.url')
            plex_token = settings.get('plex.token')
            if plex_url and plex_token:
                try:
                    meta_resp = requests.get(
                        f"{plex_url}/library/metadata/{matched_key}",
                        headers={'X-Plex-Token': plex_token}, timeout=3, allow_redirects=False,
                    )
                    if meta_resp.status_code == 200:
                        root = _safe_xml.fromstring(meta_resp.content)
                        video = root.find('.//Video')
                        if video is not None and video.get('art'):
                            art = f"/api/img/plex?url={video.get('art')}"
                except Exception:
                    pass  # art stays None — thumb is still good
    except Exception as e:
        logger.debug(f"Plex library lookup failed for '{title}': {e}")

    # --- Strategy 2: TMDb poster search (fallback) ---
    if not thumb:
        tmdb_api_key = settings.get('apis.tmdb.api_key') or ''
        if tmdb_api_key:
            try:
                params = {'api_key': tmdb_api_key, 'query': title}
                if year:
                    params['year'] = year
                resp = requests.get('https://api.themoviedb.org/3/search/movie', params=params, timeout=5)
                if resp.status_code == 200:
                    tmdb_results = resp.json().get('results', [])
                    if not tmdb_results and year:
                        # Retry without year filter
                        params.pop('year', None)
                        resp = requests.get('https://api.themoviedb.org/3/search/movie', params=params, timeout=5)
                        if resp.status_code == 200:
                            tmdb_results = resp.json().get('results', [])
                    if tmdb_results:
                        poster_path = tmdb_results[0].get('poster_path')
                        backdrop_path = tmdb_results[0].get('backdrop_path')
                        if poster_path:
                            thumb = f"/api/img/tmdb?path={poster_path}&size=w300"
                        if backdrop_path:
                            art = f"/api/img/tmdb?path={backdrop_path}&size=w780"
            except Exception as e:
                logger.debug(f"TMDb poster lookup failed for '{title}': {e}")

    _kodi_poster_cache[cache_key] = {'url': thumb, 'art': art, 'ts': time.time()}
    return {'thumb': thumb, 'art': art}


def _query_kodi_activity(device: dict, service: dict) -> dict | None:
    """Query a Kodi device for now-playing info.

    Returns an activity dict compatible with the sessions endpoint, or None.
    """
    from app.kodi_service import KodiService
    kodi_host = service.get('kodi_host', '') or device.get('host', '')
    kodi_port = int(service.get('kodi_port') or 8080)
    kodi_user = service.get('kodi_username', '')
    kodi_pass = service.get('kodi_password', '')

    if not kodi_host:
        return None

    try:
        kodi = KodiService(kodi_host, kodi_port, kodi_user, kodi_pass, timeout=2)
        player = kodi.get_active_player()
        if not player:
            return None

        player_id = player.get('playerid', 1)
        item = kodi.get_playing_item(player_id)
        props = kodi.get_player_properties(player_id)

        if not item:
            return None

        # Kodi returns empty 'title' for files not in its library;
        # 'label' always contains the display name (derived from filename).
        title = item.get('title') or item.get('label') or 'Unknown'
        year = item.get('year') if item.get('year') else None
        speed = props.get('speed', 0)
        state = 'playing' if speed > 0 else 'paused'

        # Calculate offset and duration in ms
        t = props.get('time', {})
        offset_ms = ((t.get('hours', 0) * 3600 + t.get('minutes', 0) * 60 +
                       t.get('seconds', 0)) * 1000 + t.get('milliseconds', 0))
        tt = props.get('totaltime', {})
        duration_ms = ((tt.get('hours', 0) * 3600 + tt.get('minutes', 0) * 60 +
                         tt.get('seconds', 0)) * 1000 + tt.get('milliseconds', 0))

        # Artwork lookup (Plex library first, then TMDb fallback)
        artwork = _lookup_kodi_artwork(title, year)

        progress_pct = round((offset_ms / duration_ms) * 100) if duration_ms > 0 else 0
        return {
            'appName': 'Kodi',
            'title': title,
            'year': str(year) if year else '',
            'state': state,
            'position': offset_ms,
            'duration': duration_ms,
            'progressPercent': progress_pct,
            'thumb': artwork.get('thumb'),
            'art': artwork.get('art'),
            'deviceId': device.get('id', ''),
        }
    except Exception as e:
        logger.debug(f"Kodi activity query failed for {kodi_host}:{kodi_port}: {e}")
        return None


_yt_thumb_cache: dict = {}  # {title: {'url': str|None, 'ts': float}}
_YT_THUMB_CACHE_TTL = 3600  # 1 hour
_YT_INNERTUBE_KEY = os.environ.get('YT_INNERTUBE_KEY', '')


def _get_youtube_thumbnail(title: str, device_ip: str, adb_port: int) -> str | None:
    """Resolve a YouTube thumbnail URL via InnerTube search, with caching."""
    import time as _time

    # Check cache first
    cached = _yt_thumb_cache.get(title)
    if cached and (_time.time() - cached['ts']) < _YT_THUMB_CACHE_TTL:
        return cached['url']

    try:
        resp = requests.post(
            f'https://www.youtube.com/youtubei/v1/search?key={_YT_INNERTUBE_KEY}',
            json={
                'context': {'client': {'clientName': 'WEB', 'clientVersion': '2.20240101'}},
                'query': title,
            },
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json()
            contents = (data.get('contents', {})
                        .get('twoColumnSearchResultsRenderer', {})
                        .get('primaryContents', {})
                        .get('sectionListRenderer', {})
                        .get('contents', []))
            for section in contents:
                for item in section.get('itemSectionRenderer', {}).get('contents', []):
                    vr = item.get('videoRenderer')
                    if vr and vr.get('videoId'):
                        thumb_url = f'https://img.youtube.com/vi/{vr["videoId"]}/hqdefault.jpg'
                        _yt_thumb_cache[title] = {'url': thumb_url, 'ts': _time.time()}
                        return thumb_url
        # No result — cache to avoid re-querying
        _yt_thumb_cache[title] = {'url': None, 'ts': _time.time()}
    except Exception as e:
        logger.debug(f"YouTube InnerTube search failed for '{title}': {e}")

    return None


def _query_adb_activity(device: dict) -> dict | None:
    """Query an Android TV / Google TV device for now-playing info via ADB.

    Returns an activity dict compatible with the sessions endpoint, or None.
    """
    device_ip = device.get('host', '')
    adb_port = device.get('connectPort') or 5555
    if not device_ip:
        return None

    try:
        import re as _re

        # Validate device_ip to prevent command injection
        import re as _re_ip
        if not isinstance(device_ip, str) or not _re_ip.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}', device_ip):
            logger.warning(f"Invalid device_ip rejected: {device_ip!r}")
            return None

        # Quick TCP check — skip unreachable devices instead of letting ADB hang
        import socket as _socket
        _sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        _sock.settimeout(1.5)
        try:
            _sock.connect((device_ip, int(adb_port)))
            _sock.close()
        except (OSError, _socket.timeout):
            _sock.close()
            return None

        # Ensure ADB is connected (idempotent — instant if already connected)
        subprocess.run(
            ['adb', 'connect', f'{device_ip}:{adb_port}'],
            capture_output=True, text=True, timeout=5,
        )

        # Get current foreground app
        app_result = subprocess.run(
            ['adb', '-s', f'{device_ip}:{adb_port}', 'shell', 'dumpsys', 'window'],
            capture_output=True, text=True, timeout=5,
        )

        current_package = ''
        current_app = 'Unknown'
        _app_names = {
            'com.plexapp.android': 'Plex',
            'com.edde746.plezy': 'Plezy',
            'com.google.android.youtube.tv': 'YouTube',
            'com.netflix.ninja': 'Netflix',
            'com.amazon.avod.thirdpartyclient': 'Prime Video',
            'com.hulu.plus': 'Hulu',
            'com.disney.disneyplus': 'Disney+',
            'com.hbo.hbonow': 'HBO Max',
            'tv.twitch.android.app': 'Twitch',
            'com.spotify.tv.android': 'Spotify',
            'ar.tvplayer.tv': 'TiViMate',
                    'com.tiviglass.iptv': 'TiviGlass',
        }
        _skip_packages = {
            'com.google.android.tvlauncher',
            'com.nvidia.shield.apps',
            'com.google.android.apps.tv.launcherx',
        }

        if app_result.returncode == 0:
            # Parse mCurrentFocus or mFocusedApp for the actual foreground package
            focus_match = _re.search(r'mCurrentFocus=.*?([a-z][a-z0-9\.]*)/[a-zA-Z0-9\.]+', app_result.stdout)
            if not focus_match:
                focus_match = _re.search(r'mFocusedApp=.*?([a-z][a-z0-9\.]*)/[a-zA-Z0-9\.]+', app_result.stdout)
            if focus_match:
                current_package = focus_match.group(1)
                current_app = _app_names.get(current_package, current_package)

        # Skip if on home screen / launcher
        if current_package in _skip_packages or not current_package:
            return None

        # Note: Plex is NOT skipped here — it serves as a fallback when
        # the Plex sessions API doesn't report the session (e.g. after
        # force-stop + relaunch).  ADB activity is only queried for rooms
        # that have no matched Plex session, so there's no duplication.

        # Get media session info, then dumpsys audio only if the session is not live.
        # The Media Session "Audio playback (lastly played comes first)" list is
        # recency, not proof of current playback — that caused idle Plezy to show
        # as playing.
        media_result = subprocess.run(
            ['adb', '-s', f'{device_ip}:{adb_port}', 'shell', 'dumpsys', 'media_session'],
            capture_output=True, text=True, timeout=5,
        )
        media_out = media_result.stdout if media_result.returncode == 0 else ''
        from app.now_playing_adb import IPTV_PACKAGES, now_playing_from_dumps
        np = now_playing_from_dumps(current_package, media_out, '')
        if not np:
            audio_result = subprocess.run(
                ['adb', '-s', f'{device_ip}:{adb_port}', 'shell', 'dumpsys', 'audio'],
                capture_output=True, text=True, timeout=5,
            )
            audio_out = audio_result.stdout if audio_result.returncode == 0 else ''
            np = now_playing_from_dumps(current_package, media_out, audio_out)
        if not np:
            return None

        current_app = np['appName']
        title = np.get('title')
        state = np['state']
        position = np.get('position') or 0
        duration = np.get('duration') or 0

        # Artwork lookup per app — never for a generic/app-name title or IPTV
        # (TiviGlass does not expose a program name; do not look up "TiviGlass").
        thumb = None
        art = None
        generic = {current_app, f'Playing in {current_app}', 'Live TV', 'Watching Live TV'}
        if current_package == 'com.google.android.youtube.tv' and title and title not in generic:
            thumb = _get_youtube_thumbnail(title, device_ip, adb_port)
        elif title and title not in generic and current_package not in IPTV_PACKAGES:
            artwork = _lookup_kodi_artwork(title)
            thumb = artwork.get('thumb')
            art = artwork.get('art')

        # Sanitize duration — buffered position is sometimes smaller than
        # the actual playback position (e.g. Plex), making it unusable.
        if duration > 0 and duration < position:
            duration = 0

        progress_pct = round((position / duration) * 100) if duration > 0 else 0
        return {
            'appName': current_app,
            'title': title,
            'subtitle': np.get('subtitle'),
            'state': state,
            'position': position,
            'duration': duration,
            'progressPercent': progress_pct,
            'thumb': thumb,
            'art': art,
            'deviceId': device.get('id', ''),
        }
    except Exception as e:
        logger.debug(f"ADB activity query failed for {device_ip}:{adb_port}: {e}")
        return None


_sessions_cache: dict = {}  # {'data': response_dict, 'ts': float}
_SESSIONS_CACHE_TTL = 1     # 1-second cache — prevents duplicate Plex API calls while keeping updates snappy

@app.route('/api/plex/sessions/active')
def plex_active_sessions():
    """Return rooms with matched Plex sessions for Now Playing / RoomsPage.

    Response: ``{rooms: [{roomId, roomName, deviceCount, session, activity}]}``
    Sessions are matched to rooms by comparing the Plex Player address/machineIdentifier
    with the room's host/ip/plex_machine_id.
    """
    try:
        # Return cached result if fresh (prevents N devices * 1req/5s all hitting Plex)
        force = request.args.get('force') == '1'
        cached = _sessions_cache.get('data')
        if not force and cached and (time.time() - cached['ts']) < _SESSIONS_CACHE_TTL:
            return jsonify(cached['result'])
        plex_url = settings.get('plex.url')
        plex_token = settings.get('plex.token')
        user = _get_current_user()
        if user and not user.get('is_admin'):
            _us = user_auth.get_user_settings(user['id']) or {}
            configured_rooms = _us.get('rooms') or settings.get('devices.rooms') or []
        else:
            configured_rooms = settings.get('devices.rooms') or []

        # -- Parse active Plex sessions --------------------------------
        plex_sessions = []
        if plex_url and plex_token:
            try:
                sessions_url = f"{plex_url}/status/sessions"
                response = requests.get(sessions_url, headers={'X-Plex-Token': plex_token}, timeout=5,
                                        allow_redirects=False)
                if response.status_code == 200:
                    root = _safe_xml.fromstring(response.content)
                    for video in root.findall('.//Video'):
                        player = video.find('.//Player')
                        state = player.get('state') if player is not None else 'stopped'
                        if state in ('playing', 'paused'):
                            user_el = video.find('.//User')
                            sd = {
                                'ratingKey': video.get('ratingKey'),
                                'title': video.get('title', ''),
                                'year': video.get('year', ''),
                                'type': video.get('type', ''),
                                'state': state,
                                'viewOffset': int(video.get('viewOffset', 0)),
                                'duration': int(video.get('duration', 0)),
                                'thumb': video.get('thumb', ''),
                                'art': video.get('art', ''),
                                'contentRating': video.get('contentRating', ''),
                                'userName': user_el.get('title', '') if user_el is not None else '',
                                'playerName': player.get('title', '') if player is not None else '',
                                '_playerAddress': player.get('address', '') if player is not None else '',
                                '_playerMachineId': player.get('machineIdentifier', '') if player is not None else '',
                                '_userId': user_el.get('id', '') if user_el is not None else '',
                            }
                            if video.get('grandparentTitle'):
                                sd['grandparentTitle'] = video.get('grandparentTitle', '')
                                sd['parentIndex'] = video.get('parentIndex', '')
                                sd['index'] = video.get('index', '')
                                sd['grandparentThumb'] = video.get('grandparentThumb', '')
                            plex_sessions.append(sd)
            except Exception as sess_err:
                logger.warning(f"Failed to fetch Plex sessions: {sess_err}")

        # -- Match sessions to rooms -----------------------------------
        used_sessions = set()
        rooms_out = []
        kodi_tasks = []  # (room_index_in_rooms_out, device, service)
        adb_tasks = []   # (room_index_in_rooms_out, device)
        for idx, room in enumerate(configured_rooms):
            if not isinstance(room, dict):
                continue
            room_id = room.get('id', f'room-{idx}')
            room_name = room.get('name', f'Room {idx + 1}')
            # Collect ALL device IPs and plex_machine_ids from the room
            # (a room may have multiple devices, e.g. a streaming box and a TV)
            room_ips = set()
            room_machine_ids = set()
            room_flat_ip = room.get('ip') or room.get('host') or ''
            if room_flat_ip:
                room_ips.add(room_flat_ip)
            room_flat_mid = room.get('plex_machine_id', '')
            if room_flat_mid:
                room_machine_ids.add(room_flat_mid)
            if isinstance(room.get('devices'), list):
                for dev in room['devices']:
                    if not isinstance(dev, dict):
                        continue
                    if dev.get('host'):
                        room_ips.add(dev['host'])
                    if dev.get('machineId'):
                        room_machine_ids.add(dev['machineId'])
                    if dev.get('plex_machine_id'):
                        room_machine_ids.add(dev['plex_machine_id'])
                    for svc in (dev.get('services') or []):
                        if isinstance(svc, dict) and svc.get('plex_machine_id'):
                            room_machine_ids.add(svc['plex_machine_id'])

            matched_session = None
            for si, sess in enumerate(plex_sessions):
                if si in used_sessions:
                    continue
                player_addr = sess.get('_playerAddress', '')
                player_mid = sess.get('_playerMachineId', '')
                if (room_machine_ids and player_mid and player_mid in room_machine_ids) or \
                   (room_ips and player_addr and player_addr in room_ips):
                    matched_session = {k: v for k, v in sess.items() if not k.startswith('_')}
                    used_sessions.add(si)
                    break

            # Collect Kodi + ADB devices to query if no Plex session matched
            room_kodi_tasks = []
            room_adb_devs = []
            if not matched_session and isinstance(room.get('devices'), list):
                for dev in room['devices']:
                    if not isinstance(dev, dict):
                        continue
                    for svc in (dev.get('services') or []):
                        if isinstance(svc, dict) and svc.get('type') == 'kodi':
                            room_kodi_tasks.append((dev, svc))
                    # ADB-capable devices (Android TV / Chromecast GTV)
                    if dev.get('platform') in ('android_tv', 'chromecast_gtv') and dev.get('host'):
                        room_adb_devs.append(dev)

            ri = len(rooms_out)
            rooms_out.append({
                'roomId': room_id,
                'roomName': room_name,
                'deviceCount': 1,
                'session': matched_session,
                'activity': None,
            })
            for dev, svc in room_kodi_tasks:
                kodi_tasks.append((ri, dev, svc))
            for dev in room_adb_devs:
                adb_tasks.append((ri, dev))

        # -- Query all Kodi + ADB devices in parallel -------------------------
        all_tasks = len(kodi_tasks) + len(adb_tasks)
        if all_tasks:
            with ThreadPoolExecutor(max_workers=max(all_tasks, 1)) as pool:
                future_to_ri = {}
                for ri, dev, svc in kodi_tasks:
                    future_to_ri[pool.submit(_query_kodi_activity, dev, svc)] = ri
                for ri, dev in adb_tasks:
                    future_to_ri[pool.submit(_query_adb_activity, dev)] = ri
                for future in as_completed(future_to_ri):
                    ri = future_to_ri[future]
                    if rooms_out[ri]['activity']:
                        continue  # already got result from another device in this room
                    try:
                        result = future.result()
                        if result:
                            rooms_out[ri]['activity'] = result
                    except Exception:
                        pass

        # Collect unmatched sessions from other users (Friends & Family)
        owner_id = str(config.PLEX_ACCOUNT_ID) if hasattr(config, 'PLEX_ACCOUNT_ID') else '1'
        unmatched = []
        for si, sess in enumerate(plex_sessions):
            if si not in used_sessions and sess.get('_userId') != owner_id:
                unmatched.append({k: v for k, v in sess.items() if not k.startswith('_')})

        result = {'rooms': rooms_out, 'unmatched': unmatched}
        _sessions_cache['data'] = {'result': result, 'ts': time.time()}
        resp = jsonify(result)
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    except Exception as e:
        logger.error(f"Error fetching active sessions: {e}")
        resp = jsonify({'rooms': []})
        resp.headers['Cache-Control'] = 'no-store'
        return resp, 200


# Legacy image proxy — prefer /api/img/plex for new code
# Playback Control Endpoints for Now Playing Modal
_PLEX_CLIENT_ADDR = re.compile(
    r'(?:\[([0-9A-Fa-f:.]+)\]|([A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?))(?::([0-9]{1,5}))?', re.ASCII)
_PLEX_CLIENTS_TTL = 45  # seconds a Plex /clients answer is reused
_plex_clients_cache: dict = {}


def _plex_default_client_port() -> int:
    try:
        return int(settings.get('plex.client_port', 32500) or 32500)
    except (TypeError, ValueError):
        return 32500


def _plex_norm_host(host):
    """A comparable host: lowercase name, or a compressed IP (IPv6 without
    brackets). None when it is not a usable host."""
    import ipaddress
    if not isinstance(host, str):
        return None
    h = host.strip()
    bracketed = h.startswith('[') and h.endswith(']')
    if bracketed:
        h = h[1:-1]
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return None if bracketed or not h else h.lower()
    if bracketed and ip.version != 6:
        return None
    return ip.compressed


def _configured_plex_clients() -> set:
    """(host, port) of every room device configured by the admin."""
    default = _plex_default_client_port()
    known = set()

    def add(host, port=None):
        h = _plex_norm_host(host)
        if h:
            try:
                known.add((h, int(port or default)))
            except (TypeError, ValueError):
                pass

    for room in settings.get('devices.rooms') or []:
        if not isinstance(room, dict):
            continue
        add(room.get('host'))
        add(room.get('ip'))
        for dev in room.get('devices') or []:
            if not isinstance(dev, dict):
                continue
            add(dev.get('host'))
            for svc in dev.get('services') or []:
                if isinstance(svc, dict) and svc.get('plex_client_port'):
                    add(dev.get('host'), svc.get('plex_client_port'))
    return known


def _discovered_plex_clients() -> dict:
    """{(host, port): machineIdentifier} of the players the Plex server lists
    in /clients, reused for 45 seconds."""
    plex_url = settings.get('plex.url')
    plex_token = settings.get('plex.token')
    if not plex_url or not plex_token:
        return {}
    now = time.time()
    import hashlib
    # Keyed on the server and token, so a Plex settings change is never served stale.
    key = (plex_url, hashlib.sha256(plex_token.encode()).hexdigest())
    cached = _plex_clients_cache.get('entry')
    if cached and cached[0] == key and now - cached[1] < _PLEX_CLIENTS_TTL:
        return cached[2]
    known = {}
    try:
        resp = requests.get(f"{plex_url}/clients", headers={'X-Plex-Token': plex_token, 'Accept': 'application/xml'},
                            timeout=3, allow_redirects=False)
        if resp.status_code == 200:
            for el in _safe_xml.fromstring(resp.content).iter('Server'):
                host = _plex_norm_host(el.get('host') or el.get('address'))
                try:
                    port = int(el.get('port') or 0)
                except ValueError:
                    continue
                if host and port:
                    known[(host, port)] = el.get('machineIdentifier') or ''
    except Exception as e:
        logger.debug(f"Plex /clients lookup failed: {type(e).__name__}")
    _plex_clients_cache['entry'] = (key, now, known)
    return known


def _plex_client_target(raw):
    """The (host, port) of a known Plex player for a caller-supplied address,
    or None. Only an exact host[:port] (IPv6 in brackets) that matches a
    configured room device or a player the Plex server lists is accepted:
    no paths, queries or userinfo."""
    if not isinstance(raw, str) or any(c in raw for c in '?#/@\\'):
        return None
    m = _PLEX_CLIENT_ADDR.fullmatch(raw)
    if not m:
        return None
    host = _plex_norm_host(f'[{m.group(1)}]' if m.group(1) is not None else m.group(2))
    if not host:
        return None
    port = int(m.group(3)) if m.group(3) else _plex_default_client_port()
    if not 1 <= port <= 65535:
        return None
    target = (host, port)
    if target in _configured_plex_clients() or target in _discovered_plex_clients():
        return target
    return None


_SEEK_MAX_MS = 24 * 60 * 60 * 1000


@app.route('/api/plex/lookup')
def plex_movie_lookup():
    """Fast single-movie ownership check using Plex search (no full index build).

    Query params: title (required), year (optional), tmdb_id (optional), imdb_id (optional)
    Returns: { owned, rating_key, libraries, library_keys }

    Strategy:
      1. Try find_movie_copies (ID-based matching) if tmdb_id or imdb_id provided
      2. Fallback: search Plex by title, match by year (±1) — handles libraries
         without external IDs stored
    """
    title = request.args.get('title', '').strip()
    if not title:
        return jsonify({'owned': False, 'libraries': [], 'library_keys': {}})
    year = request.args.get('year', type=int)
    tmdb_id = request.args.get('tmdb_id', type=int)
    imdb_id = request.args.get('imdb_id', '')

    not_found = {'owned': False, 'libraries': [], 'library_keys': {}}

    try:
        # Strategy 1: ID-based match (most reliable when IDs are available)
        if tmdb_id or imdb_id:
            copies = plex_service.find_movie_copies(
                title,
                tmdb_id=tmdb_id if tmdb_id else None,
                imdb_id=imdb_id if imdb_id else None,
            )
            if copies:
                return jsonify(_copies_to_response(copies))

        # Strategy 2: Title + year search fallback
        sections = plex_service.get_sections_lean()
        movie_sections = [s for s in sections if s['type'] == 'movie']

        libraries = []
        library_keys = {}
        first_rk = None
        title_lower = title.lower().strip()

        for section in movie_sections:
            results = plex_service.search_library(
                title, section_id=section['id'], media_type=1, limit=5,
            )
            for item in results:
                item_title = (item.get('title') or '').lower().strip()
                item_year = item.get('year')
                rk = item.get('ratingKey') or item.get('rating_key')

                # Exact title match + year within ±1 (or no year to compare)
                if item_title == title_lower and rk:
                    if not year or not item_year or abs(item_year - year) <= 1:
                        if first_rk is None:
                            first_rk = rk
                        lib_name = section['title']
                        if lib_name not in library_keys:
                            libraries.append(lib_name)
                            library_keys[lib_name] = rk

        if first_rk:
            return jsonify({
                'owned': True,
                'rating_key': first_rk,
                'libraries': libraries,
                'library_keys': library_keys,
            })

        return jsonify(not_found)
    except Exception as e:
        logger.warning(f"plex_movie_lookup failed: {e}")
        return jsonify(not_found)


def _copies_to_response(copies):
    """Convert find_movie_copies result to API response dict."""
    libraries = []
    library_keys = {}
    first_rk = None
    for copy in copies:
        lib_name = copy.get('library_name', '')
        rk = copy.get('ratingKey') or copy.get('rating_key')
        if first_rk is None and rk:
            first_rk = rk
        if lib_name and rk and lib_name not in library_keys:
            libraries.append(lib_name)
            library_keys[lib_name] = rk
    return {
        'owned': True,
        'rating_key': first_rk,
        'libraries': libraries,
        'library_keys': library_keys,
    }


@app.route('/api/plex/movie/<int:rating_key>')
def plex_movie_metadata(rating_key):
    """Get movie metadata from Plex via HTTP API (no CIFS/SQLite dependency)."""
    try:
        meta = plex_service.get_metadata(rating_key)
        if not meta:
            if plex_service.item_is_gone(rating_key):
                fast_search_index.drop_rating_key(rating_key)   # removed from Plex: stop offering it in search
            return jsonify({'error': 'Movie not found'}), 404

        # Discard a Plex-supplied tmdb_id that points to the wrong media type
        # (e.g. a bad agent match that gave a movie a TV show's id). Without
        # this, the modal would load TMDb details for an unrelated title.
        plex_tmdb_id = meta.get('tmdb_id')
        if plex_tmdb_id and _validate_tmdb_id_type(plex_tmdb_id, 'movie') is False:
            logger.warning(
                'Plex movie ratingKey=%s has tmdb_id=%s that is not a movie on TMDb — discarding',
                rating_key, plex_tmdb_id,
            )
            meta['tmdb_id'] = None

        # Build cast list matching frontend expectations
        raw_cast = meta.get('cast', [])
        cast = []
        for c in raw_cast[:15]:
            entry = {
                'name': c.get('tag', ''),
                'tag': c.get('tag', ''),
                'character': c.get('role', ''),
                'role': c.get('role', ''),
            }
            # Proxy actor thumb through image proxy (never expose token)
            thumb = c.get('thumb')
            if thumb:
                if thumb.startswith('/'):
                    entry['thumb'] = f"/api/img/plex?url={thumb}"
                elif thumb.startswith('http'):
                    entry['thumb'] = thumb
            cast.append(entry)

        # Build directors list
        raw_directors = meta.get('directors', [])
        directors = [{'name': d.get('name', '')} for d in raw_directors]

        # Build genres as list of {tag: ...} dicts
        raw_genres = meta.get('genres', [])
        genres = [{'tag': g} if isinstance(g, str) else g for g in raw_genres]

        tmdb_id = meta.get('tmdb_id')
        imdb_id = meta.get('imdb_id')

        # Find copies across libraries (HTTP API based)
        libraries = []
        library_keys = {}
        if tmdb_id or imdb_id:
            try:
                copies = plex_service.find_movie_copies(
                    meta.get('title', ''),
                    tmdb_id=int(tmdb_id) if tmdb_id else None,
                    imdb_id=imdb_id,
                )
                for copy in copies:
                    lib_name = copy.get('library_name', '')
                    rk = copy.get('ratingKey') or copy.get('rating_key')
                    if lib_name and rk and lib_name not in library_keys:
                        libraries.append(lib_name)
                        library_keys[lib_name] = rk
            except Exception as e:
                logger.warning(f"Library copies search failed: {e}")

        # Build proxy URLs for images
        clearlogo_url = None
        backdrop_url = None
        poster_url = None

        if meta.get('clearLogoPath'):
            clearlogo_url = f"/api/img/plex?url={meta['clearLogoPath']}"
        if meta.get('artPath'):
            backdrop_url = f"/api/img/plex?url={meta['artPath']}"
        if meta.get('thumbPath'):
            poster_url = f"/api/img/plex?url={meta['thumbPath']}"

        result = {
            'rating_key': rating_key,
            'title': meta.get('title', ''),
            'year': meta.get('year'),
            'summary': meta.get('summary', ''),
            'content_rating': meta.get('content_rating', meta.get('contentRating', '')),
            'studio': meta.get('studio', ''),
            'rating': meta.get('rating'),
            'duration': meta.get('duration', meta.get('duration_ms', 0)),
            'cast': cast,
            'genres': genres,
            'directors': directors,
            'tmdb_id': tmdb_id,
            'imdb_id': imdb_id,
            'libraries': libraries if libraries else ['Library'],
            'library_keys': library_keys if library_keys else {},
            'library_name': libraries[0] if libraries else 'Library',
            'clearlogo_url': clearlogo_url,
            'backdrop_url': backdrop_url,
            'poster_url': poster_url,
        }

        return jsonify(result)

    except Exception as e:
        logger.error(f"Error getting movie metadata for rating_key {rating_key}: {e}")
        return jsonify({'error': _public_error(e)}), 500

@app.route('/api/plex/file-info/<int:rating_key>')
def plex_file_info(rating_key):
    """File Info sheet (movie modal ⓘ button): versions/parts/streams + NAS path.

    Requires a signed-in session — it exposes real NAS file paths.
    Path mapping lives in app/plex_file_info.py (PLEX_PATH_MAP override).
    """
    err = _require_auth()
    if err:
        return err
    from app.plex_file_info import build_file_info
    try:
        plex = get_plex_for_request()
        info = build_file_info(plex, rating_key, settings,
                               apply_path_map=plex is plex_service)
        if not info:
            return jsonify({'error': 'Not found'}), 404
        return jsonify(info)
    except Exception as e:
        logger.error(f"Error building file info for rating_key {rating_key}: {e}")
        return jsonify({'error': 'Failed to load file info'}), 500


# ---------------------------------------------------------------------------
# Fix Match — owner-only Plex rematch from the movie/show popup (app/plex_match.py)
# ---------------------------------------------------------------------------

def _fix_match_invalidate(plex, rating_key, items):
    """Drop every Luma cache that could still show the old match for this item."""
    import app.plex_service as _ps_mod
    try:
        with _ps_mod._metadata_cache_lock:
            _ps_mod._metadata_cache.pop(rating_key, None)
    except Exception as exc:
        logger.warning(f"Fix Match: metadata cache clear failed: {exc}")
    for key in (rating_key, str(rating_key)):
        _plex_ratings_cache.pop(key, None)
        _ultrablur_cache.pop(key, None)
    _ultrablur_guid_cache.clear()
    _ownership_cache.clear()
    try:
        from app import rt_top_reviews as _rt
        with _rt._lock:
            for it in items:
                if not it or not it.get('title'):
                    continue
                mt = 'tv' if it.get('type') == 'show' else 'movie'
                for y in (it.get('year'), None):
                    _rt._cache.pop(f"{mt}|{it['title'].strip().lower()}|{y or ''}", None)
    except Exception as exc:
        logger.warning(f"Fix Match: RT cache clear failed: {exc}")

    def _rebuild():
        try:
            plex.build_ownership_index(force=True)
        except Exception as exc:
            logger.warning(f"Fix Match: ownership rebuild failed: {exc}")
    threading.Thread(target=_rebuild, name='fixmatch-ownership', daemon=True).start()
    try:
        _vibe_refresh_async(plex, getattr(plex, 'plex_url', '') or 'global')
    except Exception as exc:
        logger.warning(f"Fix Match: vibe refresh failed: {exc}")


def _fix_match_followup(plex, rating_key, out):
    """Plex finishes the external-id/artwork refresh a few seconds after the match call.
    Re-check then, and invalidate + rebuild again so ownership/detail never keep the old tmdb id."""
    def _later():
        from app import plex_match as _pm
        for delay in (10, 45):
            time.sleep(delay)
            try:
                cur = _pm.get_item(plex, rating_key)
            except Exception as exc:
                logger.warning(f"Fix Match: follow-up read failed: {exc}")
                continue
            _fix_match_invalidate(plex, rating_key, [out['before'], out['after'], cur])
            logger.info(f"Fix Match: follow-up {rating_key} now {cur['title']!r} ({cur['year']}) tmdb {cur.get('tmdb_id')}")
    threading.Thread(target=_later, name='fixmatch-followup', daemon=True).start()


def _fix_match_error(exc):
    from app.plex_match import MatchError
    if isinstance(exc, MatchError):
        return jsonify({'error': str(exc)}), exc.status
    logger.error(f"Fix Match error: {exc}")
    return jsonify({'error': 'Something went wrong'}), 500


@app.route('/api/plex/match/<int:rating_key>/search')
def plex_match_search(rating_key):
    err = _require_admin()
    if err:
        return err
    from app import plex_match
    title = (request.args.get('title') or '').strip()[:200]
    try:
        year = int(request.args.get('year', ''))
    except ValueError:
        year = None
    try:
        resp = jsonify(plex_match.search(get_plex_for_request(), rating_key, title, year))
        resp.headers['Cache-Control'] = 'no-store'
        return resp
    except Exception as exc:
        return _fix_match_error(exc)


@app.route('/api/plex/match/<int:rating_key>/apply', methods=['POST'])
def plex_match_apply(rating_key):
    err = _require_admin()
    if err:
        return err
    from app import plex_match
    data = request.get_json(silent=True) or {}
    guid = str(data.get('guid') or '').strip()
    name = str(data.get('name') or '').strip()[:300]
    try:
        year = int(data.get('year')) if data.get('year') not in (None, '') else None
    except (TypeError, ValueError):
        year = None
    plex = get_plex_for_request()
    try:
        out = plex_match.apply(plex, rating_key, guid, name, year)
    except Exception as exc:
        return _fix_match_error(exc)
    _fix_match_invalidate(plex, rating_key, [out['before'], out['after']])
    _fix_match_followup(plex, rating_key, out)
    a = out['after']
    return jsonify({'ok': True, 'rating_key': rating_key, 'type': a['type'], 'title': a['title'],
                    'year': a['year'], 'guid': a['guid'], 'tmdb_id': a['tmdb_id'],
                    'changed': out['before']['guid'] != a['guid']})


@app.route('/api/plex/match/<int:rating_key>/unmatch', methods=['POST'])
def plex_match_unmatch(rating_key):
    err = _require_admin()
    if err:
        return err
    from app import plex_match
    plex = get_plex_for_request()
    try:
        out = plex_match.unmatch(plex, rating_key)
    except Exception as exc:
        return _fix_match_error(exc)
    _fix_match_invalidate(plex, rating_key, [out['before'], out['after']])
    _fix_match_followup(plex, rating_key, out)
    a = out['after']
    return jsonify({'ok': True, 'rating_key': rating_key, 'type': a['type'], 'title': a['title'],
                    'year': a['year'], 'guid': a['guid'], 'tmdb_id': a['tmdb_id']})


@app.route('/api/reviews/top')
def top_reviews():
    """Rotten Tomatoes reviews for the movie modal's "Ratings & Reviews" row.

    Query: title (required), year, media_type=movie|tv.
    Critic reviews (Top Critics first); falls back to audience reviews
    (verified first) when RT has no critic reviews. See app/rt_top_reviews.py
    (cached server-side).
    """
    from app.rt_top_reviews import get_top_reviews
    title = (request.args.get('title') or '').strip()
    try:
        year = int(request.args.get('year', ''))
    except ValueError:
        year = None
    media_type = 'tv' if request.args.get('media_type') == 'tv' else 'movie'
    if not title:
        return jsonify({'source': None, 'reviews': [], 'url': None})
    try:
        resp = jsonify(get_top_reviews(title[:200], year, media_type))
        resp.headers['Cache-Control'] = 'private, max-age=600'
        return resp
    except Exception as e:
        logger.error(f"Error fetching top reviews for {title!r} ({year}): {e}")
        return jsonify({'source': None, 'reviews': [], 'url': None})


# Recently Watched — Plex history, collapsed to one tile per title.
# Short TTL: this rail is the one place in the app that should visibly react to
# something you finished five minutes ago.
_recently_watched_cache: Dict[str, tuple] = {}
_RECENTLY_WATCHED_TTL = 120


# Download tracking endpoints


def _parse_torrent_name(name: str, category: str = '') -> dict:
    """Extract title, year, and media_type from a torrent filename."""
    import re
    media_type = 'movie'
    year = ''

    # Strip file extensions (.mp4, .mkv, .avi, etc.)
    name = re.sub(r'\.(mp4|mkv|avi|m4v|ts|wmv|flv|webm)$', '', name, flags=re.IGNORECASE)

    title = name

    ep_match = re.search(r'S(\d{2})E(\d{2})', name, re.IGNORECASE)
    if ep_match or 'tv' in category.lower() or 'sonarr' in category.lower():
        media_type = 'tv'
        show = re.split(r'S\d{2}E\d{2}|S\d{2}(?!E)|[._ ](?:19|20)\d{2}[._ ]', name, flags=re.IGNORECASE)[0]
        title = show.replace('.', ' ').replace('_', ' ').strip()
    else:
        yr = re.search(r'[._ ]((?:19|20)\d{2})[._ ]', name)
        if yr:
            year = yr.group(1)
            title = name[:yr.start()].replace('.', ' ').replace('_', ' ').strip()
        else:
            # Also try year at end of string (no trailing separator)
            yr_end = re.search(r'[._ ]((?:19|20)\d{2})$', name)
            if yr_end:
                year = yr_end.group(1)
                title = name[:yr_end.start()].replace('.', ' ').replace('_', ' ').strip()
            else:
                title = re.split(r'[._ ](?:1080p|720p|2160p|4K|BluRay|WEB|HDTV|REMUX|x264|x265|H\.?264|H\.?265|AAC|DTS)', name, flags=re.IGNORECASE)[0]
                title = title.replace('.', ' ').replace('_', ' ').strip()

    return {'title': title, 'year': year, 'media_type': media_type}


def _parse_season_episode(name: str) -> tuple:
    """Pull (season, episode) from a torrent name. Episode is None for season
    packs. Returns (None, None) when nothing matches."""
    import re
    m = re.search(r'[sS](\d{1,2})[eE](\d{1,2})', name)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r'(\d{1,2})x(\d{2})', name)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r'[sS](\d{1,2})(?![eE\d])', name)   # season pack, e.g. "Show S02"
    if m:
        return int(m.group(1)), None
    return None, None


_history_cache: Dict[str, tuple] = {}  # key → (timestamp, data)
_HISTORY_CACHE_TTL = 180  # 3 minutes

@app.route('/api/downloads/history')
def get_download_history():
    """Get download history from qBittorrent completed torrents + auto_renamer,
    enriched with TMDb poster/id.  Default limit 30, max 100."""
    try:
        from concurrent.futures import ThreadPoolExecutor
        import requests as req
        from app.auto_rename import auto_renamer

        limit = min(int(request.args.get('limit', 30)), 100)

        # --- Endpoint-level cache (3 min TTL) ---
        cache_key = f'history_{limit}'
        cached = _history_cache.get(cache_key)
        if cached:
            ts, data = cached
            if time.time() - ts < _HISTORY_CACHE_TTL:
                return jsonify(data)

        # --- Build lookup from auto_renamer history (keyed by hash) ---
        renamer_by_hash = {}
        for item in auto_renamer.get_history(limit=100):
            h = (item.get('torrent_hash') or '').lower()
            if h:
                renamer_by_hash[h] = item

        # --- Fetch completed torrents from qBittorrent ---
        qb_items = []
        try:
            session = _qbit_new_session()  # no proxy, never follows a redirect
            login_resp = session.post(
                f"{settings.get('qbittorrent.url')}/api/v2/auth/login",
                data={
                    'username': settings.get('qbittorrent.username'),
                    'password': settings.get('qbittorrent.password'),
                },
                timeout=10, allow_redirects=False,
            )
            if _qbit_login_ok(login_resp):
                torrents_resp = session.get(
                    f"{settings.get('qbittorrent.url')}/api/v2/torrents/info",
                    timeout=10,
                )
                if torrents_resp.status_code == 200:
                    qb_items = [
                        t for t in torrents_resp.json()
                        if t.get('progress', 0) >= 1.0
                    ]
        except Exception as e:
            logger.warning(f"qBittorrent unavailable for history: {e}")

        # --- Union qB completed torrents with the persistent auto_renamer
        # history. qBittorrent removes torrents once Radarr/Sonarr import them,
        # so qB alone silently drops recently-imported downloads — the
        # auto_renamer log keeps them. Key by hash; the live qB torrent (when
        # present) supplies tracker/category, the persistent record supplies
        # title/metadata. This is why the feed could read "no downloads" even
        # when titles had just finished. ---
        qb_by_hash = {}
        for t in qb_items:
            h = (t.get('hash') or '').lower()
            if h:
                qb_by_hash[h] = t

        def _completion_ts(h):
            t = qb_by_hash.get(h)
            if t:
                return t.get('completion_on', t.get('added_on', 0)) or 0
            return (renamer_by_hash.get(h) or {}).get('completed_timestamp', 0) or 0

        union_hashes = list(qb_by_hash.keys())
        for h in renamer_by_hash:
            if h not in qb_by_hash:
                union_hashes.append(h)
        union_hashes.sort(key=_completion_ts, reverse=True)
        union_hashes = union_hashes[:limit]

        items_meta = []
        for t_hash in union_hashes:
            t = qb_by_hash.get(t_hash)
            renamer = renamer_by_hash.get(t_hash)

            if renamer:
                title = renamer.get('tmdb_title', '')
                year = str(renamer.get('tmdb_year', ''))
                media_type = renamer.get('media_type', 'movie')
                success = renamer.get('success', True)
                error_msg = renamer.get('error_message')
                dest = renamer.get('destination_path', '')
            elif t:
                parsed = _parse_torrent_name(t.get('name', ''), t.get('category', ''))
                title = parsed['title']
                year = parsed['year']
                media_type = parsed['media_type']
                success = True
                error_msg = None
                dest = t.get('save_path', '')
            else:
                continue

            name = (t.get('name', '') if t else '') or (renamer.get('torrent_name', '') if renamer else '')
            # tracker/source come from the live qB torrent's category; a record
            # qB has already removed has no category → fall back by media type.
            if t:
                tracker_name = _normalize_tracker_url(t.get('tracker', ''))
                category = (t.get('category') or '').lower()
                if 'sonarr' in category:
                    source = 'sonarr'
                elif 'radarr' in category:
                    source = 'radarr'
                else:
                    source = 'manual'
            else:
                tracker_name = ''
                source = 'sonarr' if media_type == 'tv' else 'manual'

            season_num, episode_num = (None, None)
            if media_type == 'tv':
                season_num, episode_num = _parse_season_episode(name)
            stored_tmdb = (renamer or {}).get('tmdb_id')
            stored_poster = (renamer or {}).get('poster_path')
            items_meta.append({
                'qb_category': (t.get('category') or '').lower() if t else '',
                'torrent_hash': t_hash,
                'torrent_name': name,
                'title': title,
                'year': year,
                'media_type': media_type,
                'completed_timestamp': _completion_ts(t_hash),
                'success': success,
                # v170: the library mover handled it (Downloads paints the row green only then)
                'imported': bool(renamer) and bool(success),
                'error_message': error_msg,
                'destination_path': dest,
                'tracker': tracker_name,
                'source': source,
                'season': season_num,
                'episode': episode_num,
                'tmdb_id': stored_tmdb,
                'poster_path': stored_poster,
            })

        # --- Resolve TMDb info in parallel (8 workers) ---
        def _resolve_one(item):
            # Prefer art/id persisted at grab/history-write time.
            if item.get('poster_path') and item.get('tmdb_id'):
                return item
            info = _resolve_tmdb_info(
                item['title'], item['year'], item['media_type'],
                tmdb_id=item.get('tmdb_id'),
            )
            return {
                **item,
                'poster_path': item.get('poster_path') or info.get('poster_path'),
                'tmdb_id': item.get('tmdb_id') or info.get('tmdb_id'),
            }

        with ThreadPoolExecutor(max_workers=8) as pool:
            history_enriched = list(pool.map(_resolve_one, items_meta))

        # Who started each download (see app/grab_origin.py).
        from app import grab_origin
        for h, o in zip(history_enriched, grab_origin.resolve(history_enriched, settings)):
            h.update(o)

        # Episode titles come from the Sonarr import webhooks (authoritative),
        # keyed by (series tmdb_id, season, episode).
        ep_title_index = {}
        for n in (_webhook_notifications or []):
            if n.get('media_type') != 'tv':
                continue
            tid, s, e, t_title = (n.get('tmdb_id'), n.get('season_number'),
                                  n.get('episode_number'), n.get('episode_title'))
            if tid and s is not None and e is not None and t_title:
                ep_title_index[(int(tid), int(s), int(e))] = t_title

        def _ep_title(h):
            tid, s, e = h.get('tmdb_id'), h.get('season'), h.get('episode')
            if tid and s is not None and e is not None:
                return ep_title_index.get((int(tid), int(s), int(e)))
            return None

        # Remap keys to match expected frontend format
        history = [{
            'torrent_hash': h['torrent_hash'],
            'torrent_name': h['torrent_name'],
            'tmdb_title': h['title'],
            'tmdb_year': h['year'],
            'media_type': h['media_type'],
            'completed_timestamp': h['completed_timestamp'],
            'success': h['success'],
            'imported': bool(h.get('imported')),
            'error_message': h['error_message'],
            'destination_path': h['destination_path'],
            'poster_path': h['poster_path'],
            'tmdb_id': h['tmdb_id'],
            'tracker': h['tracker'],
            'source': h['source'],
            'season': h.get('season'),
            'episode': h.get('episode'),
            'episode_title': _ep_title(h),
            'origin': h.get('origin', 'other'),
            'origin_label': h.get('origin_label', 'Other'),
        } for h in history_enriched]

        result = {'history': history}
        _history_cache[cache_key] = (time.time(), result)
        return jsonify(result)

    except Exception as e:
        logger.error(f"Error getting download history: {e}")
        return jsonify({'error': _public_error(e)}), 500

def _normalize_tracker_url(tracker_url: str) -> str | None:
    """Extract a short tracker name from a qBittorrent tracker URL."""
    if not tracker_url:
        return None
    try:
        from urllib.parse import urlparse
        host = urlparse(tracker_url).hostname or ''
        host = host.lower()
        _map = {
            'privatehd': 'PHD',
            'beyondhd': 'BHD',
            'beyond-hd': 'BHD',
            'iptorrents': 'IPT',
            'morethantv': 'MTV',
            'torrentleech': 'TL',
            'filelist': 'FL',
            'passthepopcorn': 'PTP',
            'broadcasthenet': 'BTN',
            'hdbits': 'HDB',
            'blutopia': 'BLU',
            'aither': 'ATH',
            'reelflix': 'RF',
            'cathode-ray.tube': 'CRT',
            'empornium': 'EMP',
            'anthelion': 'ANT',
            'uhdbits': 'UHD',
            'pixelhd': 'PxHD',
            'empirehost': 'IPT',
            'stackoverflow.tech': 'IPT',
            'bgp.technology': 'IPT',
        }
        for key, short in _map.items():
            if key in host:
                return short
        # Fallback: use domain name minus common prefixes
        parts = host.replace('tracker.', '').replace('async.', '').replace('routing.', '').split('.')
        name = parts[0] if parts else ''
        # Skip numeric-only segments (e.g. 127.0.0.1)
        if name and not name.replace('.', '').isdigit():
            return name.upper()[:6]
    except Exception:
        pass
    return None


def _dest_path_to_library_name(dest_path: str) -> str:
    """Map a destination file path to a human-readable Plex library name."""
    from app.config import Config
    _map = {
        Config.RECENT_ROOT:   'Recently Released',
        Config.MOVIES_ROOT:   'Movies',
        Config.FOURKAY_ROOT:  '4K Movies',
        Config.FULLRIPS_ROOT: 'Full Rips',
        Config.TV_ROOT:       'TV Shows',
        Config.TV_4K_ROOT:    '4K TV',
    }
    if hasattr(Config, 'TV_REMUX_ROOT'):
        _map[Config.TV_REMUX_ROOT] = 'Remux TV'
    for root, name in _map.items():
        if dest_path.startswith(root):
            return name
    return 'Library'

# Lightweight TMDb cache for notification items: {(title,year,type): (timestamp, {id, poster_path})}
_notification_tmdb_cache: dict = {}
_notification_tmdb_cache_lock = threading.Lock()
_NOTIFICATION_TMDB_TTL = 60 * 60  # 1 hour
_NOTIFICATION_TMDB_CACHE_MAX = 500


def _evict_notification_tmdb_cache():
    """Purge expired entries; if still over cap, drop oldest by insertion time.
    Must be called while holding _notification_tmdb_cache_lock."""
    now = time.time()
    expired_keys = [k for k, (ts, _) in list(_notification_tmdb_cache.items())
                    if now - ts >= _NOTIFICATION_TMDB_TTL]
    for k in expired_keys:
        del _notification_tmdb_cache[k]
    if len(_notification_tmdb_cache) > _NOTIFICATION_TMDB_CACHE_MAX:
        sorted_keys = sorted(_notification_tmdb_cache, key=lambda k: _notification_tmdb_cache[k][0])
        for k in sorted_keys[:len(_notification_tmdb_cache) - _NOTIFICATION_TMDB_CACHE_MAX]:
            del _notification_tmdb_cache[k]

# Webhook notification store — persisted to JSON, capped at 200
_webhook_notifications: list = []
_webhook_notifications_lock = _threading.Lock()
_WEBHOOK_NOTIFICATIONS_FILE = (
    os.path.join('logs', 'webhook_notifications.json') if os.name == 'nt'
    else '/app/data/webhook_notifications.json'
)

def _load_webhook_notifications():
    global _webhook_notifications
    try:
        if os.path.exists(_WEBHOOK_NOTIFICATIONS_FILE):
            with open(_WEBHOOK_NOTIFICATIONS_FILE, 'r') as f:
                _webhook_notifications = json.load(f)
    except Exception as e:
        logger.warning(f"Could not load webhook notifications: {e}")
        _webhook_notifications = []

def _save_webhook_notifications():
    """Write current list to disk (caller must hold _webhook_notifications_lock)."""
    try:
        os.makedirs(os.path.dirname(_WEBHOOK_NOTIFICATIONS_FILE), exist_ok=True)
        with open(_WEBHOOK_NOTIFICATIONS_FILE, 'w') as f:
            json.dump(_webhook_notifications, f)
    except Exception as e:
        logger.warning(f"Could not save webhook notifications: {e}")

def _add_webhook_notification(record: dict):
    with _webhook_notifications_lock:
        _webhook_notifications.insert(0, record)
        # Cap at 200 entries
        del _webhook_notifications[200:]
        _save_webhook_notifications()

# Load persisted webhook notifications on startup
_load_webhook_notifications()


# ---------------------------------------------------------------------------
# Manual-grab log — authoritative record of acquisitions the USER initiated
# (via the Sources panel grab). Lets the activity log show "Manual" vs the
# automation that grabbed something, with certainty instead of inference.
# ---------------------------------------------------------------------------
_manual_grab_lock = _threading.Lock()
_MANUAL_GRAB_FILE = (
    os.path.join('logs', 'manual_grab_log.json') if os.name == 'nt'
    else '/app/data/manual_grab_log.json'
)


def _record_origin(origin: str, **kw):
    """Record who started a grab for the Activity badge. Never raises."""
    try:
        from app import grab_origin
        from flask import has_app_context
        if 'evidence' not in kw and has_app_context() and getattr(g, 'origin_evidence', ''):
            kw['evidence'] = g.origin_evidence  # e.g. 'request page: <name>'
        grab_origin.record(origin, **kw)
        _history_cache.clear()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Origin record failed: {exc}")


def _clean_title_for_tmdb(title: str) -> str:
    """Strip junk that breaks TMDb search (e.g. 'Show (2004)' → 'Show')."""
    import re
    t = (title or '').strip()
    # Trailing parenthetical year — common in Sonarr/folder names
    t = re.sub(r'\s*\((?:19|20)\d{2}\)\s*$', '', t).strip()
    t = re.sub(r'\s+', ' ', t)
    return t


def _tmdb_poster_by_id(tmdb_id: int, media_type: str) -> dict:
    """Fetch poster_path (+ id) directly from TMDb by id."""
    result = {'tmdb_id': int(tmdb_id), 'poster_path': None}
    try:
        kind = 'tv' if media_type == 'tv' else 'movie'
        resp = requests.get(
            f'{tmdb.BASE_URL}/{kind}/{int(tmdb_id)}',
            params={'api_key': tmdb.api_key},
            timeout=8,
        )
        if resp.status_code == 200:
            data = resp.json() or {}
            result['poster_path'] = data.get('poster_path')
    except Exception:
        pass
    return result


def _resolve_tmdb_info(title: str, year: str, media_type: str,
                       tmdb_id: int | None = None) -> dict:
    """Resolve TMDb id + poster path for Activity/notification rows (cached).

    Release-group years often disagree with TMDb primary_release_year
    (e.g. Sound of Metal tagged 2019, TMDb 2020). A strict year search that
    misses was cached for an hour and left Activity with no art.
    Prefer a known tmdb_id; else search with year, then year±1, then no-year.
    Titles are cleaned of trailing (YYYY).
    """
    clean = _clean_title_for_tmdb(title)
    key = (clean, str(year or ''), media_type, int(tmdb_id) if tmdb_id else None)
    with _notification_tmdb_cache_lock:
        _evict_notification_tmdb_cache()
        cached = _notification_tmdb_cache.get(key)
        if cached:
            ts, data = cached
            age = time.time() - ts
            if age < _NOTIFICATION_TMDB_TTL:
                # Trust hits; only serve pure misses for 5 minutes so a bad
                # year miss can be retried after the fallback logic lands.
                if data.get('poster_path') or data.get('tmdb_id') or age < 300:
                    return data

    if tmdb_id:
        result = _tmdb_poster_by_id(int(tmdb_id), media_type)
        with _notification_tmdb_cache_lock:
            _notification_tmdb_cache[key] = (time.time(), result)
        return result

    # Check download metadata cache first (populated from Radarr queue)
    for meta in list(_dl_meta_cache.values()):
        meta_title = (meta.get('title') or '').lower()
        if not meta.get('tmdb_id') or meta_title != clean.lower():
            continue
        meta_year = str(meta.get('year', '') or '')
        year_ok = (not year) or meta_year == str(year)
        if not year_ok:
            try:
                year_ok = abs(int(meta_year or 0) - int(year or 0)) <= 1
            except Exception:
                year_ok = False
        if not year_ok:
            continue
        result = {'tmdb_id': meta['tmdb_id'], 'poster_path': meta.get('poster_path')}
        if result.get('tmdb_id') and not result.get('poster_path'):
            filled = _tmdb_poster_by_id(int(result['tmdb_id']), media_type)
            if filled.get('poster_path'):
                result['poster_path'] = filled['poster_path']
        with _notification_tmdb_cache_lock:
            _notification_tmdb_cache[key] = (time.time(), result)
        return result

    result = {'tmdb_id': None, 'poster_path': None}
    try:
        yr = int(year) if year and str(year).isdigit() else None
        results = []
        if media_type == 'tv':
            if yr:
                results = tmdb.search_tv(clean, year=yr) or []
            if not results:
                results = tmdb.search_tv(clean) or []
        else:
            if yr:
                results = tmdb.search_movies(clean, year=yr) or []
                if not results:
                    for alt in (yr - 1, yr + 1):
                        results = tmdb.search_movies(clean, year=alt) or []
                        if results:
                            break
            if not results:
                results = tmdb.search_movies(clean) or []
        if results:
            pick = results[0]
            cl = clean.lower()
            for r in results:
                rt = (r.get('title') or r.get('name') or '').lower()
                if rt == cl:
                    pick = r
                    break
            result['tmdb_id'] = pick.get('id')
            result['poster_path'] = pick.get('poster_path')
        with _notification_tmdb_cache_lock:
            _notification_tmdb_cache[key] = (time.time(), result)
    except Exception:
        pass
    return result


@app.route('/api/notifications/unseen')
def get_unseen_notifications():
    """Get unseen download notifications (successful downloads since last seen)"""
    try:
        from app.auto_rename import auto_renamer

        # Determine seen-at file path (same Docker-vs-Windows pattern as AutoRenamer)
        if os.name == 'nt':
            seen_file = os.path.join('logs', 'notifications_seen_at.json')
        else:
            seen_file = '/app/data/notifications_seen_at.json'

        # Read last-seen timestamp
        seen_at = 0.0
        if os.path.exists(seen_file):
            try:
                with open(seen_file, 'r') as f:
                    seen_at = json.load(f).get('seen_at', 0.0)
            except Exception:
                seen_at = 0.0

        # --- Source 1: AutoRenamer history ---
        history = auto_renamer.get_history()
        renamer_items = [
            item for item in history
            if item.get('success') and item.get('completed_timestamp', 0) > seen_at
        ]

        # --- Source 2: Webhook notifications ---
        with _webhook_notifications_lock:
            webhook_items = [
                item for item in _webhook_notifications
                if item.get('completed_timestamp', 0) > seen_at
            ]

        # --- Source 2b: Luma library_notify local buffer (when the bell hook was unset) ---
        try:
            from app import library_notify as _ln
            for item in _ln.local_records(seen_at):
                webhook_items.append(item)
        except Exception:
            pass

        # Build unified list from renamer items
        unified = []
        seen_keys: set = set()  # (title_lower, year) for dedup

        for item in renamer_items:
            title = item.get('tmdb_title', '')
            year = item.get('tmdb_year', '')
            ts = item.get('completed_timestamp', 0)
            key = (title.lower(), str(year))
            seen_keys.add((key, ts))
            tmdb_info = _resolve_tmdb_info(
                title, str(year), item.get('media_type', 'movie')
            )
            unified.append({
                'tmdb_title': title,
                'tmdb_year': year,
                'media_type': item.get('media_type', 'movie'),
                'completed_timestamp': ts,
                'library_name': _dest_path_to_library_name(item.get('destination_path', '')),
                'poster_path': tmdb_info.get('poster_path'),
                'tmdb_id': tmdb_info.get('tmdb_id'),
                'season_number': item.get('season_number'),
                'episode_number': item.get('episode_number'),
            })

        # Merge webhook items, deduplicating against renamer items
        for item in webhook_items:
            title = item.get('title', '')
            year = item.get('year', '')
            ts = item.get('completed_timestamp', 0)
            key = (title.lower(), str(year))
            # Skip if renamer already has this title+year within 5 minutes
            is_dupe = any(
                k == key and abs(t - ts) < 300
                for k, t in seen_keys
            )
            if is_dupe:
                continue
            # Webhook items may already have tmdb_id from the Radarr/Sonarr payload
            tmdb_id = item.get('tmdb_id')
            tmdb_info = _resolve_tmdb_info(title, str(year), item.get('media_type', 'movie'))
            poster_path = tmdb_info.get('poster_path')
            if not tmdb_id:
                tmdb_id = tmdb_info.get('tmdb_id')
            unified.append({
                'tmdb_title': title,
                'tmdb_year': year,
                'media_type': item.get('media_type', 'movie'),
                'completed_timestamp': ts,
                'library_name': _dest_path_to_library_name(item.get('dest_path', '')),
                'poster_path': poster_path,
                'tmdb_id': tmdb_id,
                'season_number': item.get('season_number'),
                'episode_number': item.get('episode_number'),
            })

        # Sort by timestamp descending, cap at 20
        unified.sort(key=lambda x: x.get('completed_timestamp', 0), reverse=True)
        unseen = unified[:20]

        return jsonify({'count': len(unseen), 'items': unseen})

    except Exception as e:
        logger.error(f"Error getting unseen notifications: {e}")
        return jsonify({'count': 0, 'items': []})

@app.route('/api/notifications/mark-seen', methods=['POST'])
def mark_notifications_seen():
    """Mark all notifications as seen"""
    try:
        import time as _time

        if os.name == 'nt':
            seen_file = os.path.join('logs', 'notifications_seen_at.json')
        else:
            seen_file = '/app/data/notifications_seen_at.json'

        os.makedirs(os.path.dirname(seen_file), exist_ok=True)
        with open(seen_file, 'w') as f:
            json.dump({'seen_at': _time.time()}, f)

        return jsonify({'success': True})

    except Exception as e:
        logger.error(f"Error marking notifications seen: {e}")
        return jsonify({'success': False, 'error': _public_error(e)}), 500

# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------

@app.route('/api/downloads/remove/<torrent_hash>', methods=['DELETE', 'POST'])
def remove_from_tracking(torrent_hash):
    """Remove a torrent from qBittorrent (and optionally delete files on disk).

    Accepts deleteFiles / delete_files via query string or JSON body (default
    false = remove torrent only, keep files). With deleteFiles the owner must
    be signed in with a session (start_flow.require_signed_in_owner); the
    implicit LAN owner, the service key and no session get 401 with
    "sign_in": true, everyone else 403. Also drops app tracking + busts
    the downloads-queue micro-cache so Activity refreshes immediately.
    """
    try:
        import requests as req

        body = request.get_json(silent=True) or {} if request.method == 'POST' else {}
        raw = (
            request.args.get('deleteFiles')
            or request.args.get('delete_files')
            or body.get('deleteFiles')
            or body.get('delete_files')
            or 'false'
        )
        delete_files = str(raw).lower() in ('1', 'true', 'yes')
        if delete_files:
            # Deleting files is a destructive file action (PM ruling): only the
            # owner signed in with a session, even with LAN sign-in off. Removing
            # the torrent alone keeps today's access.
            _user, err = _start_flow.require_signed_in_owner()
            if err is not None:
                resp, status = err
                resp.headers['Cache-Control'] = 'no-store'
                return resp, status

        h = (torrent_hash or '').strip().lower()
        if not h or len(h) < 16:
            return jsonify({'success': False, 'error': 'Invalid torrent hash'}), 400

        qbit_url = settings.get('qbittorrent.url')
        if not qbit_url:
            return jsonify({'success': False, 'error': 'qBittorrent not configured', 'needs_setup': 'qbittorrent'}), 500

        qs = _qbit_new_session()  # no proxy, never follows a redirect
        lr = qs.post(
            f"{qbit_url}/api/v2/auth/login",
            data={
                'username': settings.get('qbittorrent.username'),
                'password': settings.get('qbittorrent.password'),
            },
            timeout=8, allow_redirects=False,
        )
        if not _qbit_login_ok(lr):
            return jsonify({'success': False, 'error': 'qBittorrent login failed'}), 502

        dr = qs.post(
            f"{qbit_url}/api/v2/torrents/delete",
            data={
                'hashes': h,
                'deleteFiles': 'true' if delete_files else 'false',
            },
            timeout=15,
        )
        if not _qbit_ok(dr):
            return jsonify({
                'success': False,
                'error': f'qBittorrent delete failed ({dr.status_code})',
            }), 502

        try:
            from app.auto_rename import auto_renamer
            if auto_renamer:
                auto_renamer.remove_from_tracking(h)
                if torrent_hash != h:
                    auto_renamer.remove_from_tracking(torrent_hash)
        except Exception as te:
            logger.warning(f"remove tracking after qBit delete: {te}")

        # Bust queue micro-cache so Activity / Downloads pollers see the removal.
        try:
            _queue_cache['data'] = None
            _queue_cache['ts'] = 0.0
        except Exception:
            pass

        return jsonify({
            'success': True,
            'hash': h,
            'deleteFiles': delete_files,
            'message': (
                'Deleted torrent and files'
                if delete_files
                else 'Removed from qBittorrent'
            ),
        })

    except Exception as e:
        logger.error(f"Error removing download {torrent_hash}: {e}")
        return jsonify({'success': False, 'error': _public_error(e)}), 500

def _bencode_element_end(data: bytes, idx: int) -> int:
    """Return the index just past the bencoded element starting at *idx*."""
    c = data[idx:idx + 1]
    if c == b'i':                       # integer: i<num>e
        return data.index(b'e', idx) + 1
    if c == b'l' or c == b'd':          # list / dict
        idx += 1
        while data[idx:idx + 1] != b'e':
            idx = _bencode_element_end(data, idx)
        return idx + 1
    colon = data.index(b':', idx)       # string: <len>:<bytes>
    length = int(data[idx:colon])
    return colon + 1 + length


def _torrent_info_hash(data: bytes):
    """Compute the v1 info-hash (sha1 of the raw 'info' dict) of a .torrent.

    Returns a lowercase hex digest, or None if the bytes aren't a bencoded
    torrent. Used to positively identify the exact torrent we handed qBit so we
    NEVER track an unrelated one.
    """
    try:
        import hashlib
        if data[:1] != b'd':
            return None
        idx = 1
        while data[idx:idx + 1] != b'e':
            colon = data.index(b':', idx)
            klen = int(data[idx:colon])
            kstart = colon + 1
            key = data[kstart:kstart + klen]
            idx = kstart + klen
            vstart = idx
            idx = _bencode_element_end(data, idx)
            if key == b'info':
                return hashlib.sha1(data[vstart:idx]).hexdigest().lower()
        return None
    except Exception:
        return None


def _magnet_info_hash(magnet: str):
    """v171+ (Reviewer): the shared parser (app.magnet.btih), the same one TV grabs use."""
    from app.magnet import btih
    return btih(magnet)


def _fetch_pasted_torrent(url: str):
    """Fetch a user-supplied .torrent link with the per-hop outbound guard.

    The single swap point for the tracker stack's tracker_http."""
    from app import outbound_guard
    return outbound_guard.fetch(url)


def _safe_magnet(uri: str) -> Optional[str]:
    """A magnet URI that is one line, or None. qBittorrent splits its `urls`
    field on newlines, so a second line would be fetched by qBit itself."""
    from app.tracker_sources import safe_magnet
    return safe_magnet(uri)


def _track_grab(torrent_hash, tmdb_data, torrent_name=None):
    """Hand a confirmed grab to the library mover, which files it into the library.

    v300: never hand TV to library_mover / AutoRenamer — that path hard-skips
    TV (error=tv) and leaves packs orphaned under the movie tag. TV grabs go
    through tv_grab (luma-test-tv / luma-tv) instead.
    """
    mt = ((tmdb_data or {}).get('media_type') or '').lower()
    if mt in ('tv', 'show', 'series'):
        logger.warning('Refusing to track a TV grab on the movie library path (hash %s)', torrent_hash)
        return
    from app import library_mover
    library_mover.track(torrent_hash, tmdb_data, torrent_name)


def _downloads_add_tv(data):
    """Route a Sources TV grab that landed on /api/downloads/add through tv_grab.

    Sets qBit category+tag to this instance's TV name (luma-test-tv on test),
    ensures the series exists, writes a tv.db grabs row. Never calls
    library_mover (which would skip with error=tv).
    """
    import time as _time
    from app import tv_grab, tv_store
    from app.tv_monitor_routes import _series_for_tmdb

    tmdb_data = data.get('tmdb_data') or {}
    try:
        tmdb_id = int(tmdb_data.get('tmdb_id') or tmdb_data.get('id') or 0)
    except (TypeError, ValueError):
        tmdb_id = 0
    torrent_url = (data.get('torrent_url') or '').strip()
    title = (data.get('torrent_name') or tmdb_data.get('title') or '').strip()
    season, episode = data.get('season'), data.get('episode')
    ok_int = lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0  # noqa: E731

    if not tmdb_id or not torrent_url:
        return jsonify({'error': 'Missing show or download link'}), 400
    if not ok_int(season):
        return jsonify({'error': 'Pick a season before downloading this show'}), 400
    if episode is not None and not ok_int(episode):
        return jsonify({'error': 'Invalid episode'}), 400
    if not tv_grab.allowed():
        return jsonify({'error': tv_grab.OFF}), 403

    now = _time.time()
    sid, why = _series_for_tmdb(tmdb_id, now)
    if sid is None:
        return jsonify({'error': why or 'Add this show to TV first'}), 400

    with tv_store.connect() as conn:
        if episode is None:
            ids = [r['id'] for r in conn.execute(
                'SELECT id FROM episodes WHERE series_id = ? AND season_number = ?',
                (sid, season))]
        else:
            ids = [r['id'] for r in conn.execute(
                'SELECT id FROM episodes WHERE series_id = ? AND season_number = ?'
                ' AND episode_number = ?', (sid, season, episode))]

    size = data.get('size')
    item = {
        'title': title or f'TV S{season:02d}',
        'downloadUrl': torrent_url,
        'indexer': str(data.get('indexer') or '')[:200] or None,
        'quality': str(data.get('quality') or '')[:100] or None,
        'size': size if ok_int(size) else 0,
        'indexerId': None,
    }
    # tokens_only=False: this endpoint historically accepted magnets/Sources links
    # like the movie path; popup_grab keeps tokens_only=True for the TV sheet.
    g = tv_grab.grab(item, sid, season, ids, 'manual', now, tokens_only=False)
    if g.get('ok'):
        msg = 'Already downloading' if g.get('existing') else 'Download added successfully'
        return jsonify({'success': True, 'message': msg, 'hash': g.get('hash'), 'tv': True})
    if g.get('blocked'):
        return jsonify({'error': g.get('error') or tv_grab.OFF}), 403
    status = g.get('status')
    if isinstance(status, int) and status >= 400:
        body = {'error': g.get('error') or "Couldn't add download"}
        if g.get('pending'):
            body['pending'] = True
        return jsonify(body), status
    return jsonify({'error': g.get('error') or "Couldn't add download"}), 502


@app.route('/api/downloads/add', methods=['POST'])
def add_torrent_to_qbittorrent():
    """Add a torrent to qBittorrent and track it.

    ROBUSTNESS CONTRACT (do not regress — see the "Obsession 2026" incident):
    a 200 from this endpoint means the torrent is CONFIRMED present in
    qBittorrent. We never report success on a bare qBit 'Ok.' (that only means
    the add *request* was accepted, not that the .torrent link resolved — a dead
    Jackett/Prowlarr link silently produces no torrent), and we never track a
    torrent we didn't positively identify by hash. The old code did both, which
    reported a phantom "added" and tracked an unrelated torrent as the movie.

    Strategy: fetch + validate the .torrent server-side (so we detect dead links
    BEFORE lying about success and so qBit never has to reach the indexer), then
    upload the bytes, then poll qBit until the exact hash appears.
    """
    denied = _require_admin()
    if denied:
        return denied
    try:
        from app.outbound_guard import BlockedURL
        import requests as req
        import time as _time

        data = request.get_json(silent=True) or {}
        torrent_url = (data.get('torrent_url') or '').strip()
        tmdb_data = data.get('tmdb_data')
        torrent_name = data.get('torrent_name')

        if not torrent_url:
            return jsonify({'error': 'Missing torrent_url'}), 400
        # v300: TV titles must use tv_grab (luma-test-tv), never the movie tag + library_mover
        # skip path (error=tv). Route here when Sources still posts TV to this endpoint.
        mt = ((tmdb_data or {}).get('media_type') or '').lower()
        if mt in ('tv', 'show', 'series'):
            return _downloads_add_tv(data)
        # v171+ (Reviewer, test must not steal from prod): on the test instance a movie add is the
        # 'movie_grab' job and goes through instance.scoped_add with the test tag as category and
        # tag, like TV grabs, so it can only ever create a luma-test torrent. Prod: unchanged.
        # Refused before any link is fetched or qBit is contacted.
        test_tag = None
        if _instance.is_test():
            if not _instance.writes_allowed(MOVIE_GRAB_JOB):
                return jsonify({'error': MOVIE_GRAB_OFF}), 403
            from app.qbit_owner import tag_name
            test_tag = tag_name()
        add_category = test_tag or _qbit_app_category()

        is_src_link, real_url = _resolve_source_link(torrent_url)
        if is_src_link:
            if not real_url:
                return jsonify({'error': 'This download link has expired. Search again.'}), 410
            torrent_url = real_url
        if torrent_url.lower().startswith('magnet:'):
            if not _safe_magnet(torrent_url):
                return jsonify({'error': 'Link not allowed'}), 400

        # A Sources row from Luma's own trackers carries a release link, not
        # the tracker's real link (that one holds a passkey and stays here).
        _tsrc = _tracker_sources_mod()
        release_tok = _tsrc.release_token(torrent_url)
        if release_tok is not None:
            denied = _tracker_member_denied()
            if denied:
                return denied

        qbit_url = settings.get('qbittorrent.url')
        qbit_user = settings.get('qbittorrent.username')
        qbit_pass = settings.get('qbittorrent.password')
        if not qbit_url:
            return jsonify({'error': 'qBittorrent isn’t set up'}), 503

        logger.info(f"Grab-to-library: {torrent_name or '(unnamed)'}")

        is_magnet = torrent_url.lower().startswith('magnet:')
        expected_hash = None
        torrent_bytes = None
        # What qBit is handed for a magnet. For a release link that's the
        # tracker's magnet; torrent_url (the release link) is what gets recorded.
        add_url = torrent_url

        if release_tok is not None:
            try:
                kind, got = _tsrc.fetch_release(release_tok)
            except _tsrc.GrabError as e:
                return jsonify({'error': e.message}), e.status
            if kind == 'magnet':
                add_url = _safe_magnet(got)
                if not add_url:
                    return jsonify({'error': 'Link not allowed'}), 400
                is_magnet = True
                expected_hash = _magnet_info_hash(got)
            else:
                torrent_bytes = got
                expected_hash = _torrent_info_hash(got)
        elif is_magnet:
            expected_hash = _magnet_info_hash(torrent_url)
        else:
            # Fetch the .torrent ourselves. This is the crux of the fix: if the
            # indexer link is dead/expired/HTML we find out NOW and fail loudly,
            # instead of handing qBit a URL it silently fails to fetch.
            # Every hop is checked and pinned (no private/metadata addresses,
            # no automatic redirects) — see app/outbound_guard.py.
            try:
                dl = _fetch_pasted_torrent(torrent_url)
            except BlockedURL as e:
                logger.warning(f"Refused torrent link: {e}")
                return jsonify({'error': 'Link not allowed'}), 400
            except Exception as e:
                logger.error(f"Failed to fetch torrent from indexer: {type(e).__name__}")
                return jsonify({'error': 'Couldn’t get the torrent from that link'}), 502

            final_url = (dl.url or '').lower()
            body_head = dl.content[:8].lower() if dl.content else b''

            if final_url.startswith('magnet:'):
                torrent_url = _safe_magnet(dl.url)
                if not torrent_url:
                    return jsonify({'error': 'Link not allowed'}), 400
                is_magnet = True
                add_url = torrent_url
                expected_hash = _magnet_info_hash(torrent_url)
            elif body_head.startswith(b'magnet:'):
                lines = dl.content.decode('utf-8', 'ignore').strip().splitlines()
                torrent_url = _safe_magnet(lines[0] if lines else '')
                if not torrent_url:
                    return jsonify({'error': 'Link not allowed'}), 400
                is_magnet = True
                add_url = torrent_url
                expected_hash = _magnet_info_hash(torrent_url)
            elif dl.status_code == 200 and dl.content[:1] == b'd':
                torrent_bytes = dl.content
                expected_hash = _torrent_info_hash(torrent_bytes)
            else:
                ct = dl.headers.get('content-type', '')
                logger.error(
                    f"Indexer did not return a valid torrent "
                    f"(status={dl.status_code}, content-type={ct}, "
                    f"head={dl.content[:80]!r})"
                )
                return jsonify({
                    'error': 'The indexer returned an invalid or expired download link. '
                             'Nothing was added — re-search for a fresh source and try again.'
                }), 502

        # v171 (Tester FF-2): a magnet with no (or a short) btih, or a .torrent
        # whose info hash can't be read, is refused here: nothing goes to qBit.
        if not expected_hash:
            logger.warning('Grab-to-library refused: the release has no info hash')
            return jsonify({'error': 'This release has no info hash'}), 400

        # The link is checked (and fetched through the guard) before qBit is
        # contacted at all, so a refused link never logs in to qBittorrent.
        session = _qbit_new_session()  # no proxy, never follows a redirect
        try:
            login_response = session.post(
                f"{qbit_url}/api/v2/auth/login",
                data={'username': qbit_user, 'password': qbit_pass},
                timeout=10, allow_redirects=False,
            )
        except req.exceptions.RequestException as e:
            logger.error(f"qBittorrent unreachable: {type(e).__name__}")
            return _download_client_unavailable()
        if 300 <= login_response.status_code < 400:
            from app.qbit_connector import REDIRECTED
            logger.error(f"qBittorrent login redirected: {login_response.status_code}")
            return jsonify({'error': REDIRECTED}), 502
        if not _qbit_login_ok(login_response):
            logger.error(f"qBittorrent login failed: {login_response.status_code}")
            return jsonify({'error': 'Download client sign-in failed'}), 502

        def _qbit_category_torrents():
            try:
                tr = session.get(
                    f"{qbit_url}/api/v2/torrents/info",
                    params={'category': add_category},
                    timeout=10,
                )
                return tr.json() if tr.status_code == 200 else []
            except Exception as e:
                logger.warning(f"qBit torrents/info failed: {e}")
                return []

        # Snapshot existing hashes so a brand-new torrent is detectable even if
        # we couldn't compute the expected hash up front (e.g. hashless magnet).
        before_hashes = {t.get('hash', '').lower() for t in _qbit_category_torrents()}

        from app import torrent_submit as _submit
        from app.qbit_connector import add_ok as _add_ok, add_pending as _add_pending
        submit_kind = 'torrent' if torrent_bytes is not None else 'magnet'
        submit_payload = torrent_bytes if torrent_bytes is not None else add_url

        def _tracker_unconfirmed(result):
            body = {'error': _submit.NOT_CONFIRMED if result == _submit.PENDING else _submit.NO_USABLE}
            if result == _submit.PENDING:
                body['pending'] = True
            return jsonify(body), 409

        def _already(info_hash):
            logger.info(f"Torrent already in qBittorrent (hash {info_hash}) — reusing")
            if tmdb_data:
                try:
                    _track_grab(info_hash, tmdb_data, torrent_name)
                except Exception as e:
                    logger.error(f"Failed to track existing download: {e}")
            return jsonify({'success': True, 'message': 'Already downloading', 'hash': info_hash})

        # Add to qBit — upload the validated bytes when we have them, otherwise
        # hand over the magnet URI (qBit resolves magnets via DHT itself).
        add_fields = _qbit_add_fields()
        if test_tag:
            add_fields.update(category=test_tag, tags=test_tag)
        else:
            # The test install's own torrents carry its tag (shared qBittorrent,
            # see app/qbit_owner): it moves only those; prod skips them.
            from app.qbit_owner import tag_name
            add_fields['tags'] = tag_name()
        import contextlib as _ctx
        scope = _instance.scoped_add(MOVIE_GRAB_JOB, test_tag) if test_tag else _ctx.nullcontext()

        # Already in this category: do not upload again. A payload that carries
        # trackers the session is missing gets those URLs added; a private
        # payload with none, and an unreadable tracker list, are not success.
        if expected_hash and expected_hash in before_hashes:
            with scope as scope_obj:
                outcome = _submit.settle(
                    session, qbit_url, expected_hash, submit_kind, submit_payload,
                    duplicate=True, sent=False, permit=getattr(scope_obj, 'allow_trackers', None))
            private_payload = _submit.inspect(submit_kind, submit_payload).private is True
            if private_payload and outcome != _submit.CONFIRMED:
                return _tracker_unconfirmed(_submit.PENDING if outcome == _submit.SKIP else outcome)
            if outcome in (_submit.PENDING, _submit.UNUSABLE):
                return _tracker_unconfirmed(outcome)
            return _already(expected_hash)

        pre = _submit.precheck(session, qbit_url, expected_hash, submit_kind, submit_payload)
        if pre == _submit.CONFIRMED:
            return _already(expected_hash)
        if pre in (_submit.PENDING, _submit.UNUSABLE):
            return _tracker_unconfirmed(pre)

        tracker_result = _submit.SKIP
        try:
            with scope as scope_obj:
                if torrent_bytes is not None:
                    add_response = session.post(
                        f"{qbit_url}/api/v2/torrents/add",
                        files={'torrents': ('release.torrent', torrent_bytes, 'application/x-bittorrent')},
                        data=add_fields,
                        timeout=30,
                    )
                else:
                    add_response = session.post(
                        f"{qbit_url}/api/v2/torrents/add",
                        data={'urls': add_url, **add_fields},
                        timeout=30,
                    )
                permit = getattr(scope_obj, 'allow_trackers', None)
                if _add_pending(add_response):
                    tracker_result = _submit.PENDING
                elif not _qbit_ok(add_response):
                    tracker_result = 'http'
                elif _add_ok(add_response):
                    tracker_result = _submit.settle(
                        session, qbit_url, expected_hash, submit_kind, submit_payload,
                        duplicate=False, sent=True, permit=permit)
                else:
                    info = _submit.inspect(submit_kind, submit_payload)
                    if info.private is True or info.has_usable:
                        tracker_result = _submit.settle(
                            session, qbit_url, expected_hash, submit_kind, submit_payload,
                            duplicate=True, sent=True, permit=permit)
        except _instance.WritesBlocked:
            logger.info('Instance test: movie add refused by the write guard')
            return jsonify({'error': MOVIE_GRAB_OFF}), 403
        except Exception as e:
            logger.error(f"qBittorrent add request failed: {type(e).__name__}")
            return _download_client_unavailable()

        logger.info(f"qBittorrent add response: status={add_response.status_code}, text='{_qbit_body(add_response)[:80]}'")
        private_add = _submit.inspect(submit_kind, submit_payload).private is True
        if private_add and tracker_result not in (_submit.CONFIRMED, 'http'):
            tracker_result = _submit.PENDING if tracker_result == _submit.SKIP else tracker_result
        if tracker_result == 'http':
            return jsonify({'error': f'qBittorrent returned HTTP {add_response.status_code}'}), 502
        if tracker_result in (_submit.PENDING, _submit.UNUSABLE):
            return _tracker_unconfirmed(tracker_result)

        # Verify the torrent ACTUALLY landed. qBit's 'Ok.' proves nothing about
        # the URL resolving — poll for the concrete torrent before claiming success.
        confirmed_hash = None
        for _ in range(10):  # up to ~15s
            _time.sleep(1.5)
            current = _qbit_category_torrents()
            if expected_hash:
                for t in current:
                    if t.get('hash', '').lower() == expected_hash:
                        confirmed_hash = t['hash']
                        break
            if not confirmed_hash and not private_add:
                # Public adds only: a new hash since the snapshot is the torrent we just added.
                # A private payload is confirmed only as the hash that was requested.
                new = [t for t in current if t.get('hash', '').lower() not in before_hashes]
                if new:
                    new.sort(key=lambda x: x.get('added_on', 0), reverse=True)
                    confirmed_hash = new[0]['hash']
            if confirmed_hash:
                break

        if not confirmed_hash and tracker_result == _submit.CONFIRMED and expected_hash:
            confirmed_hash = expected_hash
        if not confirmed_hash:
            logger.error("Torrent was accepted by qBit but never appeared — treating as FAILED (no track).")
            return jsonify({
                'error': 'qBittorrent accepted the request but the torrent never appeared — '
                         'the link is likely dead. Nothing was added or tracked.'
            }), 502

        logger.info(f"✅ Torrent confirmed in qBittorrent (hash {confirmed_hash})")
        _record_origin('manual', info_hash=confirmed_hash, download_url=torrent_url,
                       tmdb_id=(tmdb_data or {}).get('tmdb_id') or (tmdb_data or {}).get('id'),
                       media_type=(tmdb_data or {}).get('media_type') or '',
                       title=(tmdb_data or {}).get('title') or torrent_name or '')

        # Positively identified — NOW it is safe to track for rename/library move.
        if tmdb_data:
            try:
                _track_grab(confirmed_hash, tmdb_data, torrent_name)
                logger.info(f"Download tracked for: {tmdb_data.get('title')}")
            except Exception as e:
                logger.error(f"Failed to track download: {e}")

        return jsonify({
            'success': True,
            'message': 'Download added successfully',
            'hash': confirmed_hash,
        })

    except Exception as e:
        logger.error(f"Error adding torrent: {type(e).__name__}")
        try:
            import requests as _rq
            if isinstance(e, _rq.exceptions.RequestException):
                return _download_client_unavailable()
        except Exception:
            pass
        return jsonify({'error': 'Couldn’t add download'}), 500

# Sonarr Integration Endpoints


# In-memory cache for Sonarr calendar. Kiosk polls every 15 min; cache evens
# out bursts of client reloads without going out of date on the upcoming window.
# Keyed by window (rolling `days` or an explicit start:end range) so the
# daily-kiosk widget, the watchlist page and the TV Calendar week pager don't
# evict each other's entry and re-hit Sonarr on every switch.
_sonarr_calendar_cache: Dict[str, tuple] = {}  # key → (timestamp, episodes)
_SONARR_CALENDAR_TTL = 10 * 60  # 10 minutes
_SONARR_CALENDAR_MAX_KEYS = 16


# ── Home Assistant: smart-home panel endpoints ────────────────────────────
# Used by the kiosk smart-home modal. All endpoints gate on HA being
# configured in settings; when it isn't, they respond with enabled=false so
# the UI can hide itself silently instead of erroring out.

def _ha_creds():
    """Return (url, token) or (None, None) if HA isn't configured."""
    url = (settings.get('homeassistant.url') or '').strip()
    token = (settings.get('homeassistant.access_token') or '').strip()
    if not url or not token:
        return None, None
    return url, token


@app.route('/api/ha/service', methods=['POST'])
def ha_service_call():
    """Forward a service call to Home Assistant.

    Expects JSON body ``{"domain": "light", "service": "turn_on",
    "data": {"entity_id": "light.living_room", "brightness_pct": 80}}``.
    """
    from app.ha_service import call_service
    url, token = _ha_creds()
    if not url or not token:
        return jsonify({'ok': False, 'detail': 'Home Assistant is not configured'}), 200

    payload = request.get_json(silent=True) or {}
    domain = (payload.get('domain') or '').strip()
    service = (payload.get('service') or '').strip()
    data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
    if not domain or not service:
        return jsonify({'ok': False, 'detail': 'domain and service are required'}), 400

    result = call_service(url, token, domain, service, data)
    return jsonify(result)


# ---------------------------------------------------------------------------
# Web Push notification endpoints
# ---------------------------------------------------------------------------

@app.route('/api/push/vapid-key')
def push_vapid_key():
    """Return VAPID public key for push subscription."""
    try:
        from app.push_service import ensure_vapid_keys, get_subscription_count
        sm = SettingsManager()
        enabled = sm.get('notifications.web_push.enabled') or False
        pub, _ = ensure_vapid_keys(sm)
        return jsonify({
            'publicKey': pub,
            'enabled': enabled,
            'subscriptionCount': get_subscription_count(),
        })
    except Exception as e:
        logger.error(f"Error getting VAPID key: {e}")
        return jsonify({'error': _public_error(e)}), 500

@app.route('/api/push/subscribe', methods=['POST'])
def push_subscribe():
    """Store a browser push subscription. Auto-enables web push on first subscribe."""
    try:
        from app.push_service import add_subscription
        info = request.get_json()
        if not info or not info.get('endpoint'):
            return jsonify({'error': 'Invalid subscription'}), 400
        user = _get_current_user()
        user_id = user['id'] if user else 0
        add_subscription(user_id, info)
        # Auto-enable web push when first device subscribes
        sm = SettingsManager()
        if not sm.get('notifications.web_push.enabled'):
            sm.update({"notifications": {"web_push": {"enabled": True}}})
            logger.info("Web Push auto-enabled on first subscription")
        return jsonify({'success': True})
    except Exception as e:
        logger.error(f"Error saving push subscription: {e}")
        return jsonify({'error': _public_error(e)}), 500

@app.route('/api/push/unsubscribe', methods=['POST'])
def push_unsubscribe():
    """Remove a push subscription."""
    try:
        from app.push_service import remove_subscription
        data = request.get_json()
        endpoint = data.get('endpoint', '') if data else ''
        remove_subscription(endpoint)
        return jsonify({'success': True})
    except Exception as e:
        logger.error(f"Error removing push subscription: {e}")
        return jsonify({'error': _public_error(e)}), 500

@app.route('/api/push/test', methods=['POST'])
def push_test():
    """Send a test push notification to all subscribers."""
    try:
        from app.push_service import send_push_notification, get_subscription_count
        count = get_subscription_count()
        if count == 0:
            return jsonify({'success': False, 'message': 'No subscribers'}), 200
        sent = send_push_notification(
            title='Test Movie (2025) added!',
            body='Tap to view details',
            tag='test',
            url='/',
        )
        return jsonify({'success': sent, 'message': f'Sent to {count} subscriber(s)' if sent else 'Push disabled'})
    except Exception as e:
        logger.error(f"Error sending test push: {e}")
        return jsonify({'error': _public_error(e)}), 500


# TV Show Endpoints
_tv_seasons_cache: Dict[int, tuple] = {}   # tmdb_id → (timestamp, result)
_TV_SEASONS_CACHE_TTL = 3600               # 1 hour — season/episode metadata is near-static
_TV_SEASONS_CACHE_MAX = 300


def _library_episodes(tvdb_id, tmdb_id):
    """Every episode your library knows about, keyed (season, episode).

    Plex and Sonarr are both TVDB-numbered — Sonarr writes the files Plex
    imports — so their episode lists union cleanly with no reconciliation.
    Neither is complete alone: 31 shows here are in Plex but not Sonarr, and
    28 more have episodes Plex holds that Sonarr has never heard of, so a
    single-source grid either loses whole shows or hides owned episodes.

    Plex contributes ownership + the rating_key that makes Play work; Sonarr
    contributes episodes that exist but aren't downloaded yet, so gaps stay
    visible and searchable.
    """
    lib = {}

    # --- Sonarr first: the "what exists" skeleton, incl. not-yet-downloaded ---
    try:
        sonarr = get_sonarr_for_request()
        if sonarr and sonarr.enabled:
            matches = sonarr.get_series(tvdb_id=tvdb_id, tmdb_id=tmdb_id)
            if matches:
                for ep in sonarr.get_episodes(matches[0]['id']):
                    s, e = ep.get('seasonNumber'), ep.get('episodeNumber')
                    if s is None or e is None:
                        continue
                    lib[(s, e)] = {
                        'air_date': ep.get('airDate'),
                        'title': ep.get('title'),
                        'overview': ep.get('overview') or '',
                        'runtime': ep.get('runtime') or None,
                        'rating_key': None,
                    }
    except Exception as e:
        logger.warning(f"Season grid: Sonarr unavailable for tmdb={tmdb_id}: {e}")

    # --- Plex second: authoritative for what is actually on disk ---
    try:
        index = plex_service.build_ownership_index()
        entry = (index['tv_by_tvdb'].get(tvdb_id) if tvdb_id else None) \
            or (index['tv_by_tmdb'].get(tmdb_id) if tmdb_id else None)
        if entry:
            for ep in plex_service.get_show_episodes(entry['rating_key']):
                s, e = ep.get('season_number'), ep.get('episode_number')
                if s is None or e is None:
                    continue
                row = lib.setdefault((s, e), {'air_date': None, 'title': None,
                                              'overview': '', 'runtime': None,
                                              'rating_key': None})
                row['rating_key'] = ep.get('rating_key')
                row['air_date'] = row['air_date'] or ep.get('originally_available_at')
                row['title'] = row['title'] or ep.get('title')
                row['overview'] = row['overview'] or ep.get('overview') or ''
                row['runtime'] = row['runtime'] or ep.get('runtime')
    except Exception as e:
        logger.warning(f"Season grid: Plex unavailable for tmdb={tmdb_id}: {e}")

    return lib


def _build_season_grid(tmdb_seasons, tvdb_id, tmdb_id):
    """Build the episode grid from the library, decorated with TMDb metadata.

    The grid used to come from TMDb with ownership painted on top, which breaks
    whenever TMDb partitions a show differently from TVDB: Hard Knocks is 21
    seasons on TMDb but 27 in Plex and Sonarr, so the newest episode had no row
    to live in and read as missing. Inverting it — library defines structure,
    TMDb decorates — removes that whole class of bug, because the grid is now
    in the same numbering as the ownership data and the playback rating_keys.

    TMDb episodes are matched by air date when that date is unique. When an
    entire binge-drop season shares one air date (e.g. The Secret Lives of
    Mormon Wives), unique-date matching would otherwise discard every still and
    season poster — fall back to (season, episode) coordinates, then to same
    episode_number among same-date candidates. Season posters fall back to the
    TMDb season with the same season_number when date mapping is empty.

    Falls back to the TMDb grid untouched for shows in neither Plex nor Sonarr.
    """
    lib = _library_episodes(tvdb_id, tmdb_id)
    if not lib:
        return tmdb_seasons

    # Index TMDb episodes for decoration. Unique air dates are preferred for
    # renumbered shows (Hard Knocks); colliding dates keep a candidate list so
    # binge drops can still resolve via season/episode coordinates.
    by_date_unique = {}
    by_date_all = {}
    by_coord = {}
    for season in tmdb_seasons:
        for ep in (season.get('episodes') or []):
            coord = (season.get('season_number'), ep.get('episode_number'))
            by_coord[coord] = (season, ep)
            air = ep.get('air_date')
            if not air:
                continue
            by_date_all.setdefault(air, []).append((season, ep))
    for air, items in by_date_all.items():
        if len(items) == 1:
            by_date_unique[air] = items[0]

    def _match_tmdb(s_num, e_num, air_date):
        if air_date and air_date in by_date_unique:
            return by_date_unique[air_date]
        if (s_num, e_num) in by_coord:
            return by_coord[(s_num, e_num)]
        if air_date and air_date in by_date_all:
            cands = by_date_all[air_date]
            same = [c for c in cands
                    if c[0].get('season_number') == s_num
                    and c[1].get('episode_number') == e_num]
            if len(same) == 1:
                return same[0]
            same_ep = [c for c in cands if c[1].get('episode_number') == e_num]
            if len(same_ep) == 1:
                return same_ep[0]
        return (None, None)

    grid = {}
    for (s_num, e_num), row in lib.items():
        t_season, t_ep = _match_tmdb(s_num, e_num, row.get('air_date'))
        t_ep = t_ep or {}
        grid.setdefault(s_num, []).append({
            'episode_number': e_num,
            'name': t_ep.get('name') or row['title'] or f'Episode {e_num}',
            'overview': t_ep.get('overview') or row['overview'] or '',
            'air_date': row['air_date'],
            'still_path': t_ep.get('still_path'),
            'runtime': t_ep.get('runtime') or row['runtime'],
            '_tmdb_season': (t_season or {}).get('season_number'),
        })

    # Append TMDb-only episodes — genuinely upcoming ones the library hasn't
    # learned about yet. A dated episode is safe to place whenever its date
    # isn't already covered. A *dateless* one (TBA, common for unannounced
    # episodes of an upcoming season) has no key to match on, so it's only safe
    # where TMDb and the library agree on numbering: if this TMDb season's
    # dated episodes landed on a different library season, the season has been
    # re-numbered and its coordinates mean something else entirely.
    covered_dates = {r['air_date'] for r in lib.values() if r['air_date']}
    lib_season_by_date = {}
    for (s_num, _), row in lib.items():
        if row['air_date']:
            # Prefer a unique library season for this date; collisions stay ambiguous.
            if row['air_date'] in lib_season_by_date and lib_season_by_date[row['air_date']] != s_num:
                lib_season_by_date[row['air_date']] = None
            else:
                lib_season_by_date.setdefault(row['air_date'], s_num)

    for season in tmdb_seasons:
        s_no = season.get('season_number')
        episodes = season.get('episodes') or []
        landed = {lib_season_by_date[e['air_date']] for e in episodes
                  if e.get('air_date') and e['air_date'] in lib_season_by_date
                  and lib_season_by_date[e['air_date']] is not None}
        renumbered = bool(landed) and landed != {s_no}
        for ep in episodes:
            air = ep.get('air_date')
            coord = (s_no, ep.get('episode_number'))
            if coord in lib:
                continue
            if (air in covered_dates) if air else renumbered:
                continue
            grid.setdefault(coord[0], []).append({
                'episode_number': coord[1],
                'name': ep.get('name') or f'Episode {coord[1]}',
                'overview': ep.get('overview') or '',
                'air_date': air,
                'still_path': ep.get('still_path'),
                'runtime': ep.get('runtime'),
                '_tmdb_season': season.get('season_number'),
            })

    out = []
    for s_num in sorted(grid):
        episodes = sorted(grid[s_num], key=lambda x: x['episode_number'])
        # Borrow the TMDb season's name/poster when this season's episodes map
        # onto exactly one TMDb season. If date matching found nothing (common
        # for same-day binge drops before coord fallback), use same-number.
        mapped = {e.pop('_tmdb_season') for e in episodes}
        mapped.discard(None)
        if len(mapped) == 1:
            src = next((s for s in tmdb_seasons
                        if s.get('season_number') == next(iter(mapped))), None)
        elif len(mapped) == 0:
            src = next((s for s in tmdb_seasons
                        if s.get('season_number') == s_num), None)
        else:
            src = None
        dated = [e['air_date'] for e in episodes if e.get('air_date')]
        out.append({
            'season_number': s_num,
            'name': (src or {}).get('name') or f'Season {s_num}',
            'overview': (src or {}).get('overview') or '',
            'air_date': min(dated) if dated else None,
            'poster_path': (src or {}).get('poster_path'),
            'episode_count': len(episodes),
            'episodes': episodes,
            'partial': False,
        })
    return out


def _plex_tv_seasons(tmdb_id: int, light: bool = False) -> Optional[Dict]:
    """Seasons/episodes payload (same shape as the TMDb one) built from Plex."""
    try:
        index = plex_service.build_ownership_index() or {}
    except Exception:
        return None
    entry = (index.get('tv_by_tmdb') or {}).get(int(tmdb_id)) or {}
    rk = entry.get('rating_key')
    if not rk:
        return None
    rk = int(rk)
    by_season: Dict[int, List[Dict]] = {}
    if not light:
        for ep in plex_service.get_show_episodes(rk) or []:
            by_season.setdefault(ep.get('season_number'), []).append({
                'episode_number': ep.get('episode_number'),
                'name': ep.get('title'),
                'overview': ep.get('overview') or '',
                'air_date': ep.get('originally_available_at'),
                'still_path': _plex_img(f"/library/metadata/{ep['rating_key']}/thumb") if ep.get('rating_key') else None,
                'runtime': ep.get('runtime'),
            })
    seasons_info = []
    for se in plex_service.get_show_children(rk) or []:
        num = se.get('index')
        eps = by_season.get(num, [])
        seasons_info.append({
            'season_number': num,
            'name': se.get('title') or (f'Season {num}' if num else 'Specials'),
            'overview': '',
            'air_date': None,
            'poster_path': _plex_img(se.get('thumbPath')),
            'episode_count': len(eps) or se.get('leafCount', 0),
            'episodes': eps,
            'partial': False,
        })
    tvdb_id = entry.get('tvdb_id')
    if not light and seasons_info:
        try:
            seasons_info = _build_season_grid(seasons_info, tvdb_id, tmdb_id)
        except Exception as e:
            logger.debug(f"Plex seasons: grid decoration skipped: {e}")
    return {'success': True, 'tmdb_id': tmdb_id, 'tvdb_id': tvdb_id, 'seasons': seasons_info,
            'light': light, 'source': 'plex'}


@app.route('/api/tv/seasons/<int:tmdb_id>')
def get_tv_seasons(tmdb_id):
    """Get TV show seasons and episodes from TMDB (cached 1h).

    A single TV modal open triggers 1+N TMDb calls; caching avoids re-fetching
    on every open and reduces the rate-limiting that made whole seasons vanish.

    Pass ?light=1 for season posters/names/counts only (no per-season episode
    fetches, no library grid). Used to unblock the Seasons button immediately.
    """
    try:
        import requests
        from concurrent.futures import ThreadPoolExecutor

        def _light_payload(tv_data):
            seasons_info = []
            for s in tv_data.get('seasons', []) or []:
                seasons_info.append({
                    'season_number': s.get('season_number'),
                    'name': s.get('name'),
                    'overview': s.get('overview') or '',
                    'air_date': s.get('air_date'),
                    'poster_path': s.get('poster_path'),
                    'episode_count': s.get('episode_count', 0),
                    'episodes': [],
                    'partial': False,
                })
            ext = tv_data.get('external_ids') or {}
            return {
                'success': True,
                'tmdb_id': tmdb_id,
                'tvdb_id': ext.get('tvdb_id'),
                'seasons': seasons_info,
                'light': True,
            }

        light = request.args.get('light') == '1'

        # Full cache hit — light callers can use it too (already has summaries).
        cached = _tv_seasons_cache.get(tmdb_id)
        if cached:
            ts, data = cached
            if time.time() - ts < _TV_SEASONS_CACHE_TTL:
                return jsonify(data)

        # Light: prefer the already-warmed /api/tv/<id> detail cache (30m) so
        # opening the modal after show details is essentially free.
        if light:
            detail_key = f"tv:{tmdb_id}"
            with _tmdb_detail_cache_lock:
                detail_cached = _tmdb_detail_cache.get(detail_key)
            if detail_cached:
                dts, ddata = detail_cached
                if time.time() - dts < _TMDB_DETAIL_TTL and ddata.get('seasons') is not None:
                    return jsonify(_light_payload(ddata))

        # Fetch TV show details with all seasons
        tmdb_key = settings.get('apis.tmdb.api_key', '') or Config.TMDB_API_KEY
        if not tmdb_key:
            # No TMDB: owned shows get their seasons and episodes from Plex.
            plex_payload = _plex_tv_seasons(tmdb_id, light)
            if plex_payload:
                return jsonify(plex_payload)
            return jsonify({'error': 'TMDb not configured', 'needs_setup': 'tmdb'}), 404
        url = f"https://api.themoviedb.org/3/tv/{tmdb_id}?api_key={tmdb_key}&append_to_response=external_ids"
        response = requests.get(url, timeout=10)

        if response.status_code == 429:
            return jsonify({'error': 'TMDb rate limited',
                            'retry_after': response.headers.get('Retry-After', '5')}), 429
        if not response.ok:
            return jsonify({'error': 'Failed to fetch TV show data'}), 502

        tv_data = response.json()

        # Warm shared detail cache only when it would not clobber a fuller entry.
        # This seasons fetch appends external_ids only — writing it blindly made
        # /api/tv/<id> return show data with no credits (empty Cast & Crew).
        with _tmdb_detail_cache_lock:
            cache_key = f"tv:{tmdb_id}"
            existing = _tmdb_detail_cache.get(cache_key)
            keep_existing = False
            if existing:
                ets, edata = existing
                if time.time() - ets < _TMDB_DETAIL_TTL and isinstance(edata, dict):
                    # Prefer any cached payload that already has credits/videos.
                    if edata.get("credits") is not None or edata.get("videos") is not None:
                        keep_existing = True
            if not keep_existing:
                _tmdb_detail_cache[cache_key] = (time.time(), tv_data)

        if light:
            return jsonify(_light_payload(tv_data))

        # Fetch each season's detail in parallel. A rate-limited/failed season is
        # retried once, then falls back to the show-level summary so it is never
        # silently dropped from the response (it renders flagged `partial`).
        def fetch_season(season_summary):
            season_number = season_summary.get('season_number')
            season_url = f"https://api.themoviedb.org/3/tv/{tmdb_id}/season/{season_number}?api_key={tmdb_key}"
            season_data = None
            for attempt in range(2):
                try:
                    r = requests.get(season_url, timeout=10)
                except requests.exceptions.RequestException:
                    r = None
                if r is not None and r.ok:
                    season_data = r.json()
                    break
                if r is not None and r.status_code == 429 and attempt == 0:
                    time.sleep(1)
                    continue
                break

            partial = season_data is None
            season_data = season_data or {}
            episodes = []
            # Skip guest_stars/crew — unused by the TV modal season/episode grids
            # and dominate payload size on long-running shows.
            for ep in season_data.get('episodes', []):
                episodes.append({
                    'episode_number': ep.get('episode_number'),
                    'name': ep.get('name'),
                    'overview': ep.get('overview'),
                    'air_date': ep.get('air_date'),
                    'still_path': ep.get('still_path'),
                    'runtime': ep.get('runtime'),
                })
            return {
                'season_number': season_number,
                'name': season_data.get('name') or season_summary.get('name'),
                'overview': season_data.get('overview') or season_summary.get('overview'),
                'air_date': season_data.get('air_date') or season_summary.get('air_date'),
                'poster_path': season_data.get('poster_path') or season_summary.get('poster_path'),
                'episode_count': len(episodes) or season_summary.get('episode_count', 0),
                'episodes': episodes,
                'partial': partial,
            }

        seasons_info = []
        if 'seasons' in tv_data:
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(fetch_season, tv_data['seasons']))
            seasons_info = [r for r in results if r is not None]

        resolved_tvdb_id = tv_data.get('external_ids', {}).get('tvdb_id')

        # Only build off a complete TMDb response — a rate-limited partial
        # would leave real episodes undecorated (and cache that way for an
        # hour), so fall back to the plain TMDb grid until it resolves.
        if seasons_info and not any(s.get('partial') for s in seasons_info):
            seasons_info = _build_season_grid(
                seasons_info, resolved_tvdb_id, tmdb_id)

        result = {
            'success': True,
            'tmdb_id': tmdb_id,
            'tvdb_id': resolved_tvdb_id,
            'seasons': seasons_info
        }

        # Only cache a fully-resolved response so transient rate-limiting doesn't
        # freeze partial data for an hour.
        if not any(s.get('partial') for s in seasons_info):
            _tv_seasons_cache[tmdb_id] = (time.time(), result)
            if len(_tv_seasons_cache) > _TV_SEASONS_CACHE_MAX:
                oldest = min(_tv_seasons_cache.items(), key=lambda kv: kv[1][0])[0]
                del _tv_seasons_cache[oldest]

        return jsonify(result)

    except Exception as e:
        logger.error(f"Error fetching TV seasons: {e}")
        return jsonify({'error': _public_error(e)}), 500


# ---------------------------------------------------------------------------
# TMDb episode detail — cached proxy
# ---------------------------------------------------------------------------
_tmdb_episode_cache: Dict[str, tuple] = {}   # key → (timestamp, data)
_TMDB_EPISODE_CACHE_TTL = 3600               # 1 hour
_TMDB_EPISODE_CACHE_MAX = 500                # max entries


@app.route('/api/tv/<int:tmdb_show_id>/season/<int:season>/episode/<int:episode>')
def tmdb_episode_detail(tmdb_show_id, season, episode):
    """Get episode metadata from TMDb.

    Fetches detailed episode info including credits and external IDs.
    Cached in-memory for 1 hour since episode metadata rarely changes.
    """
    cache_key = f"tmdb_ep:{tmdb_show_id}:s{season}e{episode}"

    # Check cache
    cached = _tmdb_episode_cache.get(cache_key)
    if cached:
        ts, data = cached
        if time.time() - ts < _TMDB_EPISODE_CACHE_TTL:
            return jsonify(data)
        del _tmdb_episode_cache[cache_key]

    tmdb_api_key = settings.get('apis.tmdb.api_key', '') or Config.TMDB_API_KEY
    if not tmdb_api_key:
        return jsonify({'error': 'TMDb API key not configured', 'needs_setup': 'tmdb'}), 503

    try:
        resp = requests.get(
            f'https://api.themoviedb.org/3/tv/{tmdb_show_id}/season/{season}/episode/{episode}',
            params={
                'api_key': tmdb_api_key,
                'append_to_response': 'credits,external_ids',
            },
            timeout=10,
        )

        if resp.status_code == 404:
            return jsonify({'error': 'Episode not found'}), 404

        resp.raise_for_status()
        ep_data = resp.json()

        # Build a clean response with only the fields the frontend needs
        payload = {
            'name': ep_data.get('name'),
            'overview': ep_data.get('overview'),
            'air_date': ep_data.get('air_date'),
            'runtime': ep_data.get('runtime'),
            'vote_average': ep_data.get('vote_average'),
            'vote_count': ep_data.get('vote_count'),
            'still_path': ep_data.get('still_path'),
            'season_number': ep_data.get('season_number', season),
            'episode_number': ep_data.get('episode_number', episode),
            'crew': [
                {
                    'id': c.get('id'),
                    'name': c.get('name'),
                    'job': c.get('job'),
                    'department': c.get('department'),
                    'profile_path': c.get('profile_path'),
                }
                for c in (ep_data.get('crew') or (ep_data.get('credits') or {}).get('crew') or [])
            ],
            # Regular episode cast (credits.cast) + guest stars. Episode modal
            # prefers these over series-level credits so special guests show up.
            'cast': [
                {
                    'id': c.get('id'),
                    'name': c.get('name'),
                    'character': c.get('character'),
                    'profile_path': c.get('profile_path'),
                }
                for c in ((ep_data.get('credits') or {}).get('cast') or [])
            ],
            'guest_stars': [
                {
                    'id': gs.get('id'),
                    'name': gs.get('name'),
                    'character': gs.get('character'),
                    'profile_path': gs.get('profile_path'),
                }
                for gs in ep_data.get('guest_stars', [])
            ],
        }

        # Include external IDs if present
        external_ids = ep_data.get('external_ids')
        if external_ids:
            payload['imdb_id'] = external_ids.get('imdb_id')
            payload['tvdb_id'] = external_ids.get('tvdb_id')

        # Cache with max-size eviction
        _tmdb_episode_cache[cache_key] = (time.time(), payload)
        if len(_tmdb_episode_cache) > _TMDB_EPISODE_CACHE_MAX:
            oldest_key = min(_tmdb_episode_cache, key=lambda k: _tmdb_episode_cache[k][0])
            del _tmdb_episode_cache[oldest_key]

        return jsonify(payload)

    except requests.exceptions.HTTPError as e:
        logger.error(f"TMDb episode API error for {tmdb_show_id} S{season}E{episode}: {e}")
        return jsonify({'error': 'Failed to fetch episode data from TMDb'}), 502
    except Exception as e:
        logger.error(f"Error fetching TMDb episode {tmdb_show_id} S{season}E{episode}: {e}")
        return jsonify({'error': _public_error(e)}), 500


@app.route('/api/tv/ownership/<int:tvdb_id>/cached')
def get_tv_ownership_cached(tvdb_id):
    """Check which episodes are owned in Plex library (uses HTTP API + cache)."""
    try:
        title = request.args.get('title')
        year = request.args.get('year')
        show_rating_key = request.args.get('show_rating_key', type=int)

        # Key the cache by the authoritative tvdb_id, never by title — two shows
        # sharing a title (e.g. The Office US/UK) would otherwise collide and
        # return each other's owned-episode maps.
        cache_key = f"tvdb_{tvdb_id}"

        force = request.args.get('force', '0') == '1'

        logger.info(f"TV ownership check: tvdb={tvdb_id}, title={title}, year={year}, "
                     f"show_rk={show_rating_key}, force={force}")

        # Check cache first (5-minute TTL) — mirrors the movie get_cached_ownership pattern
        if not force:
            cached_ownership = library_cache.get_tv_episode_ownership(cache_key, max_age_seconds=300)
            if cached_ownership:
                logger.info(f"TV ownership: cache HIT for {cache_key} ({len(cached_ownership)} episodes)")
                return jsonify({
                    'success': True, 'tvdb_id': tvdb_id,
                    'episodes': cached_ownership,
                    'total_owned': len(cached_ownership),
                    'is_owned': len(cached_ownership) > 0,
                    'from_cache': True
                })
            logger.info(f"TV ownership: cache MISS for {cache_key}, fetching from Plex")

        # Find show rating_key. The explicit show_rating_key (passed by the
        # frontend for owned shows) is authoritative; otherwise resolve by the
        # authoritative tvdb_id via the ownership index (cached) BEFORE any
        # title-based lookup, so same-title shows never cross-resolve.
        show_rk = show_rating_key
        if not show_rk:
            try:
                index = plex_service.build_ownership_index(force=force)
                show_entry = index['tv_by_tvdb'].get(tvdb_id)
                if show_entry:
                    show_rk = show_entry['rating_key']
                    logger.info(f"TV ownership: tvdb_id={tvdb_id} resolved → rk={show_rk}")
            except Exception as idx_err:
                logger.warning(f"TV ownership: ownership index unavailable: {idx_err}")
        if not show_rk and title:
            # Title-only fallback (last resort) — used only when the tvdb_id
            # isn't found in the library index.
            fast_results = fast_search_index.search(q=title, media_type='show', limit=10)
            for r in fast_results:
                if r['title'].lower() == title.lower():
                    show_rk = int(r['rating_key'])
                    logger.info(f"TV ownership: title fallback resolved '{title}' → rk={show_rk}")
                    break

        if not show_rk:
            logger.warning(f"TV ownership: no Plex show found for tvdb={tvdb_id}, title={title}")
            return jsonify({
                'success': True, 'tvdb_id': tvdb_id,
                'episodes': {}, 'total_owned': 0, 'is_owned': False, 'from_cache': False
            })

        # Get all episodes via HTTP API
        logger.info(f"TV ownership: fetching episodes for show_rk={show_rk}")
        episodes = plex_service.get_show_episodes(show_rk)
        ownership = {}
        for ep in episodes:
            s = ep.get('season_number')
            e = ep.get('episode_number')
            if s is not None and e is not None:
                key = f"s{s}e{e}"
                ownership[key] = {
                    'owned': True,
                    'rating_key': ep.get('rating_key'),
                    'runtime': ep.get('runtime')
                }

        # Log season breakdown for debugging
        season_counts = {}
        for k in ownership:
            s_num = k.split('e')[0][1:]  # extract season number from "s6e1"
            season_counts[s_num] = season_counts.get(s_num, 0) + 1
        logger.info(f"TV ownership: Plex returned {len(episodes)} episodes, "
                     f"{len(ownership)} owned, seasons: {season_counts}")

        if ownership:
            library_cache.update_tv_episode_ownership(cache_key, ownership)

        return jsonify({
            'success': True, 'tvdb_id': tvdb_id,
            'episodes': ownership,
            'total_owned': len(ownership),
            'is_owned': len(ownership) > 0,
            'from_cache': False
        })

    except Exception as e:
        logger.error(f"Error checking TV ownership (cached): {e}")
        return get_tv_ownership(tvdb_id)

@app.route('/api/tv/ownership/<int:tvdb_id>')
def get_tv_ownership(tvdb_id):
    """Check which episodes are owned in Plex library via HTTP API."""
    try:
        title = request.args.get('title')
        year = request.args.get('year')

        # Find show via ownership index
        index = plex_service.build_ownership_index()
        show_entry = index['tv_by_tvdb'].get(tvdb_id)
        if not show_entry and title:
            key = f"{title.lower()}|{year}" if year else title.lower()
            show_entry = index['tv'].get(key)
            if not show_entry:
                candidates = index['tv_by_title'].get(title.lower(), [])
                show_entry = candidates[0] if candidates else None

        if not show_entry:
            return jsonify({
                'success': True, 'tvdb_id': tvdb_id,
                'episodes': {}, 'total_owned': 0, 'is_owned': False
            })

        episodes = plex_service.get_show_episodes(show_entry['rating_key'])
        ownership = {}
        for ep in episodes:
            s = ep.get('season_number')
            e = ep.get('episode_number')
            if s is not None and e is not None:
                ownership[f"s{s}e{e}"] = {
                    'owned': True,
                    'rating_key': ep.get('rating_key'),
                    'runtime': ep.get('runtime')
                }

        return jsonify({
            'success': True, 'tvdb_id': tvdb_id,
            'episodes': ownership,
            'total_owned': len(ownership),
            'is_owned': len(ownership) > 0
        })

    except Exception as e:
        logger.error(f"Error checking TV ownership: {e}")
        return jsonify({'error': _public_error(e)}), 500

@app.route('/api/tv/show')
def get_tv_show():
    """Get TV show info from Plex by title via ownership index."""
    try:
        title = request.args.get('title')
        year = request.args.get('year')

        if not title:
            return jsonify({'error': 'Missing title parameter'}), 400

        index = plex_service.build_ownership_index()
        key = f"{title.lower()}|{year}" if year else title.lower()
        show_entry = index['tv'].get(key)
        if not show_entry:
            candidates = index['tv_by_title'].get(title.lower(), [])
            show_entry = candidates[0] if candidates else None

        if show_entry:
            return jsonify({
                'success': True,
                'show': {
                    'rating_key': show_entry['rating_key'],
                    'title': show_entry['title'],
                    'year': show_entry['year'],
                }
            })
        else:
            return jsonify({
                'success': False,
                'message': 'Show not found in Plex library'
            }), 404

    except Exception as e:
        logger.error(f"Error getting TV show: {e}")
        return jsonify({'error': _public_error(e)}), 500

@app.route('/api/tv/episodes')
def get_tv_episode():
    """Get specific episode from Plex via HTTP API."""
    try:
        show_rating_key = request.args.get('show_rating_key', type=int)
        season = request.args.get('season', type=int)
        episode = request.args.get('episode', type=int)

        if not all([show_rating_key, season is not None, episode is not None]):
            return jsonify({'error': 'Missing required parameters'}), 400

        # Fetch all episodes for show, find the matching one
        episodes = plex_service.get_show_episodes(show_rating_key)
        matched = None
        for ep in episodes:
            if ep.get('season_number') == season and ep.get('episode_number') == episode:
                matched = ep
                break

        if matched:
            show_meta = plex_service.get_metadata(show_rating_key)
            episode_data = {
                'rating_key': matched['rating_key'],
                'episode_title': matched['title'],
                'episode_number': matched['episode_number'],
                'season_number': matched['season_number'],
                'show_rating_key': show_rating_key,
                'show_title': show_meta.get('title', '') if show_meta else '',
                'show_year': show_meta.get('year') if show_meta else None,
            }

            # Find copies across libraries
            copies = plex_service.find_show_copies(
                episode_data['show_title'],
                tmdb_id=show_meta.get('tmdb_id') if show_meta else None,
                tvdb_id=show_meta.get('tvdb_id') if show_meta else None,
            )
            library_keys = {}
            for copy in copies:
                lib_name = copy.get('library_name', '')
                rk = copy.get('ratingKey') or copy.get('rating_key')
                if lib_name and rk and lib_name not in library_keys:
                    library_keys[lib_name] = matched['rating_key']
            if not library_keys:
                library_keys = {'Library': matched['rating_key']}

            episode_data['libraries'] = list(library_keys.keys())
            episode_data['library_keys'] = library_keys

            return jsonify({'success': True, 'episode': episode_data})
        else:
            return jsonify({
                'success': False,
                'message': f'Episode S{season:02d}E{episode:02d} not found'
            }), 404

    except Exception as e:
        logger.error(f"Error getting TV episode: {e}")
        return jsonify({'error': _public_error(e)}), 500


# ============================================================================
# ACTIVITY / PLAYBACK MONITORING ENDPOINTS
# ============================================================================


def _configured_device_hosts() -> set:
    """Every device host the admin configured in rooms, lowercased."""
    hosts = set()
    for room in settings.get('devices.rooms') or []:
        if not isinstance(room, dict):
            continue
        for h in (room.get('host'), room.get('ip')):
            if isinstance(h, str) and h:
                hosts.add(h.strip().lower())
        for dev in room.get('devices') or []:
            if isinstance(dev, dict) and isinstance(dev.get('host'), str) and dev['host']:
                hosts.add(dev['host'].strip().lower())
    return hosts


def _adb_target(host, port):
    """'host:port' for adb -s for a configured device, or None (see adb_utils)."""
    from app.adb_utils import adb_target
    return adb_target(host, port, _configured_device_hosts())


def _kodi_launch_args(target, file_url):
    """adb argv that opens *file_url* in Kodi; the device command is one quoted arg."""
    from app.adb_utils import shell_command
    return ['adb', '-s', target, 'shell',
            shell_command('am', 'start', '-a', 'android.intent.action.VIEW', '-d', file_url,
                          '-t', 'video/*', '-n', 'org.xbmc.kodi/.Splash')]


def _plex_deeplink_args(target, uri, start_playback=False):
    """adb argv that opens a Plex deep link; the device command is one quoted arg."""
    from app.adb_utils import shell_command
    extra = ['--ez', 'android.intent.extra.START_PLAYBACK', 'true'] if start_playback else []
    return ['adb', '-s', target, 'shell',
            shell_command('am', 'start', *extra, '-a', 'android.intent.action.VIEW', '-d', uri,
                          'com.plexapp.android')]


# =============================================================================
# Screensaver API - Movie Orb Screensaver data
# =============================================================================


# Static file serving — Flask's built-in handler at /static/ does the heavy
# lifting. The after_request hook (above) sets Cache-Control headers.
# Only manifest.json needs a custom route (served at root /manifest.json).

@app.route('/manifest.json')
def manifest():
    """PWA manifest — app is always Luma."""
    sm = SettingsManager()
    theme = sm.get("ui.theme_color") or "#15102a"
    prefix = app.config.get('URL_BASE', '') or ''
    data = {
        "name": "Luma",
        "short_name": "Luma",
        "description": "Your personal media library and search",
        "start_url": f"{prefix}/",
        "scope": f"{prefix}/",
        "display": "standalone",
        "background_color": "#15102a",
        "theme_color": theme,
        "orientation": "portrait",
        "icons": [
            {"src": f"{prefix}/static/images/ic_launcher_round.png", "sizes": "72x72", "type": "image/png"},
            {"src": f"{prefix}/static/images/ic_launcher.png", "sizes": "72x72", "type": "image/png", "purpose": "any"},
        ],
    }
    return jsonify(data)

@app.route('/sw.js')
def service_worker():
    """Service Worker file — short cache so updates propagate quickly."""
    resp = send_from_directory(app.static_folder, 'sw.js')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = (app.config.get('URL_BASE', '') or '') + '/'
    return resp


# =============================================================================
# React SPA Assets
# =============================================================================

@app.route('/assets/<path:filename>')
def spa_assets(filename):
    """Serve Vite-built assets (JS/CSS) for the React SPA.
    Hashed filenames → immutable cache (1 year)."""
    resp = send_from_directory(os.path.join(app.config['SPA_DIR'], 'assets'), filename)
    resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    return resp


@app.route('/fonts/<path:filename>')
def spa_fonts(filename):
    """Serve font files from the SPA public/fonts directory."""
    resp = send_from_directory(os.path.join(app.config['SPA_DIR'], 'fonts'), filename)
    resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    return resp


# =============================================================================
# Settings API — Phase 1
# =============================================================================


from app.settings_manager import SettingsVeto as _SettingsVeto  # noqa: E402


@app.route('/api/settings/rooms', methods=['GET'])
def get_rooms():
    """Return rooms in the nested shape expected by PlaybackModal + defaultPlaybackTarget.

    Rooms may already be stored in the full nested format (with ``devices`` array)
    from the frontend RoomsPage, or in the older flat format (``ip``, ``adb_port``).
    This endpoint normalises both into the shape PlaybackModal expects.
    """
    # Admins use global rooms; non-admin users fall back to per-user rooms
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Authentication required", "sign_in": True}), 401
    is_admin = user.get('is_admin')
    try:
        if is_admin:
            raw_rooms = settings.get('devices.rooms') or []
        else:
            user_settings = user_auth.get_user_settings(user['id']) or {}
            raw_rooms = user_settings.get('rooms') or []
        frontend_rooms = []
        for idx, r in enumerate(raw_rooms):
            if not isinstance(r, dict):
                continue
            room_id = r.get('id', f'room-{idx}')

            # Nested rooms (including empty devices: []) pass through as-is.
            # Only invent a nested shape for true legacy flat rooms that never
            # had a devices array — empty [] must NOT become a phantom Kodi device.
            if isinstance(r.get('devices'), list):
                frontend_rooms.append({
                    'id': room_id,
                    'name': r.get('name', f'Room {idx + 1}'),
                    'useHarmonyHub': r.get('useHarmonyHub', False),
                    'harmonyHubIp': r.get('harmonyHubIp', ''),
                    'harmonyVolumeDevice': r.get('harmonyVolumeDevice', ''),
                    'devices': r['devices'],
                })
            else:
                # Legacy flat room — build the nested shape once for consumers
                dev_id = f"{room_id}-dev-0"
                svc_id = f"{room_id}-svc-kodi"
                platform = r.get('platform') or r.get('type') or 'android_tv'
                host = r.get('host') or r.get('ip') or ''
                connect_port = r.get('connectPort') or r.get('adb_port') or 5555
                frontend_rooms.append({
                    'id': room_id,
                    'name': r.get('name', f'Room {idx + 1}'),
                    'useHarmonyHub': r.get('useHarmonyHub', False),
                    'harmonyHubIp': r.get('harmonyHubIp', ''),
                    'harmonyVolumeDevice': r.get('harmonyVolumeDevice', ''),
                    'devices': [{
                        'id': dev_id,
                        'name': r.get('name', f'Room {idx + 1}'),
                        'platform': platform,
                        'host': host,
                        'connectPort': connect_port,
                        'pairPort': r.get('pairPort'),
                        'paired': r.get('paired', False),
                        'services': [{
                            'id': svc_id,
                            'type': 'kodi',
                            'kodi_host': '',
                            'kodi_port': 8080,
                            'kodi_username': '',
                            'kodi_password': '',
                        }],
                    }],
                })
        # Build default playback target from first room
        default_target = {'roomId': '', 'deviceId': '', 'serviceId': ''}
        if frontend_rooms:
            # v224: the default room (Settings > Rooms, devices.defaultRoomId), else the first room
            # v231 (PM): every user who can play gets it preselected, family users included (editing stays admin-only)
            want = settings.get('devices.defaultRoomId') or ''
            first = next((r for r in frontend_rooms if want and r['id'] == want), frontend_rooms[0])
            devs = first.get('devices', [])
            if devs:
                svcs = devs[0].get('services', [])
                default_target = {
                    'roomId': first['id'],
                    'deviceId': devs[0].get('id', ''),
                    'serviceId': svcs[0].get('id', '') if svcs else '',
                }
        if not is_admin:
            # v231e (Reviewer): non-admins get only what PlaybackModal needs to pick a room; player/play
            # resolves the host from the room id on the server. No host, port, MAC, Harmony or Kodi details.
            frontend_rooms = [_public_settings_room(r, default_target['roomId']) for r in frontend_rooms]
        return jsonify({'rooms': frontend_rooms, 'defaultPlaybackTarget': default_target,
                        'defaultRoomId': default_target['roomId']})
    except Exception as e:
        logger.error(f"GET /api/settings/rooms error: {e}")
        return jsonify({'rooms': [], 'defaultPlaybackTarget': {}, 'error': _public_error(e)}), 500


def _public_settings_room(r, default_id):
    """A room as GET /api/settings/rooms shows it to a non-admin: ids, names, default, and whether a device can play."""
    return {
        'id': r['id'], 'name': r.get('name', ''), 'default': r['id'] == default_id,
        'devices': [{
            'id': d.get('id', ''), 'name': d.get('name', ''), 'platform': d.get('platform', ''),
            'available': bool(d.get('host')),
            'services': [{'id': sv.get('id', ''), 'type': sv.get('type', '')}
                         for sv in (d.get('services') or []) if isinstance(sv, dict)],
        } for d in (r.get('devices') or []) if isinstance(d, dict)],
    }


# --- Device CRUD ---


# --- Service CRUD ---


# --- Default playback target ---


# --- Device test & pair ---


# --- Legacy room-level test/pair (for backwards compat) ---


@app.route('/api/room/<room_id>/remote', methods=['POST'])
def room_remote(room_id):
    """Send a remote-control command to a room device.

    Routes commands through the appropriate backend:
    - power, vol_up, vol_down → Harmony Hub (if configured) or ADB
    - play, pause, stop → Kodi JSON-RPC (if device has Kodi service) or ADB
    - all other commands → ADB keyevent
    """
    from app.adb_utils import send_key_event, adb_allowlist_active
    _u, _err = _start_flow.require_signed_in_owner()   # v265: the remote is the signed-in owner's
    if _err:
        return _err
    try:
        room = settings.get_room_by_id(room_id)
        if not room:
            return jsonify({'ok': False, 'detail': 'Room not found'}), 404

        body = request.get_json(silent=True) or {}
        command = body.get('command', '').strip()
        req_device_id = body.get('device_id', '')
        if not command:
            return jsonify({'ok': False, 'detail': 'command is required'}), 400

        # Resolve the target device from the v3 hierarchy
        devs = room.get('devices', []) if isinstance(room.get('devices'), list) else []
        device = None
        if req_device_id:
            device = next((d for d in devs if isinstance(d, dict) and d.get('id') == req_device_id), None)
        if not device and devs:
            device = devs[0] if isinstance(devs[0], dict) else None

        host = (device.get('host', '') if device else '') or room.get('host') or room.get('ip') or ''
        port = (device.get('connectPort') if device else None) or room.get('connectPort') or room.get('adb_port', 5555)

        # v265b / v285: when LUMA_ADB_COMMANDS is set (test), skip Kodi / HA / WoL side
        # channels so Remote cannot wake a TV via those paths. Pair/Connect stays.
        # v285: Harmony Hub is direct local API by room IP — keep it open whenever the
        # room has a Hub configured (do not leave volume / transport inert on LIVE).
        # Prod leaves LUMA_ADB_COMMANDS unset, so Kodi/HA/WoL stay open there.
        _remote_side_channels = not adb_allowlist_active()

        # --- Kodi JSON-RPC direct path (takes priority for playback + nav commands) ---
        # For devices with a Kodi service, route commands directly via Kodi's
        # JSON-RPC API instead of Harmony or ADB.  This is more reliable
        # because Kodi's HTTP API controls the player/UI directly.
        _KODI_PLAYBACK_CMDS = ('play', 'pause', 'stop', 'play_pause')
        _KODI_NAV_CMDS = ('up', 'down', 'left', 'right', 'select', 'home', 'back')
        _KODI_ALL_CMDS = _KODI_PLAYBACK_CMDS + _KODI_NAV_CMDS
        if _remote_side_channels and command in _KODI_ALL_CMDS and device:
            kodi_svc = next(
                (s for s in (device.get('services') or [])
                 if isinstance(s, dict) and s.get('type') == 'kodi'),
                None,
            )
            if kodi_svc:
                from app.kodi_service import KodiService
                kodi_host = kodi_svc.get('kodi_host', '') or device.get('host', '')
                kodi_port = int(kodi_svc.get('kodi_port') or 8080)
                kodi_user = kodi_svc.get('kodi_username', '')
                kodi_pass = kodi_svc.get('kodi_password', '')
                if kodi_host:
                    try:
                        kodi = KodiService(kodi_host, kodi_port, kodi_user, kodi_pass)
                        if command in _KODI_PLAYBACK_CMDS:
                            player = kodi.get_active_player()
                            player_id = player.get('playerid', 1) if player else 1
                            if command == 'stop':
                                kodi.stop(player_id)
                            else:
                                kodi.pause_toggle(player_id)
                            return jsonify({'ok': True, 'detail': f'Kodi {command}'})
                        elif command in _KODI_NAV_CMDS:
                            # If Harmony is configured for navigation on this device,
                            # prefer Harmony over Kodi JSON-RPC for nav commands.
                            # Harmony sends IR/BT commands that the device handles
                            # natively, which is more reliable for navigation
                            # (Kodi Input.* during video playback maps to seek/OSD
                            # actions, not directional navigation).
                            _harmony_nav_device = (
                                (device.get('harmonyNavigationDevice', '') if device else '')
                                or room.get('harmonyNavigationDevice', '')
                            )
                            _has_harmony_nav = (
                                room.get('useHarmonyHub')
                                and room.get('harmonyHubIp')
                                and _harmony_nav_device
                            )
                            if _has_harmony_nav:
                                logger.debug(f"Skipping Kodi JSON-RPC nav for {command} — Harmony nav configured ({_harmony_nav_device})")
                                # Fall through to Harmony path below
                            # Only route nav through Kodi if it has an active player
                            # (avoids sending Input.* to Kodi when Plex is playing)
                            elif (player := kodi.get_active_player()):
                                _kodi_nav_map = {
                                    'up': kodi.input_up,
                                    'down': kodi.input_down,
                                    'left': kodi.input_left,
                                    'right': kodi.input_right,
                                    'select': kodi.input_select,
                                    'home': kodi.input_home,
                                    'back': kodi.input_back,
                                }
                                _kodi_nav_map[command]()
                                return jsonify({'ok': True, 'detail': f'Kodi {command}'})
                    except Exception as kodi_err:
                        logger.warning(f"Kodi JSON-RPC {command} for room {room_id}: {kodi_err} — falling through")

        # --- Harmony Hub path (direct connection) ---
        # Maps our command names → Harmony device command names
        _HARMONY_VOLUME_CMDS = {
            'vol_up': 'VolumeUp', 'vol_down': 'VolumeDown', 'mute': 'Mute',
        }
        _HARMONY_NAV_CMDS = {
            'up': 'DirectionUp', 'down': 'DirectionDown',
            'left': 'DirectionLeft', 'right': 'DirectionRight',
            'select': 'Select', 'home': 'Home', 'back': 'Back',
            'channel_up': 'ChannelUp', 'channel_down': 'ChannelDown',
            'play': 'Play', 'pause': 'Pause', 'play_pause': 'Pause',
            'stop': 'Stop',
        }
        harmony_commands = {'power'} | set(_HARMONY_VOLUME_CMDS) | set(_HARMONY_NAV_CMDS)
        # Direct Hub path: open when the room has a Hub IP (v285). useHarmonyHub alone
        # without an IP is not enough. Not gated by LUMA_ADB_COMMANDS (ADB Pair safety).
        if command in harmony_commands and room.get('harmonyHubIp'):
            hub_ip = room.get('harmonyHubIp', '')
            volume_device = room.get('harmonyVolumeDevice', '')
            nav_device = (device.get('harmonyNavigationDevice', '') if device else '') or room.get('harmonyNavigationDevice', '')

            if hub_ip:
                from app import harmony_service
                try:
                    if command == 'power':
                        # Get current activity to determine if we should power on or off
                        current = harmony_service.get_current_activity(hub_ip)
                        if current == 'off':
                            # Power on — start the device's activity if configured
                            activity = device.get('harmonyActivity', '') if device else ''
                            if activity:
                                ok = harmony_service.start_activity(hub_ip, activity)
                            else:
                                ok = False
                        else:
                            ok = harmony_service.power_off(hub_ip)
                        logger.info(f"Harmony remote power (was '{current}'): ok={ok}")
                        return jsonify({'ok': ok, 'detail': f'Harmony power (was {current})'})
                    elif command in _HARMONY_VOLUME_CMDS:
                        # Volume/mute → send_command to the volume device
                        cmd = _HARMONY_VOLUME_CMDS[command]
                        target_device = volume_device
                        if not target_device:
                            return jsonify({'ok': False, 'detail': 'Set a Harmony volume device for this room in Settings'}), 400
                        ok = harmony_service.send_command(hub_ip, target_device, cmd)
                        logger.info(f"Harmony remote {command} → {target_device}: ok={ok}")
                        return jsonify({'ok': ok, 'detail': f'Harmony {command}'})
                    elif command in _HARMONY_NAV_CMDS and nav_device:
                        # Navigation/channel/playback → send_command to the navigation device
                        cmd = _HARMONY_NAV_CMDS[command]
                        ok = harmony_service.send_command(hub_ip, nav_device, cmd)
                        logger.info(f"Harmony remote {command} → {nav_device}: ok={ok}")
                        return jsonify({'ok': ok, 'detail': f'Harmony {command}'})
                except Exception as harmony_err:
                    logger.warning(f"Harmony remote {command} failed: {harmony_err}, falling through to ADB")

        # --- Home Assistant power path ---
        # When device.powerMethod is 'homeassistant' and command is 'power',
        # fire the HA entity directly (toggle behavior for remote control).
        if _remote_side_channels and command == 'power' and device and device.get('powerMethod') == 'homeassistant':
            entity_id = device.get('haPowerEntity', '')
            if entity_id:
                ha_url = settings.get('homeassistant.url', '')
                ha_token = settings.get('homeassistant.access_token', '')
                if ha_url and ha_token:
                    from app.ha_service import fire_entity
                    result = fire_entity(ha_url, ha_token, entity_id)
                    return jsonify(result)
                else:
                    return jsonify({'ok': False, 'detail': 'Home Assistant not configured in settings'}), 400

        # --- Play/pause/stop routing ---
        # For playback commands, decide between Kodi JSON-RPC and ADB based
        # on which device is actually playing.  If no explicit device_id was
        # provided, check if any device has an active Plex session — if so,
        # route to that device via ADB (not to a Kodi device that isn't playing).
        if _remote_side_channels and command in ('play', 'pause', 'stop', 'play_pause') and device:
            playback_device = device
            if not req_device_id and len(devs) > 1:
                # No explicit device — check if a Plex device has an active session
                plex_dev = None
                for dev in devs:
                    if not isinstance(dev, dict):
                        continue
                    for svc in (dev.get('services') or []):
                        if isinstance(svc, dict) and svc.get('type') == 'plex':
                            plex_dev = dev
                            break
                    if plex_dev:
                        break
                if plex_dev:
                    playback_device = plex_dev

            # Route to Kodi only if the targeted device actually has Kodi
            kodi_svc = next(
                (s for s in playback_device.get('services', [])
                 if isinstance(s, dict) and s.get('type') == 'kodi'),
                None,
            )
            if kodi_svc:
                from app.kodi_service import KodiService
                kodi_host = kodi_svc.get('kodi_host', '') or playback_device.get('host', '')
                kodi_port = int(kodi_svc.get('kodi_port') or 8080)
                kodi_user = kodi_svc.get('kodi_username', '')
                kodi_pass = kodi_svc.get('kodi_password', '')
                try:
                    kodi = KodiService(kodi_host, kodi_port, kodi_user, kodi_pass)
                    player = kodi.get_active_player()
                    player_id = player.get('playerid', 1) if player else 1
                    if command == 'stop':
                        kodi.stop(player_id)
                    else:
                        kodi.pause_toggle(player_id)
                    return jsonify({'ok': True})
                except Exception as kodi_err:
                    logger.warning(f"Kodi remote {command} for room {room_id}: {kodi_err} — falling through to ADB")

            # ADB keyevent (primary for Plex devices, fallback when Kodi fails)
            pb_host = playback_device.get('host', '') or host
            pb_port = playback_device.get('connectPort') or port
            if pb_host:
                mac_address = playback_device.get('macAddress', '') or ''
                result = send_key_event(pb_host, int(pb_port), command, mac_address=mac_address)
                return jsonify(result)

        # --- ADB keyevent fallback ---
        if not host:
            return jsonify({'ok': False, 'detail': 'Room has no host/IP configured'}), 400

        mac_address = (device.get('macAddress', '') if device else '') or ''
        result = send_key_event(host, int(port), command, mac_address=mac_address)
        return jsonify(result)
    except Exception as e:
        logger.error(f"POST /api/room/{room_id}/remote error: {e}")
        return jsonify({'ok': False, 'detail': _public_error(e)}), 500


@app.route('/api/room/<room_id>/harmony/ensure', methods=['GET', 'POST'])
def room_harmony_ensure(room_id):
    """Warm the Harmony Hub pool for this room so the first remote key is snappy.

    Owner-auth'd (same as /remote). No-op when the room has no Hub IP.
    """
    _u, _err = _start_flow.require_signed_in_owner()
    if _err:
        return _err
    try:
        room = settings.get_room_by_id(room_id)
        if not room:
            return jsonify({'ok': False, 'detail': 'Room not found'}), 404
        hub_ip = (room.get('harmonyHubIp') or '').strip()
        if not hub_ip:
            return jsonify({'ok': True, 'warmed': False})
        from app import harmony_service
        ok = harmony_service.ensure_connected(hub_ip)
        return jsonify({'ok': ok, 'warmed': bool(ok)})
    except Exception as e:
        logger.error(f"/api/room/{room_id}/harmony/ensure error: {e}")
        return jsonify({'ok': False, 'detail': _public_error(e)}), 500



# SmartHome and the play sheet read resume points here (v385: kept; the dead-route sweep missed its digit-only allowlist rule).
@app.route('/api/plex/resume_info/<rating_key>')
def plex_resume_info(rating_key):
    """Get resume information for a given rating key via Plex HTTP API."""
    try:
        meta = plex_service.get_metadata(int(rating_key))
        offset_ms = meta.get('viewOffset', 0) if meta else 0

        # Convert to human-readable format
        offset_seconds = offset_ms / 1000
        hours = int(offset_seconds // 3600)
        minutes = int((offset_seconds % 3600) // 60)
        seconds = int(offset_seconds % 60)

        if hours > 0:
            time_string = f"{hours}:{minutes:02d}:{seconds:02d}"
        else:
            time_string = f"{minutes}:{seconds:02d}"

        return jsonify({
            'has_resume_point': offset_ms > 0,
            'offset_ms': offset_ms,
            'offset_seconds': int(offset_seconds),
            'time_string': time_string,
            'rating_key': rating_key
        })

    except Exception as e:
        logger.error(f"Error getting resume info: {e}")
        return jsonify({'error': _public_error(e)}), 500

@app.route('/api/plex/playqueue', methods=['POST'])
def create_plex_playqueue():
    """Create a Plex play queue (e.g. for shuffle-play mode)."""
    try:
        body = request.get_json(silent=True) or {}
        rating_key = body.get('rating_key')
        shuffle = body.get('shuffle', True)

        if not rating_key:
            return jsonify({'success': False, 'error': 'rating_key is required'}), 400

        plex_url = settings.get('plex.url')
        plex_token = settings.get('plex.token')
        machine_id = settings.get('plex.machine_id') or ''

        if not plex_url or not plex_token:
            return jsonify({'success': False, 'error': 'Plex not configured'}), 500

        # Fetch machine_id from Plex server if not saved in settings
        if not machine_id:
            try:
                root = plex_service._get('/')
                if root is not None:
                    machine_id = root.get('machineIdentifier', '')
                    if machine_id:
                        settings.update({'plex': {'machine_id': machine_id}})
                        logger.info(f"Auto-saved Plex machine_id: {machine_id}")
            except Exception as mid_err:
                logger.warning(f"Could not fetch Plex machine_id: {mid_err}")

        if not machine_id:
            return jsonify({'success': False, 'error': 'Plex machine_id not configured and could not be auto-detected'}), 500

        # Plex-native: python-plexapi PlayQueue.create(..., shuffle=1)
        try:
            from plexapi.server import PlexServer
            from plexapi.playqueue import PlayQueue
            plex = PlexServer(plex_url, plex_token, timeout=10)
            item = plex.fetchItem(int(rating_key))
            pq = PlayQueue.create(plex, item, shuffle=1 if shuffle else 0)
            pq_id = str(pq.playQueueID)
            logger.info(
                "PlayQueue.create rk=%s shuffle=%s -> pq=%s shuffled=%s selected=%s",
                rating_key, shuffle, pq_id, getattr(pq, 'playQueueShuffled', None),
                getattr(getattr(pq, 'selectedItem', None), 'title', None),
            )
            return jsonify({
                'success': True,
                'play_queue_id': pq_id,
                'shuffled': bool(getattr(pq, 'playQueueShuffled', shuffle)),
                'selected_rating_key': str(getattr(getattr(pq, 'selectedItem', None), 'ratingKey', '') or ''),
            })
        except Exception as plexapi_err:
            logger.warning("PlayQueue.create via plexapi failed (%s); falling back to HTTP", plexapi_err)

        uri = f'server://{machine_id}/com.plexapp.plugins.library/library/metadata/{rating_key}'
        resp = requests.post(
            f"{plex_url}/playQueues",
            params={
                'uri': uri,
                'type': 'video',
                'shuffle': '1' if shuffle else '0',
            },
            headers={
                'X-Plex-Client-Identifier': 'luma',
                'X-Plex-Token': plex_token,
                'Accept': 'application/xml',
            },
            timeout=10,
        )

        if resp.status_code in (200, 201):
            root = _safe_xml.fromstring(resp.content)
            pq_id = root.get('playQueueID', '')
            return jsonify({'success': True, 'play_queue_id': pq_id})
        else:
            logger.error(f"Plex /playQueues returned {resp.status_code}: {resp.text[:500]}")
            return jsonify({'success': False, 'error': f'Plex returned {resp.status_code}'}), 502

    except Exception as e:
        logger.error(f"POST /api/plex/playqueue error: {e}")
        return jsonify({'success': False, 'error': _public_error(e)}), 500


# ---------------------------------------------------------------------------
# Connection test helpers
# ---------------------------------------------------------------------------


def _infer_type_from_plex_section(section: dict) -> str:
    """Guess a media type tag from a Plex library section's type and title."""
    sec_type = section.get('type', '')
    title_lower = section.get('title', '').lower()

    # TV sections
    if sec_type == 'show':
        if '4k' in title_lower or '2160' in title_lower:
            return 'tv_4k'
        if 'remux' in title_lower:
            return 'tv_remux'
        return 'tv'

    # Movie sections
    if '4k' in title_lower or '2160' in title_lower:
        return '4k'
    if 'remux' in title_lower or 'fullrip' in title_lower or 'full rip' in title_lower:
        return 'fullrips'
    if 'recent' in title_lower:
        return 'recent'
    return 'movies'


# ---------------------------------------------------------------------------
# Cloudflare Tunnel endpoints
# ---------------------------------------------------------------------------


# =============================================================================
# Automation features (on/off summary for Settings → Automation)
# =============================================================================


# =============================================================================
# Trending Watchlist Automation
# =============================================================================

from app.trending_watchlist import get_status as _tw_get_status, get_log as _tw_get_log, trigger_manual_run as _tw_trigger


# ── Trending TV Watchlist Automation ──────────────────────────────

from app.trending_tv_watchlist import get_status as _ttv_get_status, get_log as _ttv_get_log, trigger_manual_run as _ttv_trigger

@app.route('/api/automation/trending-tv-watchlist/status')
def trending_tv_watchlist_status():
    """Return last run info for the trending TV watchlist automation."""
    return jsonify(_ttv_get_status())

@app.route('/api/automation/trending-tv-watchlist/run', methods=['POST'])
def trending_tv_watchlist_run():
    """Manually trigger a trending TV watchlist cycle."""
    _ttv_trigger()
    return jsonify({'success': True, 'message': 'Cycle triggered'})

@app.route('/api/automation/trending-tv-watchlist/log')
def trending_tv_watchlist_log():
    """Return the persistent log of shows added by the trending TV watchlist."""
    return jsonify(_ttv_get_log())

# ── Now Available Watchlist Automation ─────────────────────────────

from app.now_available_watchlist import get_status as _naw_get_status, get_log as _naw_get_log, trigger_manual_run as _naw_trigger


# ── Anticipated Watchlist Automation ───────────────────────────────

from app.anticipated_watchlist import get_status as _anw_get_status, get_log as _anw_get_log, trigger_manual_run as _anw_trigger


# ── Latest Auto-Grab Automation ────────────────────────────────────

from app.latest_auto_grab import (
    get_status as _lag_get_status,
    get_log as _lag_get_log,
    trigger_manual_run as _lag_trigger,
)


# ── 4K Remux Auto-Grab Automation ──────────────────────────────────

from app.upgrade_4k_auto_grab import (
    get_status as _u4k_get_status,
    get_log as _u4k_get_log,
    trigger_manual_run as _u4k_trigger,
)


# ── Latest automation addition (for Daily Kiosk "Now Available" widget) ───

_latest_auto_cache: dict = {}
_latest_auto_cache_ts: float = 0


# =============================================================================
# SPA catch-all — React Router paths (must be LAST route registered)
# =============================================================================


# Initialize app
# ---------------------------------------------------------------------------
# Start flow (first run: Sign in with Plex, create PIN)
# ---------------------------------------------------------------------------

def _start_plex_saved(url: str, token: str, machine_id: str) -> int:
    """Save the Plex server picked in the Start flow and sync its libraries."""
    settings.update({'plex': {'url': url, 'token': token, 'machine_id': machine_id}})
    os.environ['PLEX_URL'], os.environ['PLEX_TOKEN'] = url, token
    os.environ['PLEX_MACHINE_ID'] = machine_id
    try:
        plex_service.update_config(url, token)
    except Exception as e:
        logger.warning(f"Start: plex_service update failed: {e}")
    try:
        sections = plex_service.get_sections_with_locations() or []
        paths = [{
            'name': sec.get('title') or f"Library {sec['id']}",
            'path': '', 'kodi_path': '',
            'type': _infer_type_from_plex_section(sec),
            'plex_section_id': sec['id'],
            'plex_locations': sec.get('locations', []),
        } for sec in sections]
        if paths:
            settings.update({'media': {'paths': paths}})
        return len(paths)
    except Exception as e:
        logger.warning(f"Start: library sync failed: {e}")
        return 0


from app import start_flow as _start_flow
_start_flow.init(
    settings=settings, user_auth=user_auth, session_cookie=AUTH_COOKIE,
    client_id=_INSTALL_SECRETS['plex_client_id'], on_plex_saved=_start_plex_saved,
    get_current_user=_get_current_user, secret=app.config['SECRET_KEY'],
)
app.register_blueprint(_start_flow.bp)
from app import setup_checklist as _setup_checklist   # v385: Home's Finish setting up card
app.register_blueprint(_setup_checklist.bp)

def _on_tmdb_key(key: str) -> None:
    """A Connectors save: the new key applies at once, no restart."""
    tmdb.api_key = key or None
    Config.TMDB_API_KEY = key
    if key:
        os.environ['TMDB_API_KEY'] = key
    else:
        os.environ.pop('TMDB_API_KEY', None)
    try:
        if key:
            threading.Thread(target=fast_search_index._refresh_tmdb_titles, daemon=True).start()
    except Exception:
        pass


def _on_trakt_change() -> None:
    """A Connectors save or remove: drop cached Trakt rails at once."""
    _trakt_cache.clear()
    from app import home_rails
    home_rails.clear_trakt_last()


_TRAKT_VIEWS = {
    'trakt_movies': lambda: trakt_trending_movies(),
    'trakt_shows': lambda: trakt_trending_shows(),
    'trakt_anticipated_movies': lambda: trakt_anticipated_movies(),
    'trakt_anticipated_shows': lambda: trakt_anticipated_shows(),
}


def _fetch_trakt_rail(rail_id: str) -> list:
    """Prod's Trakt endpoint output for a Home rail (its cache, 429 handling
    and TMDB poster lookup), called in-process with limit=20."""
    view = _TRAKT_VIEWS.get(rail_id)
    if view is None:
        return []
    with app.test_request_context('/', query_string={'limit': '20', 'page': '1'}):
        rv = view()
    resp, code = (rv if isinstance(rv, tuple) else (rv, 200))
    data = resp.get_json(silent=True) or {}
    if code != 200:
        # never silent: the rail would otherwise show nothing with no trace (the error text holds no key)
        logger.warning('Home: Trakt rail %s got HTTP %s (%s)', rail_id, code, str(data.get('error') or '')[:120])
        raise TraktRailFailed(f'HTTP {code}')
    if data.get('enabled') is False:
        logger.warning('Home: Trakt rail %s: Trakt is not enabled or has no client ID', rail_id)
    return data.get('movies') or data.get('shows') or []


class TraktRailFailed(Exception):
    """A Home Trakt rail's fetch didn't answer 200 (home_rails keeps its last good cards)."""


from app import connectors as _connectors
_connectors.init(settings=settings, owner_or_error=_start_flow._owner_or_error, on_tmdb_key=_on_tmdb_key,
                 on_trakt_change=_on_trakt_change)
app.register_blueprint(_connectors.bp)

from app import qbit_connector as _qbit_connector
_qbit_connector.init(settings=settings, owner_or_error=_start_flow._owner_or_error)
app.register_blueprint(_qbit_connector.bp)

from app import ha_connector as _ha_connector
_ha_connector.init(settings=settings, owner_or_error=_start_flow._owner_or_error)
app.register_blueprint(_ha_connector.bp)
from app import library_notify as _library_notify
_library_notify.set_bell_hook(_add_webhook_notification)
from app import webpush_connector as _webpush_connector
_webpush_connector.init(settings=settings, owner_or_error=_start_flow._owner_or_error)
app.register_blueprint(_webpush_connector.bp)

# Settings > Library paths and the library mover (LUMA_MINIMAL builds only).
from app import file_management as _file_management
from app import library_mover as _library_mover
_file_management.init(settings=settings, owner_or_error=_start_flow._owner_or_error)
from app import qbit_owner as _qbit_owner  # noqa: E402
_qbit_owner.init(settings=settings)
_library_mover.init(settings=settings)
app.register_blueprint(_file_management.bp)

def _watchlist_rail_poster(tmdb_id):
    """Poster path for a native watchlist rail card from the /api/movie detail cache, else TMDB."""
    with _tmdb_detail_cache_lock:
        cached = _tmdb_detail_cache.get(f"movie:{tmdb_id}")
    data = cached[1] if cached else (tmdb.get_movie_details(tmdb_id) or {})
    return data.get('poster_path') if isinstance(data, dict) else None


from app import hero_source as _hero_source  # noqa: E402  v237: Settings > Home screen hero
from app import paths as _paths_v237  # noqa: E402
_hero_source.init(settings=settings, get_plex=lambda: plex_service,   # v238: no request context in the rebuild thread
                  get_current_user=_get_current_user,
                  tmdb_details=lambda tid: tmdb.get_movie_details(tid),
                  cache_dir=_paths_v237.cache_dir, sections=lambda p: __import__('app.home_rails', fromlist=['_sections'])._sections(p),
                  clear_hero=lambda: _hero_result_cache.clear())
app.register_blueprint(_hero_source.bp)

from app import home_rails as _home_rails
_home_rails.init(get_plex=lambda: plex_service, get_current_user=_get_current_user,
                 trakt_connected=_connectors.trakt_connected, fetch_trakt=_fetch_trakt_rail,
                 fetch_poster=_watchlist_rail_poster,
                 owned_lookup=lambda tid, kind: fast_search_index.find_by_tmdb(tid, kind),
                 logo_cached=_cached_logo, logo_warm=_warm_logos, wl_annotate=_wl_sync_and_annotate)
app.register_blueprint(_home_rails.bp)


from app import tracker_routes as _tracker_routes
from app import tracker_search as _tracker_search
from app import section_trackers as _section_trackers


def _on_tracker_deleted(rec):
    _tracker_search.on_tracker_deleted(rec)
    try:
        _section_trackers.forget(rec.get('id'))
    except Exception as e:
        logger.warning('Section tracker lists not updated after a delete: %s', type(e).__name__)


_tracker_routes.init(get_current_user=_get_current_user, get_owner=lambda: _access.owner(user_auth),
                     is_implicit=lambda: bool(getattr(g, 'implicit_user', False)),
                     on_change=_tracker_search.on_tracker_changed,
                     on_delete=_on_tracker_deleted,
                     on_list_change=_all_results_cache.clear,
                     get_setting=settings.get,   # v170: Import from Prowlarr reads the Indexer settings
                     update_settings=settings.update)   # v174: Trackers > Search (owner only, validated)
app.register_blueprint(_tracker_routes.bp)

# TV (luma-test builds; owner only): per-section tracker lists and TV settings.
from app import tv_settings as _tv_settings
_section_trackers.init(owner_or_error=_start_flow._owner_or_error)
app.register_blueprint(_section_trackers.bp)
_tv_settings.init(owner_or_error=_start_flow._owner_or_error,
                  signed_in_owner=_start_flow.require_signed_in_owner)
app.register_blueprint(_tv_settings.bp)
from app import movie_settings as _movie_settings  # noqa: E402  v198: Settings > Movies (movies.db)
app.register_blueprint(_movie_settings.bp)
from app import rooms_setup as _rooms_setup  # noqa: E402  v224: Settings > Rooms (Option A; reads signed in, writes signed-in owner)
_rooms_setup.init(settings=settings, get_current_user=lambda: _get_current_user(),
                  signed_in_owner=_start_flow.require_signed_in_owner,
                  can_play=lambda u: user_auth.is_plex_approved(u))
app.register_blueprint(_rooms_setup.bp)
from app import rooms_options as _rooms_options  # noqa: E402  premium pass: Rooms pickers (HA entities, Harmony, MAC)
app.register_blueprint(_rooms_options.bp)
from app import movie_watchlist as _movie_watchlist  # noqa: E402  v202: the native movie watchlist (test only)
app.register_blueprint(_movie_watchlist.bp)
from app.automation import gr_routes as _gr_routes  # noqa: E402  v252: Settings > Automation > Genre Roulette
app.register_blueprint(_gr_routes.bp)
from app.automation import antic_routes as _antic_routes  # noqa: E402  v253: Settings > Automation > Anticipated
app.register_blueprint(_antic_routes.bp)
from app.automation import ttv_routes as _ttv_routes  # noqa: E402  v279: Settings > Automation > Trending TV
app.register_blueprint(_ttv_routes.bp)
from app.automation import remux4k_routes as _remux4k_routes  # noqa: E402  v359: Settings > Automation > 4K Remux auto-grab
app.register_blueprint(_remux4k_routes.bp)
from app.automation import wym_routes as _wym_routes  # noqa: E402  v254: What you're missing (rail + Settings > Automation)
app.register_blueprint(_wym_routes.bp)
from app.automation import dg_routes as _dg_routes  # noqa: E402  v260: Settings > Automation > Downloads guard
app.register_blueprint(_dg_routes.bp)
from app import movie_import as _movie_import  # noqa: E402  v204: movie import and rename (test only)
app.register_blueprint(_movie_import.bp)
try:
    _movie_import.start()       # v204: 1-min movie import pass (test only)
except Exception:  # noqa: BLE001
    logger.exception("Movie import not started")
try:
    from app import import_reconciler as _import_reconciler
    _import_reconciler.start()  # P0: completed Luma downloads that never imported are re-queued (test only)
except Exception:  # noqa: BLE001
    logger.exception("Import reconciler not started")
_tv_settings.migrate_on_start()   # TV paths of earlier builds become Library path selections

# TV library scan (Phase 1): TMDB key from Settings > Connectors.
from app import tv_tmdb as _tv_tmdb, tv_library_routes as _tv_library_routes
_tv_tmdb.init(get_key=lambda: settings.get('apis.tmdb.api_key') or os.environ.get('TMDB_API_KEY', ''), cache=True)
app.register_blueprint(_tv_library_routes.bp)
from app import tv_monitor_routes as _tv_monitor_routes  # noqa: E402
app.register_blueprint(_tv_monitor_routes.bp)

# tv.db: migrate once at boot (backs up the old file first); a failure is
# logged and left to the lazy path, never a failed boot.
from app import tv_store as _tv_store_boot
_tv_store_boot.migrate_on_start()
try:                                       # the TMDB cache: TTL + size cap, then give freed space back once
    from app import tv_tmdb as _tv_tmdb_boot  # noqa: E402
    _tv_tmdb_boot._cfg.setdefault('cache', True)
    _tv_tmdb_boot.prune_cache()
    _tv_store_boot.compact_on_start()
except Exception:                          # noqa: BLE001 - never a failed boot
    logger.exception('tv.db housekeeping at boot failed')
# New TV files get linked as they land: a boot pass, then a 60s folder poll (+ inotify where it works).
from app import tv_watch as _tv_watch, tv_plex as _tv_plex  # noqa: E402
_tv_plex.init(get_plex=lambda: plex_service)

# v173 (Reviewer): own_addresses() adds the public app URL's host unless it's served through the tunnel
from app import tracker_http as _tracker_http_own  # noqa: E402
_tracker_http_own.public_behind_tunnel = lambda: bool(settings.get('network.tunnel.enabled', False)
                                                       and settings.get('network.tunnel.token', ''))


_tv_watch.start()
try:
    from app import tv_downloads as _tv_downloads
    _tv_downloads.start()      # 1-min TV download watch (this instance's TV category only)
    try:
        from app import tv_grab as _tv_grab_links
        _tv_grab_links.register_link_resolver(_resolve_source_link)   # Sources links for the TV popup grab
    except Exception:
        logger.exception('TV grab: link resolver not registered')
except Exception as _e:  # noqa: BLE001
    logger.error('TV download watch not started: %s', type(_e).__name__)
try:
    from app import tv_search as _tv_search
    _tv_search.start()         # feed (15 min tick), after-air and on-add searches, 12 h series refresh
    try:
        from app import movie_scanner as _movie_scanner
        _movie_scanner.start()     # v203: the movie scanner (test install only; never prod)
    except Exception:
        logger.exception('Movie scanner did not start')
    try:
        from app.automation import gr_scheduler as _gr_scheduler
        _gr_scheduler.start()      # v252: Genre Roulette (native, no Radarr; test install only; off until turned on)
    except Exception:
        logger.exception('Genre Roulette scheduler did not start')
    try:
        from app.automation import antic as _antic
        _antic.start()             # v253: Anticipated shows and movies (native; test install only; off until turned on)
    except Exception:
        logger.exception('Anticipated scheduler did not start')
    try:
        from app.automation import ttv as _ttv
        _ttv.start()               # v279: Trending TV (native; test install only; on by default)
    except Exception:
        logger.exception('Trending TV scheduler did not start')
    try:
        from app.automation import remux4k as _remux4k
        _remux4k.start()           # v359: 4K Remux auto-grab (native, no Radarr; test install only)
    except Exception:
        logger.exception('4K Remux auto-grab scheduler did not start')
except Exception as _e:  # noqa: BLE001
    logger.error('TV search not started: %s', type(_e).__name__)
from app import tv_scan as _tv_scan_boot  # noqa: E402
_tv_scan_boot.auto_import_on_start()       # old review rows with a ranked pick import now (background)


if __name__ == '__main__':
    # Initialize services (database, caches, background threads)
    start_services(app)
    
    # Run the app with Flask dev server (development mode)
    from app.server_config import get_port, get_bind_address, get_https_cert
    
    port = get_port(settings)
    bind = get_bind_address(settings)
    https_config = get_https_cert(settings)
    
    logger.info(f"Starting Luma (dev mode) on {'https' if https_config else 'http'}://{bind}:{port}")
    
    # Use Flask development server
    if https_config:
        cert_path, key_path = https_config
        app.run(host=bind, port=port, debug=False, ssl_context=(cert_path, key_path))
    else:
        app.run(host=bind, port=port, debug=False)
