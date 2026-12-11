"""v385: Home's "Finish setting up" checklist for the owner of a new install.

GET /api/setup/checklist  -> {items: [{id, label, detail, done, href, essential, optional}], show}
PUT /api/setup/checklist  {hidden: true|false} -> the same view

Each item reads the setting that makes it work: Plex (server URL and token), TMDB (the Connectors key), library
folders (a library path saved and the downloads folder readable), qBittorrent (URL and password), trackers (one
saved) and rooms (one saved, optional). `show` is true while anything is left and the owner hasn't hidden the card;
it is always true while Plex or TMDB is missing, since Luma does little without them. Owner only; the signed-in
owner can hide it. Hidden is stored in settings.json as setup.checklist_hidden.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)
bp = Blueprint('setup_checklist', __name__)
URL = '/api/setup/checklist'
HIDDEN_KEY = 'setup.checklist_hidden'


def _settings():
    from app.main import settings
    return settings


def _safe(fn) -> bool:
    try:
        return bool(fn())
    except Exception as e:                               # noqa: BLE001 - one unreadable item never breaks the card
        logger.warning('Setup checklist: a check failed (%s)', type(e).__name__)
        return False


def _plex() -> bool:
    s = _settings()
    return bool(s.get('plex.url') and s.get('plex.token'))


def _tmdb() -> bool:
    from app import connectors
    return bool(connectors._stored_key())


def _library() -> bool:
    from app import file_management as fm
    return bool(fm.load()['paths']) and fm.downloads_status()['status'] == 'ok'


def _qbit() -> bool:
    from app import qbit_connector
    v = qbit_connector.view()
    return bool(v.get('url')) and bool((v.get('password') or {}).get('set'))


def _trackers() -> bool:
    from app import tracker_store
    return bool(tracker_store.get_store().list_public())


def _rooms() -> bool:
    return bool(_settings().get('devices.rooms'))


OPTIONAL = frozenset({'rooms'})                          # Luma works fully without these

ITEMS = (
    ('plex', 'Connect Plex', 'Luma shows and plays what is in your Plex library.', '/settings/connectors#plex', True, _plex),
    ('tmdb', 'Add a TMDB key', "Posters, search for films you don't have, and What you're missing.", '/settings/connectors#tmdb', True, _tmdb),
    ('library', 'Choose your library folders', 'Where films and shows live, and where downloads land.', '/settings/library-paths', False, _library),
    ('qbittorrent', 'Connect qBittorrent', 'Downloads the releases you pick.', '/settings/connectors#qbittorrent', False, _qbit),
    ('trackers', 'Add a tracker', 'Where Luma searches for releases.', '/settings/trackers', False, _trackers),
    ('rooms', 'Add a room', 'So Luma can play on the TVs in your house.', '/settings/rooms', False, _rooms),
)


def view() -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    for id_, label, detail, href, essential, check in ITEMS:
        items.append({'id': id_, 'label': label, 'detail': detail, 'href': href, 'essential': essential,
                      'optional': id_ in OPTIONAL, 'done': _safe(check)})
    left = [i for i in items if not i['done']]
    essentials_left = any(i['essential'] for i in left)
    hidden = _settings().get(HIDDEN_KEY) is True
    return {'items': items, 'show': bool(left) and (essentials_left or not hidden), 'hidden': hidden}


def _guard(write: bool = False):
    from app import start_flow
    if write:
        return start_flow.require_signed_in_owner()[1]
    return start_flow._owner_or_error(allow_implicit=True)[1]


def _out(body: Dict[str, Any], status: int = 200):
    resp = jsonify(body)
    resp.headers['Cache-Control'] = 'no-store'
    return resp, status


@bp.route(URL, methods=['GET'])
def checklist_get():
    return _guard() or _out(view())


@bp.route(URL, methods=['PUT'])
def checklist_put():
    err = _guard(write=True)
    if err:
        return err
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get('hidden'), bool):
        return _out({'error': 'Invalid', 'errors': {'hidden': 'Invalid'}}, 400)
    _settings().update({'setup': {'checklist_hidden': body['hidden']}})
    return _out(view())
