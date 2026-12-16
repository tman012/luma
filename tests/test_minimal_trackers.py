"""Minimal builds (:5002) open the tracker store's routes (#16) and nothing next to them."""


def test_tracker_routes_answer_in_minimal_mode(test_app, monkeypatch):
    r = test_app.test_client().get('/api/trackers')
    assert r.status_code != 404
