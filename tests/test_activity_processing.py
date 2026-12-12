"""Activity: a finished download shows "Processing" (status 'importing') until its import ends."""
import time
from contextlib import contextmanager

import pytest

import app.main as m
from app import file_management, movie_grabs, qbit_owner, tv_downloads, tv_store

H = 'a' * 40


class _Resp:
    status_code, text = 200, 'Ok.'

    def __init__(self, data=None):
        self._data = data

    def json(self):
        return self._data


@pytest.fixture
def queue(test_app, monkeypatch):
    """queue(torrent fields, job=, movie_grab=, tv_grab=) -> the statuses /api/downloads/queue lists."""
    vals = {'qbittorrent.url': 'http://qbit.test', 'qbittorrent.username': 'u', 'qbittorrent.password': 'p'}
    real = m.settings.get
    monkeypatch.setattr(m.settings, 'get', lambda k, *a, **kw: vals[k] if k in vals else real(k, *a, **kw))
    monkeypatch.setattr(m, '_resolve_tmdb_info', lambda *a: {})

    def run(job=None, movie_grab=None, tv_grab=None, **torrent):
        t = {'hash': H.upper(), 'name': 'Heat.1995.1080p.BluRay', 'category': qbit_owner.tag_name(), 'progress': 1,
             'state': 'stalledUP', 'completion_on': time.time() - 30, 'total_size': 9, **torrent}

        class Session:
            def post(self, *a, **k):
                return _Resp()

            def get(self, *a, **k):
                return _Resp([t])

        @contextmanager
        def tv_db():
            class Conn:
                def execute(self, *a):
                    return self

                def fetchone(self):
                    return {'state': tv_grab} if tv_grab else None
            yield Conn()
        monkeypatch.setattr(m, '_qbit_new_session', Session)
        monkeypatch.setattr(file_management, 'load', lambda: {'jobs': {H: {'state': job}} if job else {}})
        monkeypatch.setattr(movie_grabs, 'by_hash', lambda h: {'state': movie_grab} if movie_grab else None)
        monkeypatch.setattr(tv_store, 'connect', tv_db)
        m._queue_cache.update(data=None, ts=0)
        try:
            with test_app.test_request_context():
                return [(d['hash'], d['status']) for d in m.get_downloads_queue().json['downloads']]
        finally:
            m._queue_cache.update(data=None, ts=0)
    return run


@pytest.mark.parametrize('state', [dict(job='waiting'), dict(movie_grab='grabbed'), dict(movie_grab='importing'),
                                   dict(job='waiting', movie_grab='importing'), {}])
def test_a_finished_movie_says_processing_until_it_is_filed(queue, state):
    assert queue(**state) == [(H, 'importing')]


@pytest.mark.parametrize('state', [dict(job='done'), dict(job='exists'), dict(job='skipped'), dict(job='failed'),
                                   dict(movie_grab='imported'), dict(movie_grab='failed'),
                                   dict(job='waiting', movie_grab='imported')])
def test_a_movie_whose_import_ended_is_gone(queue, state):
    assert queue(**state) == []


@pytest.mark.parametrize('state,shown', [('downloading', True), ('importing', True), ('imported', False),
                                         ('partial', False), ('failed', False)])
def test_tv_follows_its_own_grab(queue, state, shown):
    assert queue(tv_grab=state, category=tv_downloads.category()) == ([(H, 'importing')] if shown else [])


@pytest.mark.parametrize('torrent', [dict(category='radarr'), dict(category=''),
                                     dict(completion_on=time.time() - 3600), dict(completion_on=0),
                                     dict(state='missingFiles')])
def test_other_and_older_torrents_are_not_flagged(queue, torrent):
    assert queue(job='waiting', **torrent) == []


def test_one_still_downloading_is_unchanged(queue):
    assert queue(progress=0.5, state='downloading') == [(H, 'downloading')]


@pytest.mark.parametrize('state', ['pausedDL', 'stoppedDL'])      # qBittorrent 4's name and 5's
def test_a_paused_download_is_not_listed_as_downloading(queue, state):
    assert queue(state=state, progress=0.4, completion_on=0) == []
    assert queue(state='downloading', progress=0.4, completion_on=0) == [(H, 'downloading')]


@pytest.mark.parametrize('reply', ['refused', 'http_500', 'bad_login'])
def test_a_silent_qbittorrent_is_not_an_empty_queue(test_app, monkeypatch, reply):
    vals = {'qbittorrent.url': 'http://qbit.test', 'qbittorrent.username': 'u', 'qbittorrent.password': 'p'}
    monkeypatch.setattr(m.settings, 'get', lambda k, *a, **kw: vals.get(k))

    class Bad(_Resp):
        status_code, text = 500, 'Fails.'

    class Session:
        def post(self, *a, **k):
            if reply == 'refused':
                raise ConnectionError('refused')
            return Bad() if reply == 'bad_login' else _Resp()

        def get(self, *a, **k):
            return Bad()
    monkeypatch.setattr(m, '_qbit_new_session', Session)
    m._queue_cache.update(data=None, ts=0)
    with test_app.test_request_context():
        assert m.get_downloads_queue().json == {'downloads': [], 'unavailable': True}
    assert m._queue_cache['data'] is None            # asked again next time
