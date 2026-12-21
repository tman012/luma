"""Roku TV support via External Control Protocol (ECP, HTTP :8060) and Plex Companion (:8324).

Handles device verification/probing, online checks, wake/power, remote keypresses,
Now Playing activity, and Plex playback without ADB.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import time
from typing import Any, Dict, Optional
from urllib.parse import quote, urlparse

import requests

from app import safe_xml

logger = logging.getLogger(__name__)

ROKU_ECP_PORT = 8060
PLEX_CHANNEL_ID = '13535'
PLEX_ROKU_PORT = 8324

_HOST_RE = re.compile(
    r'^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    r'(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$'
)
_MAC_RE = re.compile(r'^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$')

# Maps Luma remote commands to Roku ECP keypress names.
KEYPRESS_MAP: Dict[str, str] = {
    'power': 'Power',
    'power_on': 'PowerOn',
    'power_off': 'PowerOff',
    'home': 'Home',
    'back': 'Back',
    'up': 'Up',
    'down': 'Down',
    'left': 'Left',
    'right': 'Right',
    'select': 'Select',
    'play': 'Play',
    'pause': 'Play',
    'play_pause': 'Play',
    'stop': 'Back',
    'vol_up': 'VolumeUp',
    'vol_down': 'VolumeDown',
    'mute': 'VolumeMute',
    'channel_up': 'ChannelUp',
    'channel_down': 'ChannelDown',
}

_DIRECT_ECP_KEYS = frozenset({'PowerOn', 'PowerOff', 'Power'})
_SKIP_APPS = frozenset({'', 'roku'})


def _valid_base_url(host: str, port: int = ROKU_ECP_PORT) -> Optional[str]:
    """Return validated ``http://host:port`` URL, or None if invalid."""
    if not isinstance(host, str):
        return None
    h = host.strip()
    if not h or '%' in h or isinstance(port, bool):
        return None
    try:
        p = int(port)
    except (TypeError, ValueError):
        return None
    if not 1 <= p <= 65535:
        return None
    try:
        ip = ipaddress.ip_address(h)
        h_out = f'[{ip.compressed}]' if ip.version == 6 else ip.compressed
    except ValueError:
        if not _HOST_RE.match(h):
            return None
        h_out = h
    return f'http://{h_out}:{p}'


def _xml_text(root, tag: str) -> str:
    el = root.find(tag)
    if el is None or el.text is None:
        return ''
    return el.text.strip()


def _normalize_mac(raw: str) -> str:
    s = (raw or '').strip()
    if not s or not _MAC_RE.match(s):
        return ''
    return s.upper().replace('-', ':')


def _parse_ms(raw: str) -> int:
    """Parse Roku media-player duration/position like '145000 ms' -> 145000."""
    m = re.search(r'(\d+)', raw or '')
    return int(m.group(1)) if m else 0


def probe_device(host: str, port: int = ROKU_ECP_PORT, timeout: float = 4.0) -> Dict[str, Any]:
    """Verify a Roku device via ``GET /query/device-info``.

    Returns ``{"ok", "state", "hint", "detail", "info"}``.
    """
    base = _valid_base_url(host, port)
    if not base:
        return {'ok': False, 'state': 'failed', 'hint': 'unreachable', 'detail': 'Enter an IP address', 'info': None}

    url = f'{base}/query/device-info'
    try:
        resp = requests.get(url, timeout=timeout, allow_redirects=False)
    except requests.exceptions.Timeout:
        return {'ok': False, 'state': 'failed', 'hint': 'timeout',
                'detail': f'Roku TV timed out on port {port}', 'info': None}
    except requests.exceptions.RequestException:
        return {'ok': False, 'state': 'failed', 'hint': 'roku_unreachable',
                'detail': f"Couldn't reach Roku TV at {host}:{port}", 'info': None}

    if resp.status_code == 403:
        return {'ok': False, 'state': 'failed', 'hint': 'roku_disabled',
                'detail': "Control by mobile apps is disabled on this Roku TV", 'info': None}
    if resp.status_code != 200:
        return {'ok': False, 'state': 'failed', 'hint': 'not_roku',
                'detail': f'Unexpected HTTP {resp.status_code} from {host}:{port}', 'info': None}

    try:
        root = safe_xml.fromstring(resp.content)
    except Exception:
        return {'ok': False, 'state': 'failed', 'hint': 'not_roku',
                'detail': 'Device did not return Roku device-info XML', 'info': None}

    if root.tag != 'device-info':
        return {'ok': False, 'state': 'failed', 'hint': 'not_roku',
                'detail': 'Device did not identify as a Roku', 'info': None}

    name = (
        _xml_text(root, 'user-device-name')
        or _xml_text(root, 'friendly-device-name')
        or _xml_text(root, 'friendly-model-name')
        or _xml_text(root, 'model-name')
        or host
    )
    net_type = _xml_text(root, 'network-type').lower()
    eth_mac = _normalize_mac(_xml_text(root, 'ethernet-mac'))
    wifi_mac = _normalize_mac(_xml_text(root, 'wifi-mac'))
    mac = (eth_mac or wifi_mac) if net_type == 'ethernet' else (wifi_mac or eth_mac)
    info = {
        'name': name,
        'model': _xml_text(root, 'friendly-model-name') or _xml_text(root, 'model-name'),
        'serial': _xml_text(root, 'serial-number'),
        'power_mode': _xml_text(root, 'power-mode'),
        'is_tv': _xml_text(root, 'is-tv').lower() == 'true',
        'mac': mac,
    }
    return {'ok': True, 'state': 'connected', 'hint': 'connected', 'detail': '', 'info': info}


def is_online(host: str, port: int = ROKU_ECP_PORT, timeout: float = 2.0) -> Optional[bool]:
    """True when the Roku answers ECP device-info, False when unreachable/blocked, None if invalid host."""
    if not _valid_base_url(host, port):
        return None
    res = probe_device(host, port=port, timeout=timeout)
    return bool(res.get('ok'))


def get_power_mode(host: str, port: int = ROKU_ECP_PORT, timeout: float = 2.0) -> str:
    """Return Roku ``power-mode`` (e.g. ``'PowerOn'``, ``'DisplayOff'``) or ``''``."""
    res = probe_device(host, port=port, timeout=timeout)
    if not res.get('ok') or not res.get('info'):
        return ''
    return str(res['info'].get('power_mode') or '')


def send_keypress(host: str, key_name: str, port: int = ROKU_ECP_PORT, timeout: float = 4.0) -> Dict[str, Any]:
    """Send a remote key command via ``POST /keypress/<Key>``."""
    base = _valid_base_url(host, port)
    if not base:
        return {'ok': False, 'detail': 'Invalid Roku host or port'}
    ecp_key = key_name if key_name in _DIRECT_ECP_KEYS else KEYPRESS_MAP.get(key_name)
    if not ecp_key:
        return {'ok': False, 'detail': f'Unknown command: {key_name}'}

    url = f'{base}/keypress/{ecp_key}'
    try:
        resp = requests.post(url, timeout=timeout, allow_redirects=False)
    except requests.exceptions.Timeout:
        return {'ok': False, 'detail': f'Roku timed out ({ecp_key})'}
    except requests.exceptions.RequestException as e:
        return {'ok': False, 'detail': f'Roku unreachable: {e}'}

    if resp.status_code == 403:
        return {'ok': False, 'detail': "Roku blocked remote control — set 'Control by mobile apps' to Permissive or Enabled"}
    if 200 <= resp.status_code < 300:
        return {'ok': True, 'detail': f'Roku {ecp_key}'}
    return {'ok': False, 'detail': f'Roku returned HTTP {resp.status_code}'}


def launch_app(host: str, app_id: str = PLEX_CHANNEL_ID, port: int = ROKU_ECP_PORT, timeout: float = 5.0) -> Dict[str, Any]:
    """Launch a Roku channel by numeric app ID via ``POST /launch/<app_id>``."""
    base = _valid_base_url(host, port)
    if not base:
        return {'ok': False, 'detail': 'Invalid Roku host or port'}
    aid = str(app_id or '').strip()
    if not aid.isdigit():
        return {'ok': False, 'detail': 'Invalid Roku app ID'}
    url = f'{base}/launch/{aid}'
    try:
        resp = requests.post(url, timeout=timeout, allow_redirects=False)
    except requests.exceptions.RequestException as e:
        return {'ok': False, 'detail': f'Roku launch failed: {e}'}
    if resp.status_code == 403:
        return {'ok': False, 'detail': "Roku blocked app launch — set 'Control by mobile apps' to Permissive or Enabled"}
    if 200 <= resp.status_code < 300:
        return {'ok': True, 'detail': f'Launched app {aid}'}
    return {'ok': False, 'detail': f'Roku launch returned HTTP {resp.status_code}'}


def get_active_app(host: str, port: int = ROKU_ECP_PORT, timeout: float = 2.5) -> Optional[Dict[str, str]]:
    """Return ``{"id": str, "name": str}`` for the foreground Roku app, or None."""
    base = _valid_base_url(host, port)
    if not base:
        return None
    try:
        resp = requests.get(f'{base}/query/active-app', timeout=timeout, allow_redirects=False)
        if resp.status_code != 200:
            return None
        root = safe_xml.fromstring(resp.content)
        app_el = root.find('app')
        if app_el is None:
            return None
        return {'id': (app_el.get('id') or '').strip(), 'name': (app_el.text or '').strip()}
    except Exception:
        return None


def wake_device(host: str, port: int = ROKU_ECP_PORT, mac: str = '', timeout: int = 10,
                sleep=None) -> Dict[str, Any]:
    """Wake a Roku TV using optional WoL and ECP ``PowerOn``."""
    _sleep = sleep or time.sleep
    steps: list[str] = []

    if mac:
        from app.wol import is_valid_mac, send_wol
        if is_valid_mac(mac):
            try:
                res = send_wol(mac)
                steps.append(f"wol: {res.get('detail', 'sent')}")
                _sleep(0.5)
            except Exception as e:
                logger.warning('WoL failed for Roku %s: %s', mac, e)
                steps.append(f'wol: failed — {e}')

    mode = get_power_mode(host, port=port, timeout=2.0)
    steps.append(f"roku_power_mode: {mode or 'unreachable'}")
    if mode == 'PowerOn':
        return {'ok': True, 'detail': 'Roku already awake', 'steps': steps}

    kp = send_keypress(host, 'PowerOn', port=port, timeout=4.0)
    steps.append(f"roku_power_on: {kp.get('detail', 'failed')}")
    if not kp.get('ok'):
        return {'ok': False, 'detail': kp.get('detail', 'Roku wake failed'), 'steps': steps}

    deadline = time.monotonic() + max(1, int(timeout))
    while time.monotonic() < deadline:
        _sleep(1)
        mode = get_power_mode(host, port=port, timeout=2.0)
        if mode == 'PowerOn':
            steps.append('roku_poll: PowerOn')
            return {'ok': True, 'detail': 'Roku awake', 'steps': steps}

    steps.append(f'roku_poll: not PowerOn after {timeout}s (last={mode or "unknown"})')
    return {'ok': True, 'detail': 'Roku PowerOn sent', 'steps': steps}


def query_activity(device: Dict[str, Any], timeout: float = 2.5) -> Optional[Dict[str, Any]]:
    """Query a Roku device for non-Plex Now Playing activity via ECP."""
    host = (device.get('host') or '').strip()
    try:
        port = int(device.get('connectPort') or ROKU_ECP_PORT)
    except (TypeError, ValueError):
        port = ROKU_ECP_PORT
    base = _valid_base_url(host, port)
    if not base:
        return None

    app_info = get_active_app(host, port=port, timeout=timeout)
    if not app_info:
        return None
    app_name = app_info.get('name') or ''
    app_id = app_info.get('id') or ''
    if not app_id or app_name.lower() in _SKIP_APPS:
        return None

    try:
        resp = requests.get(f'{base}/query/media-player', timeout=timeout, allow_redirects=False)
        if resp.status_code != 200:
            return None
        root = safe_xml.fromstring(resp.content)
    except Exception:
        return None

    raw_state = (root.get('state') or '').strip().lower()
    if raw_state in ('play', 'buffer', 'open'):
        state = 'playing'
    elif raw_state == 'pause':
        state = 'paused'
    else:
        return None

    position = _parse_ms(_xml_text(root, 'position'))
    duration = _parse_ms(_xml_text(root, 'duration'))
    if duration > 0 and duration < position:
        duration = 0
    progress_pct = round((position / duration) * 100) if duration > 0 else 0

    return {
        'appName': app_name,
        'title': app_name,
        'subtitle': None,
        'state': state,
        'position': position,
        'duration': duration,
        'progressPercent': progress_pct,
        'thumb': None,
        'art': None,
        'deviceId': device.get('id', ''),
    }


def _plex_companion_play_url(device_ip: str, plex_url: str, machine_id: str, rating_key: Any,
                             offset_ms: int, play_queue_id: Any = None,
                             client_port: int = PLEX_ROKU_PORT) -> str:
    parsed = urlparse(plex_url) if plex_url else None
    server_protocol = parsed.scheme if parsed else 'http'
    server_address = parsed.hostname if parsed else ''
    server_port = parsed.port or (443 if server_protocol == 'https' else 32400) if parsed else 32400

    key = quote(f'/library/metadata/{rating_key}')
    url = (
        f'http://{device_ip}:{int(client_port)}/player/playback/playMedia'
        f'?key={key}'
        f'&offset={0 if play_queue_id else int(offset_ms or 0)}'
        f'&machineIdentifier={machine_id}'
        f'&address={server_address}'
        f'&port={server_port}'
        f'&protocol={server_protocol}'
        f'&type=video'
        f'&commandID=1'
    )
    if play_queue_id:
        container = quote(f'/playQueues/{play_queue_id}?own=1&window=200', safe='')
        url += f'&containerKey={container}'
    return url


def play_plex_media(
    *,
    device_ip: str,
    ecp_port: int,
    plex_url: str,
    plex_token: str,
    server_machine_id: str,
    rating_key: Any,
    offset_ms: int,
    room_name: str,
    play_queue_id: Any = None,
    source_rating_key: Any = None,
    client_port: int = PLEX_ROKU_PORT,
    sleep=None,
) -> tuple[Dict[str, Any], int]:
    """Launch Plex on Roku via ECP and start playback through Plex Companion (:8324)."""
    _sleep = sleep or time.sleep
    report_rk = source_rating_key or rating_key

    active = get_active_app(device_ip, port=ecp_port, timeout=3.0)
    already_in_plex = bool(active and active.get('id') == PLEX_CHANNEL_ID)
    if not already_in_plex:
        launched = launch_app(device_ip, PLEX_CHANNEL_ID, port=ecp_port, timeout=5.0)
        logger.info('Roku Plex launch on %s:%s -> ok=%s (%s)', device_ip, ecp_port, launched.get('ok'), launched.get('detail'))
        if not launched.get('ok'):
            return ({
                'success': False,
                'message': launched.get('detail') or f"Couldn't launch Plex on Roku in {room_name}",
                'rating_key': report_rk,
                'method': 'roku_ecp',
            }, 409)
        _sleep(4)

    url = _plex_companion_play_url(
        device_ip, plex_url, server_machine_id, rating_key, offset_ms,
        play_queue_id=play_queue_id, client_port=client_port,
    )
    headers = {
        'X-Plex-Token': plex_token,
        'X-Plex-Client-Identifier': 'luma-roku-controller',
        'X-Plex-Device-Name': 'Luma',
    }

    attempts = 5 if not already_in_plex else 3
    last_err = ''
    for attempt in range(attempts):
        try:
            resp = requests.get(url, headers=headers, timeout=5, allow_redirects=False)
            logger.info('Roku Plex playMedia attempt %d -> status=%s', attempt + 1, resp.status_code)
            if resp.status_code == 200:
                return ({
                    'success': True,
                    'message': f'Plex {"shuffle" if play_queue_id else "playback"} started in {room_name}',
                    'rating_key': report_rk,
                    'play_queue_id': play_queue_id,
                    'resume_offset': 0 if play_queue_id else int(offset_ms or 0),
                    'method': 'roku_plex_companion',
                }, 200)
            last_err = f'HTTP {resp.status_code}'
        except requests.exceptions.RequestException as e:
            last_err = str(e)
            logger.debug('Roku Plex playMedia attempt %d failed: %s', attempt + 1, e)
        if attempt < attempts - 1:
            _sleep(2)

    logger.warning('Roku Plex playMedia failed on %s after %d attempts (%s)', device_ip, attempts, last_err)
    return ({
        'success': False,
        'message': (
            f"Couldn't start Plex in {room_name} — make sure the Plex app is installed "
            f"and Remote Control is enabled in Plex settings on the Roku TV"
        ),
        'rating_key': report_rk,
        'method': 'roku_plex_companion',
    }, 409)
