#!/usr/bin/env python3
"""
Release search entry point (v172, tracker port step 4: the Prowlarr bridge is out).

Searches go to Luma's own trackers (Settings > Trackers, app.tracker_search) and nowhere else.
The Prowlarr and Torznab-proxy clients, their LAN download bridge and their separate guard
(indexer_guard.json) are gone. What is left here is shared by the callers: category tables,
the sweep queries, the release-name parser and the get_indexer_client() factory, which now
returns the native client or None.

Existing installs: the old `indexer.*` settings (provider, base_url, torznab_url, api_key) are
left as they are in settings.json (no data loss; Import from Prowlarr in Settings > Trackers
reads base_url/api_key on demand) but are never used to search or grab. indexer_guard.json is
left on disk untouched for one release (rollback); Import from Prowlarr reads it, read-only.
"""

import logging
import re
import threading
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Newznab standard movie subcategories.  Prowlarr browse mode does NOT expand
# the parent 2000 category, so we must list every sub-category explicitly.
MOVIE_CATEGORIES_EXPANDED = [
    2000, 2010, 2020, 2030, 2040, 2045, 2050, 2060, 2070, 2080,
]

# Newznab TV + Sports subcategories.  Appended to the movie-expanded set when
# a raw (broad) search targets TV content. Includes TV/Sport (5060) so wrestling PPVs etc. surface
# (IPT files AEW under TV Sports). 5010/5020/5050 fill standard TV gaps;
# 5070/5080 kept for older/nonstandard indexer mappings.
TV_SPORTS_CATEGORIES = [5000, 5010, 5020, 5030, 5040, 5045, 5050, 5060, 5070, 5080]


class IndexerSkipped(Exception):
    """Raised when a search to one indexer is deliberately not sent."""


def _build_search_query(query: str, year: Optional[int] = None) -> str:
    """Compose the indexer search string, appending *year* only when the title
    doesn't already contain it (avoids a redundant "Title 2026 2026" that some
    trackers match too strictly)."""
    query = (query or '').strip()
    if year and str(year) not in query:
        return f'{query} {year}'
    return query


def _expand_movie_categories(categories_str: str) -> List[int]:
    """Expand a comma-separated category string.

    If the parent category ``2000`` is present the full set of movie
    sub-categories is returned so that Prowlarr browse mode returns
    items filed under sub-categories like 2050 (BluRay) or 2080 (WEB-DL).
    """
    cats = set()
    for part in categories_str.split(','):
        part = part.strip()
        if part.isascii() and part.isdigit() and len(part) <= 6:   # v174 (FF-8): never int() a huge string
            cats.add(int(part))
    if 2000 in cats:
        cats.update(MOVIE_CATEGORIES_EXPANDED)
    return sorted(cats)


# ---------------------------------------------------------------------------
# Title parser — extract metadata from torrent names
# ---------------------------------------------------------------------------

_YEAR_RE = re.compile(r'[\.\s\(](\d{4})[\.\s\)]')
_RES_RE = re.compile(r'(2160p|1080p|720p|480p)', re.IGNORECASE)
_SOURCE_RE = re.compile(
    r'(REMUX|WEB-DL|WEB\.DL|WEBDL|WEBRip|WEB(?=[\s\.])|BluRay|Blu-Ray|BDRip|BRRip|HDRip|DVDRip|HDTV)',
    re.IGNORECASE,
)


def _parse_title(name: str) -> Dict[str, Any]:
    """Extract year, resolution, and source type from a torrent name."""
    result: Dict[str, Any] = {
        'year': None,
        'resolution': None,
        'source': None,
        'clean_title': name,
    }

    # Year
    m = _YEAR_RE.search(name)
    if m:
        year = int(m.group(1))
        if 1920 <= year <= 2030:
            result['year'] = str(year)
            # Clean title = everything before the year
            idx = name.index(m.group(0))
            result['clean_title'] = re.sub(r'[\.\-_]', ' ', name[:idx]).strip()

    # Resolution — normalize to lowercase (2160P → 2160p)
    m = _RES_RE.search(name)
    if m:
        result['resolution'] = m.group(1).lower()

    # Source — check REMUX first (torrent names like "BluRay.REMUX" must
    # classify as REMUX, but the regex captures the leftmost match which
    # would be "BluRay").
    name_upper = name.upper()
    if 'REMUX' in name_upper:
        result['source'] = 'REMUX'
    else:
        m = _SOURCE_RE.search(name)
        if m:
            raw = m.group(1)
            upper = raw.upper().replace('.', '-')
            if upper in ('WEBDL', 'WEB-DL', 'WEB'):
                result['source'] = 'WEB-DL'
            elif upper in ('BLURAY', 'BLU-RAY', 'BDRIP', 'BRRIP'):
                result['source'] = 'BluRay'
            else:
                result['source'] = raw

    return result


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_legacy_logged = [False]
_legacy_lock = threading.Lock()


def legacy_configured(settings) -> bool:
    """An old Prowlarr/Torznab-proxy search setup is still saved (it is no longer used)."""
    try:
        return bool(str(settings.get('indexer.api_key') or '').strip()
                    and (str(settings.get('indexer.base_url') or '').strip()
                         or str(settings.get('indexer.torznab_url') or '').strip()))
    except Exception:  # noqa: BLE001 - a broken settings object is "not configured"
        return False


def get_indexer_client(settings) -> Optional[Any]:
    """The native trackers client when at least one tracker is on in Settings > Trackers, else None.

    v172: never a Prowlarr or Torznab-proxy client. A saved Prowlarr/Torznab setup from an older
    version is left alone and logged once; searches then simply find nothing until a tracker is on."""
    from app.tracker_search import LumaTrackersClient, has_enabled_trackers
    if has_enabled_trackers():
        return LumaTrackersClient()
    if legacy_configured(settings):
        with _legacy_lock:
            if not _legacy_logged[0]:
                _legacy_logged[0] = True
                logger.warning('Search: a Prowlarr/Torznab setup is still saved but is no longer used; '
                               'turn on a tracker in Settings > Trackers (Import from Prowlarr can copy them)')
    return None
