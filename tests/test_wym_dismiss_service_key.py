"""SmartHome's Home dismisses a missing movie with the service key; everything else about the rail stays the owner's."""
import app.main
import pytest

from tests.test_file_management import HDR
from tests.test_signed_in_owner_guard import KEY, LAN, REMOTE, _client, full  # noqa: F401

RAIL = '/api/rails/what-youre-missing'
API = '/api/settings/automation/what-youre-missing'
SVC = dict(HDR, **{'X-API-Key': KEY})


@pytest.fixture
def gone(full, monkeypatch):  # noqa: F811
    from app import daily_missing
    ids = []
    monkeypatch.setattr(daily_missing, 'dismiss', lambda tid: ids.append(tid) or {'ok': True, 'tmdb_id': tid})
    monkeypatch.setattr(daily_missing, 'get_rail', lambda **k: {'movies': []})
    return ids


def test_the_service_key_may_dismiss(full, gone):  # noqa: F811
    c = full.test_client()
    assert c.post(RAIL + '/dismiss', json={'tmdb_id': 603}, environ_base=LAN, headers=SVC).status_code == 200
    assert c.post(RAIL + '/dismiss', json={'tmdb_id': 'x'}, environ_base=LAN, headers=SVC).status_code == 400
    assert gone == [603]


def test_nobody_else_new_may(full, gone):  # noqa: F811
    _client(full)
    assert _client(full, admin=False, name='viewer').post(
        RAIL + '/dismiss', json={'tmdb_id': 1}, environ_base=LAN, headers=HDR).status_code == 403
    for env, headers in ((LAN, HDR), (REMOTE, HDR), (REMOTE, dict(HDR, **{'X-API-Key': 'wrong'}))):
        assert full.test_client().post(RAIL + '/dismiss', json={'tmdb_id': 1}, environ_base=env,
                                       headers=headers).status_code == 401
    assert gone == []


def test_the_service_key_gets_nothing_else(full, gone):  # noqa: F811
    c = full.test_client()
    for method, url in (('post', RAIL + '/restore'), ('post', RAIL + '/refresh'), ('put', API)):
        assert getattr(c, method)(url, json={'tmdb_id': 1}, environ_base=LAN, headers=SVC).status_code == 401
    assert app.main._SERVICE_API_KEY == KEY
