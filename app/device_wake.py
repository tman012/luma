"""
device_wake.py — Device wake orchestration for playback.

Inspects the device/room config and runs the appropriate wake sequence
(WoL, ADB connect, Harmony switch, HA power, display poll) so the
caller can assume the device is ready for playback.

Each step is best-effort: failures are logged but never abort the
sequence, because a partially-awake device is still worth attempting
playback on.
"""

import logging
import time

from app.adb_utils import run_adb, get_wake_state
from app.wol import is_valid_mac, send_wol

logger = logging.getLogger(__name__)

# Platforms that use ADB for wake/display management
_ADB_PLATFORMS = {'android_tv', 'chromecast_gtv', ''}  # '' = legacy/unset

# Display states that mean the panel is already on (screensaver included).
_DISPLAY_ON = {'Awake', 'Dreaming'}


def ensure_device_ready(device: dict, room: dict,
                        timeout: int = 10) -> dict:
    """Orchestrate the full wake sequence for *device* in *room*.

    Returns ``{"ok": bool, "detail": str, "steps": [str, ...]}``.
    """
    steps: list[str] = []
    host = device.get('host', '')
    port = int(device.get('connectPort', 5555) or 5555)
    platform = device.get('platform', '')

    if not host:
        return {"ok": False, "detail": "No device host configured", "steps": steps}

    # ── Roku TVs (ECP over HTTP :8060, never ADB) ──
    if (platform or '').lower() == 'roku':
        roku_port = int(device.get('connectPort') or 8060)
        return _roku_wake_sequence(device, room, host, roku_port, timeout, steps)

    # ── Network-only devices (no ADB, e.g. Kodi / Ugoos box) ──
    if platform == 'network':
        mac = device.get('macAddress', '')
        if mac and is_valid_mac(mac):
            _step_wol(mac, steps)
        if device.get('powerMethod') == 'homeassistant':
            _step_ha_power(device, 'unknown', steps, room=room)
        _step_harmony_switch(room, device, steps)
        return {"ok": True, "detail": "Network device — WoL/Harmony only", "steps": steps}

    # ── Home Assistant power path ──
    # When powerMethod is 'homeassistant', skip the slow ADB connect attempts
    # to a powered-off TV. Fire HA first, then wait for the device to boot.
    if device.get('powerMethod') == 'homeassistant':
        return _ha_wake_sequence(device, room, host, port, platform, timeout, steps)

    # ── Standard ADB-based wake path ──
    return _adb_wake_sequence(device, room, host, port, platform, timeout, steps)


def _roku_wake_sequence(device: dict, room: dict,
                        host: str, port: int,
                        timeout: int, steps: list[str]) -> dict:
    """Wake sequence for Roku TVs (ECP PowerOn, WoL, HA, or Harmony — never ADB)."""
    from app import roku_service

    pm = (device.get('powerMethod') or '').lower()
    if pm == 'none':
        steps.append('roku_wake: power control disabled')
        return {'ok': True, 'detail': 'Roku power control disabled', 'steps': steps}

    if _has_harmony(room, device):
        _, harmony_confirmed = _harmony_switch(room, device, steps)
        return {
            'ok': True,
            'detail': 'Roku awake (Harmony)' if harmony_confirmed else 'Harmony activity started for Roku',
            'steps': steps,
        }

    if pm == 'homeassistant':
        mode = roku_service.get_power_mode(host, port=port, timeout=1.5)
        steps.append(f"roku_power_mode: {mode or 'unreachable'}")
        if mode == 'PowerOn':
            return {'ok': True, 'detail': 'Roku already awake', 'steps': steps}
        ha_fired = _step_ha_power(device, 'unknown', steps, room=room)
        mac = device.get('macAddress', '')
        if mac and is_valid_mac(mac):
            _step_wol(mac, steps)
        if ha_fired:
            deadline = time.monotonic() + max(timeout, 20)
            while time.monotonic() < deadline:
                time.sleep(1)
                if roku_service.get_power_mode(host, port=port, timeout=2.0) == 'PowerOn':
                    steps.append('roku_poll: PowerOn (HA power)')
                    return {'ok': True, 'detail': 'Roku awake (HA power)', 'steps': steps}
            return {'ok': False, 'detail': f'HA fired but Roku not awake after {max(timeout, 20)}s', 'steps': steps}
        steps.append('ha_fallback: falling back to Roku ECP wake')

    res = roku_service.wake_device(host, port=port, mac=device.get('macAddress', ''), timeout=timeout)
    steps.extend(res.get('steps') or [])
    return {'ok': bool(res.get('ok')), 'detail': res.get('detail', ''), 'steps': steps}


def _ha_wake_sequence(device: dict, room: dict,
                      host: str, port: int, platform: str,
                      timeout: int, steps: list[str]) -> dict:
    """Wake sequence optimized for HA-powered devices.

    HA entities typically power the TV on nearly instantly, so the real
    wait is for Android to boot and ADB to come online (~10-15s).
    We minimize overhead by firing HA as early as possible and polling
    with built-in ADB reconnect attempts.
    """
    # 1. Quick ADB probe (1s) — just checking if already on
    _step_adb_connect(host, port, steps, connect_timeout=1)
    state = _step_check_display(host, port, steps)

    if state == 'Awake':
        return {"ok": True, "detail": "Device already awake", "steps": steps}

    # 2. Fire HA entity immediately — this is the fast part
    ha_fired = _step_ha_power(device, state, steps, room=room)

    # 3. WoL — helps ADB come online faster once Android boots
    mac = device.get('macAddress', '')
    if mac and is_valid_mac(mac):
        _step_wol(mac, steps)

    if ha_fired:
        # 4. Poll immediately with ADB reconnect — no boot wait needed,
        #    HA powers the TV on fast, we just wait for Android/ADB.
        #    GTV cold-boot from standby is typically 30-50s. 60s gives us
        #    headroom without blocking the request excessively.
        ha_timeout = max(timeout, 60)
        awake = _step_poll_awake(host, port, ha_timeout, steps, reconnect=True)
        if awake:
            return {"ok": True, "detail": "Device awake (HA power)", "steps": steps}

        return {
            "ok": False,
            "detail": f"HA fired but device not awake after {ha_timeout}s",
            "steps": steps,
        }

    # HA didn't fire (not configured, etc.) — fall back to standard ADB path
    steps.append("ha_fallback: falling back to ADB wake")
    return _adb_wake_sequence(device, room, host, port, platform, timeout, steps)


def _has_harmony(room: dict, device: dict) -> bool:
    return bool(room.get('useHarmonyHub') and device.get('harmonyActivity')
                and room.get('harmonyHubIp'))


def _adb_wake_sequence(device: dict, room: dict,
                       host: str, port: int, platform: str,
                       timeout: int, steps: list[str]) -> dict:
    """Standard ADB-based wake sequence (WoL, Harmony, ADB keyevents).

    v300: when the room uses a Harmony Hub, the Harmony activity is checked
    first, before the "player already awake" shortcut. A Shield can stay awake
    while the TV and receiver are off; Harmony owns that whole chain, so it
    must get the chance to start the activity. After a switch the player's
    screen state is read again, so KEYCODE_POWER (a toggle) is only sent when
    the player is really still off.

    v373: rooms without Harmony can power the TV on through a per-room
    Android TV Remote / TV media_player in Home Assistant when the TV is off
    or ADB is offline or stale. Stale "already connected" / offline ADB
    sessions are disconnected and re-connected before playback.
    """

    # 1. Wake-on-LAN (skip when Harmony handles power — it controls the whole chain)
    has_harmony = _has_harmony(room, device)
    mac = device.get('macAddress', '')
    if mac and is_valid_mac(mac) and not has_harmony:
        _step_wol(mac, steps)

    # 2. Initial ADB connect (refreshes stale offline transports)
    adb_state = _step_adb_connect(host, port, steps)

    # 3. Check display state
    state = _step_check_display(host, port, steps)

    if has_harmony:
        # 4. Harmony first: turns on the TV and receiver even when the player is awake
        switched, harmony_confirmed = _harmony_switch(room, device, steps)
        if harmony_confirmed:
            return {"ok": True, "detail": "Device awake (confirmed by Harmony poll)", "steps": steps}
        if switched:
            # Harmony may have woken (or power-cycled) the player: reconnect and re-read
            adb_state = _step_adb_connect(host, port, steps)
            state = _step_check_display(host, port, steps)
        if state == 'Awake':
            return {"ok": True, "detail": "Device already awake", "steps": steps}
        if not switched:
            adb_state = _step_adb_connect(host, port, steps)
    else:
        if state == 'Awake':
            return {"ok": True, "detail": "Device already awake", "steps": steps}
        # When the TV is off or ADB is offline/stale, power it through HA
        # first (generic per room that has an Android TV Remote or TV
        # media_player). Then force a fresh ADB session and wait.
        needs_ha = state not in _DISPLAY_ON or adb_state == 'offline' or adb_state == ''
        if needs_ha:
            ha_fired = _step_ha_power(device, state, steps, room=room)
            if ha_fired:
                _step_adb_connect(host, port, steps, force_fresh=True)
                ha_timeout = max(timeout, 60)
                awake = _step_poll_awake(host, port, ha_timeout, steps, reconnect=True)
                if awake:
                    return {"ok": True, "detail": "Device awake (HA power)", "steps": steps}
                # Fall through to ADB keyevents; poll already used the HA window.
                state = _step_check_display(host, port, steps)
            else:
                # 5. Reconnect ADB
                adb_state = _step_adb_connect(host, port, steps)
        else:
            adb_state = _step_adb_connect(host, port, steps)

    # 6. ADB wakeup keyevent (POWER only when the fresh state says the player is off)
    _step_adb_wake(host, port, platform, state, steps)

    # 7. Poll until awake
    awake = _step_poll_awake(host, port, timeout, steps, reconnect=True)

    return {
        "ok": awake,
        "detail": "Device awake" if awake else f"Device not confirmed awake after {timeout}s",
        "steps": steps,
    }


# ---------------------------------------------------------------------------
# Private step helpers
# ---------------------------------------------------------------------------

def _step_wol(mac: str, steps: list[str]) -> None:
    try:
        result = send_wol(mac)
        steps.append(f"wol: {result.get('detail', 'sent')}")
        time.sleep(0.5)
    except Exception as e:
        logger.warning("WoL failed for %s: %s", mac, e)
        steps.append(f"wol: failed — {e}")


def _adb_serial_state(host: str, port: int) -> str:
    """Return this target's `adb devices` state, or '' if it is not listed."""
    target = f"{host}:{port}"
    try:
        result = run_adb(["adb", "devices"], timeout=5)
    except Exception:
        return ""
    for line in (result.get("stdout") or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[0] == target:
            return parts[1]
    return ""


def _step_adb_connect(host: str, port: int, steps: list[str],
                      connect_timeout: int = 5, force_fresh: bool = False) -> str:
    """Connect ADB, refreshing stale offline transports.

    ``adb connect`` reports "already connected" for an offline transport and
    leaves it that way. When the target is offline, missing after a stale
    connect, or *force_fresh* is set, we disconnect first and connect again.
    """
    target = f"{host}:{port}"
    state = _adb_serial_state(host, port)
    stale = force_fresh or state == 'offline'

    def _connect():
        result = run_adb(["adb", "connect", target], timeout=connect_timeout)
        detail = (result.get("stdout") or "").strip() or (result.get("stderr") or "").strip() or "OK"
        return result, detail

    try:
        if stale:
            try:
                run_adb(["adb", "disconnect", target], timeout=3)
                steps.append(f"adb_disconnect: was {state or 'missing'}")
            except Exception as e:
                steps.append(f"adb_disconnect: failed — {e}")
            time.sleep(0.2)

        _, detail = _connect()
        steps.append(f"adb_connect: {detail}")
        new_state = _adb_serial_state(host, port)

        already = "already connected" in detail.lower()
        if new_state == "offline" or (already and new_state != "device"):
            try:
                run_adb(["adb", "disconnect", target], timeout=3)
            except Exception:
                pass
            time.sleep(0.2)
            _, detail = _connect()
            new_state = _adb_serial_state(host, port)
            steps.append(f"adb_reconnect: {detail} state={new_state or 'missing'}")
        return new_state
    except Exception as e:
        logger.warning("ADB connect failed for %s:%s: %s", host, port, e)
        steps.append(f"adb_connect: failed — {e}")
        return _adb_serial_state(host, port)


def _step_check_display(host: str, port: int, steps: list[str]) -> str:
    try:
        state = get_wake_state(host, port)
        steps.append(f"display_check: {state}")
        return state
    except Exception as e:
        logger.warning("Display check failed for %s:%s: %s", host, port, e)
        steps.append(f"display_check: failed — {e}")
        return "unknown"


def _step_harmony_switch(room: dict, device: dict,
                         steps: list[str]) -> bool:
    """Switch Harmony activity via direct Hub connection. Returns True if device confirmed awake."""
    return _harmony_switch(room, device, steps)[1]


def _harmony_switch(room: dict, device: dict, steps: list[str]) -> tuple:
    """Start the device's Harmony activity unless the hub already runs it.

    Returns ``(switched, confirmed_awake)``.
    """
    if not (room.get('useHarmonyHub') and device.get('harmonyActivity')):
        return False, False
    hub_ip = room.get('harmonyHubIp', '')
    activity = device.get('harmonyActivity', '')
    if not (hub_ip and activity):
        return False, False

    from app.harmony_service import get_current_activity, start_activity

    try:
        current = get_current_activity(hub_ip)
        steps.append(f"harmony_state: current='{current}', target='{activity}'")

        if current.lower() == activity.lower():
            steps.append("harmony_switch: already correct")
            return False, False

        ok = start_activity(hub_ip, activity)
        if not ok:
            steps.append("harmony_switch: start_activity returned False")
            return False, False

        if current.lower() in ('off', 'unknown', 'poweroff'):
            # Brief poll — if not awake yet, ADB/Roku wake step handles the rest
            steps.append("harmony_switch: power on — polling for wake")
            plat = (device.get('platform') or '').lower()
            is_roku = plat == 'roku'
            is_network = plat == 'network'
            kodi_svc = next(
                (s for s in (device.get('services') or []) if isinstance(s, dict) and s.get('type') == 'kodi'),
                None,
            ) if is_network else None
            for elapsed in range(1, 6):  # max 5s
                time.sleep(1)
                if is_roku:
                    from app.roku_service import get_power_mode
                    awake = get_power_mode(
                        device.get('host', ''),
                        port=int(device.get('connectPort') or 8060),
                        timeout=2.0,
                    ) == 'PowerOn'
                elif is_network:
                    if kodi_svc:
                        from app.kodi_service import KodiService
                        kh = kodi_svc.get('kodi_host') or device.get('host', '')
                        kp = int(kodi_svc.get('kodi_port') or device.get('connectPort') or 8080)
                        awake = KodiService(kh, kp, kodi_svc.get('kodi_username', ''),
                                            kodi_svc.get('kodi_password', ''), timeout=2).ping() if kh else False
                    else:
                        awake = False
                else:
                    awake = get_wake_state(
                        device.get('host', ''),
                        int(device.get('connectPort', 5555) or 5555),
                    ) == 'Awake'
                if awake:
                    steps.append(f"harmony_switch: device awake after {elapsed}s")
                    return True, True  # confirmed awake — caller can skip remaining steps
            steps.append("harmony_switch: not confirmed awake after 5s, continuing")
        else:
            steps.append(f"harmony_switch: '{current}' → '{activity}' — waiting 3s")
            time.sleep(3)
        return True, False
    except Exception as e:
        logger.warning("Harmony switch failed: %s", e)
        steps.append(f"harmony_switch: failed — {e}")
    return False, False


def _ha_creds():
    """Return (url, token) from Settings, or ('', ''). Never logs the token."""
    try:
        from app.settings_manager import SettingsManager
        _settings = SettingsManager()
        return (
            (_settings.get('homeassistant.url', '') or '').strip(),
            (_settings.get('homeassistant.access_token', '') or '').strip(),
        )
    except Exception as e:
        logger.warning("HA settings unavailable: %s", e)
        return '', ''


def _resolve_ha_tv_entity(device: dict, room: dict) -> str:
    """Configured haPowerEntity, or a unique Android TV Remote for this room."""
    explicit = (device.get('haPowerEntity') or '').strip()
    ha_url, ha_token = _ha_creds()
    try:
        from app.ha_service import resolve_android_tv_power_entity
        found = resolve_android_tv_power_entity(
            ha_url,
            ha_token,
            room_name=(room or {}).get('name') or '',
            explicit_entity=explicit,
        )
        return (found or '').strip()
    except Exception as e:
        logger.warning("HA TV entity resolve failed: %s", e)
        return explicit


def _step_ha_power(device: dict, display_state: str,
                   steps: list[str], room: dict | None = None) -> bool:
    """Fire the HA power entity when display is not confirmed awake.

    Fires when *display_state* is ``Asleep``, ``Doze``, or ``unknown``
    (TV fully off means ADB can't query state at all → ``unknown``).
    Skips only when ``Awake`` — but the caller already returns early
    for ``Awake``, so this is just a safety guard.

    The entity comes from ``device.haPowerEntity`` or a unique Android
    TV Remote / TV media_player resolved for the room name.

    Returns True if the entity was fired, False if skipped.
    """
    entity_id = _resolve_ha_tv_entity(device, room or {})
    if not entity_id:
        steps.append("ha_power: skipped — no entity configured")
        return False

    if display_state == 'Awake':
        steps.append("ha_power: skipped — display already Awake")
        return False

    ha_url, ha_token = _ha_creds()
    if not ha_url or not ha_token:
        steps.append("ha_power: skipped — HA not configured in settings")
        return False

    from app.ha_service import fire_entity
    result = fire_entity(ha_url, ha_token, entity_id)
    steps.append(f"ha_power: {result.get('detail', 'unknown')} ({entity_id})")
    return result.get('ok', False)


def _step_adb_wake(host: str, port: int, platform: str,
                   display_state: str, steps: list[str]) -> None:
    """Send wake keyevent(s) via ADB.

    KEYCODE_WAKEUP (224) is safe (non-toggle, no-op when already awake)
    but Chromecast/GTV devices often ignore it.

    KEYCODE_POWER (26) is a toggle — it works on GTV but would turn an
    awake device *off*.  We only send it when the display state is
    confirmed asleep/dozing, so there's no risk of toggling off.
    """
    target = f"{host}:{port}"

    # KEYCODE_POWER (26) — only when we're sure the display is off
    confirmed_off = display_state in ('Asleep', 'Doze')
    if confirmed_off:
        try:
            result = run_adb(["adb", "-s", target, "shell",
                              "input", "keyevent", "26"], timeout=5)
            steps.append(f"adb_wake_power: {'OK' if result['ok'] else result['stderr'].strip()}")
        except Exception as e:
            logger.warning("ADB POWER failed for %s:%s: %s", host, port, e)
            steps.append(f"adb_wake_power: failed — {e}")

    # KEYCODE_WAKEUP (224) — always safe to send
    try:
        result = run_adb(["adb", "-s", target, "shell",
                          "input", "keyevent", "KEYCODE_WAKEUP"], timeout=5)
        steps.append(f"adb_wake_wakeup: {'OK' if result['ok'] else result['stderr'].strip()}")
    except Exception as e:
        logger.warning("ADB WAKEUP failed for %s:%s: %s", host, port, e)
        steps.append(f"adb_wake_wakeup: failed — {e}")


def _step_poll_awake(host: str, port: int, timeout: int,
                     steps: list[str], reconnect: bool = False) -> bool:
    """Poll dumpsys power until the display is Awake or we hit *timeout* seconds.

    When *reconnect* is True we also try to re-establish the ADB connection
    periodically — the device may have booted into a fresh ADB listener.

    get_wake_state is called with a short per-probe timeout (2s) so an
    offline device doesn't burn the entire window on one stuck probe.
    """
    start = time.monotonic()
    iteration = 0
    while time.monotonic() - start < timeout:
        iteration += 1
        # Retry ADB connect every other iteration (~every 2s) once reconnect is on
        if reconnect and iteration % 2 == 0:
            try:
                stale = _adb_serial_state(host, port) != 'device'
                _step_adb_connect(host, port, steps, connect_timeout=2, force_fresh=stale)
            except Exception:
                pass
        state = get_wake_state(host, port, timeout=2)
        if state == 'Awake':
            elapsed = int(time.monotonic() - start)
            steps.append(f"poll_awake: Awake after {elapsed}s ({iteration} probes)")
            return True
        time.sleep(1)
    steps.append(f"poll_awake: not awake after {timeout}s ({iteration} probes)")
    return False
