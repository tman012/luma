"""The ratings a movie or TV popup shows, on their own (/api/ratings/inline).

A detail reply (/api/movie, /api/tv, /api/plex/movie, /api/plex/tv) carries the ratings its sources have already
answered and does not wait for the rest (Dec 17, 2026: it waited up to RATINGS_BUDGET_S, 0.6 s, for an OMDb call or a
Rotten Tomatoes scrape, and every popup waited with it). The sources keep running and fill their caches; the popup asks
here for the full set, which then usually comes from those caches. app.main passes in its ratings function (init).
"""
from typing import Any, Callable, Optional

from flask import Blueprint, jsonify, request

bp = Blueprint('ratings_inline', __name__)

_inline_ratings: Optional[Callable[..., Any]] = None
_warm_header = 'X-Luma-Warm'


def init(*, inline_ratings: Callable[..., Any], warm_header: str) -> None:
    global _inline_ratings, _warm_header
    _inline_ratings, _warm_header = inline_ratings, warm_header


@bp.route('/api/ratings/inline')
def ratings_inline():
    kind = request.args.get('kind', '')
    title = (request.args.get('title') or '').strip()
    if kind not in ('movie', 'tv') or not title or _inline_ratings is None:
        return jsonify({'error': 'kind (movie|tv) and title are required'}), 400
    year = (request.args.get('year') or '')[:4]
    rk = request.args.get('rating_key', type=int)
    ratings, partial, skipped = _inline_ratings(kind, title, year, rk, request.headers.get(_warm_header))
    out = {'ratings': ratings}
    if partial:
        out['ratings_partial'] = True
    if skipped:
        out['ratings_skipped'] = True
    return jsonify(out), 200, {'Cache-Control': 'private, no-store'}
