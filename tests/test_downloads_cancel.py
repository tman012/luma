"""POST /api/downloads/cancel/<hash>: only an unfinished download, for the signed-in owner or the service key."""
import time

import pytest

from app import downloads_cancel as dc
from tests.test_file_management import HDR
from tests.test_signed_in_owner_guard import KEY, LAN, REMOTE, _client, full  # noqa: F401

H = 'a' * 40
SVC = dict(HDR, **{'X-API-Key': KEY})


def torrent(**o):
    return {'hash': H, 'progress': 0.4, 'state': 'downloading', 'completion_on': -1, 'seeding_time': 0,
            'content_path': '/downloads/New.Film', **o}


@pytest.fixture
def qbit(full, monkeypatch):  # noqa: F811
    from app import file_management as fm
    from app import storage_cleanup
    box = {'torrents': [torrent()], 'deleted': [], 'ok': True}
    monkeypatch.setattr(storage_cleanup, 'fetch_torrents', lambda: box['torrents'])
    monkeypatch.setattr(fm, 'load', lambda: {'path_map': [], 'paths': [{'path': '/media/Movies'}]})

    def delete(h, files):
        box['deleted'].append((h, files))
        return box['ok']
    monkeypatch.setattr(dc, '_delete', delete)
    return box


def cancel(c, h=H, env=LAN, headers=SVC):
    return c.post(f'/api/downloads/cancel/{h}', environ_base=env, headers=headers)


def test_the_service_key_and_the_signed_in_owner_may(full, qbit):  # noqa: F811
    import app.main
    app.main._queue_cache.update(data={'downloads': []}, ts=time.time())
    r = cancel(full.test_client())
    assert r.status_code == 200 and r.get_json() == {'success': True, 'files_deleted': True}
    assert app.main._queue_cache['data'] is None
    assert cancel(_client(full), headers=HDR).status_code == 200
    assert qbit['deleted'] == [(H, True)] * 2


def test_everyone_else_is_refused(full, qbit):  # noqa: F811
    _client(full)
    for c in (_client(full, name='admin2'), _client(full, admin=False, name='viewer')):
        assert cancel(c, headers=HDR).status_code == 403
    for env, headers in ((LAN, HDR), (REMOTE, HDR), (REMOTE, dict(HDR, **{'X-API-Key': 'wrong'}))):
        assert cancel(full.test_client(), env=env, headers=headers).status_code == 401
    assert qbit['deleted'] == []


@pytest.mark.parametrize('state', sorted(dc.CANCELLABLE))
def test_a_downloading_state_is_cancelled(full, qbit, state):  # noqa: F811
    qbit['torrents'] = [torrent(state=state, completion_on=4294967295)]   # older qBittorrent's "never"
    assert cancel(full.test_client()).status_code == 200


@pytest.mark.parametrize('o', [
    {'progress': 1}, {'progress': 1, 'state': 'stoppedDL'}, {'progress': 1, 'state': 'uploading'},
    {'completion_on': 1700000000}, {'seeding_time': 60}, {'state': 'checkingDL'}, {'state': 'checkingResumeData'},
    {'state': 'moving'}, {'state': 'missingFiles'}, {'state': 'stalledUP'}, {'state': None}, {'progress': None},
    {'progress': 'x', 'state': 'downloading'},
])
def test_a_finished_or_busy_or_unreadable_one_is_left_alone(full, qbit, o):  # noqa: F811
    qbit['torrents'] = [torrent(**o)]
    r = cancel(full.test_client())
    assert r.status_code == 409 and r.get_json()['error']
    assert qbit['deleted'] == []


@pytest.mark.parametrize('path,others', [
    ('/downloads/New.Film', ['/downloads/New.Film']), ('/downloads', ['/downloads/Other']),
    ('/downloads/New.Film/a.mkv', ['/downloads/New.Film']), ('/media/Movies/New.Film', []), ('', []),
])
def test_shared_or_library_files_stay(full, qbit, path, others):  # noqa: F811
    qbit['torrents'] = [torrent(content_path=path)] + [
        torrent(hash='b' * 40, progress=1, state='uploading', content_path=p) for p in others]
    r = cancel(full.test_client())
    assert r.status_code == 200 and r.get_json()['files_deleted'] is False
    assert qbit['deleted'] == [(H, False)]


def test_a_neighbour_with_a_longer_name_does_not_count_as_shared(full, qbit):  # noqa: F811
    qbit['torrents'].append(torrent(hash='b' * 40, content_path='/downloads/New.Film.2'))
    assert cancel(full.test_client()).get_json()['files_deleted'] is True


def test_errors(full, qbit):  # noqa: F811
    c = full.test_client()
    for bad in ('all', 'a' * 39, f'{H}|{H}', 'g' * 40):
        assert cancel(c, bad).status_code == 400
    assert cancel(c, 'c' * 40).status_code == 404
    qbit['ok'] = False
    assert cancel(c).status_code == 502
    qbit['deleted'].clear()
    qbit['torrents'] = None
    assert cancel(c).status_code == 502
    assert qbit['deleted'] == []


def test_the_request_to_qbittorrent(monkeypatch):
    from app import library_mover, storage_cleanup
    sent = []

    class S:
        def post(self, url, data=None, **kw):
            sent.append((url, data))
            return type('R', (), {'status_code': 200})()
    monkeypatch.setattr(storage_cleanup, '_session', lambda: (S(), 'http://qbit.test:8080'))
    monkeypatch.setattr(library_mover, '_close', lambda s: None)
    assert dc._delete(H, False) is True
    assert sent == [('http://qbit.test:8080/api/v2/torrents/delete', {'hashes': H, 'deleteFiles': 'false'})]
