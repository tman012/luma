"""v254 What you're missing: the Home rail's own settings (Settings > Automation), JSON in the data dir.

How many movies it shows, how many days before one repeats, the genres it leaves out and whether a poster is needed.
Which films it can show at all is the Missing movies list's (wym_full). Whether the rail shows, and where, is Home
screen settings' (home_rails: the one show/hide and order, last by default), not a setting here.

File: what_youre_missing_settings.json, 0600, atomic replace. Keys an older version saved there are ignored.
Nothing here talks to a network service.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.paths import atomic_write_json, read_store

_cfg: Dict[str, Any] = {}
logger = logging.getLogger(__name__)
_lock = threading.RLock()

SETTINGS_FILE = 'what_youre_missing_settings.json'

# The genres the rail can leave out, with their TMDb ids.
GENRES: Dict[str, int] = {
    'Action': 28, 'Adventure': 12, 'Animation': 16, 'Comedy': 35, 'Crime': 80, 'Drama': 18, 'Family': 10751,
    'Fantasy': 14, 'History': 36, 'Horror': 27, 'Mystery': 9648, 'Romance': 10749, 'Science Fiction': 878,
    'Thriller': 53,
}
MOVIES_MIN, MOVIES_MAX = 5, 40
NO_REPEAT_MAX = 14                       # served history is kept 14 days (daily_missing.SERVED_HISTORY_KEEP_DAYS)


def defaults() -> Dict[str, Any]:
    return {'movies_shown': 20, 'no_repeat_days': 3, 'exclude_genres': [], 'require_poster': True}


def data_dir() -> Path:
    """The data dir for What you're missing's files (daily_missing._data_dir): /app/data, else next to DATABASE_PATH."""
    if _cfg.get('data_dir'):
        return Path(_cfg['data_dir'])
    if os.environ.get('LUMA_STATE_DIR'):                 # Luma's state dir (first_run.data_dir)
        return Path(os.environ['LUMA_STATE_DIR'])
    docker_data = Path('/app/data')
    try:
        if docker_data.is_dir():
            return docker_data
    except OSError:                                      # e.g. /app unreadable outside the container
        pass
    db_path = os.environ.get('DATABASE_PATH', '')
    if db_path:
        return Path(db_path).parent
    return Path(__file__).resolve().parent.parent.parent / 'data'


def path() -> Path:
    return data_dir() / SETTINGS_FILE


class Invalid(Exception):
    def __init__(self, errors: Dict[str, str]):
        super().__init__('invalid')
        self.errors = errors


def _int(v: Any, lo: int, hi: int) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
        return None
    v = int(v)
    return v if lo <= v <= hi else None


def _subset(v: Any, allowed) -> Optional[List[str]]:
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or any(x not in allowed for x in v):
        return None
    return [x for x in allowed if x in v]


RULES = {
    'movies_shown': lambda v: _int(v, MOVIES_MIN, MOVIES_MAX),
    'no_repeat_days': lambda v: _int(v, 0, NO_REPEAT_MAX),
    'exclude_genres': lambda v: _subset(v, GENRES),
    'require_poster': lambda v: v if isinstance(v, bool) else None,
}


def check(body: Any, cur: Dict[str, Any]) -> Dict[str, Any]:
    """The settings after applying *body* (a partial update) to *cur*. Raises Invalid."""
    if not isinstance(body, dict):
        raise Invalid({'_': 'Invalid'})
    out, errors = dict(cur), {}
    for k, v in body.items():
        if k not in RULES:
            errors[k] = 'Unknown'
            continue
        got = RULES[k](v)
        if got is None:
            errors[k] = 'Invalid'
        else:
            out[k] = got
    if errors:
        raise Invalid(errors)
    return out


def _read() -> Dict[str, Any]:
    """What was saved. Raises OSError when it can't be read, so a save never replaces it with the defaults."""
    return read_store(path(), logger, lambda raw: isinstance(raw, dict)) or {}


def settings() -> Dict[str, Any]:
    """Saved settings over the defaults; a bad saved value falls back to its default."""
    try:
        return _over_defaults(_read())
    except OSError as e:
        logger.warning("What you're missing: settings read failed: %s", type(e).__name__)
        return defaults()


def _over_defaults(saved: Dict[str, Any]) -> Dict[str, Any]:
    out = defaults()
    for k, v in saved.items():
        try:
            out = check({k: v}, out)
        except Invalid:
            pass
    return out


def save(body: Any) -> Dict[str, Any]:
    with _lock:
        new = check(body, _over_defaults(_read()))
        atomic_write_json(path(), new, mode=0o600, indent=2)
    return new


def slate_sig(cfg: Dict[str, Any]) -> str:
    """A fingerprint of the settings that decide the order of the day's slate (how many are shown doesn't)."""
    body = {k: cfg.get(k) for k in ('no_repeat_days', 'exclude_genres', 'require_poster')}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
