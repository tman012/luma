"""GET /api/tmdb/person_by_id/<id>/credits: one credit per title, directing kept."""
import pytest

import app.main as m


class _Resp:
    def __init__(self, data, ok=True):
        self._data, self.ok, self.status_code = data, ok, 200 if ok else 500

    def json(self):
        return self._data


@pytest.fixture
def credits(test_app, monkeypatch):
    def run(cast=(), crew=(), person_ok=True):
        def get(url, **kw):
            if url.endswith('/combined_credits'):
                return _Resp({'cast': list(cast), 'crew': list(crew)})
            return _Resp({'name': 'Pat'}, person_ok)
        monkeypatch.setattr(m.requests, 'get', get)
        m._person_credits_cache.clear()
        with test_app.test_request_context():
            resp = m.get_tmdb_person_credits_by_id.__wrapped__(9) if hasattr(
                m.get_tmdb_person_credits_by_id, '__wrapped__') else m.get_tmdb_person_credits_by_id(9)
        rows = resp.json['credits']
        return {(c['media_type'], c['tmdb_id']): (c['credit_type'], c['directed']) for c in rows}, len(rows)
    yield run
    m._person_credits_cache.clear()


def film(tid, **kw):
    return {'id': tid, 'media_type': 'movie', 'title': f'Film {tid}', 'release_date': '2020-01-01', 'poster_path': '/p.jpg', **kw}


def show(tid, **kw):
    return {'id': tid, 'media_type': 'tv', 'name': f'Show {tid}', 'first_air_date': '2020-01-01', 'poster_path': '/p.jpg', **kw}


def test_a_film_acted_in_and_directed_is_one_credit_marked_directed(credits):
    got, n = credits(cast=[film(1), film(2)], crew=[film(1, department='Writing'), film(1, department='Directing')])
    assert n == 2
    assert got == {('movie', 1): ('cast', True), ('movie', 2): ('cast', False)}


def test_directing_is_kept_over_another_crew_job(credits):
    got, n = credits(crew=[film(1, department='Writing'), film(1, department='Directing')])
    assert n == 1 and got == {('movie', 1): ('crew', True)}


def test_a_movie_and_a_show_with_one_id_are_two_credits(credits):
    got, n = credits(cast=[film(1), show(1)])
    assert n == 2 and set(got) == {('movie', 1), ('tv', 1)}


def test_credits_without_the_person_are_not_cached(credits):
    credits(cast=[film(1)], person_ok=False)
    assert not m._person_credits_cache
