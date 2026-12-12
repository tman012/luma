"""v320: media.downloads_root settings win over LUMA_DOWNLOADS_ROOT for import/watch."""
import os

import pytest

from app import file_management as fm
from app import storage_cleanup as sc
from tests.test_file_management import API, HDR, _add, media, minimal, store  # noqa: F401
from tests.test_home_rails import REMOTE, _client


@pytest.fixture
def no_env(monkeypatch):
    monkeypatch.delenv('LUMA_DOWNLOADS_ROOT', raising=False)


def _fake_settings(monkeypatch, value):
    class Fake:
        def get(self, k, default=None):
            if k == 'media.downloads_root':
                return value
            return default
    monkeypatch.setattr('app.settings_manager.SettingsFile', Fake)


def test_settings_absolute_wins_over_env(monkeypatch, tmp_path, no_env):
    chosen = tmp_path / 'from-settings'
    chosen.mkdir()
    env_dir = tmp_path / 'from-env'
    env_dir.mkdir()
    _fake_settings(monkeypatch, str(chosen))
    monkeypatch.setenv('LUMA_DOWNLOADS_ROOT', str(env_dir))
    assert fm.downloads_root() == os.path.realpath(chosen)
    assert sc._media_root() == os.path.realpath(chosen)


def test_empty_settings_falls_back_to_env(monkeypatch, tmp_path, no_env):
    env_dir = tmp_path / 'from-env'
    env_dir.mkdir()
    _fake_settings(monkeypatch, '')
    monkeypatch.setenv('LUMA_DOWNLOADS_ROOT', str(env_dir))
    assert fm.downloads_root() == os.path.realpath(env_dir)
    assert sc._media_root() == os.path.realpath(env_dir)


def test_missing_settings_falls_back_to_env(monkeypatch, tmp_path, no_env):
    env_dir = tmp_path / 'from-env'
    env_dir.mkdir()
    _fake_settings(monkeypatch, None)
    monkeypatch.setenv('LUMA_DOWNLOADS_ROOT', str(env_dir))
    assert fm.downloads_root() == os.path.realpath(env_dir)


def test_empty_settings_and_env_default_slash_downloads(monkeypatch, no_env):
    _fake_settings(monkeypatch, '   ')
    assert fm.downloads_root() == os.path.realpath('/downloads')


def test_relative_settings_ignored_uses_env(monkeypatch, tmp_path, no_env):
    env_dir = tmp_path / 'from-env'
    env_dir.mkdir()
    _fake_settings(monkeypatch, 'relative/dir')
    monkeypatch.setenv('LUMA_DOWNLOADS_ROOT', str(env_dir))
    assert fm.downloads_root() == os.path.realpath(env_dir)


def test_library_mover_and_remote_container_root_use_resolver(monkeypatch, tmp_path, no_env):
    chosen = tmp_path / 'settings-root'
    chosen.mkdir()
    _fake_settings(monkeypatch, str(chosen))
    monkeypatch.setenv('LUMA_DOWNLOADS_ROOT', str(tmp_path / 'env-root'))
    from app import library_mover as lm
    from app import remote_mover as rm
    assert lm._downloads_root() == os.path.realpath(chosen)
    assert rm._container_downloads_root() == (os.path.realpath(chosen).rstrip('/') or '/downloads')


def test_remote_host_map_env_untouched(monkeypatch):
    """LUMA_REMOTE_DOWNLOADS_ROOT stays the .72 host map — not media.downloads_root."""
    monkeypatch.setenv('LUMA_REMOTE_DOWNLOADS_ROOT', '/scratch/elsewhere')
    from app import remote_mover as rm
    assert rm.ENV_DOWNLOADS == 'LUMA_REMOTE_DOWNLOADS_ROOT'
    assert rm.config()['downloads_root'] == '/scratch/elsewhere'


# ------------------------------------------------ Settings > Library paths saves the folder

ROUTE = API + '/downloads'


class _Settings:
    """The settings store the route writes to."""
    def __init__(self):
        self.saved, self.problems = [], []

    def update(self, updates):
        if self.problems:
            return False, self.problems
        self.saved.append(updates)
        return True, []


@pytest.fixture
def settings(monkeypatch):
    s = _Settings()
    monkeypatch.setitem(fm._cfg, 'settings', s)
    return s


def _put(c, path, **headers):
    return c.put(ROUTE, json={'path': path}, environ_base=REMOTE, headers={**HDR, **headers})


def test_owner_saves_the_downloads_folder(minimal, media, settings):
    c = _client(minimal)
    folder = media / 'Full Rips'
    r = _put(c, str(folder))
    assert r.status_code == 200, r.get_json()
    assert settings.saved == [{'media': {'downloads_root': str(folder)}}]
    assert {'paths', 'rules', 'downloads'} <= set(r.get_json())


def test_only_the_owner_can_change_it(minimal, media, settings):
    folder = str(media / 'Full Rips')
    _client(minimal)                                       # the owner exists
    assert _put(_client(minimal, admin=False, name='guest'), folder).status_code == 403
    assert _put(minimal.test_client(), folder).status_code == 401
    assert _put(_client(minimal), folder, Origin='https://evil.example').status_code == 403
    assert settings.saved == []


@pytest.mark.parametrize('raw,err', [
    ('relative/dir', None), ('', None), (None, None), (7, None),
    ('/etc', fm.NOT_ALLOWED), ('/no/such/folder', fm.NOT_FOUND)])
def test_bad_folders_are_refused(minimal, settings, raw, err):
    r = _put(_client(minimal), raw)
    assert r.status_code == 400
    body = r.get_json()
    assert body['error'] == body['errors']['path'] and (err is None or body['error'] == err)
    assert settings.saved == []


def test_a_library_path_or_its_parent_is_refused(minimal, media, settings):
    c = _client(minimal)
    assert _add(c, 'Movies', media / 'Movies').status_code in (200, 201)
    (media / 'Movies' / 'sub').mkdir()
    for p in (media / 'Movies', media / 'Movies' / 'sub', media):
        r = _put(c, str(p))
        assert (r.status_code, r.get_json()['error']) == (400, fm.OVERLAPS), p
    assert settings.saved == []


def test_a_failed_save_says_so(minimal, media, settings):
    settings.problems = ['media.downloads_root: no']
    r = _put(_client(minimal), str(media / 'Full Rips'))
    assert r.status_code == 500 and r.get_json() == {'error': "Couldn't save"}
