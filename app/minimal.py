"""LUMA_MINIMAL=1: a fresh-install test build with only the core turned on.

With the flag set, Luma runs Get Started, sign-in and the main screen only.
No background threads start (caches, automations, schedulers, tunnel) beyond the
few start_services names (search index, mover, TV rescan, What you're missing), and
every other route answers 404. Nothing is removed: with the flag unset,
Luma behaves exactly as before. The flag is read at call time.
"""

from __future__ import annotations

import os
import re

_TRUE = ('1', 'true', 'yes', 'on')

# Pages and API paths that stay on in minimal mode.
ALLOWED_PATHS = frozenset({
    '/', '/start', '/login', '/logout', '/unlock', '/health',
    '/manifest.json', '/sw.js', '/api/security', '/api/version',
    # Home (#11): rails, the Libraries choice and proxied posters. Sign-in required.
    '/api/home', '/api/home/libraries', '/api/img/plex', '/settings', '/settings/libraries', '/settings/home-screen', '/settings/plex',
    '/api/settings/plex', '/api/settings/plex/pin', '/api/settings/plex/server',
    # Web kiosk home (#12, >=1024px): prod's hero slideshow data. Sign-in required.
    '/api/hero/content', '/api/home/kiosk',
    # Search (prod's typo-tolerant library + TMDB search). Sign-in required.
    '/search', '/api/library/search',
    # Settings > Connectors (owner only): the TMDB key.
    '/settings/connectors', '/api/settings/connectors', '/api/settings/connectors/tmdb',
    '/api/settings/connectors/tmdb/test',
    # Settings > Connectors: Trakt (its rails join Home's list once connected).
    '/api/settings/connectors/trakt', '/api/settings/connectors/trakt/test',
    # Settings > Connectors: TheTVDB (Calendar air times).
    '/api/settings/connectors/tvdb', '/api/settings/connectors/tvdb/test',
    '/api/settings/connectors/omdb', '/api/settings/connectors/omdb/test',
    # Settings > Connectors: qBittorrent (the download path's settings section).
    '/api/settings/connectors/qbittorrent', '/api/settings/connectors/qbittorrent/test',
    # Settings > Connectors: Home Assistant (URL + long-lived access token).
    '/api/settings/connectors/homeassistant', '/api/settings/connectors/homeassistant/test',
    # v273/v280: Web Push channel settings (prod 1b4ea74 Services; no Telegram).
    # v280: Settings > Notifications page (subscribe UX); APIs stay under connectors/webpush.
    '/settings/notifications',
    '/api/settings/connectors/webpush', '/api/settings/connectors/webpush/test',
    # v270: push subscribe + in-app bell (import-complete notifies need these on minimal).
    '/api/push/vapid-key', '/api/push/subscribe', '/api/push/unsubscribe', '/api/push/test',
    '/api/notifications/unseen', '/api/notifications/mark-seen',
    # Search and the detail popup: TMDB images through prod's proxy (works when
    # the browser can't reach image.tmdb.org) and the read-only ownership check.
    '/api/img/tmdb', '/api/check-ownership-batch',
    # Prowlarr port (#16, PR2, PR3): Settings > Trackers and the popup's
    # Sources with grab. Tracker use needs a real sign-in (owner-only for
    # Settings > Trackers); the routes check that themselves.
    '/api/trackers', '/api/sources/all-results', '/api/sources/config',
    '/api/downloads/add', '/api/tmdb/match-search', '/settings/trackers',
    # Settings > Library paths (owner only; the routes check that themselves).
    '/api/settings/library-paths', '/api/settings/library-rules',
    # TV settings (owner only; the route checks).
    '/api/settings/tv',
    # v198 Settings > Movies (owner only; the routes check).
    '/api/settings/movies',
    # v224 Settings > Rooms (reads signed in; writes the signed-in owner; the routes check).
    '/api/rooms',
    # v237: Settings > Home screen hero source and count (PUT is admin-only; the route checks).
    '/api/settings/hero',
    # v202 the native movie watchlist (test instance only; the routes check).
    '/api/movies/watchlist',
    # v252 Settings > Automation > Genre Roulette (owner only; changes and runs the signed-in owner; the routes check).
    '/api/settings/automation/genre-roulette',
    # v253 Settings > Automation > Anticipated (owner only; changes and Run now the signed-in owner; the routes check).
    '/api/settings/automation/anticipated',
    # v279 Settings > Automation > Trending TV (owner only; changes and Run now the signed-in owner; the routes check).
    '/api/settings/automation/trending-tv',
    # v359 Settings > Automation > 4K Remux auto-grab (owner only; changes, runs and previews the signed-in owner).
    '/api/settings/automation/4k-remux',
    # v254 What you're missing: the Home rail (signed in), dismiss, restore and refresh (the signed-in owner),
    # and Settings > Automation (owner only; changes the signed-in owner). The routes check. Not /dismissed (debug).
    '/api/rails/what-youre-missing', '/api/rails/what-youre-missing/dismiss',
    '/api/rails/what-youre-missing/restore', '/api/rails/what-youre-missing/refresh', '/api/rails/what-youre-missing/all',
    '/api/settings/automation/what-youre-missing', '/api/settings/automation/what-youre-missing/status',
    '/api/settings/automation/what-youre-missing/list', '/api/settings/automation/what-youre-missing/list/refresh',
    # v260 Downloads guard: the Home storage pill (free space for the signed in; the delete the signed-in owner)
    # and Settings > Automation (owner only; widening changes, Clean up now and real runs the signed-in owner).
    # The routes check. Deletes go through qBittorrent only, and instance.writes_allowed('downloads_guard').
    '/api/storage/downloads', '/api/storage/downloads/cleanup',
    '/api/downloads-guard/status', '/api/downloads-guard/trackers', '/api/downloads-guard/preview',
    '/api/downloads-guard/run', '/api/downloads-guard/keep', '/api/downloads-guard/unkeep', '/api/settings/automation/downloads-guard',
    # v267 Activity (Home pill → ActivitySheet): live queue + last-30 history from the
    # Connectors qBittorrent client (same settings keys as Downloads Guard / storage cleanup).
    # Remove stays gated by instance.writes_allowed('qbit') and the owner session check.
    '/api/downloads/queue', '/api/downloads/history',
    # v279: legacy trending-tv-watchlist status/run/log (Sonarr job; native UI uses /api/settings/automation/trending-tv).
    '/api/automation/trending-tv-watchlist/status', '/api/automation/trending-tv-watchlist/run',
    '/api/automation/trending-tv-watchlist/log',
    # Voice / Home Assistant bot wrappers (auth required; the routes check).
    '/api/bot/play', '/api/bot/watch-game', '/api/bot/watch-channel', '/api/bot/resolve', '/api/bot/search', '/api/bot/rooms',
    # Fast in-memory library search used by /api/bot/search and /api/bot/play.
    '/api/library/search/fast',
})
ALLOWED_PREFIXES = ('/api/auth/', '/api/start/', '/static/', '/assets/', '/fonts/', '/settings/',
                    '/api/trackers/', '/api/settings/library-paths/',
                    # Per-section tracker lists (owner only; the routes check).
                    '/api/settings/sections/',
                    # TV library paths, scan, shows and fix-match (owner only; the routes check).
                    '/api/settings/tv/', '/api/settings/movies/', '/api/movies/watchlist/', '/api/wl-image/', '/api/rooms/',
                    # v216: the file-info sheet's Fix Match (admin only; the routes check).
                    '/api/plex/match/',
                    # v252 Genre Roulette status, run and preview (owner only; the routes check).
                    '/api/settings/automation/genre-roulette/',
                    # v253 Anticipated status and Run now (owner only; the routes check).
                    '/api/settings/automation/anticipated/',
                    # v279 Trending TV status and Run now (owner only; the routes check).
                    '/api/settings/automation/trending-tv/',
                    # v359 4K Remux auto-grab status, run and preview (owner only; the routes check).
                    '/api/settings/automation/4k-remux/')
# Read-only data for main's movie/TV detail popup (tapping a Home card).
# GET only, sign-in required like everything else in minimal mode.
DETAIL_READ_PREFIXES = (
    '/api/plex/movie/', '/api/plex/tv/', '/api/movie/', '/api/tv/',
    '/api/plex/ratings/', '/api/plex/ultrablur/', '/api/tmdb/colors/',
    '/api/clearlogo/', '/api/plex/lookup', '/api/plex/episode/',
    '/api/tmdb/person_by_id/',
    # v216: the wide popup's file-info (i) sheet, prod 1b4ea74's (signed-in; the route checks).
    '/api/plex/file-info/',
    # v217: prod 1b4ea74's reviews (the popup's 'Cast & Reviews' and the RT score fill). Keyless RT reads.
    '/api/reviews/top', '/api/rt/reviews',
)
# v180: prod's library ownership (Plex match) on test. These are the routes the
# owned Play/Watch and Home's owned orbs read; every one was already on above
# (no new allowance). All are reads: GET, plus the batch check's POST body query.
# tests/test_v180_ownership_routes.py keeps them reads and off the gated list.
OWNERSHIP_READ = (
    ('GET', '/api/plex/lookup'),
    ('POST', '/api/check-ownership-batch'),
    ('GET', '/api/plex/movie/<int:rating_key>'),
    ('GET', '/api/plex/tv/<int:rating_key>'),
    ('GET', '/api/plex/tv/<int:rating_key>/seasons'),
    ('GET', '/api/tv/ownership/<int:tvdb_id>/cached'),
)
# v219 (PM): prod 1b4ea74's playback (Play/Watch in the movie and TV popups, the TV
# Shuffle). Exactly the routes PlaybackModal / MobilePlaybackSheet call, each on
# its one method. None of them writes to the Plex library: rooms and resume info
# are reads, the play queue is a Plex playback object, and /api/player/play sends
# a play command to the room device the user picked. Room edits stay closed.
PLAYBACK_ROUTES = (
    ('GET', '/api/settings/rooms'),
    # Game Day / sports-hub uses this to turn a room on via Luma (HA scene).
    ('POST', '/api/ha/service'),
    ('GET', '/api/plex/resume_info/'),   # + <rating_key>
    ('POST', '/api/plex/playqueue'),
    ('POST', '/api/player/play'),
)


def _playback_allowed(path: str, method: str) -> bool:
    for m, route in PLAYBACK_ROUTES:
        if route.endswith('/'):
            rest = path[len(route):] if path.startswith(route) else None
            ok = rest is not None and rest.isdigit()
        else:
            ok = path == route
        if ok:
            return method == m or (m == 'GET' and method == 'HEAD')
    return False


# Local voice (orb): the status read and the three signed-in proxies to the
# on-server speech service, which acts only through the Luma MCP server.
LOCAL_VOICE_ROUTES = (
    ('GET', '/api/voice/local/status'),
    ('POST', '/api/voice/local'),
    ('POST', '/api/voice/local/text'),
    ('POST', '/api/voice/local/choice'),
)


def _local_voice_allowed(path: str, method: str) -> bool:
    for m, route in LOCAL_VOICE_ROUTES:
        if path == route:
            return method == m or (m == 'GET' and method == 'HEAD')
    return False


# Inside /static/, these belong to disabled features.
BLOCKED_PREFIXES = ('/static/request/', '/static/hero_cache/')
# Under /api/auth/, these belong to disabled features (no self sign-up).
BLOCKED_PATHS = frozenset({'/api/auth/register'})
# Reachable signed out (minimal mode signs in every address, LAN included).
SIGNED_OUT_PATHS = frozenset({'/', '/start', '/unlock'})
SIGNED_OUT_PREFIXES = ('/api/start/', '/assets/', '/fonts/')


def enabled() -> bool:
    return os.environ.get('LUMA_MINIMAL', '').strip().lower() in _TRUE


# v265: prod's legacy room/device test and pair routes (main.py) have no owner check; test's Pair is
# rooms_setup's owner-only POST /api/rooms/<id>/connect, so these stay closed.
_ROOMS_LEGACY = re.compile(r'^/api/rooms/[^/]+/(?:devices/[^/]+/)?(?:test|pair)/?$')
# v265: prod's Rooms sheet (Now Playing: a Plex read) and its remote (the route checks the signed-in owner).
_ROOM_REMOTE = re.compile(r'^/api/room/[^/]+/remote$')
# v291: Harmony pool warmup when FullScreenRemote mounts (owner-checked route).
_ROOM_HARMONY_ENSURE = re.compile(r'^/api/room/[^/]+/harmony/ensure$')
# v267: Activity delete/remove torrent (route checks owner + instance qbit write).
_DOWNLOADS_REMOVE = re.compile(r'^/api/downloads/remove/[^/]+/?$')


def path_allowed(path: str, method: str = 'GET') -> bool:
    path = path or '/'
    if _ROOMS_LEGACY.match(path):
        return False
    if path == '/api/plex/sessions/active':
        return method in ('GET', 'HEAD')
    if _ROOM_REMOTE.match(path):
        return method == 'POST'
    if _ROOM_HARMONY_ENSURE.match(path):
        return method in ('GET', 'POST')
    if _DOWNLOADS_REMOVE.match(path):
        return method in ('DELETE', 'POST')
    if _playback_allowed(path, method):
        return True
    if _local_voice_allowed(path, method):
        return True
    if path.startswith(DETAIL_READ_PREFIXES):
        return method in ('GET', 'HEAD') and '..' not in path
    if len(path) > 1 and path.endswith('/') and path.rstrip('/') in ALLOWED_PATHS:
        path = path.rstrip('/')
    if path in ALLOWED_PATHS:
        return True
    if path.rstrip('/') in BLOCKED_PATHS or path.startswith(BLOCKED_PREFIXES):
        return False
    return path.startswith(ALLOWED_PREFIXES)
