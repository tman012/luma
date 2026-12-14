"""Keeps the Plex ownership index warm in the background, and looks after two small things on the same clock: the
hourly resources line and the backup's state."""

import logging
import os
import threading
import time

from app import backup_watch

logger = logging.getLogger(__name__)


_ownership_warm_started = False
OWNERSHIP_WARM_INTERVAL_S = 600


def resources() -> str:
    """This process now, for the hourly log line: a leak shows as a number that only climbs (docs/performance.md)."""
    with open('/proc/self/status') as f:
        status = dict(line.split(':', 1) for line in f)
    return (f"{int(status['VmRSS'].split()[0]) // 1024} MB, {status['Threads'].strip()} threads, "
            f"{len(os.listdir('/proc/self/fd'))} open files")


def start_ownership_warm(interval_s: int = OWNERSHIP_WARM_INTERVAL_S) -> bool:
    """Build the Plex ownership index at startup, then refresh it
    every interval_s (a full read of Plex only when it changed, or hourly). Home's rails ask it who owns what; without a warm index the first Home load after an
    idle spell waits 10-20 s for a rebuild, past Home's own budget. Reads Plex only; once per process."""
    global _ownership_warm_started
    if _ownership_warm_started:
        return False
    _ownership_warm_started = True

    def loop():
        rounds = 0
        while True:
            try:
                from app.plex_service import plex_service
                if rounds == 0:
                    plex_service.build_ownership_index()
                else:
                    plex_service.refresh_ownership_index()
            except Exception as e:    # noqa: BLE001 - Plex may be down; try again next round
                logger.warning('Ownership index warm-up failed (%s)', type(e).__name__)
            if rounds % 6 == 0:
                try:
                    logger.info('Resources: %s', resources())
                except (OSError, KeyError, ValueError) as e:      # no /proc (a Mac): nothing to report
                    logger.debug('Resources unknown: %s', e)
            try:
                backup_watch.check()
            except Exception as e:    # noqa: BLE001 - never ends the loop; looked at again next round
                logger.warning('Backup check failed (%s)', type(e).__name__)
            rounds += 1
            time.sleep(interval_s)

    threading.Thread(target=loop, name='ownership-warm', daemon=True).start()
    return True

