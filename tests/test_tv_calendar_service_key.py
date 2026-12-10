"""GET /api/settings/tv/calendar takes Luma's service key (SmartHome's Coming Soon rail) in minimal mode, as the
watchlist reads do; everything else on Settings > TV stays owner-only. No network: fake TMDB, tmp tv.db."""
import pytest

from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_home_rails import REMOTE, _client
from tests.test_tv_calendar import aired, scanned  # noqa: F401
from tests.test_tv_libraries import tv_env  # noqa: F401
from tests.test_tv_scan import PID, lib, select  # noqa: F401
from tests.tv_fake import fake_tmdb  # noqa: F401

CAL = '/api/settings/tv/calendar'
WEEK = {'start': '2026-10-11', 'days': '7'}
KEY = 'test-service-key'


@pytest.fixture
def api_key(minimal_app, monkeypatch):  # noqa: F811
    import app.main
    _client(minimal_app)                                    # the owner exists; requests below carry no session
    monkeypatch.setattr(app.main, '_SERVICE_API_KEY', KEY)
    return KEY


@pytest.fixture(autouse=True)
def _no_refresh(monkeypatch):
    from app import tv_scan
    monkeypatch.setattr(tv_scan, 'refresh_on_open', lambda *a, **k: False)


def _get(app, url=CAL, key=None, **q):
    headers = dict(HDR, **({'X-API-Key': key} if key else {}))
    return app.test_client().get(url, query_string=q or WEEK, environ_base=REMOTE, headers=headers)


def test_service_key_reads_the_calendar_in_minimal(minimal_app, scanned, api_key):  # noqa: F811
    r = _get(minimal_app, key=api_key)
    assert r.status_code == 200 and r.headers['Cache-Control'] == 'no-store'
    data = r.get_json()
    assert len(data['episodes']) == 8 and data['libraries'] == 1 and 'refreshing' in data
    assert data['episodes'][0]['show'] == 'Severance' and data['episodes'][0]['air_date'] == '2026-10-12'
    assert _get(minimal_app, key=api_key, start='x').status_code == 400        # same validation as the owner


def test_no_session_no_key_is_401(minimal_app, scanned, api_key):  # noqa: F811
    r = _get(minimal_app)
    assert r.status_code == 401 and 'episodes' not in (r.get_json() or {})


@pytest.mark.parametrize('bad', ['wrong', KEY + 'x', KEY[:-1]])
def test_wrong_key_is_401(minimal_app, scanned, api_key, bad):  # noqa: F811
    r = _get(minimal_app, key=bad)
    assert r.status_code == 401 and 'episodes' not in (r.get_json() or {})


def test_no_service_key_configured_is_401(minimal_app, scanned, monkeypatch):  # noqa: F811
    import app.main
    monkeypatch.setattr(app.main, '_SERVICE_API_KEY', '')
    assert _get(minimal_app, key=KEY).status_code == 401


def test_key_does_not_bypass_the_guard_when_minimal_is_off(minimal_app, scanned, api_key, monkeypatch):  # noqa: F811
    from app import minimal
    monkeypatch.delenv('LUMA_MINIMAL')
    assert not minimal.enabled()
    with_key, without = _get(minimal_app, key=api_key), _get(minimal_app)
    assert with_key.status_code == 404                       # past the sign-in, tv_settings._guard still answers
    assert without.status_code == 401
    for r in (with_key, without):
        assert 'episodes' not in (r.get_json() or {})


def test_key_opens_only_the_calendar_get(minimal_app, scanned, api_key):  # noqa: F811
    c = minimal_app.test_client()
    h = dict(HDR, **{'X-API-Key': api_key})
    for u in ('/api/settings/tv/library', '/api/settings/tv/import', '/api/settings/tv/find?q=Dark',
              '/api/settings/tv/search?q=Dark'):
        assert c.get(u, environ_base=REMOTE, headers=h).status_code in (401, 403), u
    # v378: POST /api/settings/tv/shows (add a show) takes the key too: tests/test_tv_service_key_v378.py
    for m, u in (('post', '/api/settings/tv/import'),
                 ('post', '/api/settings/tv/scan'), ('post', CAL), ('put', CAL), ('delete', CAL)):
        r = getattr(c, m)(u, json={'tmdb_id': 6001}, environ_base=REMOTE, headers=h)
        assert r.status_code in (401, 403, 405), (m, u, r.status_code)


def test_calendar_is_allowlisted_in_minimal():
    from app import minimal
    assert minimal.path_allowed(CAL, 'GET')
