"""Round 6: forwarded host via trusted proxies, proxy range limits, LAN host record."""

import json
import logging
from types import SimpleNamespace

import pytest

import app.main
import app.user_auth as user_auth
from app import access, lan_hosts

PROXY = {'REMOTE_ADDR': '10.0.0.1'}
LAN_XFF = {'X-Forwarded-For': '192.168.1.30'}


@pytest.fixture
def client(test_app, tmp_path, monkeypatch):
    monkeypatch.setattr(app.main, '_LAN_HOSTS_DIR', tmp_path)
    lan_hosts._last_write.clear()
    user_auth.create_user('owner', '1234', is_admin=True)
    app.main.settings.update({'security': {'trusted_proxies': '10.0.0.1'}})
    return test_app.test_client()


def _me(client, env=PROXY, **headers):
    return client.get('/api/auth/me', headers=headers, environ_base=env)


# --- item 1 -----------------------------------------------------------------


def test_untrusted_peer_xfh_ignored(client):
    r = _me(client, env={'REMOTE_ADDR': '192.168.1.20'}, Host='docker-server', **{'X-Forwarded-Host': 'evil.com'})
    assert r.status_code == 200   # XFH from a non-proxy is ignored; Host decides


def test_flag_checked_by_should_authenticate():
    req = SimpleNamespace(remote_addr='192.168.1.20', headers={}, host='docker-server',
                          environ={access.HOST_UNTRUSTED: True})
    assert access.should_authenticate(SimpleNamespace(get=lambda k, d=None: d), req) is True


# --- item 2 -----------------------------------------------------------------


def test_broad_ranges_ignored_on_parse_and_logged(caplog):
    access._warned.clear()
    s = SimpleNamespace(get=lambda k, d=None: '0.0.0.0/0, ::/0, 172.20.0.0/16, 203.0.113.0/24'
                        if k == 'security.trusted_proxies' else d)
    with caplog.at_level(logging.WARNING, logger='app.access'):
        nets = access.trusted_proxies(s)
    assert [str(n) for n in nets] == ['172.20.0.0/16', '203.0.113.0/24']
    assert 'ignoring trusted proxy 0.0.0.0/0' in caplog.text
    assert 'public address range' in caplog.text


def test_all_hops_trusted_gives_no_client():
    s = SimpleNamespace(get=lambda k, d=None: '172.20.0.0/16' if k == 'security.trusted_proxies' else d)
    req = SimpleNamespace(remote_addr='172.20.0.2', headers={'X-Forwarded-For': '172.20.0.5, 172.20.0.3'})
    assert access.client_ip(req, s) is None


# --- item 3 -----------------------------------------------------------------

LAN = {'REMOTE_ADDR': '192.168.1.20'}


def test_last_write_capped(tmp_path):
    lan_hosts._last_write.clear()
    for i in range(10 * lan_hosts.MAX_NAMES):
        lan_hosts.record(f'h{i}.lan', tmp_path)
    assert len(lan_hosts._last_write) <= 4 * lan_hosts.MAX_NAMES + 1


# --- item 5 -----------------------------------------------------------------

def test_one_suffix_list():
    assert not hasattr(lan_hosts, 'PRIVATE_SUFFIXES')
    for name in ('a.local', 'a.lan', 'a.home.arpa', 'a.internal', 'a.localdomain', 'a.home', 'tv'):
        assert lan_hosts.is_seedable(name) and access.is_home_name(name)
    for name in ('a.corp', 'a.private', 'a.intranet', 'a.example.com'):
        assert not lan_hosts.is_seedable(name) and not access.is_home_name(name)
