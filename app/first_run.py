"""First-run bootstrap: install secrets kept in the data dir, no env needed.

``data/secrets.json`` (mode 600) holds a generated Flask secret key, the
service API key and the Plex client identifier for this install. Values set
in the environment always win, so existing installs keep their keys.

``export_settings_to_env()`` copies a few values saved in settings.json into
the process environment when the environment does not set them, so modules
that read their configuration from the environment at import time (TMDB key,
Plex URL/token) also work on an install configured only through the UI.
"""

import json
import logging
import os
import secrets
import uuid
from pathlib import Path
from typing import Dict

logger = logging.getLogger(__name__)


def data_dir() -> Path:
    override = os.environ.get('LUMA_STATE_DIR', '')
    if override:
        return Path(override)
    from app.paths import data_dir as configured_data_dir
    d = configured_data_dir()
    if d.is_dir():
        return d
    db = os.environ.get('DATABASE_PATH', '')
    if db:
        return Path(db).parent
    return Path(__file__).resolve().parent.parent / 'data'


def _secrets_path() -> Path:
    return data_dir() / 'secrets.json'


def load_or_create_secrets() -> Dict[str, str]:
    """Return the install secrets, generating any that are missing.

    New keys sign everyone out and change the service key, so a damaged file is kept (.bad-...) and said so in the
    log, and one that can't be read stops the start (OSError) instead of being replaced."""
    from app.paths import atomic_write_json, read_store
    path = _secrets_path()
    existed = path.exists()
    data: Dict[str, str] = read_store(path, logger, lambda raw: isinstance(raw, dict)) or {}
    if existed and not data:
        logger.error('%s held no usable keys: making new ones. Everyone has to sign in again, and apps that use the '
                     'service key need the new one.', path)
    changed = False
    for key, make in (
        ('flask_secret_key', lambda: secrets.token_hex(32)),
        ('service_api_key', lambda: secrets.token_urlsafe(32)),
        ('plex_client_id', lambda: f'luma-{uuid.uuid4()}'),
    ):
        if not data.get(key):
            data[key] = make()
            changed = True
    if changed:
        try:
            atomic_write_json(path, data, mode=0o600, indent=2)
        except OSError:
            pass  # read-only data dir: keys live for this process only
    return data


_SETTINGS_ENV = {
    'TMDB_API_KEY': ('apis', 'tmdb', 'api_key'),
    'OMDB_API_KEY': ('apis', 'omdb', 'api_key'),
    'PLEX_URL': ('plex', 'url'),
    'PLEX_TOKEN': ('plex', 'token'),
    'PLEX_MACHINE_ID': ('plex', 'machine_id'),
}


def export_settings_to_env() -> None:
    """Fill unset env vars from settings.json (never overrides the env)."""
    try:
        data = json.loads((data_dir() / 'settings.json').read_text())
    except (FileNotFoundError, ValueError):
        data = {}
    from app import minimal
    for env, path in _SETTINGS_ENV.items():
        if os.environ.get(env):
            continue
        if env == 'TMDB_API_KEY':
            continue   # only the Connectors key, read from settings
        cur = data
        for k in path:
            cur = cur.get(k) if isinstance(cur, dict) else None
        if isinstance(cur, str) and cur.strip():
            os.environ[env] = cur.strip()
    _export_database_path(data)


def _export_database_path(data: dict) -> None:
    """Resolve the database once and export DATABASE_PATH, so every module
    that reads the env var opens the same file (see app.paths)."""
    if os.environ.get('DATABASE_PATH'):
        return
    from app.paths import database_path
    saved = ((data.get('media') or {}).get('database_path') if isinstance(data, dict) else None)
    os.environ['DATABASE_PATH'] = str(database_path(saved))
