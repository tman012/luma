"""SmartHome's Add a TV: the service key can set up one room and nothing else. Nothing contacts a device."""
import copy

import pytest

from app import main, rooms_options, rooms_setup
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_v224_rooms_setup import API, FakeSettings

OLD = {'id': 'r1', 'name': 'Den', 'devices': [{'id': 'd1', 'name': 'Den TV', 'platform': 'android_tv', 'host': '192.168.1.40',
                                               'connectPort': 5555, 'paired': True, 'services': [{'id': 's1', 'type': 'plex'}]}]}


@pytest.fixture
def key(minimal_app, monkeypatch):  # noqa: F811
    fake = FakeSettings({'devices': {'rooms': [copy.deepcopy(OLD)]}})
    wait = {'ok': True, 'state': 'connected', 'hint': 'connected'}
    for k, v in (('settings', fake), ('clients_fn', lambda: []), ('wait_fn', lambda *a, **kw: wait), ('adb_online_fn', lambda d: None),
                 ('ha_states_fn', lambda: [{'entity_id': 'scene.tv_on', 'attributes': {'friendly_name': 'TV On'}}])):
        monkeypatch.setitem(rooms_setup._cfg, k, v)
    monkeypatch.delenv('LUMA_DISABLE_ADB', raising=False)
    c = minimal_app.test_client()

    def call(method, path='', body=None, good=True):
        h = dict(HDR, **{'X-API-Key': main._SERVICE_API_KEY if good else 'wrong'})
        return getattr(c, method)(API + path, json=body, headers=h)
    return call, fake, wait


def _new(call, name='Foyer'):
    r = call('post', '', {'name': name})
    assert r.status_code == 201, r.data
    return next(x['id'] for x in r.get_json()['rooms'] if x['name'] == name)


def _connect(call, rid):
    return call('post', f'/{rid}/connect', {'player': {'host': '192.168.1.50', 'platform': 'android_tv'}, 'port': 5555})


def test_a_new_room_is_filled_and_gets_its_power(key):
    call, fake, _ = key
    rid = _new(call)
    assert _connect(call, rid).get_json()['ok'] is True
    assert call('get', '/options/ha').get_json()['entities'] == [{'id': 'scene.tv_on', 'name': 'TV On'}]
    assert call('put', f'/{rid}', {'wake': 'homeassistant', 'ha_power_entity': 'scene.tv_on'}).status_code == 200
    room = fake._find_room(fake._settings, rid)
    assert (room['devices'][0]['host'], room['devices'][0]['haPowerEntity']) == ('192.168.1.50', 'scene.tv_on')
    assert call('delete', f'/{rid}').status_code == 403          # it has a TV now
    assert _connect(call, rid).status_code == 403


def test_a_tv_that_does_not_connect_leaves_an_empty_room_that_can_be_removed(key):
    call, fake, wait = key
    rid = _new(call)
    wait.update(ok=False, state='failed', hint='unreachable')
    assert _connect(call, rid).get_json()['ok'] is False
    assert call('delete', f'/{rid}').status_code == 200
    assert [r['id'] for r in fake._settings['devices']['rooms']] == ['r1']


def test_a_room_that_was_there_is_never_touched(key):
    call, fake, _ = key
    before = copy.deepcopy(fake._settings)
    for m, p, b in (('put', '/r1', {'wake': 'none'}), ('put', '/r1', {'name': 'X'}), ('delete', '/r1', None)):
        assert call(m, p, b).status_code == 403, (m, b)
    assert _connect(call, 'r1').status_code == 403
    assert call('get', '/players').status_code == 401 and call('get', '/r1/mac').status_code == 401
    assert fake._settings == before


def test_only_the_power_and_only_for_an_hour(key, monkeypatch):
    call, fake, _ = key
    rid = _new(call)
    _connect(call, rid)
    for b in ({'name': 'X'}, {'host': '10.0.0.1'}, {'wake': 'none', 'default': True}, [1]):
        assert call('put', f'/{rid}', b).status_code == 403, b
    now = rooms_setup.time.time()
    monkeypatch.setattr(rooms_setup.time, 'time', lambda: now + rooms_setup.SETUP_S + 1)
    assert call('put', f'/{rid}', {'wake': 'none'}).status_code == 403


def test_a_wrong_key_does_nothing(key):
    call, fake, _ = key
    assert call('post', '', {'name': 'X'}, good=False).status_code in (401, 403)
    assert call('get', '/options/ha', good=False).status_code in (401, 403) and fake.saves == 0
    assert rooms_options.POWER_DOMAINS == ('scene',)
