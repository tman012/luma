"""RAR releases through the TV import and the movie import (app/unpack; the library mover is in test_library_mover).
Temp folders and fakes only."""
import os

import pytest

from app import movie_grabs, movie_import as mi, tv_downloads, unpack
from tests.test_file_management import store  # noqa: F401
from tests.test_tv_calendar import aired, scanned  # noqa: F401
from tests.test_tv_download_watch_v158a import H1, _on, dl, grab  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401
from tests.test_tv_scan import PID, lib, rows, select  # noqa: F401
from tests.test_unpack import MOVIE, rar4_volumes
from tests.test_v204_movie_import import H, REL, env, torrent  # noqa: F401
from tests.tv_fake import fake_tmdb  # noqa: F401


@pytest.fixture(autouse=True)
def inline(monkeypatch):
    unpack._reset()
    monkeypatch.setattr(unpack, '_start_worker', unpack._work)
    yield
    unpack._reset()


def test_a_rar_episode_is_unpacked_and_imported(dl):  # noqa: F811
    _on(1, 1)
    rel = 'Severance.S01E01.1080p.WEB-DL-GRP'
    d = grab(dl, H1, rel, [])
    rar4_volumes(str(d), rel.lower(), [(rel + '.mkv', MOVIE)])
    dl.tick()                                          # unpacks (inline here), then waits for the next pass
    dl.tick()
    st = tv_downloads.status(H1)
    assert st['state'] == 'imported', st
    assert [open(f['path'], 'rb').read() for f in st['files']] == [MOVIE]
    assert not (dl.root / '.luma-unpack' / H1).exists()


def test_the_movie_import_unpacks_a_rar_release(env, monkeypatch):  # noqa: F811
    dl, lib = env
    monkeypatch.setenv('LUMA_DOWNLOADS_ROOT', str(dl))
    for f in os.listdir(dl / REL):
        os.unlink(dl / REL / f)
    rar4_volumes(str(dl / REL), 'dune', [(REL + '.mkv', MOVIE)])
    movie_grabs.record(693134, REL, H)
    mi.tick(now=100, fetch=lambda: [torrent(dl)], path_map=lambda p: p)
    out = mi.tick(now=200, fetch=lambda: [torrent(dl)], path_map=lambda p: p)
    assert out == {'checked': 1, 'imported': 1}
    g = movie_grabs.by_hash(H)
    assert g['state'] == 'imported' and open(g['path'], 'rb').read() == MOVIE
    assert not (dl / '.luma-unpack' / H).exists()
