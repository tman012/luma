"""v372 Rooms Power: HA picker lists scene.* only; fire_entity calls domain.turn_on
(so a saved scene uses scene.turn_on). A previously saved non-scene entity is still
accepted on PUT. Home Assistant is stubbed; nothing is activated or contacted."""
from unittest.mock import patch

from app import ha_service
from tests.test_v224_rooms_setup import API, _create_empty, rs  # noqa: F401
from tests.test_v182_series_detail import _req
from tests.test_file_management import minimal as minimal_app, store  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401


def _with_player(c, name, entity):
    rid = _create_empty(c, name).get_json()['rooms'][0]['id']
    assert _req(c, 'post', f'{API}/{rid}/connect', {
        'player': {'host': '192.168.1.50', 'name': 'Shield', 'platform': 'android_tv'},
    }).get_json()['ok']
    return _req(c, 'put', f'{API}/{rid}', {'wake': 'homeassistant', 'ha_power_entity': entity})


def test_saved_non_scene_power_entity_is_kept_on_put(rs):  # noqa: F811
    r = _with_player(c := rs[0], 'Den', 'media_player.living_room_tv')
    assert r.status_code == 200
    rid = r.get_json()['rooms'][0]['id']
    again = _req(c, 'put', f'{API}/{rid}', {'ha_power_entity': 'media_player.living_room_tv'})
    assert again.status_code == 200
    assert again.get_json()['rooms'][0]['player']['ha_power_entity'] == 'media_player.living_room_tv'


def test_scene_choice_is_saved_as_ha_power_entity(rs):  # noqa: F811
    r = _with_player(rs[0], 'Den', 'scene.movie_night')
    assert r.status_code == 200
    assert r.get_json()['rooms'][0]['player']['ha_power_entity'] == 'scene.movie_night'


def test_fire_entity_calls_scene_turn_on_for_a_scene():
    seen = {}

    class FakeResp:
        status_code = 200
        text = "[]"

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["url"] = url
        seen["json"] = json
        assert "Bearer" in (headers or {}).get("Authorization", "")
        return FakeResp()

    with patch.object(ha_service.requests, "post", fake_post):
        result = ha_service.fire_entity("http://ha.example:8123", "token", "scene.movie_night")
    assert result == {"ok": True, "detail": "Fired scene.movie_night"}
    assert seen["url"] == "http://ha.example:8123/api/services/scene/turn_on"
    assert seen["json"] == {"entity_id": "scene.movie_night"}


def test_fire_entity_still_calls_domain_turn_on_for_a_legacy_entity():
    seen = {}

    class FakeResp:
        status_code = 200
        text = "[]"

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["url"] = url
        seen["json"] = json
        return FakeResp()

    with patch.object(ha_service.requests, "post", fake_post):
        result = ha_service.fire_entity("http://ha.example:8123", "token", "switch.tv_plug")
    assert result["ok"] is True
    assert seen["url"] == "http://ha.example:8123/api/services/switch/turn_on"
    assert seen["json"] == {"entity_id": "switch.tv_plug"}
