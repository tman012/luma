"""Sign-ins that ran out are dropped, a switched-off account's sign-in stops working, no member can push to every
device, and what an older settings.json holds for retired features stays on disk untouched."""
import json

import app.main as m
from app import user_auth as ua
from app.settings_manager import SettingsManager


def _expiry(token, when):
    with ua._get_db() as db:
        db.execute("UPDATE user_sessions SET expires_at = datetime('now', ?) WHERE token = ?", (when, token))


def _tokens():
    with ua._get_db() as db:
        return {r['token'] for r in db.execute('SELECT token FROM user_sessions')}


def test_signing_in_drops_only_the_sessions_that_ran_out(test_app):
    uid = ua.create_user('owner', 'pass1234', is_admin=True)['id']
    old, live = ua.create_session(uid), ua.create_session(uid)
    _expiry(old, '-2 days')
    assert ua.validate_session(old) is None
    new = ua.create_session(uid)
    assert _tokens() == {live, new}
    assert ua.validate_session(live)['id'] == ua.validate_session(new)['id'] == uid


def test_a_session_needs_an_active_account(test_app):
    uid = ua.create_user('joe', 'pass1234')['id']
    token = ua.create_session(uid)
    assert ua.validate_session(token)['name'] == 'joe'
    with ua._get_db() as db:
        db.execute("UPDATE users SET status = 'pending' WHERE id = ?", (uid,))
    assert ua.validate_session(token) is None


def test_a_member_cannot_push_to_every_device(test_app, monkeypatch):
    sent = []
    monkeypatch.setattr('app.push_service.send_push_notification', lambda **kw: sent.append(kw))
    ua.create_user('owner', 'pass1234', is_admin=True)
    ua.create_user('joe', 'pass1234')
    m.settings.update({'security': {'auth_required': 'enabled'}})
    c = test_app.test_client()
    assert c.post('/api/auth/login', json={'name': 'joe', 'pin': 'pass1234'}).status_code == 200
    for path in ('/api/push/test', '/api/settings/connectors/webpush/test'):
        assert c.post(path, json={}, headers={'Origin': 'http://localhost'}).status_code in (401, 403, 404, 405), path
    assert sent == []


def test_retired_settings_stay_on_disk(tmp_path):
    p = tmp_path / 'settings.json'
    retired = {'sonarr': {'url': 'http://tv', 'api_key': 'k1'}, 'radarr': {'api_key': 'k2'},
               'sources': {'movie_provider': 'radarr'}, 'apis': {'openai': {'api_key': 'k3'}},
               'ui': {'screensaver': {'enabled': True}}, 'automation': {'movie_night': {'enabled': True}}}
    p.write_text(json.dumps(retired))
    sm = SettingsManager(str(p))
    ok, errors = sm.update({'ui': {'theme_color': '#123456'}})
    assert ok, errors
    saved = json.loads(p.read_text())
    assert saved['ui']['theme_color'] == '#123456'
    for a, block in retired.items():
        for b, v in block.items():
            assert saved[a][b] == v, (a, b)
