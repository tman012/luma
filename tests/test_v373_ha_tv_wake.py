"""v373: ADB-path wake can power a TV through a per-room HA Android TV
Remote, and stale offline ADB transports are disconnected then reconnected.
No hub, TV or Home Assistant is touched."""
import sys
import types

import pytest

from app import device_wake as dw
from app import ha_service


LIVING = {"name": "Living Room", "useHarmonyHub": False}
LIVING_DEV = {"host": "192.0.2.9", "connectPort": 5555, "platform": "android_tv",
              "powerMethod": "adb"}
HARMONY_ROOM = {"name": "Family Room", "useHarmonyHub": True, "harmonyHubIp": "192.0.2.19"}
HARMONY_DEV = {"host": "192.0.2.126", "connectPort": 5555, "platform": "android_tv",
               "harmonyActivity": "SHIELD TV", "powerMethod": "adb"}


def _devices_stdout(entries):
    lines = ["List of devices attached"]
    for serial, state in entries:
        lines.append(f"{serial}\t{state}")
    return "\n".join(lines) + "\n"


@pytest.fixture
def rig(monkeypatch):
    calls = {"adb": [], "fire": [], "states": []}
    devices = {}  # serial -> state
    display = []
    fire_ok = {"ok": True}

    def fake_state(host, port, timeout=None):
        calls["states"].append(1)
        return display.pop(0) if display else "Awake"

    def fake_run_adb(args, timeout=None, input_text=None):
        calls["adb"].append(list(args))
        joined = " ".join(str(a) for a in args)
        target = "192.0.2.9:5555"
        if len(args) >= 3 and args[1] == "connect":
            target = args[2]
            # If we just disconnected, come online as device.
            devices[target] = "device"
            return {"ok": True, "stdout": f"connected to {target}\n", "stderr": "", "returncode": 0}
        if len(args) >= 3 and args[1] == "disconnect":
            target = args[2]
            devices.pop(target, None)
            return {"ok": True, "stdout": f"disconnected {target}\n", "stderr": "", "returncode": 0}
        if args[:2] == ["adb", "devices"]:
            return {"ok": True, "stdout": _devices_stdout(devices.items()), "stderr": "", "returncode": 0}
        return {"ok": True, "stdout": "ok\n", "stderr": "", "returncode": 0}

    def fake_fire(url, token, entity_id):
        calls["fire"].append(entity_id)
        return {"ok": fire_ok["ok"], "detail": f"Fired {entity_id}"}

    monkeypatch.setattr(dw, "get_wake_state", fake_state)
    monkeypatch.setattr(dw, "run_adb", fake_run_adb)
    monkeypatch.setattr(dw.time, "sleep", lambda s: None)
    monkeypatch.setattr(dw, "send_wol", lambda mac: {"detail": "sent"})
    monkeypatch.setattr(dw, "_ha_creds", lambda: ("http://ha.example", "token"))
    monkeypatch.setattr("app.ha_service.fire_entity", fake_fire)
    # Also patch the symbol used if already imported in the function path
    import app.ha_service as hs
    monkeypatch.setattr(hs, "fire_entity", fake_fire)

    hs_mod = types.ModuleType("app.harmony_service")
    hs_mod.get_current_activity = lambda ip: "SHIELD TV"
    hs_mod.start_activity = lambda ip, act: True
    monkeypatch.setitem(sys.modules, "app.harmony_service", hs_mod)

    return calls, devices, display, fire_ok


def test_offline_adb_disconnects_then_reconnects_without_ha_when_awake(rig):
    calls, devices, display, _ = rig
    devices["192.0.2.9:5555"] = "offline"
    display[:] = ["Awake"]
    r = dw.ensure_device_ready(dict(LIVING_DEV), dict(LIVING))
    assert r["ok"] is True
    assert r["detail"] == "Device already awake"
    assert calls["fire"] == []
    assert any(a[1] == "disconnect" for a in calls["adb"])
    assert any(a[1] == "connect" for a in calls["adb"])
    assert any("adb_disconnect: was offline" in s for s in r["steps"])


def test_ha_turn_on_when_tv_off_and_adb_offline(rig, monkeypatch):
    calls, devices, display, _ = rig
    devices["192.0.2.9:5555"] = "offline"
    display[:] = ["unknown"] + ["unknown"] * 3 + ["Awake"]
    monkeypatch.setattr(dw, "_resolve_ha_tv_entity", lambda device, room: "remote.living_room_tv")
    r = dw.ensure_device_ready(dict(LIVING_DEV), dict(LIVING))
    assert calls["fire"] == ["remote.living_room_tv"]
    assert r["ok"] is True
    assert r["detail"] == "Device awake (HA power)"
    assert any("adb_disconnect: was offline" in s for s in r["steps"])
    assert any(s.startswith("ha_power: Fired remote.living_room_tv") for s in r["steps"])


def test_configured_ha_power_entity_is_used(rig, monkeypatch):
    calls, devices, display, _ = rig
    display[:] = ["unknown", "Awake"]
    monkeypatch.setattr(dw, "_resolve_ha_tv_entity", lambda device, room: device.get("haPowerEntity", ""))
    dev = dict(LIVING_DEV, haPowerEntity="media_player.living_room_tv_3")
    r = dw.ensure_device_ready(dev, dict(LIVING))
    assert calls["fire"] == ["media_player.living_room_tv_3"]
    assert r["ok"] is True



def test_homeassistant_power_method_fires_configured_scene(rig, monkeypatch):
    """Living Room Rooms picker: powerMethod=homeassistant + scene.living_room_tv_power."""
    calls, devices, display, _ = rig
    devices["192.0.2.9:5555"] = "offline"
    display[:] = ["unknown"] + ["unknown"] * 3 + ["Awake"]
    dev = dict(LIVING_DEV, powerMethod="homeassistant",
               haPowerEntity="scene.living_room_tv_power")
    r = dw.ensure_device_ready(dev, dict(LIVING))
    assert calls["fire"] == ["scene.living_room_tv_power"]
    assert r["ok"] is True
    assert r["detail"] == "Device awake (HA power)"
    assert any("ha_power: Fired scene.living_room_tv_power" in s for s in r["steps"])
    assert any(a[1] == "disconnect" for a in calls["adb"])
    assert any(a[1] == "connect" for a in calls["adb"])


def test_homeassistant_power_method_skips_scene_when_already_awake(rig):
    calls, devices, display, _ = rig
    devices["192.0.2.9:5555"] = "device"
    display[:] = ["Awake"]
    dev = dict(LIVING_DEV, powerMethod="homeassistant",
               haPowerEntity="scene.living_room_tv_power")
    r = dw.ensure_device_ready(dev, dict(LIVING))
    assert calls["fire"] == []
    assert r["detail"] == "Device already awake"

def test_no_ha_when_already_awake(rig, monkeypatch):
    calls, devices, display, _ = rig
    devices["192.0.2.9:5555"] = "device"
    display[:] = ["Awake"]
    monkeypatch.setattr(dw, "_resolve_ha_tv_entity", lambda device, room: "remote.living_room_tv")
    r = dw.ensure_device_ready(dict(LIVING_DEV), dict(LIVING))
    assert calls["fire"] == []
    assert r["detail"] == "Device already awake"


def test_harmony_room_does_not_fire_ha(rig, monkeypatch):
    calls, devices, display, _ = rig
    devices["192.0.2.126:5555"] = "offline"
    display[:] = ["unknown", "Awake"]
    monkeypatch.setattr(dw, "_resolve_ha_tv_entity", lambda device, room: "remote.family_room_shield")
    r = dw.ensure_device_ready(dict(HARMONY_DEV), dict(HARMONY_ROOM))
    assert calls["fire"] == []
    assert r["ok"] is True
    # Harmony was already on the right activity in the fixture, so it
    # continues to ADB wake rather than calling start_activity.


def test_dreaming_does_not_power_cycle_via_ha(rig, monkeypatch):
    calls, devices, display, _ = rig
    devices["192.0.2.9:5555"] = "device"
    display[:] = ["Dreaming", "Awake"]
    monkeypatch.setattr(dw, "_resolve_ha_tv_entity", lambda device, room: "remote.living_room_tv")
    r = dw.ensure_device_ready(dict(LIVING_DEV), dict(LIVING))
    assert calls["fire"] == []
    assert r["ok"] is True


# --- entity resolver (pure, no HTTP) ---

STATES = [
    {"entity_id": "remote.living_room_tv", "state": "off",
     "attributes": {"friendly_name": "Living Room TV", "supported_features": 4}},
    {"entity_id": "media_player.living_room_tv_3", "state": "off",
     "attributes": {"friendly_name": "Living Room TV", "device_class": "tv",
                    "supported_features": 153529}},
    {"entity_id": "media_player.plex_plezy_living_room_tv", "state": "playing",
     "attributes": {"friendly_name": "Plex (Plezy - Living Room TV)", "supported_features": 131584}},
    {"entity_id": "remote.family_room_shield", "state": "on",
     "attributes": {"friendly_name": "Family Room Shield", "supported_features": 4}},
    {"entity_id": "media_player.family_room_shield", "state": "on",
     "attributes": {"friendly_name": "Family Room Shield", "device_class": "tv",
                    "supported_features": 153529}},
    {"entity_id": "remote.chromecast", "state": "on",
     "attributes": {"friendly_name": "Master Bedroom TV", "supported_features": 4}},
]


def test_resolver_prefers_remote_for_living_room():
    eid = ha_service.resolve_android_tv_power_entity("", "", "Living Room", states=STATES)
    assert eid == "remote.living_room_tv"


def test_resolver_matches_family_room_by_name():
    eid = ha_service.resolve_android_tv_power_entity("", "", "Family Room", states=STATES)
    assert eid == "remote.family_room_shield"


def test_resolver_matches_master_bedroom_friendly_name():
    eid = ha_service.resolve_android_tv_power_entity("", "", "Master Bedroom", states=STATES)
    assert eid == "remote.chromecast"


def test_resolver_uses_explicit_entity():
    eid = ha_service.resolve_android_tv_power_entity(
        "", "", "Living Room", explicit_entity="media_player.living_room_tv_3", states=STATES,
    )
    assert eid == "media_player.living_room_tv_3"


def test_resolver_ignores_plex_clients_and_ambiguous_pairs():
    # Two remotes both named for the same room, different ids, no exact slug.
    states = [
        {"entity_id": "remote.tv_a", "state": "on",
         "attributes": {"friendly_name": "Den TV"}},
        {"entity_id": "remote.tv_b", "state": "on",
         "attributes": {"friendly_name": "Den TV"}},
    ]
    assert ha_service.resolve_android_tv_power_entity("", "", "Den", states=states) is None


def test_resolver_skips_invalid_explicit_entity():
    assert ha_service.resolve_android_tv_power_entity(
        "", "", "Living Room", explicit_entity="not an id", states=STATES,
    ) is None
