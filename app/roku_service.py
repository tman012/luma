"""Roku TV support via External Control Protocol (ECP, HTTP :8060) and Plex Companion (:8324).

Handles device verification/probing, online checks, wake/power, remote keypresses,
Now Playing activity, and Plex playback without ADB.
"""
from __future__ import annotations

import ipaddress
import itertools
import logging
import re
import time
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import requests

from app import safe_xml

logger = logging.getLogger(__name__)

ROKU_ECP_PORT = 8060
PLEX_CHANNEL_ID = '13535'
PLEX_ROKU_PORT = 8324
_COMMAND_ID_SEQ = itertools.count(1)


def _next_command_id() -> int:
    """Return a strictly increasing commandID so Plex for Roku never drops repeat plays as duplicates."""
    return (int(time.time()) % 100_000_000) * 10 + (next(_COMMAND_ID_SEQ) % 1000)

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


def _plex_companion_play_params(
    *,
    plex_url: str,
    server_machine_id: str,
    rating_key: Any,
    offset_ms: int,
    play_queue_id: Any = None,
    is_shuffle: bool = False,
    delegation_token: str = '',
    command_id: int = 1,
) -> Dict[str, str]:
    parsed = urlparse(plex_url) if plex_url else None
    server_protocol = parsed.scheme if parsed else 'http'
    server_address = parsed.hostname if parsed else ''
    server_port = parsed.port or (443 if server_protocol == 'https' else 32400) if parsed else 32400

    params: Dict[str, str] = {
        'providerIdentifier': 'com.plexapp.plugins.library',
        'machineIdentifier': str(server_machine_id),
        'protocol': server_protocol,
        'address': server_address,
        'port': str(server_port),
        'offset': str(0 if is_shuffle else int(offset_ms or 0)),
        'key': f'/library/metadata/{rating_key}',
        'type': 'video',
        'commandID': str(command_id),
    }
    if play_queue_id:
        params['containerKey'] = f'/playQueues/{play_queue_id}?window=100&own=1'
    if delegation_token:
        params['token'] = delegation_token
    return params


def _create_play_queue(plex_url: str, plex_token: str, server_machine_id: str, rating_key: Any) -> str:
    """Create a single-item PlayQueue on PMS (Plex for Roku v9 requires containerKey)."""
    if not plex_url or not plex_token or not server_machine_id:
        return ''
    uri = f'server://{server_machine_id}/com.plexapp.plugins.library/library/metadata/{rating_key}'
    try:
        resp = requests.post(
            f"{plex_url.rstrip('/')}/playQueues",
            params={'uri': uri, 'type': 'video', 'shuffle': '0', 'own': '1', 'includeChapters': '1'},
            headers={'X-Plex-Token': plex_token, 'X-Plex-Client-Identifier': 'luma-roku-controller', 'Accept': 'application/xml'},
            timeout=8,
            allow_redirects=False,
        )
        if resp.status_code in (200, 201):
            root = safe_xml.fromstring(resp.content)
            return (root.get('playQueueID') or '').strip()
    except Exception as e:
        logger.debug('Roku Plex PlayQueue create failed: %s', e)
    return ''


def _fetch_delegation_token(plex_url: str, plex_token: str) -> str:
    """Fetch a transient Plex delegation token (never logged)."""
    if not plex_url or not plex_token:
        return ''
    try:
        resp = requests.get(
            f"{plex_url.rstrip('/')}/security/token",
            params={'type': 'delegation', 'scope': 'all'},
            headers={'X-Plex-Token': plex_token, 'Accept': 'application/xml'},
            timeout=5,
            allow_redirects=False,
        )
        if resp.status_code == 200:
            root = safe_xml.fromstring(resp.content)
            tok = (root.get('token') or '').strip()
            if tok:
                return tok
    except Exception as e:
        logger.debug('Roku Plex delegation token fetch failed: %s', type(e).__name__)
    return plex_token


def _discover_roku_plex_client(device_ip: str, client_port: int, plex_url: str, plex_token: str) -> Optional[Dict[str, Any]]:
    """Probe Roku's local Plex Companion (:8324/resources) or PMS /clients for this IP."""
    try:
        resp = requests.get(f'http://{device_ip}:{int(client_port)}/resources', timeout=2.0, allow_redirects=False)
        if resp.status_code == 200:
            root = safe_xml.fromstring(resp.content)
            player = root.find('.//Player')
            if player is None:
                player = root.find('.//Server')
            mid = (player.get('machineIdentifier') or '').strip() if player is not None else ''
            return {'machine_id': mid, 'port': int(client_port), 'direct': True, 'via_pms': False}
    except Exception:
        pass

    if plex_url and plex_token:
        try:
            resp = requests.get(
                f"{plex_url.rstrip('/')}/clients",
                headers={'X-Plex-Token': plex_token, 'Accept': 'application/xml'},
                timeout=3.0,
                allow_redirects=False,
            )
            if resp.status_code == 200:
                root = safe_xml.fromstring(resp.content)
                for srv in root.findall('.//Server'):
                    addr = (srv.get('address') or srv.get('host') or '').strip()
                    if addr == device_ip:
                        mid = (srv.get('machineIdentifier') or '').strip()
                        try:
                            p = int(srv.get('port') or client_port)
                        except (TypeError, ValueError):
                            p = int(client_port)
                        return {'machine_id': mid, 'port': p, 'direct': False, 'via_pms': True}
        except Exception:
            pass
    return None


def _plex_sessions_for_roku(plex_url: str, plex_token: str, device_ip: str, client_machine_id: str = '') -> list[Dict[str, Any]]:
    """Active Plex sessions on this Roku (matched by IP or client machineIdentifier)."""
    if not plex_url or not plex_token:
        return []
    try:
        resp = requests.get(
            f"{plex_url.rstrip('/')}/status/sessions",
            headers={'X-Plex-Token': plex_token, 'Accept': 'application/xml'},
            timeout=5,
            allow_redirects=False,
        )
        if resp.status_code != 200:
            return []
        root = safe_xml.fromstring(resp.content)
        out = []
        for v in root.findall('.//Video'):
            p = v.find('.//Player')
            if p is None:
                continue
            p_addr = (p.get('address') or '').strip()
            p_mid = (p.get('machineIdentifier') or '').strip()
            if (device_ip and p_addr == device_ip) or (client_machine_id and p_mid == client_machine_id):
                out.append({
                    'sessionKey': v.get('sessionKey') or '',
                    'ratingKey': str(v.get('ratingKey') or ''),
                    'parentRatingKey': str(v.get('parentRatingKey') or ''),
                    'grandparentRatingKey': str(v.get('grandparentRatingKey') or ''),
                    'title': v.get('title') or '',
                    'state': (p.get('state') or '').lower(),
                    'viewOffset': int(v.get('viewOffset') or 0),
                })
        return out
    except Exception as e:
        logger.debug('Roku Plex session poll failed: %s', e)
        return []


def _session_started(before: list[Dict[str, Any]], now: list[Dict[str, Any]], rating_key: Any, source_rating_key: Any = None) -> Optional[Dict[str, Any]]:
    want = {str(x) for x in (rating_key, source_rating_key) if x}
    before_keys = {(s.get('sessionKey'), s.get('ratingKey')) for s in before}
    for s in now:
        if s.get('state') not in ('playing', 'buffering', 'paused'):
            continue
        keys = {s.get('ratingKey'), s.get('parentRatingKey'), s.get('grandparentRatingKey')}
        matched = bool(want & keys)
        is_new = (s.get('sessionKey'), s.get('ratingKey')) not in before_keys
        if matched and (is_new or s.get('state') in ('playing', 'buffering')):
            return s
    return None


def _companion_response_ok(resp) -> tuple[bool, str]:
    """Validate both HTTP status and Plex Companion XML/text response."""
    if resp.status_code != 200:
        return False, f'HTTP {resp.status_code}'
    body = (getattr(resp, 'content', b'') or b'').strip()
    if b'ignoring duplicate' in body.lower():
        return False, 'duplicate playback event ignored by Roku'
    if body.startswith(b'<'):
        try:
            root = safe_xml.fromstring(body)
            code = (root.get('code') or '').strip()
            status = (root.get('status') or '').strip()
            if code and code != '200':
                return False, f'Plex code={code} {status}'.strip()
        except Exception:
            pass
    return True, 'OK'


def _send_and_verify_companion(
    *,
    url: str,
    params: Dict[str, str],
    headers: Dict[str, str],
    plex_url: str,
    plex_token: str,
    device_ip: str,
    client_machine_id: str,
    before: list[Dict[str, Any]],
    rating_key: Any,
    source_rating_key: Any,
    verify_seconds: int,
    sleep,
) -> tuple[Optional[Dict[str, Any]], str]:
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=6, allow_redirects=False)
    except requests.exceptions.RequestException as e:
        return None, str(e)
    ok, detail = _companion_response_ok(resp)
    logger.info('Roku Plex playMedia -> ok=%s (%s)', ok, detail)
    if not ok:
        return None, detail
    for _ in range(max(1, verify_seconds)):
        sleep(1)
        now = _plex_sessions_for_roku(plex_url, plex_token, device_ip, client_machine_id)
        hit = _session_started(before, now, rating_key, source_rating_key)
        if hit:
            return hit, 'verified'
    return None, 'no active Plex session started'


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
    """Launch Plex on Roku via ECP, send a full Plex Companion playMedia (with PlayQueue + token),
    and confirm playback actually started via PMS /status/sessions."""
    _sleep = sleep or time.sleep
    report_rk = source_rating_key or rating_key
    is_shuffle = bool(play_queue_id)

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

    # Wait for Plex for Roku's Companion receiver (:8324 or PMS /clients) to come ready.
    client_info = None
    wait_iters = 2 if already_in_plex else 18
    for i in range(wait_iters):
        client_info = _discover_roku_plex_client(device_ip, client_port, plex_url, plex_token)
        if client_info:
            logger.info('Roku Plex client ready on %s after %ds (via_pms=%s)', device_ip, i, client_info.get('via_pms'))
            break
        if i < wait_iters - 1:
            _sleep(1)

    target_port = int((client_info or {}).get('port') or client_port)
    client_mid = (client_info or {}).get('machine_id') or ''

    pq_id = str(play_queue_id or '').strip()
    if not pq_id:
        pq_id = _create_play_queue(plex_url, plex_token, server_machine_id, rating_key)

    delegation_token = _fetch_delegation_token(plex_url, plex_token)
    before = _plex_sessions_for_roku(plex_url, plex_token, device_ip, client_mid)

    headers = {
        'X-Plex-Token': plex_token,
        'X-Plex-Client-Identifier': 'luma-roku-controller',
        'X-Plex-Device-Name': 'Luma',
    }
    if client_mid:
        headers['X-Plex-Target-Client-Identifier'] = client_mid

    # Attempt 1: direct local Roku Plex Companion (:8324), then Attempt 2: PMS-proxied if client registered with PMS.
    routes = [(f'http://{device_ip}:{target_port}/player/playback/playMedia', 'direct', 14)]
    if plex_url and client_mid:
        routes.append((f"{plex_url.rstrip('/')}/player/playback/playMedia", 'pms_proxy', 8))

    last_err = ''
    for url, mode, verify_s in routes:
        params = _plex_companion_play_params(
            plex_url=plex_url,
            server_machine_id=server_machine_id,
            rating_key=rating_key,
            offset_ms=offset_ms,
            play_queue_id=pq_id,
            is_shuffle=is_shuffle,
            delegation_token=delegation_token,
            command_id=_next_command_id(),
        )
        session, detail = _send_and_verify_companion(
            url=url, params=params, headers=headers,
            plex_url=plex_url, plex_token=plex_token,
            device_ip=device_ip, client_machine_id=client_mid,
            before=before, rating_key=rating_key, source_rating_key=source_rating_key,
            verify_seconds=verify_s, sleep=_sleep,
        )
        if session:
            logger.info('Roku Plex OK (%s) rk=%s pq=%s on %s', mode, rating_key, pq_id, device_ip)
            return ({
                'success': True,
                'message': f'Plex {"shuffle" if is_shuffle else "playback"} started in {room_name}',
                'rating_key': report_rk,
                'play_queue_id': play_queue_id,
                'resume_offset': 0 if is_shuffle else int(offset_ms or 0),
                'method': 'roku_plex_companion',
                'verified': 'session',
            }, 200)
        last_err = f'{mode}: {detail}'
        logger.warning('Roku Plex %s did not start playback on %s (%s)', mode, device_ip, detail)

    logger.error('Roku Plex playback failed in %s (%s): %s', room_name, device_ip, last_err)
    return ({
        'success': False,
        'message': (
            f"Plex opened in {room_name}, but playback didn't start — verify Remote Control is enabled "
            f"in Plex on Roku and add {device_ip} to Plex Server → Network → Allowed without auth"
        ),
        'rating_key': report_rk,
        'method': 'roku_plex_companion',
    }, 409)
