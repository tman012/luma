"""v174 (Reviewer on c669f76).

1) REQUIRED: the coverage guard's exit never releases, and resets its streak, while the mount the
   path was on is dropped or the recorded mount is not mounted now: one known folder on the bare mount
   point stays Unavailable across scans at +0/+600/+1200/+3700 s, nothing detached. PM's rule as
   stated, no exception: a path retired from the NAS to local disk at the same path with under half its
   known folders stays Unavailable until the owner edits the path to another folder or removes it
   (both clear the recorded mount).
2) A streak whose first timestamp is in the future restarts now.
3) own_addresses(): each name resolves in its own try; one failing name never drops the rest.
Fake TMDB, temp folders, fake DNS only."""
import hashlib
import json
import os
import shutil
import socket
import unittest.mock as um

import pytest

from app import tv_scan, tv_store
from tests.test_file_management import store  # noqa: F401
from tests.test_tv_libraries import tv_env  # noqa: F401
from tests.test_tv_m34 import _state, _visible
from tests.test_tv_scan import PID, lib, rows  # noqa: F401
from tests.test_v171_m34 import _known, mount  # noqa: F401
from tests.tv_fake import fake_tmdb  # noqa: F401

T0 = 2000.0


def _coverage():
    raw = tv_store.get_meta(tv_scan.COVERAGE_META + PID)
    return json.loads(raw) if raw else None


def _one_known_on_bare_mount_point(lib, tmp_path):  # noqa: F811
    tv_scan.scan_all(now=1000.0)
    assert tv_store.get_meta(tv_scan.MOUNT_META + PID) == os.path.realpath(lib)
    known = sorted(_known())
    assert len(known) >= 3                                        # one folder is under half
    share = tmp_path / 'share'
    shutil.move(str(lib), str(share))
    lib.mkdir()                                                   # the bare mount point...
    shutil.copytree(str(share / known[0]), str(lib / known[0]))   # ...with one known folder on it
    return share, known


def test_a_dropped_mount_never_releases_and_nothing_detaches(lib, mount, tmp_path):  # noqa: F811
    _one_known_on_bare_mount_point(lib, tmp_path)
    before, seen, known = _state(), _visible(), _known()
    mount['on'] = False                                           # the mount drops
    assert tv_scan._dropped_mount(PID, os.path.realpath(lib))
    for dt in (0, 600, 1200, 3700):
        out = tv_scan.scan_all(now=T0 + dt)
        assert out['missing'] == [PID] and tv_scan.skipped(PID)    # Unavailable every time
        assert _coverage() is None                                 # no streak builds up
    assert _state() == before and _visible() == seen and _known() == known   # nothing detached
    assert tv_store.get_meta(tv_scan.MOUNT_META + PID) == os.path.realpath(lib)   # not re-recorded


def test_the_recorded_mount_not_mounted_is_enough(lib, mount, tmp_path, monkeypatch):  # noqa: F811
    _one_known_on_bare_mount_point(lib, tmp_path)
    before = _state()
    mount['on'] = False
    monkeypatch.setattr(tv_scan, '_dropped_mount', lambda pid, root: False)   # only the ismount signal
    for dt in (0, 600, 1200, 3700, 86400 * 2):
        tv_scan.scan_all(now=T0 + dt)
        assert tv_scan.skipped(PID) and _coverage() is None
    assert _state() == before


def test_a_streak_built_while_mounted_resets_when_the_mount_drops(lib, mount, tmp_path):  # noqa: F811
    _one_known_on_bare_mount_point(lib, tmp_path)
    for n, dt in enumerate((0, 600), 1):                          # mounted, coverage 1/N: counting
        tv_scan.scan_all(now=T0 + dt)
        assert tv_scan.skipped(PID) and _coverage()['scans'] == n
    mount['on'] = False
    tv_scan.scan_all(now=T0 + 3700)                               # would have been the releasing scan
    assert tv_scan.skipped(PID) and _coverage() is None
    mount['on'] = True                                            # back up, same set: count from scratch
    tv_scan.scan_all(now=T0 + 3800)
    assert tv_scan.skipped(PID) and _coverage()['scans'] == 1 and _coverage()['first'] == T0 + 3800


def test_a_retire_to_local_disk_at_the_same_path_stays_unavailable_until_the_path_is_edited(lib, mount, tmp_path):  # noqa: F811
    """PM's rule, no exception: the old mount is not mounted, so the exit never counts it as up."""
    _one_known_on_bare_mount_point(lib, tmp_path)                # NAS gone, a partial local copy
    mount['on'] = False                                           # same path, no longer a mount point
    before = _state()
    for dt in (0, 600, 3700, 86400 * 3):
        tv_scan.scan_all(now=T0 + dt)
        assert tv_scan.skipped(PID)
    assert _state() == before
    tv_scan.forget_mount(PID)                                     # what an edit to another folder / removal does
    assert tv_store.get_meta(tv_scan.MOUNT_META + PID) is None and tv_store.get_meta(tv_scan.DEV_META + PID) is None


def test_device_id_rule_another_device_at_the_same_path_is_not_up(lib, mount, tmp_path, monkeypatch):  # noqa: F811
    """PM's device-id rule: still a mount point (or no mount at all), but the folder's st_dev differs
    from the last good scan's: never counts as up, so the exit never releases."""
    _one_known_on_bare_mount_point(lib, tmp_path)
    dev = tv_store.get_meta(tv_scan.DEV_META + PID)
    assert dev == str(os.stat(os.path.realpath(lib)).st_dev)     # recorded at the good scan
    real_dev = tv_scan._dev_of
    monkeypatch.setattr(tv_scan, '_dev_of', lambda p: (real_dev(p) or 0) + 1)   # a different device now
    before = _state()
    for dt in (0, 600, 1200, 3700, 86400 * 2):
        tv_scan.scan_all(now=T0 + dt)
        assert tv_scan.skipped(PID) and _coverage() is None
    assert _state() == before
    monkeypatch.setattr(tv_scan, '_dev_of', real_dev)             # same device again: the exit counts as usual
    for dt in (90000, 90600):
        tv_scan.scan_all(now=T0 + dt)
        assert tv_scan.skipped(PID)
    tv_scan.scan_all(now=T0 + 90000 + 3600)
    assert not tv_scan.skipped(PID)


def test_no_device_record_yet_is_no_signal(lib, mount, tmp_path):  # noqa: F811
    """A path last scanned before v174 has no device id: the exit works as in v173 (mount up) and the
    next good scan records it."""
    _one_known_on_bare_mount_point(lib, tmp_path)
    tv_store.set_meta(tv_scan.DEV_META + PID, None)
    for dt in (0, 600):
        tv_scan.scan_all(now=T0 + dt)
        assert tv_scan.skipped(PID)
    tv_scan.scan_all(now=T0 + 3700)
    assert not tv_scan.skipped(PID)
    assert tv_store.get_meta(tv_scan.DEV_META + PID) == str(os.stat(os.path.realpath(lib)).st_dev)


def test_a_future_first_timestamp_restarts_now(lib, mount, tmp_path):  # noqa: F811
    _one_known_on_bare_mount_point(lib, tmp_path)
    shows = [f for f in tv_scan.show_folders(os.path.realpath(lib)) if not tv_scan._system_dir(f)]
    sig = hashlib.sha256('\x00'.join(sorted(shows)).encode('utf-8', 'surrogatepass')).hexdigest()[:32]
    tv_store.set_meta(tv_scan.COVERAGE_META + PID, json.dumps({'sig': sig, 'first': T0 + 10 ** 7, 'scans': 9}))
    before = _state()
    tv_scan.scan_all(now=T0)
    assert tv_scan.skipped(PID) and _state() == before
    assert _coverage() == {'sig': sig, 'first': T0, 'scans': 1}
    tv_scan.scan_all(now=T0 + 600)
    tv_scan.scan_all(now=T0 + 3700)                               # a normal hour from *now* releases
    assert not tv_scan.skipped(PID)


@pytest.mark.parametrize('bad', ['', None, 'x', [1]])
def test_an_unreadable_first_timestamp_restarts_now(bad):
    sig = hashlib.sha256(b'A').hexdigest()[:32]
    meta = {tv_scan.COVERAGE_META + 'p_x': json.dumps({'sig': sig, 'first': bad, 'scans': 2})}
    with um.patch.object(tv_store, 'get_meta', lambda k: meta.get(k)), \
            um.patch.object(tv_store, 'set_meta', lambda k, v: meta.__setitem__(k, v)):
        assert tv_scan._coverage_released('p_x', ['A'], 'coverage 1/3', T0) is False
    st = json.loads(meta[tv_scan.COVERAGE_META + 'p_x'])
    assert float(st['first']) == T0


# 3) own_addresses

def test_one_failing_name_never_drops_the_others(monkeypatch):
    from app import tracker_http
    monkeypatch.setattr(tracker_http, 'interface_addresses', lambda: frozenset())
    monkeypatch.setattr(tracker_http, '_public_behind_tunnel', lambda: False)
    monkeypatch.setattr(tracker_http, 'public_hosts',
                        lambda: frozenset({'luma.example.test', 'broken.example.test', 'bad.example.test'}))
    monkeypatch.setattr(socket, 'gethostname', lambda: 'kiosk-host')
    monkeypatch.setattr(socket, 'getfqdn', lambda: 'kiosk-host.lan')
    table = {'kiosk-host': '192.168.1.40', 'kiosk-host.lan': '192.168.1.41', 'luma.example.test': '203.0.113.9'}

    def fake(name, port, *a, **k):
        if name == 'broken.example.test':
            raise socket.gaierror(-2, 'Name or service not known')
        if name == 'bad.example.test':
            raise UnicodeError('label too long')
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (table[name], 0))]
    monkeypatch.setattr(socket, 'getaddrinfo', fake)
    tracker_http.reset_own_addresses_cache()
    try:
        assert tracker_http.own_addresses() >= {'192.168.1.40', '192.168.1.41', '203.0.113.9'}
    finally:
        tracker_http.reset_own_addresses_cache()
