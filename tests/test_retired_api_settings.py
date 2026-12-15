"""Retired integrations' settings leave settings.json on its next load (ElevenLabs and Alfred, Dec 2026; twilio and
fanart before them). Nothing reads them; the live and the kept sections stay as they were."""
import json

from app.settings_manager import RETIRED_APIS, SettingsManager, _migrate_remove_retired_apis


def test_every_retired_section_goes_and_the_rest_stays():
    data = {'apis': {'tmdb': {'api_key': 'k'}, 'elevenlabs': {'model_id': 'm', 'stability': 0.5},
                     'alfred': {'timeout': 90}, 'twilio': {}, 'fanart': {}}}
    assert _migrate_remove_retired_apis(data) is True
    assert data == {'apis': {'tmdb': {'api_key': 'k'}}}
    assert _migrate_remove_retired_apis(data) is False          # a clean file is a no-op
    assert set(RETIRED_APIS) == {'twilio', 'fanart', 'elevenlabs', 'alfred'}


def test_a_saved_file_loses_them_on_load(tmp_path):
    path = tmp_path / 'settings.json'
    path.write_text(json.dumps({'apis': {'tvdb': {'api_key': 'k'}, 'elevenlabs': {'model_id': 'm'}, 'alfred': {'timeout': 90}}}))
    sm = SettingsManager(str(path))
    assert sm.get('apis.tvdb.api_key') == 'k'
    assert sm.get('apis.elevenlabs') is None and sm.get('apis.alfred') is None
    saved = json.loads(path.read_text())['apis']
    assert 'elevenlabs' not in saved and 'alfred' not in saved and saved['tvdb']['api_key'] == 'k'
