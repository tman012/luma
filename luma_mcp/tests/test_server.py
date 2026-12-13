"""Luma MCP tools against a fake Luma (httpx.MockTransport): no app, no network.

Run:  pip install -r luma_mcp/requirements.txt pytest
      python -m pytest luma_mcp/tests -p no:cacheprovider
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from luma_mcp.client import LumaClient
from luma_mcp.server import build_server

KEY = "test-service-key"


class FakeLuma:
    """Routes (method, path) to canned JSON and records every request."""

    def __init__(self, routes):
        self.routes = routes
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.headers.get("X-API-Key") != KEY:
            return httpx.Response(401, json={"error": "Authentication required"})
        handler = self.routes.get((request.method, request.url.path))
        if handler is None:
            return httpx.Response(404, text="<html>Not Found</html>")
        status, body = handler(request) if callable(handler) else handler
        return httpx.Response(status, json=body)

    def last(self, path):
        return [c for c in self.calls if c.url.path == path][-1]


def make(routes, *, read_only=False, key=KEY):
    fake = FakeLuma(routes)
    client = LumaClient("http://luma.test", key, transport=httpx.MockTransport(fake))
    return build_server(client, read_only=read_only), fake


def run(server, tool, **args):
    result = asyncio.run(server.call_tool(tool, args))
    assert not result.is_error, result
    return result.structured_content


def tool_names(server):
    return {t.name for t in asyncio.run(server.list_tools())}


FAST = ("GET", "/api/library/search/fast")


def test_read_only_hides_actions():
    full, _ = make({})
    ro, _ = make({}, read_only=True)
    actions = {"request_download", "remove_from_watchlist", "play"}
    assert actions <= tool_names(full)
    assert not actions & tool_names(ro)
    assert "search_library" in tool_names(ro)


def test_read_tools_are_annotated_read_only():
    server, _ = make({})
    for t in asyncio.run(server.list_tools()):
        ro = bool(t.annotations and t.annotations.read_only_hint)
        assert ro == (t.name not in {"request_download", "remove_from_watchlist", "play"}), t.name


def test_search_library_maps_filters_and_trims():
    server, fake = make({FAST: (200, {"results": [{
        "rating_key": "42", "title": "Alien", "year": 1979, "media_type": "movie",
        "section_name": "Movies", "genres": ["Horror"], "thumb": "/x", "title_lower": "alien",
    }], "index_initialized": True})})
    out = run(server, "search_library", query="alien", media_type="tv", limit=500)
    assert out["results"] == [{
        "rating_key": "42", "title": "Alien", "year": 1979, "media_type": "movie",
        "section_name": "Movies", "genres": ["Horror"],
    }]
    params = fake.last("/api/library/search/fast").url.params
    assert params["media_type"] == "show" and params["limit"] == "100" and "genre" not in params


def test_search_library_needs_query_or_filter():
    server, _ = make({})
    with pytest.raises(ToolError, match="query or at least one filter"):
        asyncio.run(server.call_tool("search_library", {}))


def test_find_title_marks_owned():
    def fast(req):
        q = req.url.params["q"]
        if q == "Dune":
            return 200, {"results": [{"rating_key": "7", "title": "Dune", "year": 2021}]}
        return 200, {"results": []}

    server, _ = make({
        ("GET", "/api/tmdb/match-search"): (200, {"results": [
            {"tmdb_id": 438631, "media_type": "movie", "title": "Dune", "year": "2021", "poster_path": "/p"},
            {"tmdb_id": 841, "media_type": "movie", "title": "Dune", "year": "1984"},
            {"tmdb_id": 693134, "media_type": "movie", "title": "Dune: Part Two", "year": "2024"},
        ]}),
        FAST: fast,
    })
    out = run(server, "find_title", query="Dune")["results"]
    assert out[0] == {"tmdb_id": 438631, "media_type": "movie", "title": "Dune", "year": "2021",
                      "in_library": True, "rating_key": "7"}
    assert out[1]["in_library"] is False      # 1984 Dune: same title, wrong year
    assert out[2]["in_library"] is False


def test_get_title_details_trims_tmdb_payload():
    server, _ = make({
        ("GET", "/api/tv/1399"): (200, {
            "name": "Game of Thrones", "first_air_date": "2011-04-17", "number_of_seasons": 8,
            "genres": [{"id": 1, "name": "Drama"}], "poster_path": "/p", "videos": {"results": [1, 2]},
            "credits": {"cast": [{"name": "Emilia Clarke", "character": "Daenerys", "profile_path": "/e"}],
                        "crew": []},
            "created_by": [{"name": "David Benioff"}], "networks": [{"name": "HBO"}],
            "external_ids": {"tvdb_id": 121361, "imdb_id": "tt0944947"},
        }),
        FAST: (200, {"results": [{"rating_key": "9", "title": "Game of Thrones", "year": 2011}]}),
    })
    out = run(server, "get_title_details", tmdb_id=1399, media_type="tv")
    assert out["title"] == "Game of Thrones" and "name" not in out
    assert out["genres"] == ["Drama"]
    assert out["cast"] == [{"name": "Emilia Clarke", "character": "Daenerys"}]
    assert out["tvdb_id"] == 121361 and out["networks"] == ["HBO"]
    assert out["in_library"] is True and out["rating_key"] == "9"
    assert "poster_path" not in out and "videos" not in out and "directors" not in out


def test_get_watchlist_both_kinds():
    server, _ = make({("GET", "/api/bot/watchlist"): (200, {
        "movies": [{"tmdb_id": 1, "title": "M", "year": 2026, "digital_release_date": "2026-12-20",
                    "digital_release_label": None}],
        "shows": [{"tmdb_id": 2, "title": "S", "year": 2027, "premiere_date": "2027-01-01"}]})})
    out = run(server, "get_watchlist")
    assert out["movies"] == [{"tmdb_id": 1, "title": "M", "year": 2026, "digital_release_date": "2026-12-20"}]
    assert out["tv"] == [{"tmdb_id": 2, "title": "S", "year": 2027, "premiere_date": "2027-01-01"}]
    assert set(run(server, "get_watchlist", media_type="tv")) == {"tv"}


def test_get_recently_added():
    server, fake = make({("GET", "/api/bot/recent"): (200, {"items": [
        {"title": "Bluey (2018)", "media_type": "tv", "year": None, "rating_key": "9", "library_name": "TV",
         "added_at": "2026-12-12"}]})})
    assert run(server, "get_recently_added", limit=500)["results"] == [
        {"rating_key": "9", "title": "Bluey", "year": 2018, "media_type": "tv", "added_at": "2026-12-12",
         "library_name": "TV"}]
    params = fake.last("/api/bot/recent").url.params
    assert params["limit"] == "50" and "media_type" not in params


def test_library_stats_count_titles_and_copies():
    def fast(req):
        if req.url.params["media_type"] == "show":
            return 200, {"results": [{"rating_key": "5", "title": "Bluey", "year": 2018, "media_type": "show"}]}
        return 200, {"results": [{"rating_key": "1", "title": "Dune", "year": 2021, "tmdb_id": 438631},
                                 {"rating_key": "2", "title": "Dune", "year": 2021, "tmdb_id": 438631},
                                 {"rating_key": "3", "title": "Heat", "year": 1995}]}
    server, _ = make({FAST: fast})
    assert run(server, "get_library_stats") == {"total_movies": 2, "movie_files": 3, "total_shows": 1}


def test_get_downloads_units():
    server, _ = make({("GET", "/api/downloads/queue"): (200, {"downloads": [{
        "title": "Alien", "progress": 0.4567, "size_total": 25_000_000_000, "speed": 12_500_000,
        "eta": "20m", "status": "downloading", "hash": "abc",
    }]})})
    d = run(server, "get_downloads")["downloads"][0]
    assert d == {"title": "Alien", "eta": "20m", "status": "downloading",
                 "progress_pct": 45.7, "size_gb": 25.0, "speed_mbps": 100.0}


def test_get_downloads_says_when_qbittorrent_did_not_answer():
    server, _ = make({("GET", "/api/downloads/queue"): (200, {"downloads": [], "unavailable": True})})
    with pytest.raises(ToolError, match="isn't answering"):
        asyncio.run(server.call_tool("get_downloads", {}))


def test_request_download_movie_forwards_to_bot_api():
    server, fake = make({("POST", "/api/bot/download"): (200, {
        "success": True, "message": "Added Alien to the watchlist.", "already_exists": False})})
    out = run(server, "request_download", media_type="movie", title=" Alien ", tmdb_id=348, year=1979)
    assert json.loads(fake.last("/api/bot/download").content) == {
        "media_type": "movie", "title": "Alien", "tmdb_id": 348, "year": 1979}
    assert out == {"success": True, "message": "Added Alien to the watchlist.", "already_exists": False}


def test_request_download_requires_tmdb_id_and_forwards_season():
    server, fake = make({("POST", "/api/bot/download"): (200, {"success": True})})
    for kind in ("tv", "movie"):
        with pytest.raises(ToolError, match="tmdb_id"):
            asyncio.run(server.call_tool("request_download", {"media_type": kind, "title": "Severance"}))
    run(server, "request_download", media_type="tv", title="Severance", tmdb_id=95396, season=2)
    assert json.loads(fake.last("/api/bot/download").content) == {
        "media_type": "tv", "title": "Severance", "tmdb_id": 95396, "season": 2}
    with pytest.raises(ToolError, match="only apply"):
        asyncio.run(server.call_tool("request_download",
                                     {"media_type": "movie", "title": "Alien", "tmdb_id": 348, "season": 1}))
    with pytest.raises(ToolError, match="needs its season"):
        asyncio.run(server.call_tool("request_download",
                                     {"media_type": "tv", "title": "Severance", "tmdb_id": 95396, "episode": 1}))


def test_remove_from_watchlist_uses_lumas_watchlist():
    server, fake = make({("DELETE", "/api/movies/watchlist/348"): (200, {"success": True})})
    assert run(server, "remove_from_watchlist", tmdb_id=348) == {"success": True}
    assert fake.calls[-1].method == "DELETE"


def test_play_maps_tv_to_show():
    server, fake = make({("POST", "/api/bot/play"): (200, {
        "success": True, "title": "Bluey", "rating_key": "5", "room": "Living Room",
        "play": {"x": 1}, "client_ip": "10.0.0.2"})})
    out = run(server, "play", title="Bluey", room="living", media_type="tv", shuffle=True)
    assert json.loads(fake.last("/api/bot/play").content) == {
        "shuffle": True, "resume": False, "title": "Bluey", "room": "living", "media_type": "show"}
    assert out == {"success": True, "title": "Bluey", "rating_key": "5", "room": "Living Room"}


def test_bad_key_message():
    server, _ = make({FAST: (200, {"results": []})}, key="wrong")
    with pytest.raises(ToolError, match="refused the API key"):
        asyncio.run(server.call_tool("search_library", {"query": "x"}))


def test_missing_route_message():
    server, _ = make({})
    with pytest.raises(ToolError, match="not available on this Luma"):
        asyncio.run(server.call_tool("get_downloads", {}))


def test_json_route_404_is_reported_as_unavailable_but_item_404_is_not():
    server, _ = make({
        ("GET", "/api/bot/watchlist"): (404, {"error": "Not found", "path": "/api/bot/watchlist"}),
        ("GET", "/api/movie/1"): (404, {"error": "Movie not found"}),
    })
    with pytest.raises(ToolError, match="not available on this Luma"):
        asyncio.run(server.call_tool("get_watchlist", {"media_type": "movie"}))
    with pytest.raises(ToolError, match="Movie not found"):
        asyncio.run(server.call_tool("get_title_details", {"tmdb_id": 1, "media_type": "movie"}))


def test_needs_setup_hint():
    server, _ = make({("GET", "/api/bot/watchlist"): (400, {"error": "TMDb not configured",
                                                      "needs_setup": "tmdb"})})
    with pytest.raises(ToolError, match="Connect tmdb in Luma Settings"):
        asyncio.run(server.call_tool("get_watchlist", {"media_type": "movie"}))


def test_unreachable_luma():
    def boom(request):
        raise httpx.ConnectError("refused")

    client = LumaClient("http://luma.test", KEY, transport=httpx.MockTransport(boom))
    server = build_server(client)
    with pytest.raises(ToolError, match="Cannot reach Luma"):
        asyncio.run(server.call_tool("get_library_stats", {}))


# ---------------------------------------------------------------- entry point

from luma_mcp.__main__ import allowed_hosts, load_api_key  # noqa: E402


def test_load_api_key_sources(tmp_path):
    secrets = tmp_path / "secrets.json"
    secrets.write_text(json.dumps({"service_api_key": "from-json", "session_key": "x"}))
    plain = tmp_path / "key.txt"
    plain.write_text("  from-text\n")
    assert load_api_key({"LUMA_API_KEY": " direct ", "LUMA_API_KEY_FILE": str(secrets)}) == "direct"
    assert load_api_key({"LUMA_API_KEY_FILE": str(secrets)}) == "from-json"
    assert load_api_key({"LUMA_API_KEY_FILE": str(plain)}) == "from-text"
    assert load_api_key({}) == ""
    with pytest.raises(SystemExit):
        load_api_key({"LUMA_API_KEY_FILE": str(tmp_path / "missing")})


def test_allowed_hosts_include_bind_address_and_extras_with_port():
    hosts = allowed_hosts({"LUMA_MCP_ALLOWED_HOSTS": "nas, nas.lan"}, "192.168.1.62", 8765)
    for h in ("192.168.1.62", "192.168.1.62:8765", "nas:8765", "nas.lan:8765", "localhost:8765"):
        assert h in hosts
    assert not any(h.startswith("0.0.0.0") for h in allowed_hosts({}, "0.0.0.0", 8765))


# ---------------------------------------------------------------- title matching

from luma_mcp.server import norm_title, split_title_year  # noqa: E402


def test_title_normalisation():
    assert split_title_year("Bluey (2018)") == ("Bluey", 2018)
    assert split_title_year("1917") == ("1917", None)          # a title that is only a year
    assert split_title_year("(2018)") == ("(2018)", None)
    assert norm_title("Bluey (2018)") == norm_title("Bluey")
    assert norm_title("Alien³") == norm_title("Alien3")
    assert norm_title("The Lord of the Rings: The Two Towers") == norm_title("Lord of the Rings - The Two Towers")
    assert norm_title("Amélie") == norm_title("Amelie")
    assert norm_title("Fast & Furious") == norm_title("Fast and Furious")
    assert norm_title("Bluey") != norm_title("Bluey Minisodes")


def test_find_title_matches_plex_title_with_year_suffix():
    """Plex 'Bluey (2018)' is TMDb 'Bluey' 2018, but not TMDb 'Bluey' 1976."""
    server, fake = make({
        ("GET", "/api/tmdb/match-search"): (200, {"results": [
            {"tmdb_id": 82728, "media_type": "tv", "title": "Bluey", "year": "2018"},
            {"tmdb_id": 13869, "media_type": "tv", "title": "Bluey", "year": "1976"},
            {"tmdb_id": 256953, "media_type": "tv", "title": "Bluey Minisodes", "year": "2024"},
        ]}),
        FAST: (200, {"results": [{"rating_key": "91797", "title": "Bluey (2018)", "year": 2018,
                                  "media_type": "show"}]}),
    })
    out = run(server, "find_title", query="Bluey")["results"]
    assert out[0]["in_library"] is True and out[0]["rating_key"] == "91797"
    assert out[1]["in_library"] is False
    assert out[2]["in_library"] is False
    searches = [c for c in fake.calls if c.url.path == "/api/library/search/fast"]
    assert len(searches) == 1                      # one search covers every "Bluey..." result


def test_find_title_searches_separately_for_differently_titled_results():
    def fast(req):
        if req.url.params["q"] == "The Lord of the Rings: The Fellowship of the Ring":
            return 200, {"results": [{"rating_key": "5", "media_type": "movie", "year": 2001,
                                      "title": "The Lord of the Rings: The Fellowship of the Ring"}]}
        return 200, {"results": []}

    server, fake = make({
        ("GET", "/api/tmdb/match-search"): (200, {"results": [
            {"tmdb_id": 120, "media_type": "movie", "year": "2001",
             "title": "The Lord of the Rings: The Fellowship of the Ring"}]}),
        FAST: fast,
    })
    out = run(server, "find_title", query="lotr")["results"]
    assert out[0]["in_library"] is True and out[0]["rating_key"] == "5"
    assert len([c for c in fake.calls if c.url.path == "/api/library/search/fast"]) == 2


def test_find_title_does_not_match_across_media_types():
    server, _ = make({
        ("GET", "/api/tmdb/match-search"): (200, {"results": [
            {"tmdb_id": 1, "media_type": "movie", "title": "Fargo", "year": "1996"},
            {"tmdb_id": 2, "media_type": "tv", "title": "Fargo", "year": "2014"}]}),
        FAST: (200, {"results": [{"rating_key": "9", "title": "Fargo", "year": 2014, "media_type": "show"}]}),
    })
    movie, show = run(server, "find_title", query="Fargo")["results"]
    assert movie["in_library"] is False and show["in_library"] is True


def test_year_suffix_decides_when_plex_year_is_missing():
    server, _ = make({
        ("GET", "/api/tmdb/match-search"): (200, {"results": [
            {"tmdb_id": 438631, "media_type": "movie", "title": "Dune", "year": "2021"}]}),
        FAST: (200, {"results": [{"rating_key": "1", "title": "Dune (1984)"}]}),
    })
    assert run(server, "find_title", query="Dune")["results"][0]["in_library"] is False


def test_search_library_strips_year_suffix_from_titles():
    server, _ = make({FAST: (200, {"results": [
        {"rating_key": "91797", "title": "Bluey (2018)", "year": 2018, "media_type": "show"},
        {"rating_key": "2", "title": "1917", "year": 2019, "media_type": "movie"},
        {"rating_key": "3", "title": "Halloween (1978)", "year": 2018, "media_type": "movie"},
    ]})})
    rows = run(server, "search_library", query="x")["results"]
    assert rows[0]["title"] == "Bluey" and rows[0]["year"] == 2018
    assert rows[1]["title"] == "1917"
    assert rows[2]["title"] == "Halloween (1978)"   # suffix disagrees with year: leave it alone


def test_get_library_titles_pages_both_kinds_sorted():
    def fast(req):
        if req.url.params["media_type"] == "movie":
            return 200, {"results": [{"rating_key": "2", "title": "Zodiac", "year": 2007, "media_type": "movie"},
                                     {"rating_key": "1", "title": "Alien", "year": 1979, "media_type": "movie",
                                      "thumb": "/t"}]}
        return 200, {"results": [{"rating_key": "3", "title": "Bluey (2018)", "year": 2018, "media_type": "show"}]}

    server, _ = make({FAST: fast})
    p1 = run(server, "get_library_titles", limit=2)
    assert [t["title"] for t in p1["titles"]] == ["Alien", "Bluey"]
    assert p1["total"] == 3 and p1["next_offset"] == 2 and "thumb" not in p1["titles"][0]
    p2 = run(server, "get_library_titles", offset=2, limit=2)
    assert [t["title"] for t in p2["titles"]] == ["Zodiac"] and "next_offset" not in p2


def test_titles_are_an_error_not_an_empty_library_while_luma_is_loading():
    """Right after a restart: local voice keeps its old titles and asks again, instead of taking none."""
    state = {"ready": False}

    def fast(req):
        rows = [{"rating_key": "1", "title": "Alien", "year": 1979, "media_type": "movie"}]
        show = req.url.params["media_type"] == "show"
        return 200, {"results": rows if state["ready"] and not show else [], "index_initialized": state["ready"]}

    server, _ = make({FAST: fast})
    with pytest.raises(Exception, match="still loading"):
        run(server, "get_library_titles")
    state["ready"] = True                      # the empty answer was not kept
    assert [t["title"] for t in run(server, "get_library_titles")["titles"]] == ["Alien"]


def test_tv_calendar():
    server, fake = make({("GET", "/api/settings/tv/calendar"): (200, {"episodes": [
        {"show": "B", "season": 1, "episode": 2, "title": "Two", "air_date": "2026-12-10",
         "airstamp": "2026-12-11T01:00:00+00:00", "downloaded": False, "monitored": True, "tmdb_id": 2},
        {"show": "A", "season": 3, "episode": 1, "title": "One", "air_date": "2026-12-09",
         "airstamp": "2026-12-10T01:00:00+00:00", "downloaded": True, "monitored": True, "tmdb_id": 1},
    ]})})
    eps = run(server, "get_tv_calendar", days=7)["episodes"]
    assert [e["series_title"] for e in eps] == ["A", "B"]
    assert eps[0] == {"series_title": "A", "season": 3, "episode": 1, "episode_title": "One",
                      "air_date_local": "2026-12-09", "air_date_utc": "2026-12-10T01:00:00+00:00",
                      "has_file": True, "monitored": True, "tmdb_id": 1}
    assert fake.last("/api/settings/tv/calendar").url.params["days"] == "7"


def _versions_luma():
    rows = [
        {"rating_key": "84382", "title": "Oppenheimer", "year": 2023, "media_type": "movie",
         "tmdb_id": 872585, "section_name": "4K Movies"},
        {"rating_key": "27", "title": "Oppenheimer", "year": 2023, "media_type": "movie",
         "tmdb_id": 872585, "section_name": "Recently Released"},
        {"rating_key": "5", "title": "Gattaca", "year": 1997, "media_type": "movie",
         "tmdb_id": 782, "section_name": "Movies"},
    ]

    def fast(req):
        kind = req.url.params.get("media_type")
        return 200, {"results": [r for r in rows if kind in (None, r["media_type"])]}

    def info(height, kbps, size, path, video="1080p (H.264)"):
        return 200, {"versions": [{"height": height, "bitrate_kbps": kbps, "parts": [
            {"path": path, "size_bytes": size, "video_streams": [{"display": video}]}]}]}

    return {
        ("GET", "/api/library/search/fast"): fast,
        ("GET", "/api/plex/file-info/84382"): info(2160, 65865, 89_100_999_892,
                                                   "/Media/Video/4K/Oppenheimer (2023)/Oppenheimer (2023).mkv",
                                                   "4K (HEVC Main 10 HDR)"),
        ("GET", "/api/plex/file-info/27"): info(1080, 4394, 5_900_000_000,
                                                "/Media/Video/Recently Released/Oppenheimer (2023)/Oppenheimer (2023).mkv"),
        ("GET", "/api/plex/file-info/5"): info(816, 4192, 4_300_000_000, "/Media/Video/Movies/Gattaca (1997)/Gattaca.mp4"),
        ("POST", "/api/bot/play"): (200, {"success": True, "rating_key": "5"}),
    }


def test_get_versions_labels_and_orders_copies():
    server, _ = make(_versions_luma())
    vs = run(server, "get_versions", title="Oppenheimer")["versions"]
    assert [(v["rating_key"], v["quality"], v["size_gb"]) for v in vs] == [
        ("84382", "4K remux · HDR", 89.1), ("27", "1080p encode", 5.9)]
    assert vs[0]["library"] == "4K Movies"


def test_quality_label_rules():
    from luma_mcp.server import quality_label
    assert quality_label(1080, 36881, "/Full Rips/Dune (1984).mkv", "Full Rips", "")["quality"] == "1080p remux"
    assert quality_label(1080, 9000, "/Other/X.REMUX.mkv", "Other", "")["quality"] == "1080p remux"
    assert quality_label(816, 4192, "/Media/Video/Movies/X/X.mp4", "Movies", "")["quality"] == "1080p encode"
    assert quality_label(1080, 4394, "/Media/Video/Recently Released/X/X.mkv", "Recently Released", "")["quality"] \
        == "1080p encode"
    assert quality_label(2160, 20000, "/Media/Video/4K/X/X.mkv", "4K Movies", "DoVi/HDR10")["quality"] \
        == "4K remux · Dolby Vision"
    assert quality_label(1080, 9000, "/Other/X.mkv", "Other", "")["quality"] == "1080p encode"


def test_play_by_title_with_several_versions_asks_instead_of_playing():
    server, fake = make(_versions_luma())
    out = run(server, "play", title="Oppenheimer", room="Family Room")
    assert out["needs_choice"] is True and len(out["versions"]) == 2
    assert not [c for c in fake.calls if c.url.path == "/api/bot/play"]
    out = run(server, "play", title="Gattaca", room="Family Room")
    assert json.loads(fake.last("/api/bot/play").content)["rating_key"] == "5"
