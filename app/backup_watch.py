"""Tells the admins' phones when Luma's backup failed or is overdue.

The backup runs outside Luma (DEPLOY.md) and reports each run with  python3 -m app.backup_watch ok|failed . Until it
has reported once, nothing is watched. One notice a day at most while the problem lasts, between 9 and 21 o'clock.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from app.paths import atomic_write_json, data_path

logger = logging.getLogger(__name__)

STATUS = 'backup_status.json'        # written by the backup's report: {"ok": epoch, "failed": epoch}
SENT = 'backup_alert.json'           # written here: {"sent": epoch}
OVERDUE_S = 2 * 86400
REPEAT_S = 23 * 3600
TZ = ZoneInfo('America/New_York')
DAYTIME = range(9, 21)


def _read(name: str) -> Optional[dict]:
    """The file's times, {} when it is damaged, None when there is none."""
    try:
        raw = json.loads(data_path(name).read_text())
        return {k: float(v) for k, v in raw.items()}
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, AttributeError):
        return {}


def report(ok: bool) -> None:
    atomic_write_json(data_path(STATUS), {**(_read(STATUS) or {}), 'ok' if ok else 'failed': time.time()})


def problem(status: dict, now: float) -> Optional[str]:
    """The notice's title while something is wrong. A damaged status counts as overdue, never as fine."""
    ok = status.get('ok', 0)
    if status.get('failed', 0) > ok:
        return 'Luma backup failed'
    return 'Luma backup is overdue' if now - ok > OVERDUE_S else None


def check() -> None:
    now = time.time()
    status = _read(STATUS)
    title = problem(status, now) if status is not None else None
    if not title or datetime.fromtimestamp(now, TZ).hour not in DAYTIME:
        return
    ok, sent = status.get('ok', 0), (_read(SENT) or {}).get('sent', 0)
    if sent > ok and now - sent < REPEAT_S:
        return
    atomic_write_json(data_path(SENT), {'sent': now})       # first: if it can't be saved, no notice every 10 minutes
    last = datetime.fromtimestamp(ok, TZ)
    body = f'The last good backup is from {last:%b} {last.day}.' if ok else 'There is no good backup yet.'
    from app import push_service, user_auth
    reached = [push_service.send_push_to_user(u['id'], title, body, tag='backup')
               for u in user_auth.list_users() if u['is_admin']]
    logger.warning('%s. %s%s', title, body, '' if any(reached) else ' No admin has notifications on.')


if __name__ == '__main__':
    if sys.argv[1:] not in (['ok'], ['failed']):
        sys.exit('usage: python3 -m app.backup_watch ok|failed')
    report(sys.argv[1] == 'ok')
