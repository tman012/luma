"""Voice query parsing, work grouping, and /api/bot/resolve behavior."""

from unittest.mock import MagicMock, patch

import pytest
from flask import Flask, g

from app import minimal
from app.bot_api import register_bot_routes
from app.bot_resolve import (
    match_kind,
    parse_voice_query,
    resolve_candidates,
    tts_title,
    work_label,
)


DUNE = [
    {"title": "Dune", "year": 1984, "media_type": "movie", "rating_key": "56488", "section_name": "Full Rips", "viewCount": 0},
    {"title": "Dune", "year": 1984, "media_type": "movie", "rating_key": "6025", "section_name": "Movies", "viewCount": 0},
    {"title": "Dune: Part One", "year": 2021, "media_type": "movie", "rating_key": "41003", "section_name": "4K Movies", "viewCount": 0},
    {"title": "Dune: Part One", "year": 2021, "media_type": "movie", "rating_key": "200", "section_name": "Recently Released", "viewCount": 0},
    {"title": "Dune: Part Two", "year": 2024, "media_type": "movie", "rating_key": "54573", "section_name": "4K Movies", "viewCount": 0},
    {"title": "Dune: Part Two", "year": 2024, "media_type": "movie", "rating_key": "201", "section_name": "Recently Released", "viewCount": 0},
    {"title": "Dune: Prophecy", "year": 2024, "media_type": "show", "rating_key": "43149", "section_name": "TV Shows", "viewCount": 0},
]

BLUES = [
    {"title": "Blue's Clues & You!", "year": 2019, "media_type": "show", "rating_key": "90531", "section_name": "TV Shows", "viewCount": 268},
    {"title": "The Blues Brothers", "year": 1980, "media_type": "movie", "rating_key": "46246", "section_name": "Full Rips", "viewCount": 0},
    {"title": "The Blues Brothers", "year": 1980, "media_type": "movie", "rating_key": "16629", "section_name": "Movies", "viewCount": 0},
    {"title": "Operation Varsity Blues", "year": 2021, "media_type": "movie", "rating_key": "999", "section_name": "Movies", "viewCount": 0},
]

OFFICE = [
    {"title": "The Office", "year": 2005, "media_type": "show", "rating_key": "300", "section_name": "TV Shows", "viewCount": 10},
    {"title": "Office Space", "year": 1999, "media_type": "movie", "rating_key": "302", "section_name": "Movies", "viewCount": 0},
]

ROOM = {
    "id": "room-basement",
    "name": "Basement",
    "devices": [{"id": "dev-1", "host": "127.0.0.1", "services": [{"id": "svc-plex", "type": "plex"}]}],
}


def test_parse_year_and_format_hints():
    assert parse_voice_query("Dune 2021") == {
        "raw": "Dune 2021",
        "query": "Dune",
        "year": 2021,
        "format_hint": None,
        "libraries": None,
    }
    parsed = parse_voice_query("Dune 2021 in 4k")
    assert parsed["query"] == "Dune"
    assert parsed["year"] == 2021
    assert parsed["format_hint"] == "4k"
    assert parsed["libraries"] == ("4K Movies",)
    parsed = parse_voice_query("dune remux")
    assert parsed["query"] == "dune"
    assert parsed["format_hint"] == "remux"
    assert parsed["libraries"] == ("Full Rips",)
    parsed = parse_voice_query("dune full rip")
    assert parsed["format_hint"] == "full_rip"
    parsed = parse_voice_query("dune 1080p")
    assert parsed["query"] == "dune"
    assert parsed["libraries"] == ("Full Rips", "Recently Released")
    parsed = parse_voice_query("blues clues")
    assert parsed["query"] == "blues clues"
    assert parsed["year"] is None
    assert parsed["format_hint"] is None


def test_tts_labels():
    assert tts_title("Blue's Clues & You!") == "Blue's Clues and You"
    assert work_label("Dune: Part One", 2021) == "Dune: Part One from 2021"
    assert work_label("Dune", 1984) == "Dune from 1984"


def test_match_kinds():
    assert match_kind("dune", "Dune") == "exact"
    assert match_kind("dune", "Dune: Part One") == "part_one"
    assert match_kind("dune", "Dune: Part Two") == "prefix"
    assert match_kind("blues clues", "Blue's Clues & You!") == "prefix"
    assert match_kind("blues clues", "The Blues Brothers") == "weak"


def test_blues_clues_is_ready_single_show():
    result = resolve_candidates(BLUES, "blues clues")
    assert result["status"] == "ready"
    assert result["chosen"]["title"] == "Blue's Clues & You!"
    assert result["chosen"]["label"] == "Blue's Clues and You from 2019"
    assert result["version"]["rating_key"] == "90531"
    assert len(result["candidates"]) == 1


def test_dune_clarifies_grouped_titles_in_preferred_order():
    result = resolve_candidates(DUNE, "dune")
    assert result["status"] == "clarify"
    titles = [(c["title"], c["year"]) for c in result["candidates"]]
    assert titles[:3] == [
        ("Dune: Part One", 2021),
        ("Dune", 1984),
        ("Dune: Part Two", 2024),
    ]
    part_one = result["candidates"][0]
    assert [v["library"] for v in part_one["versions"]] == ["4K Movies", "Recently Released"]
    dune_1984 = result["candidates"][1]
    assert [v["library"] for v in dune_1984["versions"]] == ["Full Rips", "Movies"]


def test_dune_2021_clarifies_two_versions():
    result = resolve_candidates(DUNE, "dune 2021")
    assert result["status"] == "clarify"
    assert len(result["candidates"]) == 1
    work = result["candidates"][0]
    assert work["title"] == "Dune: Part One"
    assert work["year"] == 2021
    assert [v["library"] for v in work["versions"]] == ["4K Movies", "Recently Released"]


def test_dune_2021_in_4k_is_ready():
    result = resolve_candidates(DUNE, "dune 2021 in 4k")
    assert result["status"] == "ready"
    assert result["chosen"]["title"] == "Dune: Part One"
    assert result["version"]["library"] == "4K Movies"
    assert result["version"]["rating_key"] == "41003"


def test_shuffle_prefers_tv_show():
    result = resolve_candidates(OFFICE, "the office", shuffle=True)
    assert result["status"] == "ready"
    assert result["chosen"]["title"] == "The Office"
    assert result["chosen"]["media_type"] == "show"


def _make_client():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    register_bot_routes(app, "luma_session", {})

    @app.before_request
    def _auth():
        g.current_user = {"id": 1, "name": "test", "is_admin": 1}

    return app, app.test_client()


def _search_data(items):
    movies = [i for i in items if i.get("media_type") != "show"]
    shows = [i for i in items if i.get("media_type") == "show"]
    return {"results": items, "movies": movies, "tv_shows": shows, "search_time": "fast"}


def test_resolve_allowlisted_in_minimal():
    assert minimal.path_allowed("/api/bot/resolve", "POST")
    assert "/api/bot/resolve" not in minimal.SIGNED_OUT_PATHS


def test_resolve_endpoint_blues_clues_ready():
    app, client = _make_client()
    with patch("app.bot_api._library_search", return_value=_search_data(BLUES)), \
         patch("app.bot_api._fetch_rooms", return_value=[ROOM]):
        resp = client.post("/api/bot/resolve", json={"title": "blues clues", "room": "basement"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["status"] == "ready"
    assert data["title"] == "Blue's Clues & You!"
    assert data["room"] == "Basement"
    assert data["rating_key"] == "90531"


def test_resolve_endpoint_dune_clarifies():
    app, client = _make_client()
    with patch("app.bot_api._library_search", return_value=_search_data(DUNE)), \
         patch("app.bot_api._fetch_rooms", return_value=[ROOM]):
        resp = client.post("/api/bot/resolve", json={"title": "dune", "room": "basement"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "clarify"
    assert [c["title"] for c in data["candidates"][:3]] == [
        "Dune: Part One",
        "Dune",
        "Dune: Part Two",
    ]
    assert "rating_key" not in data
    assert "Part One from 2021" in data["message"]


def test_play_confirm_ambiguous_does_not_play_dune():
    app, client = _make_client()
    with patch("app.bot_api._library_search", return_value=_search_data(DUNE)), \
         patch("app.bot_api._fetch_rooms", return_value=[ROOM]), \
         patch("app.bot_api._local") as local:
        resp = client.post("/api/bot/play", json={
            "title": "dune",
            "room": "basement",
            "confirm_ambiguous": True,
        })
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "clarify"
    assert data["ok"] is True
    assert len(data["candidates"]) >= 3
    local.assert_not_called()


def test_play_confirm_ambiguous_plays_ready_match():
    app, client = _make_client()
    play_resp = MagicMock()
    play_resp.status_code = 200
    play_resp.get_json.return_value = {"success": True, "message": "ok"}
    with patch("app.bot_api._library_search", return_value=_search_data(BLUES)), \
         patch("app.bot_api._fetch_rooms", return_value=[ROOM]), \
         patch("app.bot_api._local", return_value=play_resp) as local:
        resp = client.post("/api/bot/play", json={
            "title": "blues clues",
            "room": "basement",
            "confirm_ambiguous": True,
        })
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "played"
    assert data["title"] == "Blue's Clues & You!"
    assert data["ok"] is True
    local.assert_called_once()
    assert local.call_args[0][2] == "/api/player/play"
    assert local.call_args[0][3]["rating_key"] == 90531


def test_play_by_rating_key_skips_resolve():
    app, client = _make_client()
    play_resp = MagicMock()
    play_resp.status_code = 200
    play_resp.get_json.return_value = {"success": True}
    with patch("app.bot_api._library_search") as search, \
         patch("app.bot_api._fetch_rooms", return_value=[ROOM]), \
         patch("app.bot_api._local", return_value=play_resp) as local:
        resp = client.post("/api/bot/play", json={
            "rating_key": "41003",
            "room": "basement",
            "title": "Dune: Part One",
        })
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "played"
    search.assert_not_called()
    assert local.call_args[0][3]["rating_key"] == 41003


YEAR_TITLES = [
    {"title": "1917", "year": 2019, "media_type": "movie", "rating_key": "1", "section_name": "Movies"},
    {"title": "Blade Runner", "year": 1982, "media_type": "movie", "rating_key": "2", "section_name": "Movies"},
    {"title": "Blade Runner 2049", "year": 2017, "media_type": "movie", "rating_key": "3", "section_name": "4K Movies"},
    {"title": "Wonder Woman 1984", "year": 2020, "media_type": "movie", "rating_key": "4", "section_name": "Movies"},
    {"title": "Wonder Woman", "year": 2017, "media_type": "movie", "rating_key": "5", "section_name": "Movies"},
]


@pytest.mark.parametrize("spoken, key", [
    ("1917", "1"), ("1917 in 4k", None), ("Blade Runner 2049", "3"), ("Blade Runner 2049 in 4k", "3"),
    ("Blade Runner 1982", "2"), ("Wonder Woman 1984", "4"), ("Wonder Woman 2017", "5"), ("Blade Runner 1999", None),
])
def test_a_year_that_belongs_to_the_title(spoken, key):
    from app.bot_api import _resolve_title

    def search(app, query):
        words = query.lower().split()
        return _search_data([i for i in YEAR_TITLES if words[0] in i["title"].lower()])
    with patch("app.bot_api._library_search", side_effect=search):
        got = _resolve_title(None, spoken)
    if key is None:
        assert got["status"] == "not_found"
    else:
        assert got["status"] == "ready" and got["version"]["rating_key"] == key
