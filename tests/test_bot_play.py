"""Focused tests for /api/bot/play, minimal allowlist, and next-episode resolution."""

from unittest.mock import MagicMock, patch

import pytest
from flask import Flask, g, jsonify

from app import minimal
from app.bot_api import register_bot_routes
from app.voice_service import resolve_next_unwatched_episode


ROOM = {
    "id": "room-living",
    "name": "Living Room",
    "devices": [
        {
            "id": "dev-1",
            "host": "127.0.0.1",
            "services": [{"id": "svc-plex", "type": "plex"}],
        }
    ],
}

ROOMS = [
    ROOM,
    {
        "id": "room-family",
        "name": "Family Room",
        "devices": [],
    },
]


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/bot/play"),
    ("POST", "/api/bot/resolve"),
    ("GET", "/api/bot/search"),
    ("GET", "/api/bot/rooms"),
    ("POST", "/api/bot/download"),
    ("GET", "/api/bot/watchlist"),
    ("GET", "/api/bot/recent"),
    ("GET", "/api/library/search/fast"),
])
def test_bot_and_fast_search_allowlisted(method, path):
    assert minimal.path_allowed(path, method)
    assert path not in minimal.SIGNED_OUT_PATHS


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/bot/library"),
    ("POST", "/api/bot/library"),
    ("GET", "/api/alfred/health"),
])
def test_other_bot_routes_stay_closed_in_minimal(method, path):
    assert not minimal.path_allowed(path, method)


def _make_client():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    register_bot_routes(app, "luma_session", {})

    @app.before_request
    def _auth():
        g.current_user = {"id": 1, "name": "test", "is_admin": 1}

    return app, app.test_client()


def test_play_requires_auth_message():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    register_bot_routes(app, "luma_session", {})
    client = app.test_client()
    resp = client.post("/api/bot/play", json={"title": "The Office", "room": "Living Room"})
    assert resp.status_code == 401
    data = resp.get_json()
    assert data["success"] is False
    assert data["message"]
    assert "authenticate" in data["message"].lower() or "sign" in data["message"].lower()


def test_play_requires_room_and_does_not_fallback():
    app, client = _make_client()
    item = {"title": "Dune", "type": "movie", "rating_key": 11}
    with patch("app.bot_api._pick_library_item", return_value=item), \
         patch("app.bot_api._fetch_rooms", return_value=ROOMS), \
         patch("app.bot_api._local") as local:
        resp = client.post("/api/bot/play", json={"title": "Dune"})
    assert resp.status_code == 400
    data = resp.get_json()
    assert data["success"] is False
    assert "room" in data["message"].lower()
    assert "message" in data
    local.assert_not_called()


def test_play_unknown_room_does_not_fallback_to_first():
    app, client = _make_client()
    item = {"title": "Dune", "type": "movie", "rating_key": 11}
    with patch("app.bot_api._pick_library_item", return_value=item), \
         patch("app.bot_api._fetch_rooms", return_value=ROOMS), \
         patch("app.bot_api._local") as local:
        resp = client.post("/api/bot/play", json={"title": "Dune", "room": "Kitchen"})
    assert resp.status_code == 404
    data = resp.get_json()
    assert data["success"] is False
    assert "Kitchen" in data["message"]
    assert "couldn't find a room" in data["message"]
    local.assert_not_called()


def test_play_fuzzy_room_match_succeeds_with_spoken_message():
    app, client = _make_client()
    item = {"title": "Dune", "type": "movie", "rating_key": 11}

    play_resp = MagicMock()
    play_resp.status_code = 200
    play_resp.get_json.return_value = {"success": True, "message": "ok"}

    with patch("app.bot_api._pick_library_item", return_value=item), \
         patch("app.bot_api._fetch_rooms", return_value=ROOMS), \
         patch("app.bot_api._local", return_value=play_resp) as local:
        resp = client.post("/api/bot/play", json={"title": "Dune", "room": "living"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["success"] is True
    assert data["room"] == "Living Room"
    assert data["message"] == "Playing Dune in Living Room."
    local.assert_called_once()
    play_body = local.call_args[0][3]
    assert play_body["rating_key"] == 11
    assert play_body["room_id"] == "room-living"


def test_play_tv_show_uses_next_unwatched_episode():
    app, client = _make_client()
    item = {"title": "The Office", "type": "show", "rating_key": 200}
    next_ep = {
        "ratingKey": 555,
        "rating_key": 555,
        "title": "The Dundies",
        "season": 2,
        "episode": 1,
        "source": "on_deck",
    }
    play_resp = MagicMock()
    play_resp.status_code = 200
    play_resp.get_json.return_value = {"success": True}

    with patch("app.bot_api._pick_library_item", return_value=item), \
         patch("app.bot_api._fetch_rooms", return_value=ROOMS), \
         patch("app.voice_service.resolve_next_unwatched_episode", return_value=next_ep), \
         patch("app.bot_api._local", return_value=play_resp) as local:
        resp = client.post("/api/bot/play", json={"title": "The Office", "room": "Living Room"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["success"] is True
    assert data["rating_key"] == "555"
    assert data["next_episode"]["season"] == 2
    assert data["message"] == "Playing The Office, season 2 episode 1, in Living Room."
    play_body = local.call_args[0][3]
    assert play_body["rating_key"] == 555


def test_play_tv_show_shuffle_skips_next_episode():
    app, client = _make_client()
    item = {"title": "The Office", "type": "show", "rating_key": 200}
    pq_resp = MagicMock()
    pq_resp.status_code = 200
    pq_resp.get_json.return_value = {"success": True, "play_queue_id": 9}
    play_resp = MagicMock()
    play_resp.status_code = 200
    play_resp.get_json.return_value = {"success": True}

    def _local(_app, method, path, json_body=None):
        if path == "/api/plex/playqueue":
            return pq_resp
        return play_resp

    with patch("app.bot_api._pick_library_item", return_value=item), \
         patch("app.bot_api._fetch_rooms", return_value=ROOMS), \
         patch("app.voice_service.resolve_next_unwatched_episode") as resolve, \
         patch("app.bot_api._local", side_effect=_local):
        resp = client.post("/api/bot/play", json={
            "title": "The Office",
            "room": "Living Room",
            "shuffle": True,
        })
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["success"] is True
    assert data["rating_key"] == "200"
    assert "next_episode" not in data
    resolve.assert_not_called()


def _mock_plex(on_deck=None, episodes=None):
    plex = MagicMock()
    plex.get_on_deck.return_value = on_deck or []
    plex.get_show_episodes.return_value = episodes or []
    return plex


def test_resolve_prefers_on_deck_episode():
    plex = _mock_plex(
        on_deck=[{
            "ratingKey": 555,
            "title": "The Dundies",
            "season_number": 2,
            "episode_number": 1,
            "show_rating_key": 200,
        }],
        episodes=[{"rating_key": 101, "title": "Pilot", "season_number": 1, "episode_number": 1, "viewCount": 0}],
    )
    found = resolve_next_unwatched_episode(plex, 200)
    assert found["ratingKey"] == 555
    assert found["source"] == "on_deck"
    plex.get_show_episodes.assert_not_called()


def test_resolve_first_unwatched_when_not_on_deck():
    plex = _mock_plex(
        on_deck=[],
        episodes=[
            {"rating_key": 101, "title": "Pilot", "season_number": 1, "episode_number": 1, "viewCount": 1},
            {"rating_key": 102, "title": "Diversity Day", "season_number": 1, "episode_number": 2, "viewCount": 0},
        ],
    )
    found = resolve_next_unwatched_episode(plex, "200")
    assert found["rating_key"] == 102
    assert found["season"] == 1
    assert found["episode"] == 2
    assert found["source"] == "unwatched"


def test_resolve_falls_back_to_s01e01_when_all_watched():
    plex = _mock_plex(
        on_deck=[],
        episodes=[
            {"rating_key": 101, "title": "Pilot", "season_number": 1, "episode_number": 1, "viewCount": 2},
            {"rating_key": 102, "title": "Diversity Day", "season_number": 1, "episode_number": 2, "viewCount": 1},
        ],
    )
    found = resolve_next_unwatched_episode(plex, 200)
    assert found["rating_key"] == 101
    assert found["source"] == "s01e01"
