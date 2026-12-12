"""Live TV voice query parsing and /api/bot/watch-channel (dry_run only)."""
from unittest.mock import patch

from flask import Flask, g

from app import minimal

from app.bot_api import register_bot_routes
from app.bot_watch_channel import (
    display_label,
    network_key,
    normalize_spoken,
    resolve_networks,
)


CHANNELS = [
    {"id": "tbs1", "num": 515, "name": "US: TBS (D)", "group": "USA Premium", "guide": True},
    {"id": "tbs2", "num": 2838, "name": "US: TBS EAST FHD", "group": "US Entertainment", "guide": True},
    {"id": "ktbs", "num": 1075, "name": "US abc 3 (KTBS) Shreveport (A)", "group": "United States", "guide": False},
    {"id": "espn1", "num": 1, "name": "US: ESPN", "group": "US Sports", "guide": True},
    {"id": "espnfhd", "num": 53, "name": "US: ESPN FHD", "group": "US Sports", "guide": True},
    {"id": "espn2", "num": 4, "name": "US: ESPN2", "group": "US Sports", "guide": True},
    {"id": "espn2hd", "num": 74, "name": "US: ESPN 2 HD", "group": "US Sports", "guide": True},
    {"id": "espnu", "num": 28, "name": "US: ESPNU", "group": "US Sports", "guide": True},
    {"id": "espnplus", "num": 9187, "name": "ESPN PLUS 00:", "group": "ESPN Plus", "guide": True},
    {"id": "tnt1", "num": 513, "name": "US: TNT", "group": "USA Premium", "guide": True},
    {"id": "fn1", "num": 2396, "name": "US: FOX News", "group": "US News", "guide": True},
    {"id": "fnfhd", "num": 2470, "name": "US: FOX NEWS FHD", "group": "US News", "guide": True},
    {"id": "cnn1", "num": 2397, "name": "US: CNN", "group": "US News", "guide": True},
    {"id": "cnni", "num": 2432, "name": "US: CNN INTERNATIONAL HD", "group": "US News", "guide": True},
    {"id": "hbo", "num": 2550, "name": "US: HBO", "group": "US Movies", "guide": True},
    {"id": "hboeast", "num": 2594, "name": "US: HBO EAST", "group": "US Movies", "guide": True},
    {"id": "hbo2", "num": 2610, "name": "US: HBO 2", "group": "US Movies", "guide": True},
    {"id": "fs1", "num": 2, "name": "US: Fox Sports 1", "group": "US Sports", "guide": True},
    {"id": "fs1fhd", "num": 52, "name": "US: FOX SPORTS 1 FHD", "group": "US Sports", "guide": True},
    {"id": "fs2", "num": 30, "name": "US: Fox Sports 2", "group": "US Sports", "guide": True},
    {"id": "fsroku", "num": 9812, "name": "(US) (RK) FOX Sports", "group": "US Roku & Free TV", "guide": True},
    {"id": "hgtv", "num": 514, "name": "US: HGTV", "group": "USA Premium", "guide": True},
    {"id": "food", "num": 521, "name": "US: Food Network", "group": "USA Premium", "guide": True},
    {"id": "btn", "num": 27, "name": "US: Big Ten Network", "group": "US Sports", "guide": True},
    {"id": "btn2", "num": 1162, "name": "USA: Big Ten Network 2 HD", "group": "United States", "guide": True},
    {"id": "usa", "num": 516, "name": "US: USA Network (D)", "group": "USA Premium", "guide": True},
    {"id": "foxhd", "num": 2894, "name": "US: FOX HD", "group": "US Entertainment", "guide": True},
    {"id": "wbff", "num": 4738, "name": "US FOX (WBFF) Baltimore (H)", "group": "US Locals & Regional", "guide": True},
    {"id": "wnyw", "num": 4654, "name": "US : FOX (WNYW   New York NY)", "group": "US Locals & Regional", "guide": True},
    {"id": "wmar", "num": 4841, "name": "US abc 2 (WMAR) Baltimore (H)", "group": "US Locals & Regional", "guide": True},
    {"id": "abcbuff", "num": 526, "name": "US: ABC (Buffalo)", "group": "USA Premium", "guide": True},
]


ROOM = {"id": "basement", "name": "Basement", "devices": [{"host": "192.168.1.50"}]}
HUB_ROOMS = [{"id": "basement", "name": "Basement", "lumaId": "basement"}]


def _pick(q):
    mode, nets = resolve_networks(q, CHANNELS)
    return mode, [n["label"] for n in nets], [n["channel_index"] for n in nets]


def test_normalize_spoken():
    assert normalize_spoken("the TBS channel") == "tbs"
    assert normalize_spoken("ESPN 2") == "espn2"
    assert normalize_spoken("espn two") == "espn2"
    assert normalize_spoken("FS1") == "fox sports 1"
    assert normalize_spoken("BTN") == "big ten network"
    assert normalize_spoken("the food network") == "food network"
    assert normalize_spoken("USA") == "usa network"
    assert normalize_spoken("NFL Network") == "nfl network"


def test_network_key_groups_feeds():
    assert network_key("US: TBS (D)") == "tbs"
    assert network_key("US: TBS EAST FHD") == "tbs"
    assert network_key("US: ESPN 2 HD") == "espn2"
    assert network_key("US: ESPN2") == "espn2"
    assert network_key("US: ESPN FHD") == "espn"
    assert network_key("US: FOX NEWS FHD") == "fox news"
    assert network_key("US: USA Network (D)") == "usa network"
    assert network_key("US abc 3 (KTBS) Shreveport (A)") != "tbs"


def test_exact_networks_pick_primary_feed():
    cases = {
        "TBS": ("exact", ["TBS"], [515]),
        "ESPN": ("exact", ["ESPN"], [1]),
        "ESPN 2": ("exact", ["ESPN 2"], [4]),
        "TNT": ("exact", ["TNT"], [513]),
        "Fox News": ("exact", ["Fox News"], [2396]),
        "CNN": ("exact", ["CNN"], [2397]),
        "HBO": ("exact", ["HBO"], [2550]),
        "HGTV": ("exact", ["HGTV"], [514]),
        "FS1": ("exact", ["Fox Sports 1"], [2]),
        "BTN": ("exact", ["Big Ten Network"], [27]),
    }
    for q, expected in cases.items():
        assert _pick(q) == expected, q


def test_espn_does_not_match_espn2():
    mode, labels, idxs = _pick("ESPN")
    assert mode == "exact"
    assert labels == ["ESPN"]
    assert 4 not in idxs


def test_fox_sports_clarifies_fs1_and_fs2():
    mode, labels, idxs = _pick("Fox Sports")
    assert mode == "fuzzy"
    assert labels == ["Fox Sports 1", "Fox Sports 2"]
    assert idxs == [2, 30]


def test_tbs_does_not_match_ktbs():
    mode, labels, idxs = _pick("TBS")
    assert idxs == [515]
    assert "KTBS" not in "".join(labels)


def test_hbo_does_not_clarify_hbo2():
    mode, labels, idxs = _pick("HBO")
    assert mode == "exact"
    assert idxs == [2550]


def test_broadcast_prefers_baltimore():
    mode, labels, idxs = _pick("FOX")
    assert mode == "exact"
    assert idxs == [4738]
    assert "Baltimore" in labels[0]
    mode, labels, idxs = _pick("ABC")
    assert idxs == [4841]


def test_display_label():
    assert display_label("tbs") == "TBS"
    assert display_label("fox sports 1") == "Fox Sports 1"
    assert display_label("fox wbff baltimore") == "FOX Baltimore"


def _client():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    register_bot_routes(app, "luma_session", {})

    @app.before_request
    def _auth():
        g.current_user = {"id": 1, "name": "test", "is_admin": 1}

    return app.test_client()


def test_watch_channel_dry_run_tbs(monkeypatch):
    import app.bot_watch_channel as mod

    monkeypatch.setattr(mod, "load_channels", lambda force=False: CHANNELS)
    monkeypatch.setattr(mod, "now_playing_map", lambda ids: {ids[0]: "The Office"} if ids else {})
    monkeypatch.setattr(mod, "_get_hub", lambda path, timeout=25: {"rooms": HUB_ROOMS})

    def no_watch(*a, **k):
        raise AssertionError("watch posted during dry_run")

    monkeypatch.setattr(mod, "_post_watch", no_watch)
    with patch("app.bot_api._fetch_rooms", return_value=[ROOM]), patch(
        "app.bot_api._lookup_room", return_value=(ROOM, None)
    ), patch("app.bot_api._require_user", return_value=None):
        c = _client()
        rv = c.post(
            "/api/bot/watch-channel",
            json={"channel": "TBS", "room": "basement", "dry_run": True, "confirm_ambiguous": True},
        )
    assert rv.status_code == 200
    data = rv.get_json()
    assert data["status"] == "ready"
    assert data["channel_index"] == 515
    assert data["label"] == "TBS"
    assert data["dry_run"] is True
    assert "The Office is on" in data["message"]
    assert "Basement" in data["message"]


def test_watch_channel_fox_sports_clarify(monkeypatch):
    import app.bot_watch_channel as mod

    monkeypatch.setattr(mod, "load_channels", lambda force=False: CHANNELS)
    monkeypatch.setattr(mod, "now_playing_map", lambda ids: {})
    monkeypatch.setattr(mod, "_get_hub", lambda path, timeout=25: {"rooms": HUB_ROOMS})
    monkeypatch.setattr(mod, "_post_watch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("watch")))
    with patch("app.bot_api._fetch_rooms", return_value=[ROOM]), patch(
        "app.bot_api._lookup_room", return_value=(ROOM, None)
    ), patch("app.bot_api._require_user", return_value=None):
        c = _client()
        rv = c.post(
            "/api/bot/watch-channel",
            json={"channel": "Fox Sports", "room": "basement", "dry_run": True, "confirm_ambiguous": True},
        )
    data = rv.get_json()
    assert rv.status_code == 200
    assert data["status"] == "clarify"
    labels = [x["label"] for x in data["candidates"]]
    assert labels == ["Fox Sports 1", "Fox Sports 2"]
    assert data["candidates"][0]["question"] == "Did you mean Fox Sports 1?"


def test_watch_channel_allowlisted_in_minimal():
    assert minimal.path_allowed("/api/bot/watch-channel", "POST")
    assert "/api/bot/watch-channel" not in minimal.SIGNED_OUT_PATHS


# --- Channel numbers come from the Live TV guide lineup (its playlist must match the TV player's). ---

GUIDE_CHANNELS = [
    {"id": "espn00001", "num": 1, "name": "US: ESPN", "group": "US Sports", "guide": True},
    {"id": "foxnews01", "num": 2393, "name": "US: FOX News", "group": "US News", "guide": True},
    {"id": "cnn0000001", "num": 2394, "name": "US: CNN", "group": "US News", "guide": True},
    {"id": "foxbiz0001", "num": 2410, "name": "US: Fox Business", "group": "US News", "guide": True},
    {"id": "msnbc00001", "num": 2408, "name": "US: MSNBC FHD", "group": "US News", "guide": True},
    {"id": "cbswjz0001", "num": 2977, "name": "US CBS 13 (WJZ) Baltimore (A)", "group": "US Entertainment", "guide": True},
]


def _guide_lineup(monkeypatch):
    import app.bot_watch_channel as mod

    calls = []

    def fake_guide(path, timeout=25):
        calls.append(path)
        if path.startswith("/api/status"):
            return {"channels": len(GUIDE_CHANNELS), "m3uAt": "t1"}
        assert path.startswith("/api/channels")
        return {"total": len(GUIDE_CHANNELS), "channels": GUIDE_CHANNELS}

    monkeypatch.setattr(mod, "_get_guide", fake_guide)
    mod._channels_cache.update({"at": 0.0, "checked": 0.0, "stamp": None, "channels": []})
    return mod, calls


def _reset(mod):
    mod._channels_cache.update({"at": 0.0, "checked": 0.0, "stamp": None, "channels": []})


def test_load_channels_uses_guide_numbers(monkeypatch):
    mod, calls = _guide_lineup(monkeypatch)
    channels = mod.load_channels(force=True)
    assert any(c.startswith("/api/channels") for c in calls)
    assert {c["name"]: c["num"] for c in channels}["US: FOX News"] == 2393
    _reset(mod)


def test_load_channels_reloads_when_guide_playlist_changes(monkeypatch):
    mod, calls = _guide_lineup(monkeypatch)
    mod.load_channels(force=True)
    n = sum(1 for c in calls if c.startswith("/api/channels"))
    mod._channels_cache["checked"] = 0.0
    mod.load_channels()  # same stamp: served from cache
    assert sum(1 for c in calls if c.startswith("/api/channels")) == n

    def changed(path, timeout=25):
        if path.startswith("/api/status"):
            return {"channels": len(GUIDE_CHANNELS), "m3uAt": "t2"}
        return {"total": len(GUIDE_CHANNELS), "channels": GUIDE_CHANNELS}

    monkeypatch.setattr(mod, "_get_guide", changed)
    mod._channels_cache["checked"] = 0.0
    mod.load_channels()  # guide reloaded its playlist: fetch again
    assert mod._channels_cache["stamp"] == (len(GUIDE_CHANNELS), "t2")
    _reset(mod)


def test_fox_news_and_aliases_resolve_exactly():
    for spoken in ("Fox News", "fox news channel", "the Fox News Channel", "FNC", "foxnews"):
        mode, nets = resolve_networks(spoken, GUIDE_CHANNELS)
        assert mode == "exact", spoken
        assert [n["channel_index"] for n in nets] == [2393], spoken
        assert nets[0]["label"] == "Fox News"


def test_named_cable_networks_resolve_exactly():
    expect = {
        "CNN": (2394, "CNN"),
        "ESPN": (1, "ESPN"),
        "MSNBC": (2408, "MSNBC"),
        "Fox Business": (2410, "Fox Business"),
        "FBN": (2410, "Fox Business"),
        "CBS": (2977, "CBS 13 Baltimore"),
    }
    for spoken, (idx, label) in expect.items():
        mode, nets = resolve_networks(spoken, GUIDE_CHANNELS)
        assert mode == "exact", spoken
        assert [n["channel_index"] for n in nets] == [idx], spoken
        assert nets[0]["label"] == label, spoken


def test_a_and_e_and_the_weather_channel():
    lineup = CHANNELS + [
        {"id": "ae", "num": 14, "name": "US: A&E", "group": "USA Premium", "guide": True},
        {"id": "ae360", "num": 4841, "name": "US (TUBI) A&E Crime 360", "group": "Tubi TV (USA)", "guide": True},
        {"id": "twc", "num": 120, "name": "US: The Weather Channel (D)", "group": "US News", "guide": True},
        {"id": "twchd", "num": 444, "name": "US: THE WEATHER CHANNEL HD", "group": "US News", "guide": True},
        {"id": "foxw", "num": 606, "name": "US: FOX WEATHER HD", "group": "US News", "guide": True},
        {"id": "twn", "num": 6536, "name": "US (TUBI) The Weather Network", "group": "Tubi TV (USA)", "guide": True},
    ]
    for spoken in ("A&E", "a and e", "A E", "the A&E channel", "A&E Network"):
        mode, nets = resolve_networks(spoken, lineup)
        assert (mode, [(n["label"], n["channel_index"]) for n in nets]) == ("exact", [("A&E", 14)]), spoken
    for spoken in ("The Weather Channel", "weather channel", "weather"):
        mode, nets = resolve_networks(spoken, lineup)
        assert mode == "exact" and nets[0]["channel_index"] in (120, 444), spoken
        assert nets[0]["label"] == "The Weather Channel"
    assert normalize_spoken("a TBS channel") == "tbs"
