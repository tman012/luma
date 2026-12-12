"""What the automations' stores share: opening automation.db, its meta table (settings and state as JSON by key), and
checking a whole number."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional


class Invalid(Exception):
    """Settings that can't be saved: *errors* is {key: reason}."""

    def __init__(self, errors: Dict[str, str]):
        super().__init__('invalid')
        self.errors = errors


@contextmanager
def open_db(path, schema: str, lock) -> Iterator[sqlite3.Connection]:
    """One transaction on the database at *path* (created owner-only), with *schema* applied, under the caller's *lock*."""
    p = str(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    try:
        os.close(os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass
    conn = sqlite3.connect(p, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with lock:
            conn.executescript(schema)
            yield conn
            conn.commit()
    finally:
        conn.close()


def get_meta(conn, key: str, default: Any) -> Any:
    r = conn.execute('SELECT value FROM meta WHERE key = ?', (key,)).fetchone()
    if not r:
        return default
    try:
        return json.loads(r['value'])
    except ValueError:
        return default


def set_meta(conn, key: str, value: Any) -> None:
    conn.execute('INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                 (key, json.dumps(value)))


def whole(v: Any, lo: int, hi: int) -> Optional[int]:
    """*v* as a whole number from *lo* to *hi*, else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not v.is_integer()):
        return None
    v = int(v)
    return v if lo <= v <= hi else None
