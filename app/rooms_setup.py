"""v224 Rooms & Players (Taylor's Option A, room first): Settings > Rooms.

Built on prod's ``devices.rooms`` (room -> devices[] -> services[]). A room here has one player,
its first device; any other devices and services in the room are kept untouched. The default room
is ``devices.defaultRoomId`` (prod already clears it when that room is deleted); when unset or
stale the first room is the default, as prod's ``defaultPlaybackTarget`` always was.

v272 (Taylor): a room is created empty. Pair is part of Add device — the player is persisted only
after ADB Pair succeeds (Allow on the TV). Offline orphans are never saved from a failed Pair.

Routes (reads: any signed-in user; writes: the owner signed in with a real session, and SmartHome's Add a TV, see SETUP_S):
    GET    /api/rooms               rooms with their player, wake method and online state
    GET    /api/rooms/players       players Plex can see now (PMS /clients only; no Offline seeds)
    POST   /api/rooms               {name} — empty room (no player)
    PUT    /api/rooms/<id>          {name?, wake?, host?, port?, mac?, harmony_hub?, harmony_activity?,
                                    harmony_volume_device?, harmony_nav_device?, ha_power_entity?, default?}
                                    (player changes go through Pair / connect)
    DELETE /api/rooms/<id>
    POST   /api/rooms/<id>/connect  Pair (owner): optional player body adds the device only on Pair
                                    success; re-pair uses the stored host. {pair_port, pair_code} runs
                                    prod's `adb pair` first.

Nothing else here starts playback or wakes a device; the only outside call besides Pair is the
read-only PMS /clients list (``clients_fn``), which tests replace. v299: wake ``homeassistant`` maps
to ``powerMethod: homeassistant`` with ``haPowerEntity`` (Connectors HA URL+token used at wake time).
"""
import copy
import ipaddress
import logging
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)
bp = Blueprint('rooms_setup', __name__)

WAKES = ('adb', 'roku', 'wol', 'harmony', 'homeassistant', 'none')
_POWER = {'adb': 'adb', 'roku': 'roku', 'wol': 'wol', 'harmony': 'harmony', 'homeassistant': 'homeassistant', 'none': 'none'}
ROKU_PORT = 8060
KODI_PORT = 8080
MAX_NAME = 40
_HOST_RE = re.compile(r'^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$')
_MAC_RE = re.compile(r'^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$')

_cfg: Dict[str, Any] = {}


def init(*, settings, get_current_user: Callable, signed_in_owner: Callable, clients_fn: Optional[Callable] = None,
         can_play: Optional[Callable] = None, stop_fn: Optional[Callable] = None,
         pair_fn: Optional[Callable] = None, wait_fn: Optional[Callable] = None,
         adb_online_fn: Optional[Callable] = None, roku_probe_fn: Optional[Callable] = None,
         roku_online_fn: Optional[Callable] = None, kodi_probe_fn: Optional[Callable] = None,
         kodi_online_fn: Optional[Callable] = None) -> None:
    _cfg.update(pair_fn=pair_fn, wait_fn=wait_fn, settings=settings, get_current_user=get_current_user, signed_in_owner=signed_in_owner,
                clients_fn=clients_fn or _plex_clients, can_play=can_play or (lambda u: bool(u)), stop_fn=stop_fn or _plex_stop,
                adb_online_fn=adb_online_fn, roku_probe_fn=roku_probe_fn, roku_online_fn=roku_online_fn,
                kodi_probe_fn=kodi_probe_fn, kodi_online_fn=kodi_online_fn)


def _plex_stop(player: Dict[str, Any]) -> bool:
    """v225 Change (PM): stop what the room's player is playing, through the Plex server (never the player's own
    address), matched by machine identifier, else address. A player Plex doesn't list is left alone."""
    s = _cfg['settings']
    url, token = s.get('plex.url'), s.get('plex.token')
    if not url or not token:
        return False
    from app.plex_client_service import _plex_server
    server = _plex_server(url, token)
    for c in server.clients():
        if (player.get('machineId') and c.machineIdentifier == player['machineId']) or \
                (not player.get('machineId') and player.get('host') and getattr(c, 'address', '') == player['host']):
            c.proxyThroughServer(True, server)
            c.stop()
            return True
    return False


def _plex_clients() -> List[Dict[str, Any]]:
    """Players advertising to the Plex server now (read-only PMS /clients)."""
    s = _cfg['settings']
    url, token = s.get('plex.url'), s.get('plex.token')
    if not url or not token:
        return []
    from app.plex_client_service import get_active_clients
    return get_active_clients(url, token) or []


def _clients() -> List[Dict[str, Any]]:
    try:
        return [c for c in (_cfg['clients_fn']() or []) if isinstance(c, dict)]
    except Exception:  # noqa: BLE001 - Plex unreachable: everything reads Offline
        logger.warning('Rooms: Plex players unavailable')
        return []


# ---------------------------------------------------------------- model

def nested(r: Dict[str, Any], idx: int) -> Dict[str, Any]:
    """A stored room in prod's nested shape; a legacy flat room (ip/adb_port, no devices list) becomes
    one Android TV device, as GET /api/settings/rooms has always shown it."""
    if isinstance(r.get('devices'), list):
        return r
    rid = r.get('id') or f'room-{idx}'
    host = r.get('host') or r.get('ip') or ''
    return {**{k: v for k, v in r.items() if k not in ('ip', 'adb_port', 'type', 'plex_client_port')},
            'id': rid, 'name': r.get('name') or f'Room {idx + 1}',
            'devices': [{'id': f'{rid}-dev-0', 'name': r.get('name') or f'Room {idx + 1}',
                         'platform': r.get('platform') or r.get('type') or 'android_tv', 'host': host,
                         'connectPort': r.get('connectPort') or r.get('adb_port') or 5555,
                         'machineId': r.get('plex_machine_id') or '', 'paired': bool(r.get('paired')),
                         'powerMethod': 'adb', 'services': [{'id': f'{rid}-svc-plex', 'type': 'plex'}]}]}


def _rooms() -> List[Dict[str, Any]]:
    return [nested(copy.deepcopy(r), i) for i, r in enumerate(_cfg['settings'].get('devices.rooms') or []) if isinstance(r, dict)]


from app.room_icons import DEFAULT_ICON, ROOM_ICONS  # noqa: E402,F401  the one icon list


def room_icon(room: Dict[str, Any]) -> str:
    """Settings premium pass: the room's stored icon, or the default when missing or unknown."""
    v = room.get('icon')
    return v if v in ROOM_ICONS else DEFAULT_ICON


def default_room_id(rooms: Optional[List[Dict[str, Any]]] = None) -> str:
    rooms = _rooms() if rooms is None else rooms
    want = _cfg['settings'].get('devices.defaultRoomId') or ''
    ids = [r['id'] for r in rooms]
    return want if want in ids else (ids[0] if ids else '')


def _wake(room: Dict[str, Any], dev: Dict[str, Any]) -> str:
    pm = (dev.get('powerMethod') or '').lower()
    if room.get('useHarmonyHub') or pm == 'harmony':
        return 'harmony'
    if pm in ('wol', 'wake_on_lan', 'wakeonlan'):
        return 'wol'
    if pm in ('homeassistant', 'ha'):
        return 'homeassistant'
    if pm == 'none':
        return 'none'
    if pm == 'roku' or (pm == '' and (dev.get('platform') or '').lower() == 'roku' and dev.get('host')):
        return 'roku'
    if pm == 'adb' or (pm == '' and dev.get('platform') in ('android_tv', 'shield', 'chromecast_gtv') and dev.get('host')):
        return 'adb'
    return 'none'


def _client_machine_id(c: Dict[str, Any]) -> str:
    """Plex client machine id. LIVE get_active_clients uses machine_id; some callers use machineIdentifier."""
    return str(c.get('machineIdentifier') or c.get('machine_id') or '')


def _plex_online(dev: Dict[str, Any], clients: List[Dict[str, Any]]) -> bool:
    mid, host = dev.get('machineId') or '', dev.get('host') or ''
    for c in clients:
        if mid and _client_machine_id(c) == mid:
            return True
        if host and c.get('address') == host:
            return True
    return False


def _adb_online_default(dev: Dict[str, Any]) -> Optional[bool]:
    """True when ADB is reachable and authorized; False when unauthorized/unreachable; None if probe unavailable."""
    host = (dev.get('host') or '').strip()
    if not host:
        return None
    try:
        port = int(dev.get('connectPort') or 5555)
    except (TypeError, ValueError):
        port = 5555
    try:
        from app.adb_utils import adb_disabled, adb_devices, run_adb, _has_adb
        if adb_disabled() or not _has_adb():
            return None
        target = f'{host}:{port}'
        # Status poll: short connect, no disconnect (must not flap an active remote session).
        run_adb(['adb', 'connect', target], timeout=2)
        entry = next((d for d in adb_devices() if d.get('serial') == target), None)
        state = (entry or {}).get('state') or ''
        if state == 'device':
            return True
        # unauthorized / offline / missing after connect → Offline (paired=true alone is not enough)
        return False
    except Exception:  # noqa: BLE001 - rooms list must not 500 if ADB probe fails
        logger.warning('Rooms: ADB online probe failed for %s', host)
        return None


def _adb_online(dev: Dict[str, Any]) -> Optional[bool]:
    fn = _cfg.get('adb_online_fn')
    if fn is not None:
        try:
            return fn(dev)
        except Exception:  # noqa: BLE001
            logger.warning('Rooms: adb_online_fn failed')
            return None
    return _adb_online_default(dev)


def _roku_online_default(dev: Dict[str, Any]) -> Optional[bool]:
    """True when Roku ECP answers device-info; False when unreachable/blocked; None if no host."""
    host = (dev.get('host') or '').strip()
    if not host:
        return None
    try:
        port = int(dev.get('connectPort') or ROKU_PORT)
    except (TypeError, ValueError):
        port = ROKU_PORT
    try:
        from app.roku_service import is_online
        return is_online(host, port=port, timeout=2.0)
    except Exception:  # noqa: BLE001 - rooms list must not 500 if Roku probe fails
        logger.warning('Rooms: Roku online probe failed for %s', host)
        return None


def _roku_online(dev: Dict[str, Any]) -> Optional[bool]:
    fn = _cfg.get('roku_online_fn')
    if fn is not None:
        try:
            return fn(dev)
        except Exception:  # noqa: BLE001
            logger.warning('Rooms: roku_online_fn failed')
            return None
    return _roku_online_default(dev)


def _kodi_svc(dev: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return the Kodi service dict for a dedicated network Kodi device (never an Android TV with a legacy Kodi service)."""
    if (dev.get('platform') or '').lower() != 'network':
        return None
    svcs = [s for s in (dev.get('services') or []) if isinstance(s, dict)]
    ksvc = next((s for s in svcs if s.get('type') == 'kodi'), None)
    if ksvc and not any(s.get('type') == 'plex' for s in svcs):
        return ksvc
    return None


def _kodi_online_default(dev: Dict[str, Any]) -> Optional[bool]:
    ksvc = _kodi_svc(dev)
    if ksvc is None:
        return None
    host = (ksvc.get('kodi_host') or dev.get('host') or '').strip()
    if not host:
        return None
    try:
        port = int(ksvc.get('kodi_port') or dev.get('connectPort') or KODI_PORT)
    except (TypeError, ValueError):
        port = KODI_PORT
    try:
        from app.kodi_service import probe_kodi
        res = probe_kodi(host, port=port, username=ksvc.get('kodi_username') or '',
                         password=ksvc.get('kodi_password') or '', timeout=2.0)
        return bool(res.get('ok'))
    except Exception:  # noqa: BLE001 - rooms list must not 500 if Kodi probe fails
        logger.warning('Rooms: Kodi online probe failed for %s', host)
        return None


def _kodi_online(dev: Dict[str, Any]) -> Optional[bool]:
    fn = _cfg.get('kodi_online_fn')
    if fn is not None:
        try:
            return fn(dev)
        except Exception:  # noqa: BLE001
            logger.warning('Rooms: kodi_online_fn failed')
            return None
    return _kodi_online_default(dev)


def _online(dev: Dict[str, Any], clients: List[Dict[str, Any]], room: Optional[Dict[str, Any]] = None) -> bool:
    """Online badge. Plex /clients match (machine_id or machineIdentifier, or host).

    v292: when wake is ADB, Online only if ADB is reachable+authorized (even if Plex misses);
    Offline if ADB unauthorized/unreachable. paired=true alone never sets Online. When the ADB
    probe is unavailable (no binary / disabled), fall back to Plex match.
    Roku devices probe ECP /query/device-info; Kodi devices probe JSON-RPC ping.
    """
    if _kodi_svc(dev) is not None:
        kodi = _kodi_online(dev)
        if kodi is True:
            return True
        if kodi is False:
            return False
    plex_hit = _plex_online(dev, clients)
    if (dev.get('platform') or '').lower() == 'roku' or (room is not None and _wake(room, dev) == 'roku'):
        roku = _roku_online(dev)
        if roku is True:
            return True
        if roku is False:
            return False
    if room is not None and _wake(room, dev) == 'adb':
        adb = _adb_online(dev)
        if adb is True:
            return True
        if adb is False:
            return False
    return plex_hit


def _view_player(dev: Dict[str, Any], room: Dict[str, Any], clients: List[Dict[str, Any]]) -> Dict[str, Any]:
    ksvc = _kodi_svc(dev)
    port = dev.get('connectPort')
    if ksvc is not None:
        try:
            port = int(ksvc.get('kodi_port') or port or KODI_PORT)
        except (TypeError, ValueError):
            port = KODI_PORT
    out: Dict[str, Any] = {
        'id': dev.get('id'), 'name': dev.get('name') or '', 'product': dev.get('product') or '',
        'platform': dev.get('platform') or '', 'machine_id': dev.get('machineId') or '',
        'host': dev.get('host') or '', 'port': port, 'mac': dev.get('macAddress') or '',
        'harmony_activity': dev.get('harmonyActivity') or '',
        # v288: device first, then room (matches remote path in main.py)
        'harmony_nav_device': (dev.get('harmonyNavigationDevice') or room.get('harmonyNavigationDevice') or ''),
        'ha_power_entity': dev.get('haPowerEntity') or '',
        'paired': bool(dev.get('paired')),
        'online': _online(dev, clients, room), 'wake': _wake(room, dev),
        'service': 'kodi' if ksvc is not None else 'plex',
    }
    if ksvc is not None:
        out['kodi_username'] = ksvc.get('kodi_username') or ''
        out['kodi_password_set'] = bool(ksvc.get('kodi_password'))
    return out


def view_room(room: Dict[str, Any], default_id: str, clients: List[Dict[str, Any]]) -> Dict[str, Any]:
    devs = [d for d in room.get('devices') or [] if isinstance(d, dict)]
    player_views = [_view_player(d, room, clients) for d in devs]
    player = player_views[0] if player_views else None
    return {'id': room['id'], 'name': room.get('name') or '', 'icon': room_icon(room), 'default': room['id'] == default_id,
            'online': any(pl['online'] for pl in player_views), 'harmony_hub': room.get('harmonyHubIp') or '',
            'harmony_volume_device': room.get('harmonyVolumeDevice') or '', 'player': player, 'players': player_views}


PUBLIC_ROOM_KEYS = ('id', 'name', 'default', 'online')


def public_view(full: Dict[str, Any]) -> Dict[str, Any]:
    """v231 (Reviewer): what a signed-in non-owner sees: each room's id, name, default and online only;
    no player, host, port, MAC, Harmony hub or any other device detail."""
    return {'rooms': [{k: r[k] for k in PUBLIC_ROOM_KEYS} for r in full.get('rooms', [])],
            'default_room_id': full.get('default_room_id')}


def view() -> Dict[str, Any]:
    rooms = _rooms()
    clients = _clients() if rooms else []
    d = default_room_id(rooms)
    return {'rooms': [view_room(r, d, clients) for r in rooms], 'default_room_id': d}


def players() -> List[Dict[str, Any]]:
    """Plex players online now (PMS /clients). v272: never list configured Offline hosts — that seeded
    orphan ATV rows (e.g. 192.168.1.108) into Add device before Pair succeeded.
    v292: accept machine_id (LIVE get_active_clients) or machineIdentifier."""
    out, seen = [], set()
    for c in _clients():
        mid = _client_machine_id(c)
        if not mid or mid in seen:
            continue
        seen.add(mid)
        out.append({'machine_id': mid, 'name': str(c.get('name') or c.get('title') or 'Player'),
                    'product': str(c.get('product') or ''), 'platform': str(c.get('platform') or ''),
                    'host': str(c.get('address') or ''), 'online': True})
    return out


# ---------------------------------------------------------------- validation

class Invalid(Exception):
    def __init__(self, errors: Dict[str, str]):
        super().__init__('invalid')
        self.errors = errors


def _name(v: Any, rooms: List[Dict[str, Any]], own: str = '') -> str:
    if not isinstance(v, str) or not v.strip() or len(v.strip()) > MAX_NAME:
        raise Invalid({'name': 'Enter a name'})
    v = ' '.join(v.split())
    if any(r['id'] != own and (r.get('name') or '').casefold() == v.casefold() for r in rooms):
        raise Invalid({'name': 'A room has this name'})
    return v


def _host(v: Any) -> str:
    if v in (None, ''):
        return ''
    if not isinstance(v, str):
        raise Invalid({'host': 'Enter an IP address'})
    v = v.strip()
    try:
        ipaddress.ip_address(v)
        return v
    except ValueError:
        if _HOST_RE.match(v):
            return v
    raise Invalid({'host': 'Enter an IP address'})


def _port(v: Any) -> Optional[int]:
    if v in (None, ''):
        return None
    if isinstance(v, bool) or not isinstance(v, (int, str)) or not str(v).isdigit() or not 1 <= int(v) <= 65535:
        raise Invalid({'port': 'Enter a port'})
    return int(v)


def _mac(v: Any) -> str:
    if v in (None, ''):
        return ''
    if not isinstance(v, str) or not _MAC_RE.match(v.strip()):
        raise Invalid({'mac': 'Enter a MAC address'})
    return v.strip().upper().replace('-', ':')


def _text(v: Any, key: str, n: int = 80) -> str:
    if v in (None, ''):
        return ''
    if not isinstance(v, str) or len(v) > n:
        raise Invalid({key: 'Invalid'})
    return v.strip()


def _player(v: Any) -> Dict[str, Any]:
    if not isinstance(v, dict):
        raise Invalid({'player': 'Pick a player'})
    out = {'name': _text(v.get('name'), 'player', MAX_NAME * 2), 'machineId': _text(v.get('machine_id'), 'player'),
           'product': _text(v.get('product'), 'player'), 'platform': _text(v.get('platform'), 'player', 40),
           'host': _host(v.get('host'))}
    if not out['machineId'] and not out['host']:
        raise Invalid({'player': 'Pick a player'})
    if not out['name']:
        out['name'] = out['host'] or 'Player'
    if not out['platform']:
        prod = out['product'].lower()
        name_low = out['name'].lower()
        if 'roku' in prod or 'roku' in name_low:
            out['platform'] = 'roku'
        else:
            out['platform'] = 'android_tv' if 'android' in prod or 'shield' in name_low else 'network' if out['product'] else 'android_tv'
    elif out['platform'].lower() == 'android':
        out['platform'] = 'android_tv'
    elif out['platform'].lower() == 'roku':
        out['platform'] = 'roku'
    return out


def _wake_in(v: Any) -> str:
    if v not in WAKES:
        raise Invalid({'wake': 'Invalid'})
    return v


# ---------------------------------------------------------------- writes

def create(body: Any) -> Dict[str, Any]:
    """v272: create an empty room only. Players are added through Pair (POST .../connect)."""
    if not isinstance(body, dict):
        raise Invalid({'_': 'Invalid'})
    if body.get('player') not in (None, ''):
        raise Invalid({'player': 'Pair the player to add it'})
    s = _cfg['settings']
    name = _name(body.get('name'), _rooms())
    room = s.add_room({'name': name, 'icon': DEFAULT_ICON, 'useHarmonyHub': False, 'harmonyHubIp': '', 'harmonyVolumeDevice': '',
                       'devices': []})
    return room


def update(room_id: str, body: Any) -> Optional[Dict[str, Any]]:  # noqa: C901
    if not isinstance(body, dict) or not body:
        raise Invalid({'_': 'Invalid'})
    allowed = {'name', 'player', 'player_name', 'wake', 'host', 'port', 'mac', 'harmony_hub', 'harmony_activity',
               'harmony_volume_device', 'harmony_nav_device', 'ha_power_entity', 'default', 'icon'}
    if set(body) - allowed:
        raise Invalid({'_': 'Invalid'})
    s = _cfg['settings']
    rooms = _rooms()
    room = next((r for r in rooms if r['id'] == room_id), None)
    if room is None:
        return None
    patch: Dict[str, Any] = {}
    if 'name' in body:
        patch['name'] = _name(body['name'], rooms, room_id)
    if 'icon' in body:
        if body['icon'] not in ROOM_ICONS:
            raise Invalid({'icon': 'Invalid'})
        patch['icon'] = body['icon']
    devs = [d for d in room.get('devices') or [] if isinstance(d, dict)]
    if not devs and any(k in body for k in ('host', 'port', 'mac', 'wake', 'harmony_activity', 'harmony_nav_device', 'ha_power_entity', 'player', 'player_name')):
        raise Invalid({'player': 'Pair the player to add it'})
    dev = dict(devs[0]) if devs else {'id': uuid.uuid4().hex[:8], 'services': [{'id': uuid.uuid4().hex[:8], 'type': 'plex'}]}
    dchanged = False
    if 'player' in body:
        # v272: Add/Change player goes through Pair (POST .../connect) so Offline orphans are never saved.
        raise Invalid({'player': 'Pair the player to add it'})
    if 'player_name' in body:
        pn = _text(body['player_name'], 'player_name', MAX_NAME)
        if not pn:
            raise Invalid({'player_name': 'Enter a label'})
        dev['name'] = pn; dchanged = True
    if 'host' in body:
        dev['host'] = _host(body['host']); dchanged = True
    if 'port' in body:
        pnum = _port(body['port'])
        dev['connectPort'] = pnum; dchanged = True
        ksvc = _kodi_svc(dev)
        if ksvc is not None and pnum is not None:
            ksvc['kodi_port'] = pnum
    if 'mac' in body:
        dev['macAddress'] = _mac(body['mac']); dchanged = True
    if 'harmony_activity' in body:
        dev['harmonyActivity'] = _text(body['harmony_activity'], 'harmony_activity'); dchanged = True
    if 'harmony_nav_device' in body:
        # primary device (Settings RoomAccordion); remote falls back to room
        dev['harmonyNavigationDevice'] = _text(body['harmony_nav_device'], 'harmony_nav_device'); dchanged = True
    if 'ha_power_entity' in body:
        # v299: HA power entity for wake=homeassistant (stored as haPowerEntity for power path)
        dev['haPowerEntity'] = _text(body['ha_power_entity'], 'ha_power_entity', 120); dchanged = True
    if 'harmony_volume_device' in body:
        patch['harmonyVolumeDevice'] = _text(body['harmony_volume_device'], 'harmony_volume_device')
    if 'harmony_hub' in body:
        patch['harmonyHubIp'] = _host(body['harmony_hub'])
        # v285: saving a Hub IP enables direct Harmony for remote keys (wake may already).
        if patch['harmonyHubIp'] and 'wake' not in body:
            patch['useHarmonyHub'] = True
        elif not patch['harmonyHubIp'] and 'wake' not in body:
            patch['useHarmonyHub'] = False
    if 'wake' in body:
        w = _wake_in(body['wake'])
        dev['powerMethod'] = _POWER[w]
        patch['useHarmonyHub'] = w == 'harmony'
        if w == 'adb' and not dev.get('connectPort'):
            dev['connectPort'] = 5555
        elif w == 'roku' and not dev.get('connectPort'):
            dev['connectPort'] = ROKU_PORT
        dchanged = True
    if 'default' in body and not isinstance(body['default'], bool):
        raise Invalid({'default': 'Invalid'})
    if dchanged:
        dev.setdefault('services', [])
        if _kodi_svc(dev) is None and not any(isinstance(x, dict) and x.get('type') == 'plex' for x in dev['services']):
            dev['services'] = [*dev['services'], {'id': uuid.uuid4().hex[:8], 'type': 'plex'}]
        patch['devices'] = [dev, *devs[1:]]
    stored = next((r for r in (s.get('devices.rooms') or []) if isinstance(r, dict) and r.get('id') == room_id), None)
    if stored is not None and not isinstance(stored.get('devices'), list):
        patch.setdefault('devices', room['devices'])            # a legacy flat room is written back nested
        for k in ('ip', 'adb_port', 'type', 'plex_client_port'):
            patch[k] = None
    if patch:
        s.update_room(room_id, patch)
        with s.edit() as saved:                         # drop the legacy flat keys once the room is nested
            for r in saved.get('devices', {}).get('rooms', []):
                if isinstance(r, dict) and r.get('id') == room_id:
                    for k in ('ip', 'adb_port', 'type', 'plex_client_port'):
                        if k in r and r[k] is None:
                            del r[k]
    if body.get('default') is True:
        _set_default(room_id)
    elif body.get('default') is False and default_room_id() == room_id:
        others = [r['id'] for r in _rooms() if r['id'] != room_id]
        _set_default(others[0] if others else '')
    return next((r for r in _rooms() if r['id'] == room_id), None)


def _set_default(room_id: str) -> None:
    with _cfg['settings'].edit() as saved:
        saved.setdefault('devices', {})['defaultRoomId'] = room_id


def delete(room_id: str) -> bool:
    return bool(_cfg['settings'].delete_room(room_id))


# ---------------------------------------------------------------- routes

def _reader():
    if not _cfg['get_current_user']():
        return jsonify({'error': 'Sign in first', 'sign_in': True}), 401
    return None


def _writer():
    _, err = _cfg['signed_in_owner']()
    return err


# SmartHome's Add a TV (its phone app, home network only) sets up one room with the service key. The key can fill a room
# that has no player, and for an hour choose how that TV turns on or remove the room while it is still empty. It never
# changes, renames or removes a room that was set up any other way.
SETUP_S = 3600
SETUP_FIELDS = frozenset({'wake', 'harmony_hub', 'harmony_activity', 'harmony_volume_device', 'harmony_nav_device', 'ha_power_entity'})


def _service_key() -> bool:
    from app import start_flow
    return start_flow.service_key_request()


def _being_set_up(room: Optional[Dict[str, Any]]) -> bool:
    at = (room or {}).get('setupAt')
    return isinstance(at, (int, float)) and 0 <= time.time() - at < SETUP_S


def _setup_writer(room_id: str, ok: Callable[[Dict[str, Any]], bool]):
    """None for the signed-in owner, or for the service key when ok(room); else the error response."""
    err = _writer()
    if err is None or not _service_key():
        return err
    room = next((r for r in _rooms() if r['id'] == room_id), None)
    if room is None:
        return jsonify({'error': 'Room not found'}), 404
    return None if ok(room) else (jsonify({'error': 'Owner only'}), 403)


@bp.route('/api/rooms', methods=['GET'])
def rooms_get():
    err = _reader()
    if err:
        return err
    _, not_owner = _cfg['signed_in_owner']()
    return jsonify(public_view(view()) if not_owner else view())


@bp.route('/api/rooms/players', methods=['GET'])
def rooms_players():
    return _writer() or jsonify({'players': players()})


def _json() -> Any:
    body = request.get_json(silent=True, force=True) if request.get_data(cache=True).strip() else {}
    return body


@bp.route('/api/rooms', methods=['POST'])
def rooms_post():
    err = _writer()
    companion = err is not None and _service_key()
    if err and not companion:
        return err
    try:
        room = create(_json())
        if companion:
            _cfg['settings'].update_room(room['id'], {'setupAt': time.time()})
    except Invalid as e:
        return jsonify({'errors': e.errors}), 400
    return jsonify(view()), 201


@bp.route('/api/rooms/<room_id>', methods=['PUT'])
def rooms_put(room_id):
    body = _json()
    err = _setup_writer(room_id, lambda r: _being_set_up(r) and isinstance(body, dict) and not set(body) - SETUP_FIELDS)
    if err:
        return err
    try:
        room = update(room_id, body)
    except Invalid as e:
        return jsonify({'errors': e.errors}), 400
    if room is None:
        return jsonify({'error': 'Room not found'}), 404
    return jsonify(view())


@bp.route('/api/rooms/<room_id>/stop', methods=['POST'])
def rooms_stop(room_id):
    """v225: Change moved playback to another room and it started there; stop the first room's player.
    Who may play may stop (the play route's Plex-approved check). Stops playback only; never the library."""
    user = _cfg['get_current_user']()
    if not user:
        return jsonify({'error': 'Sign in first', 'sign_in': True}), 401
    if not _cfg['can_play'](user):
        return jsonify({'error': 'Not allowed'}), 403
    room = next((r for r in _rooms() if r['id'] == room_id), None)
    dev = next((d for d in (room or {}).get('devices') or [] if isinstance(d, dict)), None)
    if room is None or dev is None:
        return jsonify({'error': 'Room not found'}), 404
    try:
        ok = bool(_cfg['stop_fn'](dev))
    except Exception:  # noqa: BLE001 - Plex or the player unreachable: nothing to stop from here
        logger.warning('Rooms: stop in %s failed', room_id)
        ok = False
    return jsonify({'stopped': ok})


@bp.route('/api/rooms/<room_id>', methods=['DELETE'])
def rooms_delete(room_id):
    err = _setup_writer(room_id, lambda r: _being_set_up(r) and not r.get('devices'))
    if err:
        return err
    if not delete(room_id):
        return jsonify({'error': 'Room not found'}), 404
    return jsonify(view())


PAIR_WAIT_S = 30.0
ADB_PLATFORMS = frozenset({'android_tv', 'shield', 'chromecast_gtv', 'android'})


def _needs_adb(platform: str, host: str) -> bool:
    """Android TV / Shield with a host: Pair (ADB Allow) is required before persist."""
    return bool(host) and (platform or '').lower() in ADB_PLATFORMS


def _is_roku(platform: str) -> bool:
    return (platform or '').lower() == 'roku'


def _is_kodi_req(body: Dict[str, Any], p: Dict[str, Any], existing: Optional[Dict[str, Any]]) -> bool:
    svc = str(body.get('service') or (body.get('player') or {}).get('service') if isinstance(body.get('player'), dict) else body.get('service') or '').strip().lower()
    if svc == 'kodi':
        return True
    if (p.get('platform') or '').lower() == 'kodi':
        return True
    if existing is not None and not body.get('player') and not body.get('host') and _kodi_svc(existing) is not None:
        return True
    return False


def _kodi_probe(host: str, port: int, username: str = '', password: str = '') -> Dict[str, Any]:
    from app.kodi_service import probe_kodi
    fn = _cfg.get('kodi_probe_fn') or probe_kodi
    return fn(host, int(port), username, password)


def _build_kodi_device(name: str, host: str, port: int, username: str = '', password: str = '',
                       harmony_activity: str = '', mac: str = '', existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    prev = dict(existing) if existing else {}
    prev_ksvc = _kodi_svc(prev) if existing else None
    svc_id = (prev_ksvc or {}).get('id') or uuid.uuid4().hex[:8]
    return {
        'id': prev.get('id') or uuid.uuid4().hex[:8],
        'name': name,
        'platform': 'network',
        'host': host,
        'connectPort': int(port),
        'paired': True,
        'powerMethod': prev.get('powerMethod') if prev.get('powerMethod') not in (None, '', 'adb', 'roku') else 'none',
        'macAddress': mac if mac else (prev.get('macAddress') or ''),
        'harmonyActivity': harmony_activity if harmony_activity else (prev.get('harmonyActivity') or ''),
        'services': [{
            'id': svc_id,
            'type': 'kodi',
            'kodi_host': '',
            'kodi_port': int(port),
            'kodi_username': username,
            'kodi_password': password,
        }],
    }


def _connect_kodi(room: Dict[str, Any], room_id: str, p: Dict[str, Any], host: str, port: int,
                  body: Dict[str, Any], existing: Optional[Dict[str, Any]], incoming: Optional[Dict[str, Any]]):
    """Verify Kodi JSON-RPC before persisting as the room's primary device."""
    if not host:
        return _pair_response(False, 'failed', 'unreachable', 'Enter an IP address'), 400
    prev_ksvc = _kodi_svc(existing) if existing else None
    username = _text(body.get('kodi_username'), 'kodi_username', 80) if 'kodi_username' in body else (prev_ksvc.get('kodi_username', '') if prev_ksvc else '')
    password = _text(body.get('kodi_password'), 'kodi_password', 120) if 'kodi_password' in body else (prev_ksvc.get('kodi_password', '') if prev_ksvc else '')
    pr = _kodi_probe(host, int(port), username, password)
    if not pr.get('ok'):
        logger.info('Rooms: kodi connect %s -> failed hint=%s', room_id, pr.get('hint'))
        return _pair_response(False, pr.get('state', 'failed'), pr.get('hint', 'kodi_unreachable'), pr.get('detail', ''))
    label = (p.get('name') or '').strip() or host
    devs = [d for d in room.get('devices') or [] if isinstance(d, dict)]
    dev = _build_kodi_device(label, host, int(port), username=username, password=password,
                             existing=existing if incoming is None else None)
    patch: Dict[str, Any] = {'devices': [dev, *devs[1:]]}
    if incoming is not None:
        patch['useHarmonyHub'] = False
    _cfg['settings'].update_room(room_id, patch)
    logger.info('Rooms: kodi connect %s -> connected (%s)', room_id, label)
    return _pair_response(True, 'connected', 'connected', extra={'connectPort': int(port), 'deviceName': label})


def _pair_response(ok: bool, state: str, hint: str, detail: str = '', stage: str = '', extra: Optional[Dict[str, Any]] = None):
    """Always a JSON body (live :5002 logged connect as 200 with 0 bytes once — keep Content-Type JSON)."""
    body = {'ok': bool(ok), 'state': state or 'failed', 'hint': hint or 'unknown'}
    if extra:
        body.update(extra)
    if detail:
        body['detail'] = detail
    if stage:
        body['stage'] = stage
    return jsonify(body)


# Hints that name the install, not the TV; passed through unchanged on either stage.
_INSTALL_HINTS = frozenset({'adb_missing', 'adb_disabled'})


def _pairing_input(body: Dict[str, Any]) -> Tuple[Optional[int], str, bool]:
    """(pair_port, code, given) from the body. The code may be grouped ("482 913"). given is False when neither
    field was sent (legacy connect-only path); a half-filled or malformed pair returns pair_port None."""
    raw_code, raw_port = body.get('pair_code'), body.get('pair_port')
    if raw_code in (None, '') and raw_port in (None, ''):
        return None, '', False
    code = re.sub(r'[\s-]', '', str(raw_code or ''))
    try:
        pport = int(str(raw_port).strip()) if not isinstance(raw_port, bool) else 0
    except (TypeError, ValueError):
        pport = 0
    if not (1 <= pport <= 65535) or not re.fullmatch(r'\d{6}', code):
        return None, code, True
    return pport, code, True


def _persist_paired_device(room: Dict[str, Any], room_id: str, p: Dict[str, Any], port: int,
                           pair_port: Optional[int] = None, mac: str = '',
                           keep_power: bool = False) -> Dict[str, Any]:
    """Write the room's first device after Pair/Connect succeeded. Replaces device[0]; keeps extras."""
    devs = [d for d in room.get('devices') or [] if isinstance(d, dict)]
    base = dict(devs[0]) if devs else {'id': uuid.uuid4().hex[:8],
                                       'services': [{'id': uuid.uuid4().hex[:8], 'type': 'plex'}]}
    base.update(p)
    base['connectPort'] = port
    base['paired'] = True
    plat = base.get('platform') or ''
    if _is_roku(plat):
        base['connectPort'] = port or ROKU_PORT
        if not keep_power or base.get('powerMethod') in (None, '', 'adb'):
            base['powerMethod'] = 'roku'
        if mac and not base.get('macAddress'):
            base['macAddress'] = mac
    elif _needs_adb(plat, base.get('host') or ''):
        base['powerMethod'] = base.get('powerMethod') if (keep_power and base.get('powerMethod')) else 'adb'
        base['connectPort'] = port or 5555
    else:
        base['powerMethod'] = base.get('powerMethod') or 'none'
    if pair_port:
        base['pairPort'] = pair_port
    base.setdefault('macAddress', '')
    base.setdefault('harmonyActivity', '')
    base.setdefault('services', [])
    if not any(isinstance(x, dict) and x.get('type') == 'plex' for x in base['services']):
        base['services'] = [*base['services'], {'id': uuid.uuid4().hex[:8], 'type': 'plex'}]
    patch = {'devices': [base, *devs[1:]]}
    if not keep_power:
        patch['useHarmonyHub'] = False
    _cfg['settings'].update_room(room_id, patch)
    return base


def _connect_roku(room: Dict[str, Any], room_id: str, p: Dict[str, Any], host: str, port: int,
                  incoming: Optional[Dict[str, Any]]):
    """Probe Roku ECP before persisting so offline orphans are never saved."""
    if not host:
        return _pair_response(False, 'failed', 'unreachable', 'Enter an IP address'), 400
    from app import roku_service
    pr = (_cfg.get('roku_probe_fn') or roku_service.probe_device)(host, int(port))
    if not pr.get('ok'):
        logger.info('Rooms: roku connect %s -> failed hint=%s', room_id, pr.get('hint'))
        return _pair_response(False, pr.get('state', 'failed'), pr.get('hint', 'roku_unreachable'),
                              pr.get('detail', ''))
    info = pr.get('info') or {}
    discovered_name = (info.get('name') or '').strip()
    if discovered_name and (not p.get('name') or p.get('name') in (host, 'Player')):
        p['name'] = discovered_name
    mac = (info.get('mac') or '').strip()
    saved_dev = _persist_paired_device(room, room_id, p, int(port), mac=mac, keep_power=(incoming is None))
    logger.info('Rooms: roku connect %s -> connected (%s)', room_id, saved_dev.get('name'))
    return _pair_response(True, 'connected', 'connected',
                          extra={'connectPort': int(port), 'deviceName': saved_dev.get('name') or host})


FIXED_ADB_PORT = 5555


def _resolve_connect_port(body: Dict[str, Any], p: Dict[str, Any], existing: Optional[Dict[str, Any]],
                          is_kodi: bool, is_roku: bool) -> Optional[int]:
    same_platform = existing is not None and (
        (is_kodi and _kodi_svc(existing) is not None)
        or (not is_kodi and (existing.get('platform') or '').lower() == (p.get('platform') or '').lower())
    )
    default_port = KODI_PORT if is_kodi else (ROKU_PORT if is_roku else FIXED_ADB_PORT)
    try:
        port = int(body.get('port') or ((existing or {}).get('connectPort') if same_platform else None) or default_port)
    except (TypeError, ValueError):
        port = default_port
    return port if 1 <= port <= 65535 else None


@bp.route('/api/rooms/<room_id>/connect', methods=['POST'])
def rooms_connect(room_id):
    """v272 Pair (signed-in owner). Optional player body = Add device: Pair first, persist only on
    success. Re-pair uses the stored host. Prod ADB: `adb connect` → Allow on TV (wait PAIR_WAIT_S);
    Google TV sends pair_port + pair_code first. Key pair in LUMA_ADB_HOME, 0600; code never logged."""
    err = _setup_writer(room_id, lambda r: not r.get('devices'))
    if err:
        return err
    resp = _connect(room_id)
    if _writer() is not None:       # the service key: the room it just filled can still get its power choice
        room = next((r for r in _rooms() if r['id'] == room_id), None)
        if room and room.get('devices'):
            _cfg['settings'].update_room(room_id, {'setupAt': time.time()})
    return resp


def _connect(room_id):
    from app import adb_utils
    rooms = _rooms()
    room = next((r for r in rooms if r['id'] == room_id), None)
    if room is None:
        return jsonify({'error': 'Room not found'}), 404
    body = _json()
    body = body if isinstance(body, dict) else {}
    existing = next((d for d in (room.get('devices') or []) if isinstance(d, dict)), None)
    incoming = None
    if body.get('player') is not None or body.get('host') or body.get('machine_id'):
        raw = body.get('player') if isinstance(body.get('player'), dict) else {
            'host': body.get('host'), 'machine_id': body.get('machine_id'), 'name': body.get('name'),
            'product': body.get('product'), 'platform': body.get('platform')}
        try:
            incoming = _player(raw)
        except Invalid as e:
            return jsonify({'errors': e.errors, 'ok': False, 'state': 'failed', 'hint': 'unreachable'}), 400
    if incoming is None and existing is None:
        return _pair_response(False, 'failed', 'unreachable', 'Add a player IP or pick a Plex player'), 400

    p = incoming or {
        'name': existing.get('name') or '', 'machineId': existing.get('machineId') or '',
        'product': existing.get('product') or '', 'platform': existing.get('platform') or 'android_tv',
        'host': existing.get('host') or ''}
    host = (p.get('host') or '').strip()
    is_kodi = _is_kodi_req(body, p, existing)
    is_roku = not is_kodi and _is_roku(p.get('platform') or '')
    port = _resolve_connect_port(body, p, existing, is_kodi, is_roku)
    if port is None:
        return _pair_response(False, 'failed', 'wrong_port', 'Enter a port'), 400

    if is_kodi:
        try:
            return _connect_kodi(room, room_id, p, host, port, body, existing, incoming)
        except Invalid as e:
            return jsonify({'errors': e.errors, 'ok': False, 'state': 'failed', 'hint': 'unreachable'}), 400

    if is_roku:
        return _connect_roku(room, room_id, p, host, port, incoming)

    # Non-ADB players (Apple TV, etc.): persist on Add without ADB.
    if not _needs_adb(p.get('platform') or '', host):
        if not (p.get('machineId') or host):
            return _pair_response(False, 'failed', 'unreachable'), 400
        _persist_paired_device(room, room_id, p, port)
        logger.info('Rooms: pair %s -> connected (no ADB)', room_id)
        return _pair_response(True, 'connected', 'connected')

    if not adb_utils.adb_target(host, port, {host.lower()}):
        return _pair_response(False, 'failed', 'unreachable', 'Enter an IP address'), 400

    # adb_disabled is enforced inside wait_for_authorization (real path). Tests inject wait_fn.

    pport, code, pairing = _pairing_input(body)
    if pairing:
        if pport is None:
            return _pair_response(False, 'failed', 'pair_failed', 'Enter the pairing port and 6-digit code', 'pair'), 400
        pr = (_cfg.get('pair_fn') or adb_utils.adb_pair)(host, pport, code)
        if not pr.get('ok'):
            hint = pr.get('hint') if pr.get('hint') in _INSTALL_HINTS else 'pair_failed'
            logger.info('Rooms: pair %s -> adb pair failed hint=%s', room_id, pr.get('hint'))
            return _pair_response(False, 'failed', hint, pr.get('detail', ''), 'pair')

    res = (_cfg.get('wait_fn') or adb_utils.wait_for_authorization)(host, int(port), timeout=PAIR_WAIT_S)
    if pairing and not res.get('ok'):
        # Paired, but `adb connect ip:connectPort` did not reach an authorized device.
        hint = res.get('hint') if res.get('hint') in _INSTALL_HINTS | {'unauthorized'} else 'connect_failed'
        state = 'unauthorized' if hint == 'unauthorized' else 'failed'
        logger.info('Rooms: pair %s -> connect failed hint=%s', room_id, res.get('hint'))
        return _pair_response(False, state, hint, res.get('detail', ''), 'connect')
    extra = None
    if res.get('ok'):
        # Wireless debugging ports are random and change on reboot: once connected, move the TV to 5555 and keep that.
        if int(port) != FIXED_ADB_PORT:
            sw = (_cfg.get('switch_fn') or adb_utils.switch_to_fixed_port)(host, int(port)) or {}
        else:
            sw = {}
        if sw:
            extra = {'switchedTo5555': bool(sw.get('switched')), 'connectPort': int(sw.get('port') or port)}
            if not sw.get('switched'):
                extra['switchReason'] = sw.get('reason') or 'unknown'
                extra['portLost'] = not sw.get('ok')
            if sw.get('switched'):
                port = FIXED_ADB_PORT
            elif not sw.get('ok'):
                logger.info('Rooms: pair %s -> port %s lost after a failed switch (%s)', room_id, port, sw.get('reason'))
            logger.info('Rooms: pair %s -> switch to %s %s', room_id, FIXED_ADB_PORT, 'done' if sw.get('switched') else f"failed ({sw.get('reason')})")
        _persist_paired_device(room, room_id, p, int(port), pair_port=pport)
    else:
        # v272: never persist / keep an Offline orphan from a failed Add. Re-pair of an existing
        # device leaves it unpaired (paired flag cleared only when we had written success before).
        if incoming is not None and existing is None:
            pass  # room stays empty
        elif incoming is not None and existing is not None:
            # Failed Change: do not swap in the new host
            pass
    logger.info('Rooms: pair %s -> %s hint=%s', room_id, res.get('state'), res.get('hint'))
    return _pair_response(bool(res.get('ok')), res.get('state', 'failed'), res.get('hint', 'unknown'),
                          res.get('detail', ''), extra=extra)


# ---------------------------------------------------------------- extra players (Kodi / multi-player rooms)

def _parse_kodi_player_input(body: Any) -> Dict[str, Any]:
    if not isinstance(body, dict):
        raise Invalid({'_': 'Invalid'})
    name = _text(body.get('name'), 'name', MAX_NAME)
    if not name:
        raise Invalid({'name': 'Enter a label'})
    host = _host(body.get('host'))
    if not host:
        raise Invalid({'host': 'Enter an IP address'})
    port = _port(body.get('port')) if body.get('port') not in (None, '') else KODI_PORT
    if port is None:
        raise Invalid({'port': 'Enter a port'})
    username = _text(body.get('kodi_username'), 'kodi_username', 80)
    password = _text(body.get('kodi_password'), 'kodi_password', 120)
    harmony_activity = _text(body.get('harmony_activity'), 'harmony_activity', 80)
    mac = _mac(body.get('mac'))
    return {
        'name': name, 'host': host, 'port': port,
        'kodi_username': username, 'kodi_password': password,
        'harmony_activity': harmony_activity, 'mac': mac,
    }


@bp.route('/api/rooms/<room_id>/players', methods=['POST'])
def rooms_players_add(room_id):
    """Add an additional labeled Kodi player to a room after verifying JSON-RPC connectivity."""
    err = _writer()
    if err:
        return err
    room = next((r for r in _rooms() if r['id'] == room_id), None)
    if room is None:
        return jsonify({'error': 'Room not found'}), 404
    try:
        parsed = _parse_kodi_player_input(_json())
    except Invalid as e:
        return jsonify({'errors': e.errors, 'ok': False, 'state': 'failed', 'hint': 'unreachable'}), 400
    pr = _kodi_probe(parsed['host'], parsed['port'], parsed['kodi_username'], parsed['kodi_password'])
    if not pr.get('ok'):
        logger.info('Rooms: add kodi player in %s -> failed hint=%s', room_id, pr.get('hint'))
        return _pair_response(False, pr.get('state', 'failed'), pr.get('hint', 'kodi_unreachable'), pr.get('detail', ''))
    devs = [d for d in room.get('devices') or [] if isinstance(d, dict)]
    dev = _build_kodi_device(
        parsed['name'], parsed['host'], parsed['port'],
        username=parsed['kodi_username'], password=parsed['kodi_password'],
        harmony_activity=parsed['harmony_activity'], mac=parsed['mac'],
    )
    _cfg['settings'].update_room(room_id, {'devices': [*devs, dev]})
    logger.info('Rooms: added kodi player %s (%s) to %s', dev['id'], parsed['name'], room_id)
    return jsonify({'ok': True, 'state': 'connected', 'hint': 'connected', 'player_id': dev['id'], **view()}), 201


def _update_room_player(room: Dict[str, Any], room_id: str, player_id: str, body: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(body, dict) or not body:
        raise Invalid({'_': 'Invalid'})
    allowed = {'name', 'host', 'port', 'kodi_username', 'kodi_password', 'clear_kodi_password', 'harmony_activity', 'mac'}
    if set(body) - allowed:
        raise Invalid({'_': 'Invalid'})
    devs = [copy.deepcopy(d) for d in room.get('devices') or [] if isinstance(d, dict)]
    idx = next((i for i, d in enumerate(devs) if d.get('id') == player_id), None)
    if idx is None:
        return None
    dev = devs[idx]
    ksvc = _kodi_svc(dev)
    if 'name' in body:
        nm = _text(body['name'], 'name', MAX_NAME)
        if not nm:
            raise Invalid({'name': 'Enter a label'})
        dev['name'] = nm
    if 'host' in body:
        h = _host(body['host'])
        if not h:
            raise Invalid({'host': 'Enter an IP address'})
        dev['host'] = h
    if 'port' in body:
        pnum = _port(body['port'])
        if pnum is None:
            raise Invalid({'port': 'Enter a port'})
        dev['connectPort'] = pnum
        if ksvc is not None:
            ksvc['kodi_port'] = pnum
    if 'harmony_activity' in body:
        dev['harmonyActivity'] = _text(body['harmony_activity'], 'harmony_activity', 80)
    if 'mac' in body:
        dev['macAddress'] = _mac(body['mac'])
    if ksvc is not None:
        if 'kodi_username' in body:
            ksvc['kodi_username'] = _text(body['kodi_username'], 'kodi_username', 80)
        if body.get('clear_kodi_password') is True:
            ksvc['kodi_password'] = ''
        elif 'kodi_password' in body and body['kodi_password'] not in (None, ''):
            ksvc['kodi_password'] = _text(body['kodi_password'], 'kodi_password', 120)
    devs[idx] = dev
    _cfg['settings'].update_room(room_id, {'devices': devs})
    return dev


@bp.route('/api/rooms/<room_id>/players/<player_id>', methods=['PUT'])
def rooms_player_put(room_id, player_id):
    err = _writer()
    if err:
        return err
    room = next((r for r in _rooms() if r['id'] == room_id), None)
    if room is None:
        return jsonify({'error': 'Room not found'}), 404
    try:
        updated = _update_room_player(room, room_id, player_id, _json())
    except Invalid as e:
        return jsonify({'errors': e.errors}), 400
    if updated is None:
        return jsonify({'error': 'Player not found'}), 404
    return jsonify(view())


@bp.route('/api/rooms/<room_id>/players/<player_id>', methods=['DELETE'])
def rooms_player_delete(room_id, player_id):
    err = _writer()
    if err:
        return err
    room = next((r for r in _rooms() if r['id'] == room_id), None)
    if room is None:
        return jsonify({'error': 'Room not found'}), 404
    devs = [d for d in room.get('devices') or [] if isinstance(d, dict)]
    kept = [d for d in devs if d.get('id') != player_id]
    if len(kept) == len(devs):
        return jsonify({'error': 'Player not found'}), 404
    _cfg['settings'].update_room(room_id, {'devices': kept})
    return jsonify(view())


@bp.route('/api/rooms/<room_id>/players/<player_id>/connect', methods=['POST'])
def rooms_player_connect(room_id, player_id):
    err = _writer()
    if err:
        return err
    room = next((r for r in _rooms() if r['id'] == room_id), None)
    if room is None:
        return jsonify({'error': 'Room not found'}), 404
    dev = next((d for d in room.get('devices') or [] if isinstance(d, dict) and d.get('id') == player_id), None)
    if dev is None:
        return jsonify({'error': 'Player not found'}), 404
    ksvc = _kodi_svc(dev)
    if ksvc is None:
        return _pair_response(False, 'failed', 'unknown', 'Only Kodi players use this endpoint'), 400
    host = (ksvc.get('kodi_host') or dev.get('host') or '').strip()
    try:
        port = int(ksvc.get('kodi_port') or dev.get('connectPort') or KODI_PORT)
    except (TypeError, ValueError):
        port = KODI_PORT
    pr = _kodi_probe(host, port, ksvc.get('kodi_username') or '', ksvc.get('kodi_password') or '')
    return _pair_response(bool(pr.get('ok')), pr.get('state', 'failed'), pr.get('hint', 'kodi_unreachable'),
                          pr.get('detail', ''))


