"""Dec 17, 2026: a movie or TV detail reply no longer waits for slow ratings sources. It carries what is at hand and the
popup asks /api/ratings/inline (app/ratings_routes.py) for the rest. Measured on the live server before: detail replies
took 0.4-1.0 s, up to 0.6 s of it RATINGS_BUDGET_S waiting on an OMDb call or a Rotten Tomatoes scrape."""
import time

import pytest

import app.main


def _slow_sources(monkeypatch, delay):
    monkeypatch.setattr(app.main, '_omdb_title_ratings', lambda *a, **k: (time.sleep(delay), ({'imdb': {'score': 8.1}}, 200))[1])
    monkeypatch.setattr(app.main, '_rt_scores', lambda *a, **k: (time.sleep(delay), {'critic': 91, 'audience': 85})[1])
    monkeypatch.setattr(app.main, '_plex_ratings_cached', lambda *a, **k: None)


def test_a_detail_reply_does_not_wait_for_a_slow_ratings_source(monkeypatch):
    _slow_sources(monkeypatch, 0.4)
    with app.main.app.test_request_context('/api/movie/1'):
        from flask import jsonify, request
        request.url_rule = None
        monkeypatch.setitem(app.main._INLINE_RATINGS_ROUTES, '', app.main._INLINE_RATINGS_ROUTES['movie_details'])
        t0 = time.monotonic()
        data = app.main._detail_ratings_inline(jsonify({'title': 'Arrival', 'release_date': '2016-11-11'})).get_json()
        took = time.monotonic() - t0
    assert took < 0.25, took
    assert data['ratings_partial'] is True


def test_the_ratings_route_returns_the_full_set_within_the_normal_budget(test_app, signed_in_gate, monkeypatch):
    client = test_app.test_client()
    _slow_sources(monkeypatch, 0.05)
    r = client.get('/api/ratings/inline?kind=movie&title=Arrival&year=2016')
    assert r.status_code == 200
    body = r.get_json()
    assert body['ratings']['imdb'] == {'score': 8.1}
    assert body['ratings']['rotten_tomatoes_critic'] == {'score': 91, 'fresh': True}
    assert 'ratings_partial' not in body
    assert r.headers['Cache-Control'] == 'private, no-store'


@pytest.mark.parametrize('qs', ['kind=movie', 'kind=book&title=X', 'title=X'])
def test_the_ratings_route_needs_a_kind_and_a_title(test_app, signed_in_gate, qs):
    client = test_app.test_client()
    assert client.get(f'/api/ratings/inline?{qs}').status_code == 400
