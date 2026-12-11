"""
plex_client_service.py — Plex client discovery and playback control.

Uses the plexapi library (already installed) to discover active Plex
clients and control playback directly, replacing the Home Assistant
media_player middleman.
"""

import logging

from plexapi.server import PlexServer
from plexapi.exceptions import NotFound

logger = logging.getLogger(__name__)


def _plex_server(plex_url: str, plex_token: str) -> PlexServer:
    """Create a PlexServer connection."""
    return PlexServer(plex_url, plex_token, timeout=10)


# ---------------------------------------------------------------------------
# Client discovery
# ---------------------------------------------------------------------------


def get_active_clients(plex_url: str, plex_token: str) -> list[dict]:
    """Discover active Plex clients via PlexServer.clients().

    Returns a list of dicts matching the shape the frontend expects
    (backwards-compatible with the old HA media_player response).
    """
    try:
        server = _plex_server(plex_url, plex_token)
        clients = server.clients()
        result = []
        for client in clients:
            result.append({
                "name": client.title,
                "machine_id": getattr(client, "machineIdentifier", ""),
                "product": getattr(client, "product", ""),
                "platform": getattr(client, "platform", ""),
                "state": getattr(client, "state", "idle"),
                "address": getattr(client, "address", ""),
                "local": getattr(client, "local", True),
            })
        return result
    except Exception as e:
        logger.error("get_active_clients failed: %s", e)
        return []


# ---------------------------------------------------------------------------
# Client control
# ---------------------------------------------------------------------------

