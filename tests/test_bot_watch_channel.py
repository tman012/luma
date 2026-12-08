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


# --- Channel numbers must come from the sports-hub playlist (the TV player's numbering), ---
# --- never from tv-guide's different lineup (Fox News once tuned the wrong channel).     ---

HUB_ENTRIES = [
    {"index": 4, "name": "US: ESPN", "group": "US Sports", "tv": "espn0001"},
    {"index": 5, "name": "US: FOX News", "group": "US News", "tv": "foxnews01"},
    {"index": 6, "name": "US: CNN", "group": "US News", "tv": "cnn0000001"},
    {"index": 85, "name": "US: Fox Business", "group": "US News", "tv": "foxbiz0001"},
    {"index": 174, "name": "US: FOX NEWS HD", "group": "US News", "tv": "foxnewshd1"},
    {"index": 257, "name": "US: MSNBC FHD", "group": "US News", "tv": "msnbc00001"},
    {"index": 530, "name": "US: CBS 13 Baltimore (WJZ)", "group": "US CBS", "tv": "cbswjz0001"},
    {"index": 2393, "name": "US FOX 50 (WRAZ) Raleigh/Durham (H)", "group": "US FOX", "tv": "foxwraz001"},
    {"index": 2394, "name": "US CBS 10 (KLFY) Lafayette (H)", "group": "US CBS", "tv": "cbsklfy001"},
]


def _hub_lineup(monkeypatch):
    import app.bot_watch_channel as mod

    calls = []

    def fake_hub(path, timeout=25):
        calls.append(path)
        assert path.startswith("/api/iptv/channels")
        return {"total": len(HUB_ENTRIES), "channels": HUB_ENTRIES}

    monkeypatch.setattr(mod, "_get_hub", fake_hub)
    mod._channels_cache["at"] = 0.0
    mod._channels_cache["channels"] = []
    return mod, mod.load_channels(force=True), calls


def test_load_channels_uses_hub_playlist_positions(monkeypatch):
    mod, channels, calls = _hub_lineup(monkeypatch)
    assert calls and calls[0].startswith("/api/iptv/channels")
    by_name = {c["name"]: c for c in channels}
    assert by_name["US: FOX News"]["num"] == 5
    assert by_name["US: FOX News"]["id"] == "foxnews01"
    mod._channels_cache["channels"] = []
    mod._channels_cache["at"] = 0.0


def test_fox_news_resolves_to_fox_news_not_another_network(monkeypatch):
    mod, channels, _ = _hub_lineup(monkeypatch)
    for spoken in ("Fox News", "fox news channel", "the Fox News Channel", "FNC", "foxnews"):
        mode, nets = resolve_networks(spoken, channels)
        assert mode == "exact", spoken
        assert [n["channel_index"] for n in nets] == [5], spoken
        assert nets[0]["label"] == "Fox News"
        # Never the neighbors that share a number in another lineup.
        assert nets[0]["channel_index"] not in (2393, 2394)
    mod._channels_cache["channels"] = []
    mod._channels_cache["at"] = 0.0


def test_named_cable_networks_resolve_exactly(monkeypatch):
    mod, channels, _ = _hub_lineup(monkeypatch)
    expect = {
        "CNN": (6, "CNN"),
        "ESPN": (4, "ESPN"),
        "MSNBC": (257, "MSNBC"),
        "Fox Business": (85, "Fox Business"),
        "CBS": (530, "CBS 13 Baltimore"),
    }
    for spoken, (idx, label) in expect.items():
        mode, nets = resolve_networks(spoken, channels)
        assert mode == "exact", spoken
        assert [n["channel_index"] for n in nets] == [idx], spoken
        assert nets[0]["label"] == label, spoken
    mod._channels_cache["channels"] = []
    mod._channels_cache["at"] = 0.0


def test_watch_channel_fox_news_tunes_hub_position(monkeypatch):
    mod, channels, _ = _hub_lineup(monkeypatch)
    posted = []
    monkeypatch.setattr(mod, "now_playing_map", lambda ids: {})
    orig_hub = mod._get_hub

    def hub(path, timeout=25):
        if path.startswith("/api/rooms"):
            return {"rooms": HUB_ROOMS}
        return orig_hub(path, timeout)

    monkeypatch.setattr(mod, "_get_hub", hub)
    monkeypatch.setattr(mod, "_post_watch", lambda room_id, idx, dry_run=False: posted.append((room_id, idx)) or {"ok": True})
    with patch("app.bot_api._fetch_rooms", return_value=[ROOM]), patch(
        "app.bot_api._lookup_room", return_value=(ROOM, None)
    ), patch("app.bot_api._require_user", return_value=None):
        c = _client()
        rv = c.post(
            "/api/bot/watch-channel",
            json={"channel": "Fox News", "room": "basement", "confirm_ambiguous": True},
        )
    data = rv.get_json()
    assert rv.status_code == 200
    assert data["status"] == "played"
    assert data["label"] == "Fox News"
    assert data["channel_index"] == 5
    assert posted == [("basement", 5)]
    mod._channels_cache["channels"] = []
    mod._channels_cache["at"] = 0.0
