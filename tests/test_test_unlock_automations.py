"""Taylor 2026-10-29: Genre Roulette unlocked on test (follows LUMA_TEST_ALLOW); Franchise Completer and 4K
auto-grab stay off on test (v198). qBittorrent add replies (text or 5.2.0+ JSON) read the same everywhere."""
import pytest

from app import instance
from app.qbit_connector import add_ok

LOCKED = ('franchise_completer', 'upgrade_4k')


@pytest.fixture
def test_instance(monkeypatch):
    monkeypatch.setenv('LUMA_INSTANCE', 'test')
    monkeypatch.delenv('LUMA_TEST_ALLOW', raising=False)
    yield
    instance.uninstall_write_guard()


class FakeSettings:
    def __init__(self, d):
        self.d = d

    def get(self, k, default=None):
        return self.d.get(k, default)


def test_roulette_allowed_on_test_when_opted_in(test_instance, monkeypatch):
    monkeypatch.setenv('LUMA_TEST_ALLOW', 'roulette')
    assert instance.writes_allowed('roulette')
    instance.require('roulette')


def test_roulette_off_on_test_when_not_allowed(test_instance, monkeypatch):
    assert not instance.writes_allowed('roulette')
    monkeypatch.setenv('LUMA_TEST_ALLOW', 'movie_night')
    assert not instance.writes_allowed('roulette')
    monkeypatch.setenv('LUMA_INSTANCE', 'Test')                 # opt-ins honored only for exactly 'test'
    monkeypatch.setenv('LUMA_TEST_ALLOW', 'roulette')
    assert not instance.writes_allowed('roulette')


@pytest.mark.parametrize('job', LOCKED)
def test_fc_and_4k_stay_off_on_test_even_when_listed(test_instance, monkeypatch, job):
    monkeypatch.setenv('LUMA_TEST_ALLOW', 'roulette,franchise_completer,upgrade_4k,arr,qbit')
    assert not instance.writes_allowed(job)
    with pytest.raises(instance.WritesBlocked):
        instance.require(job)
    monkeypatch.setattr(instance, 'is_test', lambda: False)                 # prod keeps them
    assert instance.writes_allowed(job)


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


