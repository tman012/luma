"""app/unpack: RAR releases are unpacked for import (Dec 2026, A Goofy Movie failed as 'no video files').

The archives are written here by rar4_volumes(): RAR 4 volumes with stored members, the layout scene releases use
(name.rar, name.r00.. or name.part1.rar..). Its block layout follows rarfile's RAR 3/4 parser; the real 83-volume
release was checked against rarfile separately (8.2 GB, CRC OK).
"""
import os
import re
import struct
import time
import zlib

import pytest
import rarfile

from app import unpack

H = 'ab' * 20
H2 = 'cd' * 20
DOS_TIME = ((40 << 9) | (1 << 5) | 1) << 16          # 2020-01-01


def _block(typ, flags, body=b''):
    rest = struct.pack('<BHH', typ, flags, 7 + len(body)) + body
    return struct.pack('<H', zlib.crc32(rest) & 0xFFFF) + rest


def rar4_volumes(folder, base, members, vol_size=64, new_numbering=False, method=0x30, password=False):
    """Writes the volumes of one archive holding *members* [(name, bytes)], each volume one piece of one member,
    and returns their paths in order. The last piece of a member carries the whole file's CRC, as RAR does."""
    pieces = []
    for name, data in members:
        chunks = [data[i:i + vol_size] for i in range(0, len(data), vol_size)] or [b'']
        for n, chunk in enumerate(chunks):
            pieces.append((name, data, chunk, n > 0, n < len(chunks) - 1))
    paths = []
    for v, (name, data, chunk, before, after) in enumerate(pieces):
        if new_numbering:
            fname = f'{base}.part{v + 1}.rar'
        else:
            fname = f'{base}.rar' if v == 0 else f'{base}.r{v - 1:02d}'
        main_flags = 0x0001 | (0x0100 if v == 0 else 0) | (0x0010 if new_numbering else 0)
        flags = 0x8000 | (0x0001 if before else 0) | (0x0002 if after else 0) | (0x0004 if password else 0)
        crc = zlib.crc32(chunk if after else data)
        raw = name.encode()
        body = struct.pack('<LLBLLBBHL', len(chunk), len(data), 3, crc, DOS_TIME, 29, method, len(raw),
                           0o100644 << 16) + raw
        last = v == len(pieces) - 1
        blob = (b'Rar!\x1a\x07\x00' + _block(0x73, main_flags, b'\x00' * 6) + _block(0x74, flags, body) + chunk
                + _block(0x7B, 0 if last else 0x0001))
        p = os.path.join(folder, fname)
        with open(p, 'wb') as f:
            f.write(blob)
        paths.append(p)
    return paths


def is_video(name):
    return name.lower().endswith(('.mkv', '.mp4'))


MOVIE = bytes(range(256)) * 3 + b'end'


@pytest.fixture(autouse=True)
def clean():
    unpack._reset()
    yield
    unpack._reset()


def run_inline(monkeypatch):
    """The worker runs in the calling thread, so a test sees the result at once."""
    monkeypatch.setattr(unpack, '_start_worker', unpack._work)


def test_old_style_volumes_unpack_to_the_movie(tmp_path, monkeypatch):
    run_inline(monkeypatch)
    rel = tmp_path / 'Heat.1995'
    rel.mkdir()
    vols = rar4_volumes(str(rel), 'heat', [('Heat.1995.1080p.mkv', MOVIE)])
    assert [os.path.basename(v) for v in vols][:3] == ['heat.rar', 'heat.r00', 'heat.r01'] and len(vols) == 13
    assert unpack.ensure(H, str(tmp_path), vols, is_video) == ('running', None)   # it ran inline meanwhile
    state, got = unpack.ensure(H, str(tmp_path), vols, is_video)
    assert state == 'done'
    assert got == [str(tmp_path / '.luma-unpack' / H / 'Heat.1995.1080p.mkv')]
    assert open(got[0], 'rb').read() == MOVIE
    assert sorted(os.listdir(rel)) == sorted(os.path.basename(v) for v in vols)   # the download is untouched


def test_new_style_part_volumes_and_only_the_video_members(tmp_path, monkeypatch):
    run_inline(monkeypatch)
    vols = rar4_volumes(str(tmp_path), 'show', [('Show.S01E01.mkv', MOVIE), ('show.nfo', b'info')],
                        new_numbering=True)
    assert os.path.basename(vols[0]) == 'show.part1.rar'
    unpack.ensure(H, str(tmp_path), vols, is_video)
    state, got = unpack.ensure(H, str(tmp_path), vols, is_video)
    assert state == 'done' and [os.path.basename(g) for g in got] == ['Show.S01E01.mkv']


def test_first_volumes_picks_each_archive_start():
    names = ['a/x.rar', 'a/x.r00', 'a/x.r01', 'b/y.part01.rar', 'b/y.part02.rar', 'c/z.part1.rar', 'c/z.part2.rar']
    assert unpack.first_volumes(names) == ['a/x.rar', 'b/y.part01.rar', 'c/z.part1.rar']
    assert unpack.is_volume('x.r71') and unpack.is_volume('X.RAR') and not unpack.is_volume('x.nfo')


@pytest.mark.parametrize('case, reason', [
    ('crc', 'damaged RAR archive'),
    ('password', 'password-protected RAR archive'),
    ('compressed', 'compressed RAR archive and no unrar in this install'),
    ('no-video', 'no video in the RAR archive'),
    ('space', 'not enough space in the downloads folder to unpack'),
    ('read-only', "can't write the .luma-unpack folder in the downloads folder"),
])
def test_an_archive_that_cant_be_unpacked_fails_with_the_reason_and_leaves_nothing(tmp_path, monkeypatch, case,
                                                                                    reason):
    run_inline(monkeypatch)
    kw = {}
    members = [('Movie.mkv', MOVIE)]
    if case == 'password':
        kw['password'] = True
    elif case == 'compressed':
        kw['method'] = 0x33

        def no_tool():
            raise rarfile.RarCannotExec('no unrar tool')
        monkeypatch.setattr(rarfile, 'tool_setup', no_tool)
    elif case == 'no-video':
        members = [('movie.nfo', b'just text')]
    elif case == 'space':
        real = os.statvfs

        class Full:
            f_bavail, f_frsize = 10, 4096

        monkeypatch.setattr(unpack.os, 'statvfs', lambda p: Full() if '.luma-unpack' in str(p) else real(p))
    if case == 'read-only':                            # Dec 16: the live downloads mount was read-only
        def ro(*a, **k):
            raise OSError(30, 'Read-only file system')
        monkeypatch.setattr(unpack.os, 'makedirs', ro)
    vols = rar4_volumes(str(tmp_path), 'movie', members, **kw)
    if case == 'crc':
        last = vols[-1]
        b = bytearray(open(last, 'rb').read())
        b[-30] ^= 0xFF                                     # a byte of the last piece's data
        open(last, 'wb').write(bytes(b))
    unpack.ensure(H, str(tmp_path), vols, is_video)
    state, why = unpack.ensure(H, str(tmp_path), vols, is_video)
    assert state == 'failed' and why.startswith(reason), why
    out = tmp_path / '.luma-unpack' / H
    assert not out.exists() or not [f for f in os.listdir(out) if not f.startswith('.done')]
    assert not (out / '.done').exists()


def test_a_failure_is_retried_after_the_hold(tmp_path, monkeypatch):
    run_inline(monkeypatch)
    vols = rar4_volumes(str(tmp_path), 'movie', [('movie.nfo', b'x')])
    t = time.time()                                   # the worker stamps a failure with the real clock
    unpack.ensure(H, str(tmp_path), vols, is_video, now=t)
    assert unpack.ensure(H, str(tmp_path), vols, is_video, now=t + 60)[0] == 'failed'
    for v in vols:
        os.unlink(v)
    vols = rar4_volumes(str(tmp_path), 'movie', [('Movie.mkv', MOVIE)])
    unpack.ensure(H, str(tmp_path), vols, is_video, now=t + unpack.FAILED_HOLD_S + 1)
    assert unpack.ensure(H, str(tmp_path), vols, is_video)[0] == 'done'


def test_member_names_cant_climb_out(tmp_path, monkeypatch):
    run_inline(monkeypatch)
    vols = rar4_volumes(str(tmp_path), 'movie', [('../../evil.mkv', MOVIE), ('dir\\Inner.mkv', MOVIE[:100])])
    unpack.ensure(H, str(tmp_path), vols, is_video)
    state, got = unpack.ensure(H, str(tmp_path), vols, is_video)
    assert state == 'done'
    assert [os.path.relpath(g, tmp_path) for g in got] == [f'.luma-unpack/{H}/Inner.mkv', f'.luma-unpack/{H}/evil.mkv']
    assert not (tmp_path.parent / 'evil.mkv').exists()


def test_a_cut_off_run_starts_over(tmp_path, monkeypatch):
    run_inline(monkeypatch)
    out = tmp_path / '.luma-unpack' / H
    out.mkdir(parents=True)
    (out / ('Movie.mkv' + unpack.PARTIAL)).write_bytes(b'half')
    vols = rar4_volumes(str(tmp_path), 'movie', [('Movie.mkv', MOVIE)])
    unpack.ensure(H, str(tmp_path), vols, is_video)
    assert sorted(os.listdir(out)) == ['.done', 'Movie.mkv']


def test_runs_in_the_background_one_at_a_time(tmp_path):
    vols = rar4_volumes(str(tmp_path), 'a', [('A.mkv', MOVIE)])
    vols2 = rar4_volumes(str(tmp_path), 'b', [('B.mkv', MOVIE)])
    assert unpack.ensure(H, str(tmp_path), vols, is_video)[0] == 'running'
    assert unpack.ensure(H2, str(tmp_path), vols2, is_video)[0] == 'running'
    unpack._worker.join(10)
    assert unpack.ensure(H, str(tmp_path), vols, is_video)[0] == 'done'
    assert unpack.ensure(H2, str(tmp_path), vols2, is_video)[0] == 'done'


def test_only_a_torrent_hash_names_a_folder(tmp_path):
    (tmp_path / '.luma-unpack' / 'keep').mkdir(parents=True)
    unpack.remove(str(tmp_path), '')                      # never the whole .luma-unpack folder
    unpack.remove(str(tmp_path), '../x')
    assert (tmp_path / '.luma-unpack' / 'keep').is_dir()
    assert unpack.ensure('', str(tmp_path), ['x.rar'], is_video) == ('failed', 'no torrent hash to unpack under')


def test_remove_and_sweep(tmp_path, monkeypatch):
    run_inline(monkeypatch)
    vols = rar4_volumes(str(tmp_path), 'movie', [('Movie.mkv', MOVIE)])
    unpack.ensure(H, str(tmp_path), vols, is_video)
    unpack.remove(str(tmp_path), H)
    assert not (tmp_path / '.luma-unpack' / H).exists()
    old = tmp_path / '.luma-unpack' / H2
    old.mkdir()
    (tmp_path / '.luma-unpack' / 'not-ours').mkdir()
    os.utime(old, (1000, 1000))
    assert unpack.sweep(str(tmp_path), now=1000 + unpack.SWEEP_AFTER_S - 1) == 0
    assert unpack.sweep(str(tmp_path), now=1000 + unpack.SWEEP_AFTER_S + 1) == 1
    assert sorted(os.listdir(tmp_path / '.luma-unpack')) == ['not-ours']


def test_an_item_queued_as_the_worker_leaves_gets_a_new_worker(tmp_path, monkeypatch):
    """Dec 16 (CI): ensure() asked is_alive(), and a worker that had found the queue empty but not yet ended
    counted as alive, so the next item waited for good. Now the worker gives up the queue under the lock."""
    starts = []
    monkeypatch.setattr(unpack, '_start_worker', lambda: starts.append(1))
    vols = rar4_volumes(str(tmp_path), 'a', [('A.mkv', MOVIE)])
    vols2 = rar4_volumes(str(tmp_path), 'b', [('B.mkv', MOVIE)])
    unpack.ensure(H, str(tmp_path), vols, is_video)
    assert starts == [1]
    unpack.ensure(H2, str(tmp_path), vols2, is_video)
    assert starts == [1]                                  # a worker owns the queue: it takes this one too
    unpack._work()                                        # that worker: both done, then it leaves
    assert unpack.ensure(H, str(tmp_path), vols, is_video)[0] == 'done'
    assert unpack.ensure(H2, str(tmp_path), vols2, is_video)[0] == 'done'
    vols3 = rar4_volumes(str(tmp_path), 'c', [('C.mkv', MOVIE)])
    unpack.ensure('ef' * 20, str(tmp_path), vols3, is_video)
    assert starts == [1, 1]                               # it left, so a new worker starts


def test_the_image_installs_unrar_and_the_build_checks_it():
    """Compressed RAR releases need unrar: the image installs it and its build fails without it (Dec 16, the owner:
    'a PERMANENT solution')."""
    dockerfile = open(os.path.join(os.path.dirname(__file__), '..', 'Dockerfile')).read()
    assert re.search(r'^\s+unrar \\$', dockerfile, re.M)
    assert 'Components: main non-free' in dockerfile
    assert 'rarfile.tool_setup(unar=False, bsdtar=False, sevenzip=False, sevenzip2=False)' in dockerfile
