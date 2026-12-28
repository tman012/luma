"""SmartHome signs the owner's phone up for Luma's pushes with the service key, turns it off and tests it."""
import threading

import pytest

from app import push_service, webpush_connector
from tests.test_file_management import HDR
from tests.test_signed_in_owner_guard import KEY, LAN, REMOTE, _client, full  # noqa: F401

SVC = dict(HDR, **{'X-API-Key': KEY})
PHONE = {'endpoint': 'https://web.push.apple.com/phone', 'keys': {'p256dh': 'p', 'auth': 'a'}}


@pytest.fixture
def subs(full, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(push_service, '_SUBS_FILE', tmp_path / 'subs.json')
    webpush_connector._tests.clear()
    yield push_service._load_subscriptions
    webpush_connector._tests.clear()


def _post(full, path, body, headers=SVC, env=LAN):  # noqa: F811
    return full.test_client().post('/api/push/' + path, json=body, environ_base=env, headers=headers)


def test_the_phone_is_the_owners(full, subs):  # noqa: F811
    from app import start_flow
    _client(full)
    owner = start_flow.owner_id()
    assert owner
    assert _post(full, 'subscribe', PHONE).status_code == 200
    assert subs() == {str(owner): [PHONE]}


def test_unsubscribe_forgets_that_phone_only(full, subs):  # noqa: F811
    other = dict(PHONE, endpoint='https://web.push.apple.com/other')
    push_service.add_subscription(1, PHONE)
    push_service.add_subscription(1, other)
    assert _post(full, 'unsubscribe', {'endpoint': PHONE['endpoint']}).get_json() == {'ok': True, 'removed': True}
    assert _post(full, 'unsubscribe', {'endpoint': PHONE['endpoint']}).get_json() == {'ok': True, 'removed': False}
    assert subs() == {'1': [other]}
    for bad in ({}, {'endpoint': ''}, {'endpoint': 7}, []):
        assert _post(full, 'unsubscribe', bad).status_code == 400


def test_the_test_reaches_that_phone_only(full, subs, monkeypatch):  # noqa: F811
    sent, done = [], threading.Event()
    monkeypatch.setattr(push_service, '_prepare_vapid', lambda sm: ('pub', 'priv', 'mailto:x@example.com'))
    monkeypatch.setattr(push_service, '_do_send', lambda *a: (sent.append(a[-1]), done.set()))
    push_service.add_subscription(1, PHONE)
    push_service.add_subscription(1, dict(PHONE, endpoint='https://web.push.apple.com/other'))
    assert _post(full, 'test', {'endpoint': PHONE['endpoint']}).status_code == 200
    assert done.wait(5)
    assert sent == [[PHONE]]
    assert _post(full, 'test', {'endpoint': 'https://web.push.apple.com/none'}).status_code == 404


def test_nobody_else_may(full, subs):  # noqa: F811
    push_service.add_subscription(1, PHONE)
    _client(full)
    viewer = _client(full, admin=False, name='viewer')
    for path in ('unsubscribe', 'test'):
        assert viewer.post('/api/push/' + path, json=PHONE, environ_base=LAN, headers=HDR).status_code == 403
        for env, headers in ((LAN, HDR), (REMOTE, dict(HDR, **{'X-API-Key': 'wrong'}))):
            assert _post(full, path, PHONE, headers, env).status_code == 401
    assert subs() == {'1': [PHONE]}
