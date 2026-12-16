"""Settings > Automation > Latest auto-grab routes (owner only; changes, runs and previews need the signed-in owner:
the implicit LAN owner gets 401).

GET  /api/settings/automation/latest-grab           {settings, has_4k_library, status, history, grabs}
PUT  /api/settings/automation/latest-grab           partial settings -> the same view (400 {errors})
GET  /api/settings/automation/latest-grab/status    {status, history, preview}
POST /api/settings/automation/latest-grab/run       scan and grab now, even when switched off -> 202
POST /api/settings/automation/latest-grab/preview   scan without grabbing; nothing recorded -> 202
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Dict

from flask import Blueprint, request

from app.automation import latest_grab

logger = logging.getLogger(__name__)
bp = Blueprint('latest_grab_native', __name__)
URL = '/api/settings/automation/latest-grab'
_start = {'fn': lambda target: threading.Thread(target=target, daemon=True, name='latest-grab-run').start()}


def _guard(write: bool = False):
    from app import movie_settings
    return movie_settings._guard(write)


def _out(body: Any, status: int = 200):
    from app import movie_settings
    return movie_settings._out(body, status)


def _has_4k_library() -> bool:
    """A 2160p pick needs 4K Remux's Plex 4K library (where a 4K copy is owned); the card says so when it's unset."""
    from app.automation import remux4k
    try:
        return bool(remux4k.settings().get('plex_4k_section_id'))
    except Exception:                                    # noqa: BLE001
        logger.exception('Latest auto-grab: 4K Remux settings unreadable')
        return False


def view() -> Dict[str, Any]:
    return {'settings': latest_grab.settings(), 'has_4k_library': _has_4k_library(), 'status': latest_grab.status(),
            'history': latest_grab.history(), 'grabs': latest_grab.grabs(20)}


def live() -> Dict[str, Any]:
    return {'status': latest_grab.status(), 'history': latest_grab.history(), 'preview': latest_grab.preview_state()}


@bp.route(URL, methods=['GET'])
def latest_grab_get():
    return _guard() or _out(view())


@bp.route(URL, methods=['PUT'])
def latest_grab_put():
    err = _guard(write=True)
    if err:
        return err
    try:
        latest_grab.save(request.get_json(silent=True))
    except latest_grab.Invalid as e:
        return _out({'error': 'Invalid', 'errors': e.errors}, 400)
    return _out(view())


@bp.route(f'{URL}/status', methods=['GET'])
def latest_grab_status():
    return _guard() or _out(live())


def _kick(kind: str):
    err = _guard(write=True)
    if err:
        return err
    if latest_grab.running():
        return _out({'error': 'Already running'}, 409)
    if kind == 'preview':
        latest_grab._preview.update(running=True)
    _start['fn'](lambda: latest_grab.run(kind))
    return _out({'ok': True, 'started': True}, 202)


@bp.route(f'{URL}/run', methods=['POST'])
def latest_grab_run():
    return _kick('manual')


@bp.route(f'{URL}/preview', methods=['POST'])
def latest_grab_preview():
    return _kick('preview')
