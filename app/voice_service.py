"""
Voice Assistant Service — GPT-powered voice command orchestration.

Uses OpenAI function calling to interpret voice commands and execute
actions against Plex (search, playback, control) via existing services.
"""

from app.err_text import public as _err_public
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool definitions for OpenAI function calling
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "search_library",
            "description": "Search the Plex media library for movies or TV shows by title or keywords. Returns top results with rating keys for playback.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query (movie or show title, keywords)",
                    },
                    "media_type": {
                        "type": "string",
                        "enum": ["movie", "show"],
                        "description": "Filter by media type. Omit to search all.",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_media",
            "description": "Start playing a specific media item in a room. Use the rating_key from search results. For TV shows, use the episode rating key.",
            "parameters": {
                "type": "object",
                "properties": {
                    "rating_key": {
                        "type": "integer",
                        "description": "Plex rating key of the item to play",
                    },
                    "room_name": {
                        "type": "string",
                        "description": "Name of the room to play in (e.g. 'Family Room', 'Bedroom')",
                    },
                    "resume": {
                        "type": "boolean",
                        "description": "Whether to resume from where the user left off",
                    },
                },
                "required": ["rating_key", "room_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_playback",
            "description": "Control current playback: pause, play/resume, stop, skip next, skip previous.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play", "pause", "stop", "next", "previous"],
                        "description": "Playback control action",
                    },
                    "room_name": {
                        "type": "string",
                        "description": "Room name. If omitted, controls the first active session.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "now_playing",
            "description": "Get information about what is currently playing across all rooms.",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_rooms",
            "description": "List all available rooms and their devices.",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
]


def resolve_next_unwatched_episode(plex_service, show_rating_key) -> Optional[Dict[str, Any]]:
    """Return the On Deck / next unwatched episode for a show, or S01E01 if all watched.

    Prefers Plex On Deck for the show. If the show is not on deck, walks
    ``get_show_episodes`` and returns the first episode with viewCount == 0.
    If every episode has been watched (or watch counts are unavailable),
    falls back to the first episode (typically S01E01). Returns None if the
    show has no episodes or Plex is unavailable.
    """
    if show_rating_key is None or show_rating_key == '':
        return None
    try:
        show_rk = int(show_rating_key)
    except (TypeError, ValueError):
        show_rk = show_rating_key

    def _same_show(value) -> bool:
        if value is None or value == '':
            return False
        try:
            return int(value) == int(show_rk)
        except (TypeError, ValueError):
            return str(value) == str(show_rk)

    def _from_item(item: Dict[str, Any], source: str) -> Optional[Dict[str, Any]]:
        rk = item.get('ratingKey', item.get('rating_key'))
        if not rk:
            return None
        return {
            'ratingKey': rk,
            'rating_key': item.get('rating_key', rk),
            'title': item.get('title', ''),
            'season': item.get('season_number', item.get('season')),
            'episode': item.get('episode_number', item.get('episode')),
            'source': source,
        }

    try:
        on_deck = plex_service.get_on_deck(limit=50) or []
    except Exception as exc:
        logger.warning('On-deck lookup failed for show %s: %s', show_rk, exc)
        on_deck = []
    for od in on_deck:
        if _same_show(od.get('show_rating_key') or od.get('grandparentRatingKey')):
            found = _from_item(od, 'on_deck')
            if found:
                return found

    try:
        episodes = plex_service.get_show_episodes(show_rk) or []
    except Exception as exc:
        logger.warning('Episode list failed for show %s: %s', show_rk, exc)
        return None
    if not episodes:
        return None

    first = None
    saw_counts = False
    for ep in episodes:
        if first is None:
            first = ep
        viewed = ep.get('viewCount')
        if viewed is None:
            continue
        saw_counts = True
        try:
            watched = int(viewed) > 0
        except (TypeError, ValueError):
            continue
        if not watched:
            found = _from_item(ep, 'unwatched')
            if found:
                return found

    # All watched, or no view counts available: fall back to the first episode.
    source = 's01e01' if saw_counts else 'first'
    return _from_item(first, source)

