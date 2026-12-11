"""PM ruling: destructive file actions need the owner signed in with a session,
even with LAN sign-in off (start_flow.require_signed_in_owner). Everything
else keeps today's LAN behavior."""
import pytest
from flask import Flask

from app import start_flow, storage_cleanup
from tests.test_file_management import HDR
from tests.test_home_rails import REMOTE, _client

CLEANUP = '/api/storage/downloads/cleanup'
LAN = {'REMOTE_ADDR': '192.168.1.20'}
KEY = 'svc-' + 'k' * 20


@pytest.fixture
def full(test_app, monkeypatch):
    import app.main
    monkeypatch.delenv('LUMA_MINIMAL', raising=False)
    calls = []
    monkeypatch.setattr(storage_cleanup, 'run_cleanup',
                        lambda target, **kw: (calls.append(target), {'success': True})[1])
    monkeypatch.setattr(app.main, '_SERVICE_API_KEY', KEY)
    app.main.settings.update({'security': {'auth_required': 'disabled_local'}})
    test_app.calls = calls
    return test_app


def _post(c, env=LAN, headers=HDR):
    return c.post(CLEANUP, json={'target_bytes': 5}, environ_base=env, headers=headers)


@pytest.mark.parametrize('env', [LAN, REMOTE])
def test_the_signed_in_owner_may(full, env):
    owner = _client(full)
    r = _post(owner, env)
    assert r.status_code == 200 and full.calls == [5]


@pytest.mark.parametrize('env', [LAN, REMOTE])
def test_the_service_key_gets_401(full, env):
    _client(full)
    r = _post(full.test_client(), env, dict(HDR, **{'X-API-Key': KEY}))   # kiosk and companion apps
    assert r.status_code == 401 and r.get_json()['sign_in'] is True
    assert full.calls == []


def test_no_session_from_outside_gets_401(full):
    _client(full)
    assert _post(full.test_client(), REMOTE).status_code == 401


@pytest.mark.parametrize('who', ['admin', 'viewer', 'guest'])
def test_others_get_403(full, who):
    _client(full)                                             # the owner
    c = _client(full, admin=(who == 'admin'), name=who)       # another admin, a viewer, a guest
    r = _post(c)
    assert r.status_code == 403 and r.get_json() == {'error': 'Owner only'}
    assert full.calls == []


def test_a_plex_approved_viewer_gets_403(full, monkeypatch):
    from app import user_auth
    _client(full)
    c = _client(full, admin=False, name='plexer')
    monkeypatch.setattr(user_auth, 'is_plex_approved', lambda u: True)
    assert _post(c).status_code == 403 and full.calls == []


def test_the_decorator_on_any_route(full, monkeypatch):
    """require_signed_in_owner is reusable: a future TV or movie delete gets
    the same answers by decorating its route."""
    hit = []

    @start_flow.signed_in_owner_required
    def delete_something():
        hit.append(1)
        return 'deleted'
    owner = _client(full)
    with full.test_request_context('/x', environ_base=LAN):
        import app.main
        app.main.load_current_user()
        resp = delete_something()
        assert resp[1] == 401 and hit == []
    with full.test_request_context('/x', environ_base=LAN,
                                   headers={'Cookie': owner.get_cookie('luma_auth_session').key + '='
                                            + owner.get_cookie('luma_auth_session').value}):
        app.main.load_current_user()
        assert delete_something() == 'deleted' and hit == [1]


# ------------------------------------------------- /api/downloads/remove/<hash>

H = 'a' * 40


class _Qbit:
    def __init__(self):
        self.posts = []

    def __call__(self):
        q = self

        class R:
            def __init__(self, text='Ok.'):
                self.status_code, self.text = 200, text

        class S:
            def post(self, url, data=None, **kw):
                q.posts.append((url.rsplit('/api/v2/', 1)[-1], dict(data or {})))
                return R()
        return S()


@pytest.fixture
def qbit(full, monkeypatch):
    import app.main
    q = _Qbit()
    monkeypatch.setattr(app.main, '_qbit_new_session', q)
    real_get = app.main.settings.get
    monkeypatch.setattr(app.main.settings, 'get',
                        lambda k, d=None: 'http://qbit.test:8080' if k == 'qbittorrent.url' else real_get(k, d))
    return q


def _remove(c, delete, env=LAN, headers=HDR, how='query'):
    url = f'/api/downloads/remove/{H}'
    if how == 'query':
        return c.delete(f'{url}?deleteFiles={"true" if delete else "false"}', environ_base=env, headers=headers)
    return c.post(url, json={'delete_files': delete}, environ_base=env, headers=headers)


def test_deleting_files_denies_everyone_else(full, qbit):
    _client(full)
    for c in (_client(full, name='admin2'), _client(full, admin=False, name='viewer'),
              _client(full, admin=False, name='guest')):
        assert _remove(c, True).status_code == 403
    for env in (LAN, REMOTE):
        r = _remove(full.test_client(), True, env, dict(HDR, **{'X-API-Key': KEY}))   # kiosk / companion apps
        assert r.status_code == 401 and r.get_json()['sign_in'] is True
    assert _remove(full.test_client(), True, REMOTE).status_code == 401
    assert qbit.posts == []


def test_removing_without_files_is_owner_only_too(full, qbit):
    owner = _client(full)
    for c in (_client(full, name='admin2'), _client(full, admin=False, name='viewer')):
        for how in ('query', 'body'):
            assert _remove(c, False, how=how).status_code == 403
    assert _remove(full.test_client(), False, REMOTE).status_code == 401
    assert _remove(full.test_client(), False, REMOTE, dict(HDR, **{'X-API-Key': KEY})).status_code == 401
    assert qbit.posts == []
    assert _remove(owner, False).status_code == 200
    assert [d['deleteFiles'] for path, d in qbit.posts if path == 'torrents/delete'] == ['false']


# ------------------------------------------------- /api/ha/service

@pytest.fixture
def ha(full, monkeypatch):
    import app.main
    from app import ha_service
    sent = []
    monkeypatch.setattr(app.main, '_ha_creds', lambda: ('http://ha.test:8123', 'token'))
    monkeypatch.setattr(ha_service, 'call_service',
                        lambda url, token, domain, service, data: (sent.append((domain, service)), {'ok': True})[1])
    full.sent = sent
    return full


def _ha(c, env=REMOTE, headers=HDR):
    return c.post('/api/ha/service', json={'domain': 'scene', 'service': 'turn_on', 'data': {}},
                  environ_base=env, headers=headers)


def test_home_assistant_calls_are_refused_for_everyone_else(ha):
    _client(ha)
    for c in (_client(ha, name='admin2'), _client(ha, admin=False, name='viewer')):
        assert _ha(c).status_code == 403
    assert _ha(ha.test_client()).status_code == 401
    assert _ha(ha.test_client(), headers=dict(HDR, **{'X-API-Key': 'wrong'})).status_code == 401
    assert ha.sent == []


def test_home_assistant_calls_from_the_owner_and_the_service_key(ha):
    """The service key is how Sports Hub turns a room on."""
    assert _ha(_client(ha)).get_json() == {'ok': True}
    assert _ha(ha.test_client(), headers={'X-API-Key': KEY}).get_json() == {'ok': True}
    assert ha.sent == [('scene', 'turn_on')] * 2


# ------------------------------------------------- /api/downloads-guard/run (prod blocker)

GUARD_RUN = '/api/downloads-guard/run'


@pytest.fixture
def guard(full, monkeypatch):
    from app import downloads_guard
    runs = []
    monkeypatch.setattr(downloads_guard, 'trigger_manual_run', lambda dry_run=True: runs.append(dry_run))
    full.runs = runs
    return full


def _run(c, dry, env=LAN, headers=HDR):
    body = {} if dry is None else {'dry_run': dry}
    return c.post(GUARD_RUN, json=body, environ_base=env, headers=headers)


@pytest.mark.parametrize('env', [LAN, REMOTE])
def test_guard_real_run_signed_in_owner_may(guard, env):
    owner = _client(guard)
    r = _run(owner, False, env)
    assert r.status_code == 200 and r.get_json() == {'ok': True, 'dry_run': False}
    assert guard.runs == [False]


@pytest.mark.parametrize('env', [LAN, REMOTE])
def test_guard_real_run_service_key_gets_401(guard, env):
    _client(guard)
    r = _run(guard.test_client(), False, env, dict(HDR, **{'X-API-Key': KEY}))
    assert r.status_code == 401 and r.get_json()['sign_in'] is True
    assert guard.runs == []


def test_guard_real_run_remote_no_session_gets_401(guard):
    _client(guard)
    r = _run(guard.test_client(), False, REMOTE)
    assert r.status_code == 401
    assert guard.runs == []


@pytest.mark.parametrize('who', ['admin', 'viewer', 'guest'])
def test_guard_real_run_others_get_403(guard, who):
    _client(guard)
    c = _client(guard, admin=(who == 'admin'), name=who)
    r = _run(c, False)
    assert r.status_code == 403 and r.get_json() == {'error': 'Owner only'}
    assert guard.runs == []


def test_guard_real_run_plex_approved_viewer_gets_403(guard, monkeypatch):
    from app import user_auth
    _client(guard)
    c = _client(guard, admin=False, name='plexer')
    monkeypatch.setattr(user_auth, 'is_plex_approved', lambda u: True)
    assert _run(c, False).status_code == 403 and guard.runs == []


GUARD_READS = ('/api/downloads-guard/status', '/api/downloads-guard/trackers', '/api/downloads-guard/preview')


@pytest.fixture
def guard_reads(guard, monkeypatch):
    from app import downloads_guard, tracker_files
    monkeypatch.setattr(downloads_guard, 'get_status', lambda: {'running': False})
    monkeypatch.setattr(downloads_guard, 'get_log', lambda: [])
    monkeypatch.setattr(downloads_guard, 'preview', lambda: {'error': None, 'rows': []})
    monkeypatch.setattr(tracker_files, 'summarise', lambda fetch: {'available': True, 'trackers': []})
    return guard


def test_guard_dry_run_remote_no_session_is_unchanged(guard):
    _client(guard)
    assert _run(guard.test_client(), True, REMOTE).status_code == 401
    assert guard.runs == []


@pytest.mark.parametrize('raw', ['[]', '[{"dry_run": false}]', '"x"', '0', 'false', '7', '1.5', 'true', 'null',
                                 'not json'])
def test_guard_run_non_object_body_is_400(guard, raw):
    owner = _client(guard)
    r = owner.post(GUARD_RUN, data=raw, content_type='application/json', environ_base=LAN, headers=HDR)
    assert r.status_code == 400 and r.get_json() == {'error': 'Invalid request'}
    assert guard.runs == []


@pytest.mark.parametrize('raw', ['[]', '"x"', '0', 'null', 'not json'])
def test_cleanup_non_object_body_is_400_after_the_owner_check(full, raw):
    owner = _client(full)
    r = owner.post(CLEANUP, data=raw, content_type='application/json', environ_base=LAN, headers=HDR)
    assert r.status_code == 400 and r.get_json() == {'error': 'Invalid request'}
    r = full.test_client().post(CLEANUP, data=raw, content_type='application/json', environ_base=LAN, headers=HDR)
    assert r.status_code == 401                               # the implicit LAN owner is refused first
    assert full.calls == []


def test_cleanup_empty_body_uses_the_default(full):
    owner = _client(full)
    r = owner.post(CLEANUP, data='', environ_base=LAN, headers=HDR)
    assert r.status_code == 200 and len(full.calls) == 1


@pytest.mark.parametrize('raw', ['', '  '])
def test_guard_run_empty_body_is_a_dry_run(guard, raw):
    owner = _client(guard)
    r = owner.post(GUARD_RUN, data=raw, content_type='application/json', environ_base=LAN, headers=HDR)
    assert r.status_code == 200 and r.get_json() == {'ok': True, 'dry_run': True}


# ------------------------------------------------- tracker routes' 401

def test_tracker_routes_401_says_sign_in(full):
    _client(full)
    r = full.test_client().get('/api/trackers', environ_base=LAN, headers=HDR)
    assert r.status_code == 401 and r.get_json()['sign_in'] is True


@pytest.mark.parametrize('env', [LAN, REMOTE])
def test_tracker_routes_service_key_gets_401_sign_in(full, env):
    _client(full)
    r = full.test_client().get('/api/trackers', environ_base=env, headers=dict(HDR, **{'X-API-Key': KEY}))
    assert r.status_code == 401 and r.get_json() == {'error': 'Authentication required', 'sign_in': True}
    assert r.headers['Cache-Control'] == 'no-store'


def test_tracker_routes_other_admin_still_403(full):
    _client(full)
    r = _client(full, name='admin2').get('/api/trackers', environ_base=LAN, headers=HDR)
    assert r.status_code == 403


# ------------------------------------------------- full boot smoke

