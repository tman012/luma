"""Activity: a download Luma grabbed itself is the show or movie it grabbed, not the first one with that name on TMDb."""
import time
from contextlib import contextmanager

import pytest

import app.main as m
from app import movie_grabs, tv_downloads, tv_store

H = 'b' * 40
SHOW = {'tmdb_id': 259731, 'title': 'HIS & HERS', 'poster_path': '/right.jpg'}


class _Resp:
    status_code = 200

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


@pytest.fixture
def activity(test_app, monkeypatch):
    """activity(route, show=, movie=, torrent fields) -> its one row. A name search finds the wrong title (24223)."""
    def resolve(title, year, media_type, tmdb_id=None):
        return {'tmdb_id': tmdb_id or 24223, 'poster_path': f'/id{tmdb_id}.jpg' if tmdb_id else None}

    def run(route, show=None, movie=None, **torrent):
        t = {'hash': H.upper(), 'name': 'HIS and HERS 2026 S01 1080p WEBRip x265-KONTRAST', 'category': tv_downloads.category(),
             'progress': 1, 'state': 'stalledUP', 'completion_on': time.time() - 30, **torrent}

        class Session:
            def get(self, *a, **k):
                return _Resp([t])

        @contextmanager
        def tv_db():
            class Conn:
                def execute(self, sql, args=()):
                    self.hit = show if args == (H,) and 'JOIN series' in sql else None
                    return self

                def fetchone(self):
                    return self.hit
            yield Conn()
        monkeypatch.setattr(m, '_qbit_signed_in', lambda *a, **k: Session())
        monkeypatch.setattr(m, '_resolve_tmdb_info', resolve)
        monkeypatch.setattr(tv_store, 'connect', tv_db)
        monkeypatch.setattr(movie_grabs, 'by_hash', lambda h: movie)
        real = m.settings.get
        monkeypatch.setattr(m.settings, 'get', lambda k, *a, **kw: 'http://qbit.test' if k == 'qbittorrent.url' else real(k, *a, **kw))
        m._history_cache.clear()
        m._queue_cache.update(data=None, ts=0)
        try:
            with test_app.test_request_context():
                if route == 'history':
                    return m.get_download_history().json['history'][0]
                return m.get_downloads_queue().json['downloads'][0]
        finally:
            m._history_cache.clear()
            m._queue_cache.update(data=None, ts=0)
    return run


def test_a_finished_show_is_the_one_luma_grabbed(activity):
    r = activity('history', show=SHOW)
    assert (r['tmdb_id'], r['tmdb_title'], r['poster_path'], r['season']) == (259731, 'HIS & HERS', '/right.jpg', 1)


def test_a_finished_movie_is_the_one_luma_grabbed(activity):
    r = activity('history', movie={'tmdb_id': 949}, name='Heat.1995.1080p.BluRay', category='')
    assert (r['tmdb_id'], r['tmdb_title'], r['poster_path'], r['media_type']) == (949, 'Heat', '/id949.jpg', 'movie')


def test_one_still_downloading_is_the_one_luma_grabbed(activity):
    r = activity('queue', show=SHOW, progress=0.4, state='downloading')
    assert (r['tmdb_id'], r['poster_path']) == (259731, '/right.jpg')


def test_anything_else_still_goes_by_its_name(activity):
    r = activity('history')
    assert (r['tmdb_id'], r['tmdb_title'], r['poster_path']) == (24223, 'HIS and HERS', None)
