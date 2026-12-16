"""v217: the original app's (1b4ea74) reviews endpoints answer in minimal builds (GET only); OMDb ratings stay closed."""


def test_reviews_route_answers_in_minimal(monkeypatch):
    import app.rt_top_reviews as rtr
    monkeypatch.setattr(rtr, 'get_top_reviews', lambda t, y, m: {'source': 'critic', 'reviews': [{'critic': 'A'}], 'url': None})
    from app.main import app
    app.config['TESTING'] = True
    with app.test_request_context('/api/reviews/top?title=Heat&year=1995'):
        from app.main import top_reviews
        r = top_reviews()
    assert r.get_json()['reviews'] == [{'critic': 'A'}]
