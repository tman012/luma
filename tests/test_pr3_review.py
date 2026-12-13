"""Merge of #3 into #2: startup probe, scheduler hook, compose fallback and e2e docs."""

import os
import re
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent


# 1) startup probe in gunicorn on_starting; scheduler in start_services ----------

def _load_gunicorn_conf():
    ns = {'__name__': 'gunicorn_conf_test'}
    exec(compile((ROOT / 'gunicorn.conf.py').read_text(), 'gunicorn.conf.py', 'exec'), ns)
    return ns


def _server():
    import logging
    return types.SimpleNamespace(log=logging.getLogger('gunicorn-test'))


class _NoSettings:
    def get(self, key, default=None):
        return default


def test_config_load_runs_probe_before_settings():
    order = []
    with patch('app.paths.ensure_writable_or_exit', lambda: order.append('probe')), \
            patch('app.settings_manager.SettingsManager', lambda *a, **k: order.append('settings') or _NoSettings()):
        ns = _load_gunicorn_conf()
    assert order[:2] == ['probe', 'settings']
    ns['on_starting'](_server())


def test_config_load_exits_for_read_only_dir(tmp_path):
    if os.geteuid() == 0:
        pytest.skip('root can write read-only folders')
    ro = tmp_path / 'ro'
    ro.mkdir()
    os.chmod(ro, 0o555)
    env = dict(os.environ, LUMA_DATA_DIR=str(ro), LUMA_STATE_DIR=str(ro))
    env.pop('SETTINGS_PATH', None)
    code = "import runpy; runpy.run_path('gunicorn.conf.py')"
    out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True,
                         env=env, timeout=60)
    os.chmod(ro, 0o755)
    assert out.returncode == 1
    assert 'not writable' in out.stderr
    assert not (ro / 'settings.json').exists()


def test_config_load_does_not_import_app_main():
    """Workers import app.main later; the master must not."""
    code = ("import sys, types, runpy, logging; ns = runpy.run_path('gunicorn.conf.py'); "
            "ns['on_starting'](types.SimpleNamespace(log=logging.getLogger('g'))); "
            "print('app.main' in sys.modules)")
    out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True,
                         text=True, env=dict(os.environ), timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == 'False'


def test_data_dir_resolvers_use_app_paths(tmp_path, monkeypatch):
    from app import first_run, settings_manager
    monkeypatch.setenv('LUMA_DATA_DIR', str(tmp_path))
    monkeypatch.delenv('LUMA_STATE_DIR', raising=False)
    assert first_run.data_dir() == tmp_path
    assert settings_manager._infer_data_dir() == tmp_path


# 2) compose fallback -----------------------------------------------------------


def test_dockerfile_spa_and_cache_dir():
    src = (ROOT / 'Dockerfile').read_text()
    assert '/app/spa' in src and re.search(r'mkdir -p [^\n]*/app/cache', src)


# 3) e2e docs ------------------------------------------------------------------------

def test_browser_tests_use_this_checkouts_build():
    """Not an /app/spa that happens to be on the machine."""
    sh = (ROOT / 'tests/e2e/run.sh').read_text()
    assert 'LUMA_SPA_DIR=$PWD/static/spa' in sh


def test_single_conftest_sandbox():
    assert not (ROOT / 'tests' / 'conftest.py').exists()
    data = os.environ['LUMA_DATA_DIR']
    assert not data.startswith('/app') and os.path.dirname(os.environ['DATABASE_PATH']) == data
