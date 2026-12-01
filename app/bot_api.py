"""Luma Bot convenience API.

Thin wrappers that resolve room-by-name / title-search, then invoke the SAME
underlying SPA routes in-process (via Flask test_client — not HTTP self-call,
which would deadlock the single-threaded app.run server):

  POST /api/plex/playqueue
  POST /api/player/play
  POST /api/watchlist          (movie download / ensure + search)
  POST /api/tv/watchlist       (TV download)
  GET  /api/settings/rooms
  GET  /api/library/search/fast  (preferred for title checks)
  GET  /api/library/search       (Plex live fallback)

Do not invent alternate playback/download behavior here.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from flask import Flask, g, jsonify, request

from app.bot_resolve import (
    clarify_message,
    parse_voice_query,
    public_candidate,
    ready_message,
    resolve_candidates,
)

logger = logging.getLogger(__name__)

# Lazy-loaded from main at init time
_LUMA_SESSION_COOKIE = None
_INSTALL_SECRETS = None


def _forward_environ_headers() -> Dict[str, str]:
    """Preserve the caller's auth when fanning out to SPA routes via test_client.
    
    SECURITY: Never inject the server's SERVICE_API_KEY on behalf of a caller.
    Pass the caller's own identity (X-API-Key or session cookie) through unchanged.
    """
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    
    # Pass through caller's API key if present (do NOT add server's key)
    incoming_key = request.headers.get("X-API-Key")
    if incoming_key:
        headers["X-API-Key"] = incoming_key
    
    # Pass through caller's session cookie if present
    cookie_name = _LUMA_SESSION_COOKIE or "luma_session"
    token = request.cookies.get(cookie_name)
    if token:
        headers["Cookie"] = f"{cookie_name}={token}"
    
    return headers


def _local(app: Flask, method: str, path: str, json_body: Optional[dict] = None):
    """In-process call to an existing route (same view code as the SPA)."""
    client = app.test_client()
    headers = _forward_environ_headers()
    return client.open(
        path,
        method=method,
        json=json_body,
        headers=headers,
    )


def _require_user():
    user = getattr(g, "current_user", None)
    if not user:
        return jsonify({
            "success": False,
            "error": "Authentication required",
            "message": "I couldn't authenticate with Luma.",
        }), 401
    return None


def _bot_error(message: str, status: int, **extra):
    """JSON error payload with a short spoken message for voice assistants."""
    body = {
        "success": False,
        "ok": False,
        "status": extra.pop("voice_status", "error"),
        "error": extra.pop("error", message),
        "message": message,
    }
    body.update(extra)
    return jsonify(body), status


def _is_show(media_type: Optional[str]) -> bool:
    return (media_type or "").lower() in ("show", "tv", "series")


def _spoken_play_message(ok: bool, title: str, room_name: str,
                         next_episode: Optional[Dict] = None,
                         fallback: Optional[str] = None) -> str:
    room_label = room_name or "that room"
    title_label = title or "that"
    if ok:
        if next_episode and next_episode.get("season") is not None and next_episode.get("episode") is not None:
            return (
                f"Playing {title_label}, season {next_episode['season']} "
                f"episode {next_episode['episode']}, in {room_label}."
            )
        return f"Playing {title_label} in {room_label}."
    if fallback:
        return fallback
    return f"I couldn't play {title_label} in {room_label}."


def _fuzzy_room(rooms: List[Dict], name: str) -> Optional[Dict]:
    if not rooms or not name:
        return None
    q = name.lower().strip()
    for r in rooms:
        if (r.get("name") or "").lower() == q:
            return r
    for r in rooms:
        n = (r.get("name") or "").lower()
        if q in n or n in q:
            return r
    return None


def _prefer_plex_target(room: Dict) -> Tuple[Optional[Dict], Optional[Dict]]:
    """Match SPA PlaybackModal preference: device with a plex service."""
    devices = room.get("devices") or []
    for dev in devices:
        if not isinstance(dev, dict):
            continue
        for svc in (dev.get("services") or []):
            if isinstance(svc, dict) and svc.get("type") == "plex":
                return dev, svc
    if devices and isinstance(devices[0], dict):
        dev = devices[0]
        svcs = [s for s in (dev.get("services") or []) if isinstance(s, dict)]
        return dev, (svcs[0] if svcs else None)
    return None, None


def _fetch_rooms(app: Flask) -> List[Dict]:
    resp = _local(app, "GET", "/api/settings/rooms")
    if resp.status_code != 200:
        logger.warning("bot rooms fetch failed: %s %s", resp.status_code, resp.get_data(as_text=True)[:200])
        return []
    return (resp.get_json() or {}).get("rooms") or []


def _library_search(app: Flask, query: str) -> Dict[str, Any]:
    """Fast in-memory library lookup via /api/library/search/fast.

    Falls back to the slower Plex live /api/library/search only if the fast
    index is unavailable. Target: one quick round trip (<1s) for do-I-have-X.
    """
    resp = _local(app, "GET", f"/api/library/search/fast?q={quote(query)}&limit=50")
    if resp.status_code == 200:
        data = resp.get_json() or {}
        results = data.get("results") or []
        movies: List[Dict[str, Any]] = []
        tv_shows: List[Dict[str, Any]] = []
        results_ordered: List[Dict[str, Any]] = []
        for r in results:
            thumb = r.get("thumb")
            item = {
                "rating_key": r.get("rating_key"),
                "ratingKey": r.get("rating_key"),
                "title": r.get("title"),
                "year": r.get("year"),
                "type": "movie" if r.get("media_type") == "movie" else "show",
                "media_type": r.get("media_type"),
                "library_name": r.get("section_name"),
                "section_name": r.get("section_name"),
                "section_id": r.get("section_id"),
                "content_rating": r.get("content_rating"),
                "genres": r.get("genres") or [],
                "viewCount": r.get("viewCount") or 0,
                "tmdb_id": r.get("tmdb_id"),
                "thumb": thumb,
                "poster_url": ("/api/img/plex?url=" + thumb) if thumb else None,
            }
            results_ordered.append(item)
            if r.get("media_type") == "show":
                tv_shows.append(item)
            else:
                movies.append(item)
        return {
            "results": results_ordered,
            "movies": movies,
            "tv_shows": tv_shows,
            "elapsed_ms": data.get("elapsed_ms"),
            "index_size": data.get("index_size"),
            "search_time": "fast",
        }

    logger.warning(
        "fast library search unavailable (%s) -- falling back to /api/library/search",
        resp.status_code,
    )
    resp = _local(app, "GET", f"/api/library/search?q={quote(query)}")
    if resp.status_code != 200:
        return {"movies": [], "tv_shows": [], "error": f"search HTTP {resp.status_code}"}
    data = resp.get_json() or {}
    data["search_time"] = "plex"
    if not data.get("results"):
        data["results"] = list(data.get("movies") or []) + list(data.get("tv_shows") or [])
    return data
def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _search_items(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    if data.get("results"):
        return list(data["results"])
    return list(data.get("movies") or []) + list(data.get("tv_shows") or [])


def _resolve_title(
    app: Flask,
    title: str,
    *,
    media_type: Optional[str] = None,
    shuffle: bool = False,
) -> Dict[str, Any]:
    parsed = parse_voice_query(title)
    data = _library_search(app, parsed.get("query") or title)
    items = _search_items(data)
    return resolve_candidates(
        items,
        title,
        shuffle=shuffle,
        media_type=media_type,
        parsed=parsed,
    )


def _work_as_item(work: Dict[str, Any], version: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    version = version or ((work.get("versions") or [None])[0])
    if not work or not version:
        return None
    return {
        "title": work.get("title"),
        "year": work.get("year"),
        "type": work.get("media_type"),
        "media_type": work.get("media_type"),
        "rating_key": version.get("rating_key"),
        "library_name": version.get("library"),
        "library": version.get("library"),
        "label": work.get("label"),
        "version_label": version.get("label"),
    }


def _pick_library_item(
    app: Flask,
    query: str,
    media_type: Optional[str] = None,
    shuffle: bool = False,
) -> Optional[Dict]:
    """Pick the preferred copy of the best work for a spoken/typed title."""
    resolved = _resolve_title(app, query, media_type=media_type, shuffle=shuffle)
    if resolved.get("status") not in ("ready", "clarify"):
        return None
    work = resolved.get("chosen") or ((resolved.get("candidates") or [None])[0])
    version = resolved.get("version")
    return _work_as_item(work, version)


def _lookup_room(
    rooms: List[Dict],
    room_name: str = "",
    room_id: Optional[str] = None,
) -> Tuple[Optional[Dict], Optional[Tuple[Any, int]]]:
    """Return (room, error_response) after validating a required room."""
    if not room_name and not room_id:
        return None, _bot_error(
            "I need a room name to play that.",
            400,
            error="room or room_id is required",
        )
    room = None
    if room_id:
        room = next((r for r in rooms if r.get("id") == room_id), None)
    if not room and room_name:
        room = _fuzzy_room(rooms, room_name)
    if room:
        return room, None
    if not rooms:
        return None, _bot_error(
            "I don't have any rooms set up yet.",
            404,
            error="No rooms configured / room not found",
        )
    if room_name:
        return None, _bot_error(
            f"I couldn't find a room called {room_name}.",
            404,
            error="No rooms configured / room not found",
        )
    return None, _bot_error(
        "I couldn't find that room.",
        404,
        error="No rooms configured / room not found",
    )


def _resolve_payload(
    resolved: Dict[str, Any],
    *,
    room: Optional[Dict] = None,
    shuffle: bool = False,
    playing: bool = False,
) -> Dict[str, Any]:
    status = resolved.get("status") or "error"
    candidates = [public_candidate(w) for w in (resolved.get("candidates") or [])]
    room_name = (room or {}).get("name") or ""
    payload: Dict[str, Any] = {
        "ok": status in ("ready", "clarify", "played"),
        "success": status in ("ready", "clarify", "played"),
        "status": status,
        "room": room_name or None,
        "shuffle": bool(shuffle),
        "candidates": candidates,
    }
    if status == "ready":
        work = resolved.get("chosen") or (resolved.get("candidates") or [None])[0]
        version = resolved.get("version") or ((work or {}).get("versions") or [None])[0]
        payload["message"] = ready_message(work or {}, version or {}, room_name, playing=playing)
        if work and version:
            payload["title"] = work.get("title")
            payload["year"] = work.get("year")
            payload["media_type"] = work.get("media_type")
            payload["rating_key"] = version.get("rating_key")
            payload["library"] = version.get("library")
            payload["label"] = work.get("label")
    elif status == "clarify":
        payload["message"] = clarify_message(resolved.get("candidates") or [])
    elif status == "not_found":
        query = resolved.get("query") or "that"
        payload["ok"] = False
        payload["success"] = False
        payload["message"] = f"I couldn't find {query} in your library."
        payload["error"] = payload["message"]
    else:
        payload["ok"] = False
        payload["success"] = False
        payload["message"] = "I couldn't find that in your library."
        payload["error"] = payload["message"]
    return payload


def register_bot_routes(app: Flask, session_cookie: str = "luma_session", install_secrets: dict = None) -> None:
    """Attach /api/bot/* routes onto the Flask app."""
    global _LUMA_SESSION_COOKIE, _INSTALL_SECRETS
    _LUMA_SESSION_COOKIE = session_cookie
    _INSTALL_SECRETS = install_secrets or {}

    @app.route("/api/bot/rooms", methods=["GET"])
    def bot_rooms():
        """List rooms/devices/services (same data as GET /api/settings/rooms)."""
        err = _require_user()
        if err:
            return err
        rooms = _fetch_rooms(app)
        return jsonify({"success": True, "rooms": rooms})

    @app.route("/api/bot/search", methods=["GET"])
    def bot_search():
        """Fast library title check -- wraps GET /api/library/search/fast.

        Query: q=title. Returns {success, movies, tv_shows, elapsed_ms, search_time}.
        Prefer this (or /api/bot/library) for do-I-have-X -- target <1s.
        """
        err = _require_user()
        if err:
            return err
        q = (request.args.get("q") or request.args.get("title") or "").strip()
        if not q:
            return jsonify({"success": False, "error": "q is required"}), 400
        data = _library_search(app, q)
        return jsonify({"success": True, **data})

    @app.route("/api/bot/library", methods=["GET"])
    def bot_library():
        """Thin alias for fast ownership lookup. Query: title= or q=.

        Same payload as /api/bot/search. Use for instant do-I-have-X.
        """
        err = _require_user()
        if err:
            return err
        q = (request.args.get("title") or request.args.get("q") or "").strip()
        if not q:
            return jsonify({"success": False, "error": "title or q is required"}), 400
        data = _library_search(app, q)
        owned = bool(data.get("movies") or data.get("tv_shows"))
        return jsonify({"success": True, "owned": owned, "title": q, **data})


    @app.route("/api/bot/resolve", methods=["POST"])
    def bot_resolve():
        """Resolve a spoken title to a ready copy or clarification candidates.

        Never starts playback. Body: {title, room, shuffle, media_type}.
        """
        err = _require_user()
        if err:
            return err

        body = request.get_json(silent=True) or {}
        title = (body.get("title") or "").strip()
        media_type = body.get("media_type")
        room_name = (body.get("room") or body.get("room_name") or "").strip()
        room_id = body.get("room_id")
        shuffle = _as_bool(body.get("shuffle", False))

        if not title:
            return _bot_error(
                "I need a show or movie title to play.",
                400,
                error="title is required",
            )

        rooms = _fetch_rooms(app)
        room, room_err = _lookup_room(rooms, room_name, room_id)
        if room_err:
            return room_err

        resolved = _resolve_title(app, title, media_type=media_type, shuffle=shuffle)
        payload = _resolve_payload(resolved, room=room, shuffle=shuffle, playing=False)
        http = 200 if payload.get("status") in ("ready", "clarify") else 404
        if payload.get("status") == "error":
            http = 400
        return jsonify(payload), http

    @app.route("/api/bot/play", methods=["POST"])
    def bot_play():
        """Play or shuffle media in a room — SPA-equivalent orchestration.

        Body:
          rating_key  int|str   (optional if title given)
          title       str       library search query (optional if rating_key)
          media_type  'movie'|'show'  hint for title resolve
          room        str       room name, e.g. "Living Room" (or room_id)
          room_id     str       optional explicit id
          device_id   str       optional; else prefer plex-capable device
          service_id  str       optional; else prefer plex service
          shuffle     bool      if true: POST /api/plex/playqueue then play with pq id
          confirm_ambiguous bool  if true, do not auto-play when multiple works
                                  or library versions match; return status=clarify
          resume      bool      forwarded to /api/player/play
          resume_offset int     ms

        Calls the same /api/plex/playqueue + /api/player/play the SPA uses.
        """
        err = _require_user()
        if err:
            return err

        body = request.get_json(silent=True) or {}
        rating_key = body.get("rating_key")
        if _blank(rating_key):
            rating_key = None
        title = (body.get("title") or "").strip()
        media_type = body.get("media_type")
        room_name = (body.get("room") or body.get("room_name") or "").strip()
        room_id = body.get("room_id")
        device_id = body.get("device_id")
        service_id = body.get("service_id")
        shuffle = _as_bool(body.get("shuffle", False))
        confirm_ambiguous = _as_bool(body.get("confirm_ambiguous", False))
        resume = _as_bool(body.get("resume", False))
        resume_offset = int(body.get("resume_offset") or 0)

        rooms = _fetch_rooms(app)
        room, room_err = _lookup_room(rooms, room_name, room_id)
        if room_err:
            return room_err

        resolved_title = title
        chosen_work = None
        chosen_version = None
        if not rating_key:
            if not title:
                return _bot_error("I need a show or movie title to play.", 400,
                                  error="rating_key or title is required")
            if confirm_ambiguous:
                resolved = _resolve_title(app, title, media_type=media_type, shuffle=shuffle)
                if resolved.get("status") != "ready":
                    payload = _resolve_payload(resolved, room=room, shuffle=shuffle, playing=False)
                    http = 200 if payload.get("status") == "clarify" else 404
                    return jsonify(payload), http
                chosen_work = resolved.get("chosen")
                chosen_version = resolved.get("version")
                item = _work_as_item(chosen_work, chosen_version)
            else:
                hint = media_type or ("show" if shuffle else None)
                item = _pick_library_item(app, title, media_type=hint, shuffle=shuffle)
            if not item:
                return _bot_error(f'I couldn\'t find {title} in your library.', 404,
                                  error=f'No library match for "{title}"',
                                  voice_status="not_found")
            rating_key = item.get("rating_key") or item.get("ratingKey")
            resolved_title = item.get("label") or item.get("title") or title
            if not media_type:
                media_type = item.get("media_type") or item.get("type")
            if not chosen_work:
                chosen_work = {
                    "title": item.get("title") or title,
                    "year": item.get("year"),
                    "media_type": media_type,
                    "label": item.get("label") or item.get("title") or title,
                }
            if not chosen_version:
                chosen_version = {
                    "rating_key": rating_key,
                    "library": item.get("library_name") or item.get("library"),
                    "label": item.get("version_label") or item.get("library_name"),
                }

        if not rating_key:
            return _bot_error("I couldn't find that in your library.", 404,
                              error="Could not resolve rating_key",
                              voice_status="not_found")

        room_id = room.get("id")
        device, service = _prefer_plex_target(room)
        if device_id:
            device = next(
                (d for d in (room.get("devices") or []) if d.get("id") == device_id),
                device,
            )
            if device:
                for svc in (device.get("services") or []):
                    if service_id and svc.get("id") == service_id:
                        service = svc
                        break
                    if not service_id and svc.get("type") == "plex":
                        service = svc
        if not device_id and device:
            device_id = device.get("id")
        if not service_id and service:
            service_id = service.get("id")
        client_ip = (device or {}).get("host") or ""

        next_episode = None
        if _is_show(media_type) and not shuffle:
            from app.voice_service import resolve_next_unwatched_episode
            from app.plex_service import plex_service
            next_episode = resolve_next_unwatched_episode(plex_service, rating_key)
            ep_rk = (next_episode or {}).get("rating_key") or (next_episode or {}).get("ratingKey")
            if ep_rk:
                rating_key = ep_rk

        play_queue_id = None
        pq_meta = None
        if shuffle:
            rk_val = int(rating_key) if str(rating_key).isdigit() else rating_key
            pq_resp = _local(
                app,
                "POST",
                "/api/plex/playqueue",
                {"rating_key": rk_val, "shuffle": True},
            )
            pq_meta = pq_resp.get_json(silent=True) or {"success": False, "error": pq_resp.get_data(as_text=True)[:300]}
            if pq_resp.status_code >= 400 or not (pq_meta or {}).get("success"):
                pq_err = (pq_meta or {}).get("error") or f"playqueue HTTP {pq_resp.status_code}"
                return _bot_error(
                    f"I couldn't shuffle {resolved_title or 'that'} in {room.get('name') or 'that room'}.",
                    502,
                    error=pq_err,
                    playqueue=pq_meta,
                )
            play_queue_id = pq_meta.get("play_queue_id")

        rk_val = int(rating_key) if str(rating_key).isdigit() else rating_key
        play_body: Dict[str, Any] = {
            "rating_key": rk_val,
            "room_id": room_id,
            "client_ip": client_ip,
            "resume_offset": resume_offset,
        }
        if device_id:
            play_body["device_id"] = device_id
        if service_id:
            play_body["service_id"] = service_id
        if play_queue_id is not None:
            play_body["play_queue_id"] = play_queue_id
        if resume:
            play_body["resume"] = True

        play_resp = _local(app, "POST", "/api/player/play", play_body)
        play_meta = play_resp.get_json(silent=True) or {"success": False, "message": play_resp.get_data(as_text=True)[:300]}

        ok = play_resp.status_code < 400 and bool(play_meta.get("success", True))
        status = 200 if ok else (play_resp.status_code if play_resp.status_code >= 400 else 502)
        play_fallback = None if ok else (play_meta.get("message") or play_meta.get("error"))
        message = _spoken_play_message(
            ok,
            resolved_title,
            room.get("name") or "",
            next_episode=next_episode,
            fallback=play_fallback if (play_fallback and " " in str(play_fallback)) else None,
        )
        if ok and chosen_work and not next_episode:
            message = ready_message(
                chosen_work,
                chosen_version or {},
                room.get("name") or "",
                playing=True,
            )
        payload = {
            "ok": ok,
            "success": ok,
            "status": "played" if ok else "error",
            "title": (chosen_work or {}).get("title") or resolved_title,
            "year": (chosen_work or {}).get("year"),
            "label": (chosen_work or {}).get("label") or resolved_title,
            "library": (chosen_version or {}).get("library"),
            "rating_key": str(rating_key),
            "media_type": media_type,
            "room": room.get("name"),
            "room_id": room_id,
            "device_id": device_id,
            "service_id": service_id,
            "client_ip": client_ip,
            "shuffle": shuffle,
            "play_queue_id": play_queue_id,
            "playqueue": pq_meta,
            "play": play_meta,
            "message": message,
        }
        if next_episode:
            payload["next_episode"] = next_episode
        if not ok:
            payload["error"] = play_meta.get("error") or play_meta.get("message") or message
        return jsonify(payload), status

    @app.route("/api/bot/watch-game", methods=["POST"])
    def bot_watch_game():
        """Tune a sports game in a room via Game Day (sports-hub).

        Body: team, room, league?, confirm_ambiguous?, game_id?, channel_index?,
        network?, game_label?, dry_run?. dry_run=true never POSTs Watch on TV.
        """
        err = _require_user()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        rooms = _fetch_rooms(app)
        room, room_err = _lookup_room(
            rooms,
            (body.get("room") or body.get("room_name") or "").strip(),
            body.get("room_id"),
        )
        if room_err:
            return room_err
        from app.bot_watch_game import handle_watch_game
        payload, status = handle_watch_game(body, room)
        return jsonify(payload), status

    @app.route("/api/bot/watch-channel", methods=["POST"])
    def bot_watch_channel():
        """Tune a Live TV channel in a room via tv-guide + Game Day (sports-hub).

        Body: channel?, room, channel_index?, channel_label?, confirm_ambiguous?,
        dry_run?. dry_run=true never POSTs Watch on TV.
        """
        err = _require_user()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        rooms = _fetch_rooms(app)
        room, room_err = _lookup_room(
            rooms,
            (body.get("room") or body.get("room_name") or "").strip(),
            body.get("room_id"),
        )
        if room_err:
            return room_err
        from app.bot_watch_channel import handle_watch_channel
        payload, status = handle_watch_channel(body, room)
        return jsonify(payload), status

    @app.route("/api/bot/download", methods=["POST"])
    def bot_download():
        """Queue media into the library the same way the SPA Download button does.

        Movies → POST /api/watchlist
        TV     → POST /api/tv/watchlist when media_type is tv/show/series
        """
        err = _require_user()
        if err:
            return err

        body = request.get_json(silent=True) or {}
        title = (body.get("title") or "").strip()
        tmdb_id = body.get("tmdb_id")
        year = body.get("year")
        profile = body.get("quality_profile") or body.get("profile") or "TFlix"
        media_type = (body.get("media_type") or "movie").lower()

        if not title and not tmdb_id:
            return jsonify({"success": False, "error": "title or tmdb_id is required"}), 400

        if media_type in ("tv", "show", "series"):
            payload: Dict[str, Any] = {
                "title": title or f"TMDb {tmdb_id}",
                "quality_profile": profile,
            }
            if tmdb_id is not None:
                payload["tmdb_id"] = tmdb_id
            if year is not None:
                payload["year"] = year
            if body.get("season") is not None:
                payload["season"] = body.get("season")
            if body.get("episode") is not None:
                payload["episode"] = body.get("episode")
            if body.get("tvdb_id") is not None:
                payload["tvdb_id"] = body.get("tvdb_id")
            resp = _local(app, "POST", "/api/tv/watchlist", payload)
        else:
            payload = {
                "title": title or f"TMDb {tmdb_id}",
                "media_type": "movie",
                "quality_profile": profile,
            }
            if tmdb_id is not None:
                payload["tmdb_id"] = tmdb_id
            if year is not None:
                payload["year"] = year
            resp = _local(app, "POST", "/api/watchlist", payload)

        meta = resp.get_json(silent=True) or {"error": resp.get_data(as_text=True)[:300]}
        ok = resp.status_code < 400 and bool(meta.get("success", resp.status_code < 400))
        return jsonify({
            "success": ok,
            "media_type": media_type,
            "request": payload,
            "result": meta,
            "message": meta.get("message") or meta.get("error"),
        }), (resp.status_code if resp.status_code >= 400 else 200)

    logger.info("Luma Bot API routes registered under /api/bot/*")
