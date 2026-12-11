"""v385: Home's Finish setting up checklist (/api/setup/checklist)."""

import secrets

import pytest

URL = '/api/setup/checklist'
REMOTE = {'REMOTE_ADDR': '203.0.113.9'}
HDR = {'Origin': 'http://localhost', 'Content-Type': 'application/json'}


@pytest.fixture
def owner(test_app):
    from app import start_flow, user_auth
    user = user_auth.create_user('owner385', secrets.token_urlsafe(24), is_admin=True, status='active')
    start_flow._save_state({'completed': True, 'owner_uid': user['id']})
    c = test_app.test_client()
    c.set_cookie('luma_auth_session', user_auth.create_session(user['id']))
    yield c
    start_flow._save_state({})


@pytest.fixture
def checks(monkeypatch):
    """Every check starts not done; a test flips the ones it needs."""
    from app import setup_checklist as sc
    state = {k: False for k in ('plex', 'tmdb', 'library', 'qbittorrent', 'trackers', 'rooms')}
    items = []
    for id_, label, detail, href, essential, _fn in sc.ITEMS:
        items.append((id_, label, detail, href, essential, (lambda k=id_: state[k])))
    monkeypatch.setattr(sc, 'ITEMS', tuple(items))
    yield state
    import app.main
    app.main.settings.update({'setup': {'checklist_hidden': False}})


def test_the_owner_sees_every_item_in_order_with_where_to_fix_it(owner, checks):
    r = owner.get(URL, environ_base=REMOTE)
    assert r.status_code == 200 and r.headers['Cache-Control'] == 'no-store'
    body = r.get_json()
    assert [i['id'] for i in body['items']] == ['plex', 'tmdb', 'library', 'qbittorrent', 'trackers', 'rooms']
    assert [i['href'] for i in body['items']] == [
        '/settings/connectors#plex', '/settings/connectors#tmdb', '/settings/library-paths',
        '/settings/connectors#qbittorrent', '/settings/trackers', '/settings/rooms']
    assert [i['id'] for i in body['items'] if i['essential']] == ['plex', 'tmdb']
    assert [i['id'] for i in body['items'] if i['optional']] == ['rooms']
    assert body['show'] is True and not any(i['done'] for i in body['items'])


def test_done_items_report_done_and_everything_done_hides_the_card(owner, checks):
    checks.update(plex=True, tmdb=True)
    body = owner.get(URL, environ_base=REMOTE).get_json()
    assert {i['id']: i['done'] for i in body['items']}['plex'] is True and body['show'] is True
    checks.update({k: True for k in checks})
    assert owner.get(URL, environ_base=REMOTE).get_json()['show'] is False


def test_hide_works_only_once_plex_and_tmdb_are_in(owner, checks):
    r = owner.put(URL, json={'hidden': True}, headers=HDR, environ_base=REMOTE)
    assert r.status_code == 200
    body = r.get_json()
    assert body['hidden'] is True and body['show'] is True      # essentials missing: still shown
    checks.update(plex=True, tmdb=True)
    assert owner.get(URL, environ_base=REMOTE).get_json()['show'] is False
    owner.put(URL, json={'hidden': False}, headers=HDR, environ_base=REMOTE)
    assert owner.get(URL, environ_base=REMOTE).get_json()['show'] is True


@pytest.mark.parametrize('body', [{}, {'hidden': 'yes'}, {'hidden': 1}, [], None])
def test_a_bad_body_is_refused(owner, checks, body):
    r = owner.put(URL, json=body, headers=HDR, environ_base=REMOTE)
    assert r.status_code == 400


def test_a_check_that_raises_counts_as_not_done(owner, monkeypatch):
    from app import setup_checklist as sc

    def boom():
        raise RuntimeError('no')
    monkeypatch.setattr(sc, 'ITEMS', (('plex', 'Connect Plex', '', '/x', True, boom),))
    body = owner.get(URL, environ_base=REMOTE).get_json()
    assert body['items'][0]['done'] is False and body['show'] is True


def test_signed_out_and_plain_users_are_refused(test_app, checks):
    from app import user_auth
    c = test_app.test_client()
    assert c.get(URL, environ_base=REMOTE).status_code == 401
    assert c.put(URL, json={'hidden': True}, headers=HDR, environ_base=REMOTE).status_code in (401, 403)
    u = user_auth.create_user('viewer385', secrets.token_urlsafe(24), is_admin=False, status='active')
    c.set_cookie('luma_auth_session', user_auth.create_session(u['id']))
    assert c.get(URL, environ_base=REMOTE).status_code == 403


def test_the_route_is_on_the_allowlist():
    from app import minimal
    assert minimal.path_allowed(URL, 'GET') and minimal.path_allowed(URL, 'PUT')


def test_real_checks_read_the_settings(test_app, monkeypatch):
    from app import setup_checklist as sc
    import app.main
    monkeypatch.setattr(app.main.settings, 'get', lambda k, d=None: {
        'plex.url': 'http://plex:32400', 'plex.token': 't', 'devices.rooms': [{'name': 'Den'}]}.get(k, d))
    assert sc._plex() is True and sc._rooms() is True
    monkeypatch.setattr(app.main.settings, 'get', lambda k, d=None: d)
    assert sc._plex() is False and sc._rooms() is False


def test_every_real_check_runs_without_raising(test_app):
    """_safe hides errors from the card; here each check runs bare, so a broken import fails the test."""
    from app import setup_checklist as sc
    for id_, *_rest, fn in sc.ITEMS:
        assert fn() in (True, False), id_
