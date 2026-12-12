"""Saved settings and small JSON stores survive a full disk, a failed read and two writers at once."""
import errno
import json
import os
from pathlib import Path

import pytest

from app import paths, settings_manager as sm


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    p = tmp_path / 'settings.json'
    sm.SettingsManager(p).update({'plex': {'url': 'http://real', 'token': 'T'}})
    return p


def _disk(p):
    return json.loads(Path(p).read_text())


def _full(*_a, **_k):
    raise OSError(errno.ENOSPC, 'No space left on device')


def _unreadable(monkeypatch, name, times=99):
    """The next *times* reads of the file called *name* fail."""
    real, left = Path.read_text, [times]

    def read_text(self, *a, **k):
        if self.name == name and left[0] > 0:
            left[0] -= 1
            raise OSError(errno.EMFILE, 'Too many open files')
        return real(self, *a, **k)
    monkeypatch.setattr(Path, 'read_text', read_text)
    return lambda: left.__setitem__(0, 0)


# ------------------------------------------------------------------ settings.json

def test_a_full_disk_keeps_the_old_settings_and_says_so(path, monkeypatch):
    s, before = sm.SettingsManager(path), path.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(json, 'dump', _full)
        with pytest.raises(sm.SettingsSaveError):
            s.update({'plex': {'url': 'http://new'}})
        with pytest.raises(sm.SettingsSaveError):
            s.add_room({'name': 'Den'})
    assert path.read_bytes() == before and not [f for f in os.listdir(path.parent) if f.startswith('.')]   # no temp files
    assert s.get('plex.url') == 'http://real' and s.get('devices.rooms') == []        # memory matches the file
    assert s.update({'plex': {'url': 'http://new'}}) == (True, []) and _disk(path)['plex']['url'] == 'http://new'


def test_settings_that_could_not_be_read_at_startup_are_never_replaced_by_defaults(path, monkeypatch):
    back = _unreadable(monkeypatch, 'settings.json')
    s = sm.SettingsManager(path)
    assert s.get('plex.url') == ''                                                    # running on defaults
    with pytest.raises(sm.SettingsSaveError):
        s.update({'ui': {'kiosk_mode': 'daily'}})
    back()
    assert s.update({'ui': {'kiosk_mode': 'daily'}})[0]                               # readable again: both are there
    assert _disk(path)['plex']['url'] == s.get('plex.url') == 'http://real' and _disk(path)['ui']['kiosk_mode'] == 'daily'


def test_one_failed_read_is_just_tried_again(path, monkeypatch):
    _unreadable(monkeypatch, 'settings.json', times=1)
    assert sm.SettingsManager(path).get('plex.url') == 'http://real'


def test_a_damaged_settings_file_is_left_for_the_owner(path):
    path.write_text('{"plex": {"url": "http://re')
    s = sm.SettingsManager(path)
    with pytest.raises(sm.SettingsSaveError):
        s.update({'ui': {'kiosk_mode': 'daily'}})
    assert path.read_text() == '{"plex": {"url": "http://re'


def test_a_save_keeps_what_another_settings_object_saved(path):
    main, push = sm.SettingsManager(path), sm.SettingsManager(path)
    push.update({'notifications': {'web_push': {'enabled': True, 'vapid_public_key': 'PUB'}}})
    room = push.add_room({'name': 'Den'})
    main.update({'security': {'hostnames': 'luma.lan'}})
    main.update_room(room['id'], {'name': 'Office'})
    d = _disk(path)
    assert d['notifications']['web_push']['vapid_public_key'] == 'PUB' and d['security']['hostnames'] == 'luma.lan'
    assert [r['name'] for r in d['devices']['rooms']] == ['Office'] and main.get('notifications.web_push.enabled') is True


def test_a_refused_or_failed_edit_changes_nothing(path):
    s, before = sm.SettingsManager(path), path.read_bytes()
    assert s.update({'plex': {'client_port': 99999}})[0] is False
    with pytest.raises(RuntimeError):
        with s.edit() as data:
            data['plex']['url'] = 'x'
            raise RuntimeError
    assert path.read_bytes() == before and s.get('plex.url') == 'http://real'
    assert s.update_room('nope', {'name': 'x'}) is None and s.delete_room('nope') is False


def test_migrated_settings_a_full_disk_refused_are_migrated_again_on_the_next_save(path, monkeypatch):
    d = _disk(path)
    d['devices']['rooms'] = [{'name': 'Den'}]                                         # an old room: no id or icon
    path.write_text(json.dumps(d))
    with monkeypatch.context() as m:
        m.setattr(json, 'dump', _full)
        s = sm.SettingsManager(path)
        assert s.get('devices.rooms')[0]['icon']
    s.update({'ui': {'kiosk_mode': 'daily'}})
    assert _disk(path)['devices']['rooms'][0]['icon'] and _disk(path)['ui']['kiosk_mode'] == 'daily'


def test_a_failed_save_reaches_the_page(test_app):
    from app import main
    with test_app.test_request_context('/api/x'):
        resp, status = main.handle_settings_save_error(sm.SettingsSaveError('x'))
    assert status == 500 and "Couldn't save settings" in resp.get_json()['error']
    assert test_app._find_error_handler(sm.SettingsSaveError('x'), []) is main.handle_settings_save_error


# ------------------------------------------------------------------ the small stores

def _stores(tmp_path, monkeypatch):
    from app import file_management, section_trackers, tv_settings
    from app.tracker_store import TrackerStore
    for mod, key in ((file_management, 'store_path'), (tv_settings, 'store_path'), (section_trackers, 'store_path')):
        monkeypatch.setitem(mod._cfg, key, str(tmp_path / f'{mod.__name__[4:]}.json'))
    ts = TrackerStore(tmp_path / 'trackers.json', tmp_path / 'k')
    return {'file_management.json': file_management.load, 'tv_settings.json': tv_settings.load,
            'section_trackers.json': section_trackers.load, 'trackers.json': ts.list}


@pytest.mark.parametrize('name', ['file_management.json', 'tv_settings.json', 'section_trackers.json', 'trackers.json'])
def test_a_store_that_cannot_be_read_now_is_not_moved_aside_or_called_empty(tmp_path, monkeypatch, name):
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    load, p = _stores(tmp_path, monkeypatch)[name], tmp_path / name
    p.write_text(json.dumps({'trackers': [{'id': 1, 'type': 'iptorrents', 'name': 'IPT'}]}))
    before = load()
    back = _unreadable(monkeypatch, name)
    with pytest.raises(OSError):
        load()
    back()
    assert load() == before and not list(tmp_path.glob('*.bad-*'))
    p.write_text('{nope')                                                             # real damage: moved aside
    load()
    assert len(list(tmp_path.glob(f'{name}.bad-*'))) == 1


def test_the_tracker_guard_waits_and_keeps_its_counts(tmp_path, monkeypatch):
    from app.tracker_guard import TrackerGuard
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    p = tmp_path / 'guard.json'
    assert TrackerGuard(p).take('site:iptorrents', True, False) is None
    saved = p.read_bytes()
    back = _unreadable(monkeypatch, 'guard.json')
    g = TrackerGuard(p)
    assert g.take('site:iptorrents', True, False) == 'paused' and p.read_bytes() == saved
    back()
    assert g.blocked('site:iptorrents') is None and len(g.log['site:iptorrents']) == 1


def test_a_preview_that_lost_to_a_scheduled_run_is_not_left_running(monkeypatch):
    from app.automation import remux4k
    monkeypatch.setitem(remux4k._run, 'running', True)
    monkeypatch.setitem(remux4k._preview, 'running', True)                            # set by the route
    assert remux4k.run('preview') == {'error': 'Already running'} and remux4k._preview['running'] is False
