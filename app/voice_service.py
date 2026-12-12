"""Which episode of a show to play next (the bot API's "play <show>")."""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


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

