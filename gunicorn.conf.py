"""Gunicorn configuration for Luma production deployment.

Bind address, port and HTTPS come from app.server_config, so the values saved
in Settings apply here too (LUMA_BIND / LUMA_PORT / LUMA_HTTPS_CERT and
LUMA_HTTPS_KEY in the environment still take precedence).
"""

import logging

# Fail fast, before anything below can create or write settings.json or a
# database: gunicorn loads this file in the master, before any worker imports
# app.main. Exits 1 with a clear message if a data/cache folder is not writable.
from app.paths import ensure_writable_or_exit
ensure_writable_or_exit()

from app import log_files as _log_files  # noqa: E402
_log_files.install()             # every handler redacts, gunicorn's and any added later

from app import server_config  # noqa: E402
from app.settings_manager import SettingsManager  # noqa: E402

logger = logging.getLogger(__name__)


def _bind(settings) -> str:
    host = server_config.get_bind_address(settings)
    port = server_config.get_port(settings)
    if ':' in host and not host.startswith('['):
        host = f'[{host}]'  # IPv6 literal
    return f'{host}:{port}'


def _tls(settings):
    cert = server_config.get_https_cert(settings)
    return cert if cert else (None, None)


_settings = SettingsManager()

# Worker configuration
bind = _bind(_settings)
workers = 1
threads = 16
# Keep upstream HTTP/1.1 connections alive well past reverse-proxy idle reuse
# (gunicorn's 2s default races Caddy's connection pool and causes 502 EOFs on image bursts).
keepalive = 65
# gthread, plus a fast close for TLS handshakes on the plain-HTTP port
# (see app/tls_guard.py). Never add Strict-Transport-Security.
worker_class = 'app.tls_guard.TLSRejectingThreadWorker'
timeout = 120

# Logging
accesslog = '-'
# gunicorn's default line plus the time Luma took to answer, so live speed can be read from real requests
# (docs/performance.md). Redacted like every other line (app/log_files.py).
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" %(M)sms'
errorlog = '-'
loglevel = 'info'

# HTTPS configuration (both None means plain HTTP)
certfile, keyfile = _tls(_settings)


def on_starting(server):
    """The startup check already ran when this file was loaded (top of file)."""
    _log_files.redact_gunicorn()
    server.log.info('[gunicorn] Startup check passed: data and cache folders are writable')


def post_fork(server, worker):
    _log_files.redact_gunicorn()


def post_worker_init(worker):
    """Initialize services after worker starts.
    
    This ensures database, caches, and background threads are initialized
    AFTER the fork, so they work correctly under gunicorn.
    """
    _log_files.redact_gunicorn()   # the worker's gunicorn.error / gunicorn.access handlers
    logger.info(f"[gunicorn] Initializing worker {worker.pid}")
    
    # Import and call start_services
    from app.main import app, start_services
    
    try:
        start_services(app)
        logger.info(f"[gunicorn] Worker {worker.pid} initialized successfully")
    except Exception as e:
        logger.error(f"[gunicorn] Worker {worker.pid} initialization failed: {e}", exc_info=True)
        raise
