"""v158a TV download watch: only luma-tv torrents, through the mover's transfer
(hardlink/copy, never overwrite, never delete), linked in tv.db on the same pass."""
import datetime as dt
import os
import time

import pytest

from app import instance, library_mover as lm, tv_calendar, tv_downloads, tv_store
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_library_mover import Resp, Settings
from tests.test_tv_calendar import aired, scanned  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401
from tests.test_tv_scan import PID, lib, rows, select  # noqa: F401
from tests.tv_fake import fake_tmdb  # noqa: F401

H1, H2, H3 = 'a' * 40, 'b' * 40, 'c' * 40


class Q:
    def __init__(self):
        self.torrents, self.calls = [], []

    def factory(self):
        q = self

        class S:
            def post(self, url, data=None, timeout=None, **kw):
                q.calls.append(('POST', url, data))
                return Resp()

            def get(self, url, params=None, timeout=None, **kw):
                q.calls.append(('GET', url, dict(params or {})))
                assert url.endswith(('/api/v2/torrents/info', '/api/v2/torrents/files')), url
                return Resp(data=list(q.torrents))         # a misbehaving qBit: answers everything

            def close(self):
                pass
        return S()


@pytest.fixture(autouse=True)
def _release_names(monkeypatch):
    """v185: these tests are about the watch, not naming: keep the release's name and 'Season 0N'
    (tests/test_v185_naming.py covers the Sonarr-style names)."""
    from app import tv_naming
    monkeypatch.setattr(tv_downloads, '_naming', lambda: {**tv_naming.DEFAULTS, 'rename_episodes': False,
                                                          'season_folder': 'Season {season:00}'})


@pytest.fixture
def dl(scanned, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lm, 'STABLE_WAIT_S', 0)
    monkeypatch.setattr(lm, 'MIN_VIDEO_BYTES', 10)
    monkeypatch.delenv('LUMA_TV_CATEGORY', raising=False)
    monkeypatch.delenv('LUMA_TV_CATEGORY', raising=False)
    monkeypatch.setenv('LUMA_REMOTE_MOVER', '0')             # local mover: the temp library is not /media
    from app import tv_plex                                   # v158c: no Plex keys left by an earlier test
    monkeypatch.setattr(tv_plex, '_have', set())
    monkeypatch.setitem(tv_plex._state, 'down', False)
    lm.init(settings=Settings())
    root = tmp_path / 'downloads'
    (root / 'incomplete').mkdir(parents=True)
    monkeypatch.setenv('LUMA_DOWNLOADS_ROOT', str(root))
    q = Q()

    class E:
        pass
    e = E()
    e.root, e.q, e.lib = root, q, scanned
    e.tick = lambda now=None: tv_downloads.tick(now=now, session_factory=q.factory)
    return e


def grab(e, h, name, files, tags='luma-tv', progress=1.0):
    d = e.root / name
    d.mkdir(parents=True, exist_ok=True)
    for f in files:
        (d / f).write_bytes(b'episode-bytes' * 10)
    e.q.torrents.append({'hash': h, 'name': name, 'tags': tags, 'category': 'tv', 'progress': progress,
                         'save_path': str(e.root) + '/', 'content_path': str(d), 'added_on': time.time() - 100,
                         'completion_on': int(time.time())})
    return d


def _down(season, episode):
    out = tv_calendar.calendar(dt.date(2026, 10, 11), 7)['episodes']
    return next(x['downloaded'] for x in out if x['show'] == 'Severance' and (x['season'], x['episode']) == (season, episode))


def _on(season, episode):
    """The scanned library is Future, and the fake air date is 2022, so this episode is unmonitored.
    A category torrent is not a manual request and must not import it that way. These tests are the
    monitored category watch, so this one episode is turned on here. That does not start a search."""
    with tv_store.write() as conn:
        sid = conn.execute("SELECT id FROM series WHERE title = 'Severance'").fetchone()['id']
        conn.execute('UPDATE series SET monitored = 1 WHERE id = ?', (sid,))
        conn.execute('UPDATE episodes SET monitored = 1 WHERE series_id = ? AND season_number = ? AND episode_number = ?',
                     (sid, season, episode))


def test_imports_only_the_tv_tag_and_links_the_card_on_the_same_pass(dl):
    _on(2, 3)
    src = grab(dl, H1, 'Severance.S02E03.1080p.WEB-DL.DDP5.1-GRP', ['Severance.S02E03.1080p.WEB-DL.DDP5.1-GRP.mkv'])
    other = grab(dl, H2, 'Severance.S02E04.1080p.WEB-DL-GRP', ['Severance.S02E04.1080p.WEB-DL-GRP.mkv'], tags='luma-movies')
    prod = grab(dl, H3, 'Severance.S02E06.1080p.WEB-DL-GRP', ['Severance.S02E06.1080p.WEB-DL-GRP.mkv'], tags='sonarr')
    assert _down(2, 3) is False
    before_src = {p: p.stat().st_mtime_ns for d in (src, other, prod) for p in d.iterdir()}
    out = dl.tick()
    assert out == {'checked': 1, 'imported': 1}
    dest = dl.lib / 'Severance (2022)' / 'Season 02' / 'Severance.S02E03.1080p.WEB-DL.DDP5.1-GRP.mkv'
    assert dest.is_file()
    assert _down(2, 3) is True and _down(2, 4) is False and _down(2, 6) is False
    assert {p: p.stat().st_mtime_ns for d in (src, other, prod) for p in d.iterdir()} == before_src   # sources untouched
    assert not (dl.lib / 'Severance (2022)' / 'Season 02' / 'Severance.S02E04.1080p.WEB-DL-GRP.mkv').exists()
    assert all(m == 'GET' or u.endswith('/api/v2/auth/login') for m, u, _ in dl.q.calls)    # reads only (+ sign-in)
    assert [c[2] for c in dl.q.calls if c[1].endswith('/torrents/info')] == [{'category': 'luma-tv', 'filter': 'completed'},
                                                                          {'tag': 'luma-tv', 'filter': 'completed'}]
    st = tv_downloads.status(H1)
    assert st['state'] == 'imported' and st['files'][0]['linked'] is True
    assert tv_downloads.status(H2) is None and tv_downloads.status(H3) is None
    assert dl.tick() == {'checked': 0, 'imported': 0}                                   # once


def test_never_overwrites_and_waits_while_incomplete_or_unwritable(dl, monkeypatch):
    _on(2, 3)
    season = dl.lib / 'Severance (2022)' / 'Season 02'
    season.mkdir(parents=True, exist_ok=True)
    keep = season / 'Severance.S02E03.720p.HDTV-OLD.mkv'
    grab(dl, H1, 'Severance.S02E03.720p.HDTV-OLD', [keep.name], progress=0.5)
    keep.write_bytes(b'already-here')
    assert dl.tick()['checked'] == 0                                                     # not complete
    dl.q.torrents[0]['progress'] = 1.0
    real_access = os.access
    monkeypatch.setattr(tv_downloads.os, 'access', lambda p, m: False if os.path.realpath(p) == str(dl.lib.resolve()) else real_access(p, m))
    dl.tick()
    assert tv_downloads.status(H1)['state'] == 'waiting' and tv_downloads.status(H1)['error'] == tv_downloads.NOT_WRITABLE
    monkeypatch.setattr(tv_downloads.os, 'access', real_access)
    dl.tick()
    assert keep.read_bytes() == b'already-here'                                          # never overwritten
    assert tv_downloads.status(H1)['files'][0]['how'] == 'exists'


def test_unknown_shows_wait(dl, monkeypatch):
    assert instance.writes_allowed('tv_import')
    grab(dl, H1, 'Nobody.Knows.This.S01E01.1080p.WEB-DL-GRP', ['Nobody.Knows.This.S01E01.1080p.WEB-DL-GRP.mkv'])
    dl.tick()
    assert tv_downloads.status(H1)['state'] == 'waiting' and tv_downloads.status(H1)['error'] == tv_downloads.NO_SHOW


def test_the_tv_tag_can_never_be_the_movie_tag_or_an_app_category(monkeypatch):
    for bad in ('luma-movies', 'sonarr', 'tv', 'bad,tag', ''):
        monkeypatch.setenv('LUMA_TV_CATEGORY', bad)
        assert tv_downloads.tag_name() == 'luma-tv'
    monkeypatch.setenv('LUMA_TV_CATEGORY', 'my-tv')
    assert tv_downloads.tag_name() == 'my-tv'


# ------------------------------------------------------------------ v158b (PM rulings 2 and 4, Reviewer M2)


def _full_library(dl, monkeypatch):
    from app import library_notify
    st = {'full': True, 'tries': 0, 'pushes': []}
    real = lm._check_space

    def check(path, size):
        st['tries'] += 1
        if st['full'] == 'mkdir':                           # reported space is fine, a new folder is refused
            raise OSError(28, 'No space left on device')
        if st['full']:
            raise lm.InsufficientSpace(lm.INSUFFICIENT_SPACE, path, 50)
        return real(path, size)
    monkeypatch.setattr(lm, '_check_space', check)
    monkeypatch.setattr(library_notify, '_push', lambda *a: st['pushes'].append(a[0]))
    monkeypatch.setattr(tv_downloads.fm, 'load', (lambda real: (lambda: {**real(), 'transfer': 'copy'}))(tv_downloads.fm.load))
    _on(2, 3)
    grab(dl, H1, 'Severance.S02E03.1080p.WEB-DL-GRP', ['Severance.S02E03.1080p.WEB-DL-GRP.mkv'])
    return st


@pytest.mark.parametrize('how', [True, 'mkdir'])
def test_a_full_library_is_tried_every_15_min_until_it_fits_and_tells_once(dl, monkeypatch, how):
    """Owner, Dec 28, 2026: replaces v158b's single automatic retry."""
    st = _full_library(dl, monkeypatch)
    st['full'] = how
    t0 = 10_000.0
    for i in range(12):                                     # past the old single retry and the 6 file-error tries
        at = t0 + i * lm.SPACE_RETRY_S
        dl.tick(now=at)
        assert st['tries'] == i + 1
        assert (tv_downloads.status(H1)['state'], tv_downloads.status(H1)['error']) == ('failed', lm.INSUFFICIENT_SPACE)
        dl.tick(now=at + 60)
        dl.tick(now=at + lm.SPACE_RETRY_S - 1)
        assert st['tries'] == i + 1                         # no per-minute retries
    assert st['pushes'] == ['Media storage is full']
    assert [f['hash'] for f in tv_downloads.failures()] == [H1]
    assert tv_downloads.retry(H1)                           # the Retry button does not wait
    dl.tick(now=at + 120)
    assert st['tries'] == 13
    st['full'] = False
    dl.tick(now=at + 120 + lm.SPACE_RETRY_S)
    assert tv_downloads.status(H1)['state'] == 'imported' and tv_downloads.failures() == []


def test_an_episode_given_up_on_for_a_full_disk_by_an_older_version_is_tried_again(dl, monkeypatch):
    st = _full_library(dl, monkeypatch)
    st['full'] = False
    tv_downloads._save(H1, state='failed', error='file error (ENOSPC)', at=1, finished=1, os_errors=6)
    dl.tick(now=10_000.0)
    assert tv_downloads.status(H1)['state'] == 'imported' and 'Media storage is full' not in st['pushes']


def test_settled_torrents_are_not_read_one_by_one(dl, monkeypatch):
    """Hundreds of finished torrents stay in qBittorrent: each pass takes their records in one read."""
    for i in range(30):
        grab(dl, f'{i:040x}', f'Done.S01E{i:02}.1080p-GRP', [])
        tv_downloads._save(f'{i:040x}', state='imported')
    _on(2, 3)
    grab(dl, H1, 'Severance.S02E03.1080p.WEB-DL-GRP', ['Severance.S02E03.1080p.WEB-DL-GRP.mkv'])
    asked, real = [], tv_downloads.status
    monkeypatch.setattr(tv_downloads, 'status', lambda h: asked.append(h) or real(h))
    assert dl.tick() == {'checked': 1, 'imported': 1}
    assert set(asked) == {H1}


def test_a_torrent_settled_since_the_pass_began_is_left_alone(dl, monkeypatch):
    _on(2, 3)
    grab(dl, H1, 'Severance.S02E03.1080p.WEB-DL-GRP', ['Severance.S02E03.1080p.WEB-DL-GRP.mkv'])
    tv_downloads._save(H1, state='imported')
    monkeypatch.setattr(tv_downloads, '_statuses', lambda: {H1: {'state': 'waiting'}})
    assert dl.tick() == {'checked': 0, 'imported': 0}
