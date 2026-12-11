"""v386: one Luma. No LUMA_INSTANCE, no opt-in list, no test tag: Luma writes to qBittorrent and its libraries,
never to Radarr, Sonarr or Prowlarr, and the two old Radarr automations never run. Its torrents carry luma-movies
(movies) and luma-tv (TV). App logs persist under /app/data/logs (10 MB x 5)."""
import logging
import os
import shutil

import pytest
import requests
from flask import Flask

from app import instance, qbit_owner, remote_mover, tv_downloads
from app import library_mover as lm
from app.qbit_connector import add_ok
from tests.test_library_mover import H1, TMDB, add_path, env, job, movie_file, torrent  # noqa: F401

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _guard_off_after():
    yield
    instance.uninstall_write_guard()


def test_every_job_may_write_except_arr_and_the_old_radarr_automations():
    for job in ('qbit', 'movie_grab', 'tv_grab', 'tv_import', 'mover', 'downloads_guard', 'storage_cleanup',
                'tv_delete_files', 'roulette', 'movie_night', 'anticipated_watchlist', 'trending_tv_watchlist'):
        assert instance.writes_allowed(job), job
    assert not instance.writes_allowed('arr')
    assert not instance.writes_allowed('franchise_completer')
    assert not instance.writes_allowed('upgrade_4k')            # the Radarr build
    assert instance.native_allowed('upgrade_4k')                # the native build (remux4k)
    with pytest.raises(instance.WritesBlocked):
        instance.require('arr')


def test_no_environment_variable_changes_the_rules(monkeypatch):
    for k, v in (('LUMA_INSTANCE', 'test'), ('LUMA_INSTANCE', 'prod'), ('LUMA_TEST_ALLOW', 'arr,franchise_completer')):
        monkeypatch.setenv(k, v)
        assert not instance.writes_allowed('arr') and instance.writes_allowed('qbit')
        assert not instance.writes_allowed('franchise_completer')


@pytest.mark.parametrize('method,url,kind', [
    ('POST', 'http://radarr:7878/api/v3/movie', 'arr'),
    ('DELETE', 'http://radarr:7878/api/v3/movie/5?deleteFiles=true', 'arr'),
    ('PUT', 'http://sonarr:8989/api/v3/series/editor', 'arr'),              # unmonitor
    ('POST', 'http://sonarr:8989/api/v3/command', 'arr'),
    ('POST', 'http://prowlarr:9696/api/v1/search', 'arr'),                  # a grab
    ('POST', 'http://qbit:8080/api/v2/torrents/add', 'qbit'),
    ('POST', 'http://qbit:8080/api/v2/torrents/delete', 'qbit'),
    ('POST', 'http://qbit:8080/api/v2/torrents/setCategory', 'qbit'),
    ('POST', 'http://qbit:8080/api/v2/torrents/setLocation', 'qbit'),
    ('GET', 'http://qbit:8080/api/v2/torrents/pause?hashes=x', 'qbit'),
    ('GET', 'http://qbit:8080/api/v2/torrents/info', None),
    ('GET', 'http://qbit:8080/api/v2/torrents/files', None),
    ('POST', 'http://qbit:8080/api/v2/auth/login', None),
    ('GET', 'http://radarr:7878/api/v3/movie', None),
    ('POST', 'https://api.themoviedb.org/3/search/tv', None),
])
def test_write_kind(method, url, kind):
    assert instance.write_kind(method, url) == kind


def test_arr_writes_are_refused_at_the_http_layer_and_everything_else_passes(monkeypatch):
    sent = []

    def ok(self, req, **k):
        sent.append((req.method, req.url))
        r = requests.Response()
        r.status_code, r.url, r.request = 200, req.url, req
        return r
    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', ok)
    assert instance.install_write_guard()
    s = requests.Session()
    s.get('http://qbit:8080/api/v2/torrents/info')
    s.post('http://qbit:8080/api/v2/torrents/delete', data={'hashes': 'x', 'deleteFiles': 'true'})
    for call in (lambda: requests.post('http://radarr:7878/api/v3/movie', json={}),
                 lambda: requests.put('http://sonarr:8989/api/v3/episode/monitor', json={'monitored': False}),
                 lambda: requests.post('http://prowlarr:9696/api/v1/search', json={})):
        with pytest.raises(requests.RequestException):
            call()
    assert [m for m, _ in sent] == ['GET', 'POST']


def test_manual_endpoints_of_jobs_luma_never_runs_answer_403():
    app = Flask('t')
    hits = []
    for path in ('/api/genre-roulette/run', '/api/downloads/add', '/api/franchise-completer/run',
                 '/api/automation/upgrade-4k-auto-grab/run', '/api/radarr/movie/grab'):
        app.add_url_rule(path, path, (lambda p=path: hits.append(p) or 'ok'), methods=['GET', 'POST'])
    instance.init_app(app)
    c = app.test_client()
    assert c.post('/api/genre-roulette/run').status_code == 200
    assert c.post('/api/downloads/add').status_code == 200
    for p in ('/api/franchise-completer/run', '/api/automation/upgrade-4k-auto-grab/run', '/api/radarr/movie/grab'):
        r = c.post(p)
        assert r.status_code == 403 and r.get_json()['error'] == 'Not available in Luma', p
    assert hits == ['/api/genre-roulette/run', '/api/downloads/add']


# ------------------------------------------------------------------ tags

def test_luma_tags(monkeypatch):
    monkeypatch.delenv('LUMA_QBIT_TAG', raising=False)
    monkeypatch.delenv('LUMA_TV_CATEGORY', raising=False)
    assert qbit_owner.tag_name() == 'luma-movies'
    assert tv_downloads.category() == 'luma-tv'
    assert qbit_owner.is_luma_torrent({'tags': 'luma-movies'})
    assert not qbit_owner.is_luma_torrent({'tags': '', 'category': 'luma-movies'})
    assert tv_downloads.is_mine({'category': 'luma-tv', 'tags': ''})
    assert tv_downloads.is_mine({'category': '', 'tags': 'luma-tv'})
    assert not tv_downloads.is_mine({'category': 'tv-sonarr', 'tags': ''})


def test_the_tv_category_never_equals_the_movie_tag_or_an_app_category(monkeypatch):
    for bad in ('luma-movies', 'radarr', 'sonarr', 'bad,comma'):
        monkeypatch.setenv('LUMA_TV_CATEGORY', bad)
        assert tv_downloads.category() == 'luma-tv', bad
    monkeypatch.setenv('LUMA_TV_CATEGORY', 'my-tv')
    assert tv_downloads.category() == 'my-tv'


# ------------------------------------------------------------------ remote mover and boot

def test_remote_mover_turns_on_with_its_socket_or_the_switch(monkeypatch):
    monkeypatch.delenv('LUMA_REMOTE_MOVER', raising=False)
    monkeypatch.delenv('LUMA_REMOTE_MOVER_SOCK', raising=False)
    assert not remote_mover.enabled()
    monkeypatch.setenv('LUMA_REMOTE_MOVER_SOCK', '/run/luma-mover/mover.sock')
    assert remote_mover.enabled()
    monkeypatch.setenv('LUMA_REMOTE_MOVER', '0')
    assert not remote_mover.enabled()


def test_boot_never_connects_to_a_tv():
    src = open(os.path.join(SRC, 'entrypoint.sh')).read()
    assert 'adb connect' not in src and 'LUMA_MINIMAL' not in src


def test_nothing_in_the_app_says_test_install():
    import re
    bad = re.compile(r'luma[-_]test|LUMA_INSTANCE|test install|test instance', re.I)
    hits = []
    for top in ('app', 'luma_mcp', 'luma_voice', 'scripts', os.path.join('frontend', 'src')):
        for d, _, files in os.walk(os.path.join(SRC, top)):
            if 'node_modules' in d:
                continue
            for f in files:
                if f.endswith(('.py', '.ts', '.tsx', '.yml', '.md', '.sh')):
                    p = os.path.join(d, f)
                    for n, line in enumerate(open(p, encoding='utf-8', errors='replace'), 1):
                        if bad.search(line):
                            hits.append(f'{os.path.relpath(p, SRC)}:{n}')
    for f in ('docker-compose.yml', '.env.example', 'README.md', 'DEPLOY.md', 'entrypoint.sh', 'Dockerfile'):
        p = os.path.join(SRC, f)
        if os.path.exists(p):
            hits += [f'{f}:{n}' for n, line in enumerate(open(p), 1) if bad.search(line)]
    assert hits == []


# ------------------------------------------------------------------ the mover

def _no_source_writes(monkeypatch, src_root):
    root = str(src_root)

    def refuse(name):
        def f(*a, **k):
            for x in a[:2]:
                if isinstance(x, (str, os.PathLike)) and str(x).startswith(root):
                    raise AssertionError(f'{name} touched a source file: {x}')
            return ORIG[name](*a, **k)
        return f
    ORIG = {'rename': os.rename, 'replace': os.replace, 'remove': os.remove, 'unlink': os.unlink, 'move': shutil.move,
            'rmtree': shutil.rmtree, 'rmdir': os.rmdir}
    for n in ('rename', 'replace', 'remove', 'unlink', 'rmdir'):
        monkeypatch.setattr(os, n, refuse(n))
    monkeypatch.setattr(shutil, 'move', refuse('move'))
    monkeypatch.setattr(shutil, 'rmtree', refuse('rmtree'))


@pytest.mark.parametrize('transfer', ['copy', 'hardlink'])
def test_mover_only_copies_or_hardlinks_and_never_touches_the_source(env, monkeypatch, transfer):  # noqa: F811
    from app import file_management as fm
    add_path('Movies', env.media / 'Movies')
    fm.update(lambda d: d.__setitem__('transfer', transfer))
    src = movie_file(env, 'Heat.1995.1080p/Heat.1995.1080p.mkv')
    before = (src.stat().st_ino, src.read_bytes(), sorted(os.listdir(src.parent)))
    lm.track(H1, TMDB, 'Heat.1995.1080p')
    torrent(env, H1, 'Heat.1995.1080p')                                          # tagged luma-movies
    _no_source_writes(monkeypatch, env.dl)
    assert env.tick()['filed'] == 1
    assert (src.stat().st_ino, src.read_bytes(), sorted(os.listdir(src.parent))) == before   # same file, same name, still there
    assert job(H1)['files'][0]['result'] in ('copied', 'linked')
    assert all(c[0] == 'GET' or c[1].endswith('/api/v2/auth/login') for c in env.q.calls)    # no qBit writes


def test_mover_skips_any_torrent_without_the_tag(env):  # noqa: F811
    add_path('Movies', env.media / 'Movies')
    src = movie_file(env, 'Heat.1995.mkv')
    lm.track(H1, TMDB, 'Heat.1995')
    torrent(env, H1, 'Heat.1995.mkv', tags='', category='luma-movies')             # a category of the same name doesn't count
    assert env.tick()['dropped'] == 1 and job(H1) is None
    assert not any(os.scandir(env.media / 'Movies')) and src.exists()


def test_mover_refuses_any_mode_but_copy_or_hardlink(tmp_path):
    with pytest.raises(lm.Refused):
        lm.transfer(str(tmp_path / 'x'), 0, str(tmp_path), 'x', 'move', None, str(tmp_path))


# ------------------------------------------------------------------ logs

def test_logs_persist_rotating_10mb_x5(tmp_path, monkeypatch):
    from logging.handlers import RotatingFileHandler
    from app import log_files
    monkeypatch.setenv('LUMA_LOG_DIR', str(tmp_path / 'logs'))
    root = logging.getLogger('luma-log-root')
    root.setLevel(logging.INFO)
    h = log_files.attach(root=root)
    try:
        assert isinstance(h, RotatingFileHandler) and (h.maxBytes, h.backupCount) == (10 * 1024 * 1024, 5)
        assert log_files.attach(root=root) is h                                   # once
        root.info('hello file')
        h.flush()
        assert 'hello file' in (tmp_path / 'logs' / 'luma.log').read_text()
        assert log_files.DEFAULT_DIR == '/app/data/logs'
    finally:
        root.removeHandler(h)
        h.close()


def test_an_unwritable_log_dir_never_breaks_boot(monkeypatch):
    from app import log_files
    monkeypatch.setenv('LUMA_LOG_DIR', '/proc/no-such/logs')
    assert log_files.attach(root=logging.getLogger('luma-log-root2')) is None


# ------------------------------------------------------------------ qBittorrent add replies

class R:
    def __init__(self, code, text):
        self.status_code, self.text, self.content = code, text, text.encode()


@pytest.mark.parametrize('code,body,ok', [
    (200, 'Ok.', True), (200, '', True), (204, '', True),
    (200, '{"added_torrent_ids":["f85a"],"failure_count":0}', True),
    (200, '{"failure_count":0}', True),
    (200, '{"added_torrent_ids":[],"failure_count":1}', False),
    (200, '{"added_torrent_ids":["a"],"failure_count":2}', False),
    (200, '{"added_torrent_ids":["a"]}', False),
    (200, '{"failure_count":"0"}', False),
    (200, '{broken', False), (200, 'Fails.', False), (200, '[]', False),
    (409, 'Ok.', False), (500, '', False), (415, 'Fails.', False),
    (200, '{"failure_count":0,"pending_count":0}', True),
    (200, '{"failure_count":0,"pending_count":1}', False),
    (202, '{"failure_count":0,"pending_count":1,"added_torrent_ids":[]}', False),
])
def test_add_ok(code, body, ok):
    assert add_ok(R(code, body)) is ok


def test_every_add_site_uses_add_ok():
    import os
    import app
    root = os.path.dirname(app.__file__)
    for f in ('tv_grab.py', 'movie_scanner.py'):
        src = open(os.path.join(root, f)).read()
        assert 'add_ok(r)' in src, f
        assert "not in ('Ok.', '')" not in src, f


