"""Keeps the Plex ownership index warm in the background."""

import logging
import threading
import time

logger = logging.getLogger(__name__)


_ownership_warm_started = False
OWNERSHIP_WARM_INTERVAL_S = 600


def start_ownership_warm(interval_s: int = OWNERSHIP_WARM_INTERVAL_S) -> bool:
    """Build the Plex ownership index at startup, then refresh it
    every interval_s (a full read of Plex only when it changed, or hourly). Home's rails ask it who owns what; without a warm index the first Home load after an
    idle spell waits 10-20 s for a rebuild, past Home's own budget. Reads Plex only; once per process."""
    global _ownership_warm_started
    if _ownership_warm_started:
        return False
    _ownership_warm_started = True

    def loop():
        first = True
        while True:
            try:
                from app.plex_service import plex_service
                if first:
                    plex_service.build_ownership_index()
                else:
                    plex_service.refresh_ownership_index()
            except Exception as e:    # noqa: BLE001 - Plex may be down; try again next round
                logger.warning('Ownership index warm-up failed (%s)', type(e).__name__)
            first = False
            time.sleep(interval_s)

    threading.Thread(target=loop, name='ownership-warm', daemon=True).start()
    return True

