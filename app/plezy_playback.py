"""Plezy playback helpers over ADB.

Plezy's ``plezy://play`` deep-link grammar has no offset/start-from-beginning
parameter — it always opens an item at its Plex server ``viewOffset``. Its
built-in "Play from beginning" action lives only in the in-app context menu.

However, Plezy's Android ``MediaSession`` (``OsMediaControls``) handles the
``previous`` transport command via ``_restartOrPlayPrevious()``: whenever the
playhead is past 3 seconds, ``previous`` seeks the current movie or episode to
``0:00`` without skipping to the previous episode or mutating Plex watch counts.
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from app.adb_utils import shell_command
from app.now_playing_adb import parse_media_session

logger = logging.getLogger(__name__)

PLEZY_PACKAGE = 'com.edde746.plezy'

# Plezy's restartBeforePreviousItemThreshold is 3 000 ms; only dispatch
# `previous` when the playhead is safely past that so an episode never skips
# back to the preceding episode.
RESTART_MIN_POSITION_MS = 3500
RESTART_CONFIRMED_MAX_MS = 15000


def _read_plezy_media_session(run_adb: Callable, target: str) -> dict | None:
    res = run_adb(
        ['adb', '-s', target, 'shell', shell_command('dumpsys', 'media_session')],
        timeout=5,
    )
    if not res.get('ok'):
        return None
    return parse_media_session(res.get('stdout') or '', PLEZY_PACKAGE)


def _cmd_media_session_failed(res: dict) -> bool:
    if not res.get('ok'):
        return True
    out = ((res.get('stdout') or '') + ' ' + (res.get('stderr') or '')).lower()
    return any(tok in out for tok in ('unknown', 'not found', 'exception', 'error:', 'inaccessible'))


def _dispatch_previous(run_adb: Callable, target: str) -> bool:
    """Send the media-session `previous` transport command to Plezy.

    Prefers ``cmd media_session dispatch previous`` (Android 10+, targets the
    active MediaSession directly) and falls back once to
    ``input keyevent KEYCODE_MEDIA_PREVIOUS`` for older Android TV builds.
    """
    res = run_adb(
        ['adb', '-s', target, 'shell',
         shell_command('cmd', 'media_session', 'dispatch', 'previous')],
        timeout=5,
    )
    if not _cmd_media_session_failed(res):
        return True
    logger.info("Plezy: cmd media_session dispatch previous unavailable on %s — trying KEYCODE_MEDIA_PREVIOUS", target)
    key = run_adb(
        ['adb', '-s', target, 'shell',
         shell_command('input', 'keyevent', 'KEYCODE_MEDIA_PREVIOUS')],
        timeout=5,
    )
    return bool(key.get('ok'))


def restart_to_beginning(
    run_adb: Callable,
    target: str,
    fallback_position_ms: int = 0,
    ready_polls: int = 10,
    confirm_polls: int = 8,
    poll_interval_s: float = 0.5,
) -> bool:
    """Restart an in-progress Plezy playback session to 0:00.

    Waits briefly for Plezy's Android ``MediaSession`` to report a live
    position past ``RESTART_MIN_POSITION_MS``, dispatches ``previous`` once,
    and confirms the playhead moved back to the beginning. Never dispatches
    ``previous`` when the playhead is at or below 3.5 s (which on an episode
    would jump to the previous episode).
    """
    live = None
    for attempt in range(ready_polls):
        live = _read_plezy_media_session(run_adb, target)
        if live is not None:
            pos = int(live.get('position') or 0)
            if pos <= RESTART_MIN_POSITION_MS:
                logger.info("Plezy on %s already at beginning (position=%dms) — no restart needed", target, pos)
                return True
            break
        if attempt + 1 < ready_polls:
            time.sleep(poll_interval_s)

    if live is None:
        if int(fallback_position_ms or 0) <= RESTART_MIN_POSITION_MS:
            logger.info("Plezy on %s has no live MediaSession and Plex offset=%sms — skipping restart",
                        target, fallback_position_ms)
            return False
        logger.info("Plezy on %s MediaSession unreadable; dispatching previous using Plex offset=%sms",
                    target, fallback_position_ms)
        return _dispatch_previous(run_adb, target)

    if not _dispatch_previous(run_adb, target):
        logger.warning("Plezy on %s: failed to dispatch previous for restart", target)
        return False

    for attempt in range(confirm_polls):
        time.sleep(poll_interval_s)
        after = _read_plezy_media_session(run_adb, target)
        if after is not None:
            pos = int(after.get('position') or 0)
            if pos < RESTART_CONFIRMED_MAX_MS:
                logger.info("Plezy on %s restarted to beginning (position=%dms)", target, pos)
                return True

    logger.warning("Plezy on %s: dispatched previous but could not confirm position < %dms",
                   target, RESTART_CONFIRMED_MAX_MS)
    return False
