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


# ------------------------------------------------------------------ Downloads guard

HASH = 'a' * 40


@pytest.fixture
def guard(tmp_path, monkeypatch):
    from app import storage_cleanup as sc
    from app.automation import dg_store
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    monkeypatch.setitem(dg_store._cfg, 'path', str(tmp_path / 'dg.json'))
    dg_store.save({'enabled': True, 'protected_hashes': [HASH], 'protected_tags': ['mine'], 'min_free_gb': 77})
    monkeypatch.setattr(sc, '_run', lambda *a: pytest.fail('a cleanup ran without its settings'))
    return dg_store


def test_the_never_delete_list_survives_a_failed_read(guard, tmp_path, monkeypatch):
    before = (tmp_path / 'dg.json').read_bytes()
    back = _unreadable(monkeypatch, 'dg.json')
    assert guard.settings()['enabled'] is False                                       # off while unknown
    for change in (lambda: guard.save({'min_free_gb': 100}), lambda: guard.keep(['b' * 40]), lambda: guard.unkeep([HASH])):
        with pytest.raises(OSError):
            change()
    guard.remember_names({})
    back()
    assert (tmp_path / 'dg.json').read_bytes() == before
    assert guard.keep(['b' * 40]) == [HASH, 'b' * 40] and guard.settings()['min_free_gb'] == 77


@pytest.mark.parametrize('damaged', [False, True])
def test_nothing_is_deleted_while_the_guard_settings_are_unknown(guard, tmp_path, monkeypatch, damaged):
    from app import downloads_guard as dg, storage_cleanup as sc
    if damaged:
        (tmp_path / 'dg.json').write_text('{"enabled": tr')
    else:
        _unreadable(monkeypatch, 'dg.json')
    monkeypatch.setattr(dg, '_data_dir', lambda: tmp_path)
    monkeypatch.setattr(sc, 'fetch_torrents', lambda: [])
    assert sc.run_cleanup(1)['error'] == sc.SETTINGS_UNREADABLE                        # the pill and any other caller
    assert dg.run_cycle(force=True)['error'] == sc.SETTINGS_UNREADABLE                 # Run now
    p = dg.preview()
    assert p['error'] == sc.SETTINGS_UNREADABLE and p['entries'] == p['rows'] == []


def test_damaged_guard_settings_are_kept_aside_by_the_next_save(guard, tmp_path):
    (tmp_path / 'dg.json').write_text('{"protected_hashes": ["%s"' % HASH)
    assert guard.settings() == guard.defaults() and not list(tmp_path.glob('*.bad-*'))  # reading moves nothing
    guard.save({'min_free_gb': 100})
    assert HASH in next(tmp_path.glob('dg.json.bad-*')).read_text()


# ------------------------------------------------------------------ notifications, dismissed films, sign-in keys

def test_a_failed_read_loses_no_notification_device(tmp_path, monkeypatch):
    from app import push_service as ps
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    monkeypatch.setattr(ps, '_SUBS_FILE', tmp_path / 'push.json')
    for n in (1, 2, 3):
        ps.add_subscription(n, {'endpoint': f'https://p/{n}'})
    back = _unreadable(monkeypatch, 'push.json')
    with pytest.raises(OSError):
        ps.add_subscription(4, {'endpoint': 'https://p/4'})
    with pytest.raises(OSError):
        ps.remove_subscription('https://p/1')
    assert ps.get_subscription_count() == 0 and ps._subscriptions_for_send(1) == []    # a send never fails its caller
    back()
    ps.add_subscription(4, {'endpoint': 'https://p/4'})
    assert ps.get_subscription_count() == 4 and ps.get_subscription_count(1) == 1
    assert ps.remove_subscription('https://p/1') and ps.get_subscription_count() == 3


def test_the_old_flat_notification_list_is_still_taken_over(tmp_path, monkeypatch):
    from app import push_service as ps
    monkeypatch.setattr(ps, '_SUBS_FILE', tmp_path / 'push.json')
    (tmp_path / 'push.json').write_text(json.dumps([{'endpoint': 'https://p/1'}]))
    assert ps.get_subscription_count(0) == 1 and _disk(tmp_path / 'push.json') == {'0': [{'endpoint': 'https://p/1'}]}


def test_a_failed_read_keeps_the_dismissed_films(tmp_path, monkeypatch):
    from app import daily_missing as dm
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    monkeypatch.setattr(dm, '_dismissed_path', lambda: tmp_path / 'dismissed.json')
    monkeypatch.setattr(dm, '_pool_item', lambda tid: {'title': f'Film {tid}'})
    dm.dismiss(1), dm.dismiss(2)
    back = _unreadable(monkeypatch, 'dismissed.json')
    for change in (dm.dismiss, dm.restore):
        with pytest.raises(OSError):
            change(3)
    back()
    assert dm.dismiss(3)['dismissed_count'] == 3 and dm.restore(1)['dismissed_count'] == 2
    assert dm._read_dismissed() == {2, 3}
    (tmp_path / 'dismissed.json').write_text('[5, 6]')                                # a bare list of ids
    assert dm._read_dismissed() == {5, 6}


def test_a_failed_read_keeps_the_missing_movies_settings(tmp_path, monkeypatch):
    from app.automation import wym_store as ws
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    monkeypatch.setattr(ws, 'path', lambda: tmp_path / 'wym.json')
    ws.save({'require_poster': False})
    back = _unreadable(monkeypatch, 'wym.json')
    assert ws.settings() == ws.defaults()
    with pytest.raises(OSError):
        ws.save({'no_repeat_days': 3})
    back()
    assert ws.save({'no_repeat_days': 3})['require_poster'] is False


@pytest.mark.parametrize('text', ['{"flask_secret_key": "OLD', '', '[]'])
def test_damaged_sign_in_keys_are_kept_and_reported(tmp_path, monkeypatch, caplog, text):
    from app import first_run
    monkeypatch.setenv('LUMA_STATE_DIR', str(tmp_path))
    p = tmp_path / 'secrets.json'
    first = first_run.load_or_create_secrets()
    assert first_run.load_or_create_secrets() == first and p.stat().st_mode & 0o777 == 0o600 and not caplog.records
    p.write_text(text)
    new = first_run.load_or_create_secrets()
    assert new['flask_secret_key'] != first['flask_secret_key'] and _disk(p) == new
    assert next(tmp_path.glob('secrets.json.bad-*')).read_text() == text
    assert 'sign in again' in caplog.text


def test_sign_in_keys_that_cannot_be_read_stop_the_start(tmp_path, monkeypatch):
    from app import first_run
    monkeypatch.setattr(paths, 'READ_WAIT_S', 0)
    monkeypatch.setenv('LUMA_STATE_DIR', str(tmp_path))
    first = first_run.load_or_create_secrets()
    back = _unreadable(monkeypatch, 'secrets.json')
    with pytest.raises(OSError):
        first_run.load_or_create_secrets()
    back()
    assert first_run.load_or_create_secrets() == first
