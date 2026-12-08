"""Luma MCP server: library search, lookups, watchlists, downloads and playback.

Every tool is a thin wrapper over an existing Luma /api route (the same ones
the web UI and /api/bot/* use). Responses are trimmed to the fields a model
needs; poster URLs, colors and other UI-only data are dropped.
"""

from __future__ import annotations

import datetime
import asyncio
import re
import time
import unicodedata
from typing import Any, Iterable, Literal, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from .client import LumaClient, LumaError

INSTRUCTIONS = """\
Luma is a self-hosted home for a Plex library, with Radarr (movies), Sonarr (TV),
qBittorrent (downloads) and TMDb (metadata) behind it.

- "Do I have X?" -> search_library (instant, owned items only).
- Anything not owned, or to get a tmdb_id -> find_title, then get_title_details.
- request_download needs media_type and, ideally, a tmdb_id from find_title.
  Check search_library and get_watchlist first so you don't re-request
  something already owned or already wanted.
- Movie watchlist = monitored in Radarr but not yet downloaded. TV watchlist =
  monitored shows that haven't premiered yet.
- Confirm with the user before request_download, remove_from_watchlist or play
  unless they asked for exactly that action.
- Many movies are kept in several versions (4K remux, 1080p remux, encode),
  one per library section. Before play, call get_versions; if there is more
  than one, ask which version (unless the user said, e.g. "in 4K") and play
  that version's rating_key. Likewise ask when two different titles share a
  name (The Office 2001 / The Office (US) 2005) instead of picking one.
"""

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
READ_EXTERNAL = ToolAnnotations(read_only_hint=True, open_world_hint=True)

MediaType = Literal["movie", "tv"]


def _pick(item: Any, keys: Iterable[str]) -> dict:
    """Keep only the listed keys that carry a value."""
    if not isinstance(item, dict):
        return {}
    return {k: item[k] for k in keys if item.get(k) not in (None, "", [], {})}


def _year(value: Any) -> Optional[int]:
    text = str(value or "")[:4]
    return int(text) if text.isdigit() else None


_YEAR_SUFFIX = re.compile(r"\s*[\(\[](\d{4})[\)\]]\s*$")


def split_title_year(title: str) -> tuple[str, Optional[int]]:
    """'Bluey (2018)' -> ('Bluey', 2018). Plex libraries often keep the year
    in the title to tell remakes apart."""
    title = (title or "").strip()
    m = _YEAR_SUFFIX.search(title)
    if m and m.start() > 0:
        return title[: m.start()].strip(), int(m.group(1))
    return title, None


def norm_title(title: str) -> str:
    """Comparable form: no year suffix, accents, punctuation, case or
    leading article. 'The Lord of the Rings: The Fellowship...' and
    'Lord of the Rings - The Fellowship...' compare equal; 'Alien³' == 'Alien3'."""
    base, _ = split_title_year(title)
    base = unicodedata.normalize("NFKD", base)
    base = "".join(c for c in base if not unicodedata.combining(c)).lower()
    base = base.replace("&", " and ")
    base = re.sub(r"[^a-z0-9]+", " ", base).strip()
    return re.sub(r"^(the|a|an) ", "", base)


def clean_library_item(item: dict, keys: Iterable[str]) -> dict:
    """Pick keys, and move a trailing '(YYYY)' out of the title into year."""
    row = _pick(item, keys)
    if "title" in row:
        base, suffix_year = split_title_year(row["title"])
        if suffix_year and (not row.get("year") or abs(int(row["year"]) - suffix_year) <= 1):
            row["title"] = base
            row.setdefault("year", suffix_year)
    return row


def quality_label(height: Any, bitrate_kbps: Any, path: str, library: str, video: str) -> dict:
    """'4K remux', '1080p encode'... The library folder decides first (this
    install: 4K = 4K remux, Full Rips = 1080p remux, Movies and Recently
    Released = encodes). Other folders: the file name, else the bitrate
    (disc-like 30+ Mb/s at 4K, 15+ at 1080p = remux)."""
    try:
        h = int(height or 0)
    except (TypeError, ValueError):
        h = 0
    try:
        mbps = round(float(bitrate_kbps or 0) / 1000, 1)
    except (TypeError, ValueError):
        mbps = 0.0
    # Heights of widescreen crops: 4K 2.40:1 is 1600, 1080p 2.40:1 is 800,
    # 720p 2.40:1 is 534.
    res = "4K" if h >= 1500 else "1080p" if h >= 780 else "720p" if h >= 520 else "SD" if h else ""
    folder = f"{library} {path.rsplit('/', 2)[0] if '/' in path else ''}".lower()
    if re.search(r"\b4k\b|\buhd\b|2160", folder):
        res, remux = "4K", True
    elif re.search(r"full ?rips?", folder):
        res, remux = "1080p", True
    elif re.search(r"recently released|/movies\b|^movies\b", folder):
        res, remux = res if res in ("720p", "SD") else "1080p", False
    else:
        remux = bool(re.search(r"remux|bd ?rip|bdmv|\.iso$", path.lower())) or \
            (mbps >= 30 if h >= 1500 else mbps >= 15 if h >= 780 else False)
    label = " ".join(x for x in (res, "remux" if remux else "encode") if x)
    v = video.lower()
    hdr = "Dolby Vision" if re.search(r"dovi|dolby ?vision|\bdv\b", v) else "HDR" if "hdr" in v else None
    out: dict[str, Any] = {"quality": label + (f" · {hdr}" if hdr else ""), "remux": remux}
    if h:
        out["height"] = h
    if mbps:
        out["bitrate_mbps"] = mbps
    return out


def _clamp(n: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(n)))


LIBRARY_KEYS = ("rating_key", "title", "year", "media_type", "section_name", "genres", "content_rating")


def build_server(client: LumaClient, *, read_only: bool = False) -> MCPServer:
    mcp = MCPServer(
        name="luma",
        title="Luma",
        instructions=INSTRUCTIONS,
        version="0.1.0",
    )

    async def call(coro):
        try:
            return await coro
        except LumaError as exc:
            raise ToolError(str(exc)) from exc

    def match_rows(rows: list[dict], title: str, year: Optional[int], media_type: str) -> list[dict]:
        """Library rows that are this title: same normalised title, same kind,
        year within one."""
        want = norm_title(title)
        kind = "show" if media_type == "tv" else "movie"
        hits = []
        for r in rows:
            if r.get("media_type") and r["media_type"] != kind:
                continue
            if norm_title(r.get("title") or "") != want:
                continue
            have_year = r.get("year") or split_title_year(r.get("title") or "")[1]
            if year and have_year and abs(int(have_year) - year) > 1:
                continue
            hits.append(clean_library_item(r, ("rating_key", "title", "year", "section_name")))
        return hits

    async def library_rows(q: str, media_type: Optional[str] = None, limit: int = 10) -> list[dict]:
        params = {"q": q, "limit": limit}
        if media_type:
            params["media_type"] = "show" if media_type == "tv" else "movie"
        data = await client.get("/api/library/search/fast", params)
        return data.get("results") or []

    async def library_matches(title: str, year: Optional[int], media_type: str) -> list[dict]:
        """Owned Plex items that are this title (one library search)."""
        return match_rows(await library_rows(title, media_type), title, year, media_type)

    # ---------------------------------------------------------------- library

    @mcp.tool(annotations=READ)
    async def search_library(
        query: Optional[str] = None,
        media_type: Optional[MediaType] = None,
        genre: Optional[str] = None,
        year: Optional[int] = None,
        content_rating: Optional[str] = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Search what is already in the Plex library (owned titles only).

        Instant, fuzzy title match. Any filter can be used without a query,
        e.g. genre="Horror", year=1985, content_rating="PG". Returns rating_key
        for each hit (used by play).
        """
        if not any((query, genre, year, content_rating)):
            raise ToolError("Give a query or at least one filter (genre, year, content_rating).")
        params = {
            "q": query,
            "genre": genre,
            "year": year,
            "content_rating": content_rating,
            "media_type": {"movie": "movie", "tv": "show"}.get(media_type or ""),
            "limit": _clamp(limit, 1, 100),
        }
        data = await call(client.get("/api/library/search/fast", params))
        results = [clean_library_item(r, LIBRARY_KEYS) for r in data.get("results") or []]
        out: dict[str, Any] = {"results": results, "count": len(results)}
        if data.get("index_initialized") is False:
            out["note"] = "Luma's library index is still loading; results may be incomplete."
        return out

    @mcp.tool(annotations=READ)
    async def get_recently_added(media_type: Optional[MediaType] = None, limit: int = 20) -> dict[str, Any]:
        """Titles most recently added to the Plex library, newest first."""
        limit = _clamp(limit, 1, 100)
        data = await call(
            client.get("/api/library/recent/cached", {"limit": limit, "type": media_type or ""})
        )
        keys = ("rating_key", "title", "year", "added_at", "library_name", "tmdb_id")
        if media_type:
            items = data.get("movies" if media_type == "movie" else "tv_shows") or data.get("items") or []
            return {"results": [clean_library_item(i, keys) for i in items[:limit]]}
        items = data.get("items") or []
        results = []
        for i in items[:limit]:
            row = clean_library_item(i, keys)
            row["media_type"] = {1: "movie", 2: "tv"}.get(i.get("metadata_type"), "other")
            results.append(row)
        return {"results": results}

    titles_cache: dict[str, tuple[float, list[dict]]] = {}

    async def all_titles(kind: str) -> list[dict]:
        """Every library row of one kind, cached for a minute so paging
        through get_library_titles doesn't re-read the whole library."""
        hit = titles_cache.get(kind)
        if hit and time.monotonic() - hit[0] < 60:
            return hit[1]
        data = await call(client.get(
            "/api/library/search/fast",
            {"media_type": "show" if kind == "tv" else "movie", "limit": 100000},
        ))
        rows = [clean_library_item(r, ("rating_key", "title", "year", "media_type", "tmdb_id", "section_name"))
                for r in data.get("results") or []]
        titles_cache[kind] = (time.monotonic(), rows)
        return rows

    @mcp.tool(annotations=READ)
    async def get_library_titles(
        media_type: Optional[MediaType] = None, offset: int = 0, limit: int = 1000
    ) -> dict[str, Any]:
        """Every title in the library as a compact list (title, year,
        media_type, rating_key, tmdb_id, section_name), sorted by title and
        paged with offset/limit. A movie kept in several versions (4K remux,
        1080p remux, encode) appears once per library section, with one tmdb_id.

        For building a local index (e.g. voice title matching). To answer a
        question about a title, use search_library instead.
        """
        kinds = [media_type] if media_type else ["movie", "tv"]
        rows: list[dict] = []
        for kind in kinds:
            rows += await all_titles(kind)
        rows.sort(key=lambda r: (str(r.get("title", "")).lower(), r.get("year") or 0, str(r.get("rating_key"))))
        offset, limit = max(0, int(offset)), _clamp(limit, 1, 2000)
        page = rows[offset: offset + limit]
        out: dict[str, Any] = {"titles": page, "total": len(rows), "offset": offset}
        if offset + len(page) < len(rows):
            out["next_offset"] = offset + len(page)
        return out

    # ---------------------------------------------------------------- versions

    async def copies_of(rating_key: Optional[str] = None, title: Optional[str] = None,
                        year: Optional[int] = None, media_type: Optional[str] = None) -> list[dict]:
        """Every library row that is the same title as rating_key (or title):
        same tmdb_id, else same normalised title, kind and year."""
        kinds = ["tv" if media_type == "tv" else "movie"] if media_type else ["movie", "tv"]
        rows: list[dict] = []
        for kind in kinds:
            rows += await all_titles(kind)
        if rating_key is not None:
            anchor = next((r for r in rows if str(r.get("rating_key")) == str(rating_key)), None)
            if not anchor:
                return []
        else:
            want = norm_title(title or "")
            hits = [r for r in rows if norm_title(r.get("title") or "") == want
                    and (not year or not r.get("year") or abs(int(r["year"]) - int(year)) <= 1)]
            if not hits:
                return []
            anchor = hits[0]
        if anchor.get("tmdb_id"):
            same = [r for r in rows if r.get("tmdb_id") == anchor["tmdb_id"]
                    and r.get("media_type") == anchor.get("media_type")]
        else:
            same = [r for r in rows if norm_title(r.get("title") or "") == norm_title(anchor.get("title") or "")
                    and r.get("media_type") == anchor.get("media_type") and r.get("year") == anchor.get("year")]
        return same or [anchor]

    async def describe_copy(row: dict) -> list[dict]:
        """One entry per file version of a library item: resolution, remux or
        encode, HDR, size, from Luma's file info."""
        base = {"rating_key": str(row.get("rating_key")), "library": row.get("section_name")}
        try:
            info = await client.get(f"/api/plex/file-info/{int(row['rating_key'])}")
        except (LumaError, ValueError, TypeError):
            info = None
        versions = (info or {}).get("versions") if isinstance(info, dict) else None
        if not versions:
            return [{**base, "quality": row.get("section_name") or "library copy"}]
        out = []
        for i, v in enumerate(versions):
            parts = v.get("parts") or []
            path = (parts[0].get("path") or "") if parts else ""
            size = sum(int(p.get("size_bytes") or 0) for p in parts)
            video = " ".join(str(st.get("display") or "") for p in parts for st in p.get("video_streams") or [])
            out.append({**base, **quality_label(v.get("height"), v.get("bitrate_kbps"), path,
                                                row.get("section_name") or "", video),
                        "size_gb": round(size / 1e9, 1) if size else None,
                        "file": path.rsplit("/", 1)[-1] or None,
                        **({"media_index": i} if len(versions) > 1 else {})})
        return out

    async def versions_of(rating_key: Optional[str] = None, title: Optional[str] = None,
                          year: Optional[int] = None, media_type: Optional[str] = None) -> list[dict]:
        copies = (await copies_of(rating_key, title, year, media_type))[:8]
        found = await asyncio.gather(*(describe_copy(r) for r in copies))
        vs = [v for group in found for v in group]
        vs.sort(key=lambda v: (-(v.get("height") or 0), not v.get("remux"), -(v.get("bitrate_mbps") or 0)))
        return vs

    @mcp.tool(annotations=READ)
    async def get_versions(
        rating_key: Optional[str] = None,
        title: Optional[str] = None,
        year: Optional[int] = None,
        media_type: Optional[MediaType] = None,
    ) -> dict[str, Any]:
        """Every copy of a library title, best first: quality ("4K remux",
        "1080p remux", "1080p encode"...), HDR, size, library section and the
        rating_key that plays it. Give rating_key (from search_library) or a
        title. When there is more than one, ask the user which version to
        play unless they already said (e.g. "in 4K"), then pass that
        version's rating_key to play."""
        if not rating_key and not title:
            raise ToolError("Give a rating_key or a title.")
        vs = await versions_of(rating_key, title, year, media_type)
        if not vs:
            raise ToolError("That title isn't in the library.")
        return {"versions": vs, "count": len(vs)}

    @mcp.tool(annotations=READ)
    async def get_library_stats() -> dict[str, Any]:
        """Counts of movies, shows and episodes in the library."""
        data = await call(client.get("/api/library/stats/cached"))
        return _pick(data, ("total_movies", "total_shows", "total_episodes", "movies", "tv_shows", "cache_info"))

    # ---------------------------------------------------------------- lookups

    @mcp.tool(annotations=READ_EXTERNAL)
    async def find_title(
        query: str, media_type: Optional[MediaType] = None, check_library: bool = True
    ) -> dict[str, Any]:
        """Look up movies or TV shows on TMDb by name, owned or not.

        Use this to get the tmdb_id needed by get_title_details and
        request_download. With check_library, the top results say whether
        the title is already in Plex (in_library).
        """
        query = query.strip()
        if not query:
            raise ToolError("query is required")
        data = await call(client.get("/api/tmdb/match-search", {"query": query, "media_type": media_type}))
        results = [
            _pick(r, ("tmdb_id", "media_type", "title", "year")) for r in (data.get("results") or [])[:10]
        ]
        if check_library and results:
            # One library search for the query covers every result whose title
            # contains it (Luma's search is a substring/fuzzy title match).
            # Only results titled differently ("lotr" -> "The Lord of the
            # Rings...") need a search of their own. Luma's index search takes
            # ~50 ms and its single worker runs them one at a time, so fewer
            # searches is what keeps this fast.
            top = results[:5]
            q_norm = norm_title(query)
            extra_titles = sorted({
                r.get("title", "") for r in top
                if q_norm not in norm_title(r.get("title", ""))
            })
            fetched = await asyncio.gather(
                library_rows(query, limit=50),
                *(library_rows(t) for t in extra_titles),
                return_exceptions=True,
            )
            if not isinstance(fetched[0], BaseException):
                pool = list(fetched[0])
                for rows in fetched[1:]:
                    if not isinstance(rows, BaseException):
                        pool.extend(rows)
                for row in top:
                    hits = match_rows(pool, row.get("title", ""), _year(row.get("year")),
                                      row.get("media_type", "movie"))
                    row["in_library"] = bool(hits)
                    if hits:
                        row["rating_key"] = hits[0].get("rating_key")
        return {"results": results}

    @mcp.tool(annotations=READ_EXTERNAL)
    async def get_title_details(tmdb_id: int, media_type: MediaType) -> dict[str, Any]:
        """Full details for one movie or show by tmdb_id: plot, cast, runtime,
        genres, rating, and whether it is in the library."""
        path = f"/api/movie/{int(tmdb_id)}" if media_type == "movie" else f"/api/tv/{int(tmdb_id)}"
        d = await call(client.get(path))
        out = _pick(d, (
            "title", "name", "original_title", "tagline", "overview", "release_date",
            "first_air_date", "last_air_date", "status", "runtime", "episode_run_time",
            "number_of_seasons", "number_of_episodes", "vote_average", "vote_count",
            "imdb_id", "original_language", "budget", "revenue",
        ))
        out["tmdb_id"] = int(tmdb_id)
        out["media_type"] = media_type
        if d.get("name") and not d.get("title"):
            out["title"] = out.pop("name")
        out["genres"] = [g.get("name") for g in d.get("genres") or [] if isinstance(g, dict)]
        credits = d.get("credits") or {}
        out["cast"] = [
            {"name": c.get("name"), "character": c.get("character")}
            for c in (credits.get("cast") or [])[:10]
        ]
        crew = credits.get("crew") or []
        out["directors"] = [c.get("name") for c in crew if c.get("job") == "Director"]
        if media_type == "tv":
            out["creators"] = [c.get("name") for c in d.get("created_by") or [] if isinstance(c, dict)]
            out["networks"] = [n.get("name") for n in d.get("networks") or [] if isinstance(n, dict)]
            ext = d.get("external_ids") or {}
            if ext.get("tvdb_id"):
                out["tvdb_id"] = ext["tvdb_id"]
            if ext.get("imdb_id"):
                out["imdb_id"] = ext["imdb_id"]
        out = {k: v for k, v in out.items() if v not in (None, "", [], {})}
        title = out.get("title")
        if title:
            year = _year(out.get("release_date") or out.get("first_air_date"))
            try:
                hits = await library_matches(title, year, media_type)
                out["in_library"] = bool(hits)
                if hits:
                    out["rating_key"] = hits[0].get("rating_key")
            except LumaError:
                pass
        return out

    @mcp.tool(annotations=READ_EXTERNAL)
    async def get_trending(media_type: MediaType, limit: int = 20) -> dict[str, Any]:
        """What's trending right now on Trakt, with tmdb_ids (needs Trakt in Luma)."""
        limit = _clamp(limit, 1, 50)
        path = "/api/trakt/movies/trending" if media_type == "movie" else "/api/trakt/shows/trending"
        data = await call(client.get(path, {"limit": limit}))
        if data.get("enabled") is False:
            raise ToolError("Trakt is not connected in Luma Settings.")
        items = data.get("movies" if media_type == "movie" else "shows") or []
        keys = ("title", "year", "tmdb_id", "imdb_id", "tvdb_id", "rating", "watchers", "overview")
        out: dict[str, Any] = {"results": [_pick(i, keys) for i in items[:limit]]}
        if data.get("error"):
            out["error"] = data["error"]
        return out

    # ---------------------------------------------------------------- watchlist / downloads

    @mcp.tool(annotations=READ)
    async def get_watchlist(media_type: Optional[MediaType] = None) -> dict[str, Any]:
        """What Luma is waiting on. Movies: monitored in Radarr, not yet
        downloaded (soonest digital release first). TV: monitored shows that
        haven't premiered. Omit media_type for both."""
        out: dict[str, Any] = {}
        if media_type in (None, "movie"):
            movies = await call(client.get("/api/watchlist"))
            out["movies"] = [
                _pick(m, ("tmdb_id", "title", "year", "quality_profile_name",
                          "digital_release_date", "digital_release_label", "added_date"))
                for m in (movies if isinstance(movies, list) else [])
            ]
        if media_type in (None, "tv"):
            tv = await call(client.get("/api/watchlist/tv"))
            if tv.get("enabled") is False:
                out["tv_note"] = "Sonarr is not connected."
            out["tv"] = [
                _pick(s, ("tmdb_id", "tvdb_id", "title", "year", "premiere_date",
                          "quality_profile_name", "added_date"))
                for s in tv.get("series") or []
            ]
        return out

    @mcp.tool(annotations=READ)
    async def get_downloads() -> dict[str, Any]:
        """Torrents downloading right now in qBittorrent: title, progress,
        speed, ETA and state, most complete first."""
        data = await call(client.get("/api/downloads/queue"))
        rows = []
        for t in data.get("downloads") or []:
            row = _pick(t, ("title", "year", "tmdb_id", "media_type", "eta", "status", "state", "tracker"))
            row["progress_pct"] = round(float(t.get("progress") or 0) * 100, 1)
            row["size_gb"] = round((t.get("size_total") or 0) / 1e9, 2)
            row["speed_mbps"] = round((t.get("speed") or 0) * 8 / 1e6, 1)
            rows.append(row)
        return {"downloads": rows, "count": len(rows)}

    @mcp.tool(annotations=READ)
    async def get_tv_calendar(days: int = 7, limit: int = 50) -> dict[str, Any]:
        """Upcoming TV episodes for the next `days` days: Luma's own TV
        calendar (Luma Test), else Sonarr's."""
        days, limit = _clamp(days, 1, 60), _clamp(limit, 1, 200)
        try:
            native = await client.get("/api/settings/tv/calendar",
                                      {"start": datetime.date.today().isoformat(), "days": min(days, 31)})
        except LumaError:
            native = None
        if isinstance(native, dict) and isinstance(native.get("episodes"), list):
            eps = sorted(native["episodes"], key=lambda e: (e.get("air_date") or "", e.get("airstamp") or ""))
            return {"episodes": [{
                "series_title": e.get("show"), "season": e.get("season"), "episode": e.get("episode"),
                "episode_title": e.get("title"), "air_date_local": e.get("air_date"),
                "air_date_utc": e.get("airstamp"), "has_file": bool(e.get("downloaded")),
                "monitored": e.get("monitored"), "tmdb_id": e.get("tmdb_id"),
            } for e in eps[:limit]]}
        data = await call(
            client.get("/api/sonarr/calendar", {"days": days, "limit": limit})
        )
        if data.get("enabled") is False:
            raise ToolError("Sonarr is not connected in Luma Settings.")
        keys = ("series_title", "season", "episode", "episode_title", "air_date_local",
                "air_date_utc", "network", "has_file", "monitored", "tmdb_id")
        out: dict[str, Any] = {"episodes": [_pick(e, keys) for e in data.get("episodes") or []]}
        if data.get("error"):
            out["error"] = data["error"]
        return out

    @mcp.tool(annotations=READ)
    async def list_rooms() -> dict[str, Any]:
        """Rooms and the playback devices in each (names to pass to play)."""
        data = await call(client.get("/api/bot/rooms"))
        rooms = []
        for r in data.get("rooms") or []:
            devices = []
            for d in r.get("devices") or []:
                if isinstance(d, dict):
                    devices.append({
                        "name": d.get("name"),
                        "id": d.get("id"),
                        "services": sorted({s.get("type") for s in d.get("services") or []
                                            if isinstance(s, dict) and s.get("type")}),
                    })
            rooms.append({"name": r.get("name"), "id": r.get("id"), "devices": devices})
        return {"rooms": rooms}

    if read_only:
        return mcp

    # ---------------------------------------------------------------- actions

    @mcp.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True,
    ))
    async def request_download(
        media_type: MediaType,
        title: str,
        tmdb_id: Optional[int] = None,
        year: Optional[int] = None,
        season: Optional[int] = None,
        episode: Optional[int] = None,
        tvdb_id: Optional[int] = None,
        quality_profile: Optional[str] = None,
    ) -> dict[str, Any]:
        """Add a movie or show to Radarr/Sonarr, monitor it and start a search,
        exactly like the Download button in Luma. Safe to repeat: an existing
        entry is re-monitored and searched again.

        Pass tmdb_id from find_title whenever possible; without it the title
        is resolved by Radarr/Sonarr's own lookup and may pick the wrong one.
        For TV, season (and episode) narrow the grab. quality_profile is a
        Radarr/Sonarr profile name; omit it to use Luma's default.
        """
        body: dict[str, Any] = {"media_type": media_type, "title": title.strip()}
        for key, val in (("tmdb_id", tmdb_id), ("year", year), ("quality_profile", quality_profile)):
            if val is not None:
                body[key] = val
        if media_type == "tv":
            if tmdb_id is None:
                raise ToolError("TV requests need a tmdb_id: look the show up with find_title first.")
            for key, val in (("season", season), ("episode", episode), ("tvdb_id", tvdb_id)):
                if val is not None:
                    body[key] = val
        elif season is not None or episode is not None:
            raise ToolError("season/episode only apply to media_type='tv'.")
        data = await call(client.post("/api/bot/download", body))
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        out = {"success": bool(data.get("success")), "message": data.get("message")}
        out.update(_pick(result, ("action", "already_exists", "profile_name", "search_issued",
                                  "digital_release_date")))
        return {k: v for k, v in out.items() if v is not None}

    @mcp.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False,
    ))
    async def remove_from_watchlist(tmdb_id: int) -> dict[str, Any]:
        """Take a movie off the watchlist by unmonitoring it in Radarr. Keeps the
        Radarr entry and never deletes files. Movies only."""
        data = await call(client.delete(f"/api/watchlist/{int(tmdb_id)}"))
        return _pick(data, ("success", "message", "action", "already_unmonitored"))

    @mcp.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False,
    ))
    async def play(
        title: Optional[str] = None,
        rating_key: Optional[str] = None,
        room: Optional[str] = None,
        media_type: Optional[MediaType] = None,
        shuffle: bool = False,
        resume: bool = False,
    ) -> dict[str, Any]:
        """Start playing a library title on a TV in a room (fuzzy room name;
        the first room if omitted). Give rating_key from search_library or
        get_versions, or a title to resolve. If a title (no rating_key) has
        several versions (4K remux, 1080p remux, encode...), nothing plays:
        the reply has needs_choice and the versions, so ask the user which
        one and call play again with its rating_key. shuffle=true plays a
        show's episodes shuffled; resume=true continues from where it was
        left off."""
        if not title and not rating_key:
            raise ToolError("Give a title or a rating_key.")
        if title and not rating_key:
            try:
                vs = await versions_of(None, title, None, media_type)
            except ToolError:
                vs = []     # can't list versions: let Luma resolve the title
            if len({v["rating_key"] for v in vs}) > 1:
                return {"success": False, "needs_choice": True, "versions": vs,
                        "message": f"{title} is in the library in {len(vs)} versions. "
                                   "Ask which one, then call play with its rating_key."}
            if vs:
                rating_key = vs[0]["rating_key"]
        body: dict[str, Any] = {"shuffle": shuffle, "resume": resume}
        if rating_key:
            body["rating_key"] = str(rating_key)
        if title:
            body["title"] = title
        if room:
            body["room"] = room
        if media_type:
            body["media_type"] = "show" if media_type == "tv" else "movie"
        data = await call(client.post("/api/bot/play", body))
        return _pick(data, ("success", "title", "rating_key", "media_type", "room", "message"))

    return mcp


__all__ = ["build_server"]
