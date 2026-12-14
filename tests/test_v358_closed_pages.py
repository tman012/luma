"""v358: pages Luma has no screen for stay closed, on the server and in the web app's routes."""
import re
from pathlib import Path

from app import minimal

ROUTES = (Path(__file__).resolve().parent.parent / 'frontend' / 'src' / 'minimalRoutes.ts').read_text()


def _minimal_patterns():
    table = ROUTES.split('export const MINIMAL_ROUTES = {', 1)[1].split('}', 1)[0]
    return re.findall(r":\s*'([^']+)'", table)


def _in_minimal_router(href: str) -> bool:
    path = re.split(r'[?#]', href)[0]
    for pattern in _minimal_patterns():
        rx = '^' + re.escape(pattern).replace(r'/\*', '(?:/.*)?').replace(r':section', '[^/]+') + '/?$'
        if re.match(rx, path):
            return True
    return False


def test_pages_without_a_minimal_screen_stay_closed():
    assert _in_minimal_router('/settings/tv?view=series') and minimal.path_allowed('/settings/tv', 'GET')
    # The old full app's Libraries, Explore and Watchlist pages and the data they read.
    for path in ('/browse', '/explore', '/watchlist', '/library',
                 '/api/library/browse', '/api/library/genres', '/api/watchlist', '/api/watchlist/tv',
                 '/api/trakt/movies/trending', '/api/explore/cached', '/api/in-theaters', '/api/sonarr/calendar'):
        assert not minimal.path_allowed(path, 'GET'), path
        assert not _in_minimal_router(path), path
