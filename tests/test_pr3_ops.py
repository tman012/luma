"""PR #3 Ops/Tester fixes: SPA outside ./static, writable-dir startup check."""
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]


def _tmpdir(test, prefix):
    d = Path(tempfile.mkdtemp(prefix=prefix))
    test.addCleanup(lambda: (os.chmod(d, 0o755), shutil.rmtree(d, True)))
    return d


def _open_lan_settings(test, main):
    """These tests serve files to a local client and must not depend on the
    sign-in mode an earlier test left behind (random order in CI)."""
    import copy
    saved = copy.deepcopy(main.settings.get('security') or {})
    main.settings.update({'security': {'auth_required': 'disabled_local', 'trusted_proxies': '',
                                       'trusted_proxy_header': '', 'hostnames': ''}})
    test.addCleanup(main.settings.update, {'security': saved})


class TestSpaOutsideStatic(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        _open_lan_settings(self, main)
        self.client = main.app.test_client()
        self.static = _tmpdir(self, 'static_')          # like a bind-mounted ./static: no spa/
        self.spa = _tmpdir(self, 'spa_')
        (self.spa / 'index.html').write_text('<html>luma-spa</html>')
        (self.spa / 'assets').mkdir()
        (self.spa / 'assets' / 'app.js').write_text('console.log(1)')
        self._use_static(main.app, self.static)
        p = patch.dict(main.app.config, {'SPA_DIR': str(self.spa)}); p.start(); self.addCleanup(p.stop)

    def _use_static(self, app, d):
        old = app.static_folder   # a Flask property: patch.object cannot restore it
        app.static_folder = str(d)
        self.addCleanup(setattr, app, 'static_folder', old)

    def test_index_served_when_static_has_no_spa(self):
        self.assertFalse((self.static / 'spa').exists())
        r = self.client.get('/')
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'luma-spa', r.data)
        r = self.client.get('/assets/app.js')
        self.assertEqual(r.status_code, 200)

    def test_resolve_prefers_env_then_image_path_then_static(self):
        resolve = self.main._resolve_spa_dir
        with patch.dict(os.environ, {'LUMA_SPA_DIR': '/x/spa'}):
            self.assertEqual(resolve(str(self.static), str(self.spa)), '/x/spa')
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('LUMA_SPA_DIR', None)
            self.assertEqual(resolve(str(self.static), str(self.spa)), str(self.spa))
            self.assertEqual(resolve(str(self.static), '/nonexistent/spa'), os.path.join(str(self.static), 'spa'))


class TestWritableStartupCheck(unittest.TestCase):
    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('permission bits are not enforced for root')
        from app import paths
        self.paths = paths

    def _populated(self):
        d = _tmpdir(self, 'luma_dir_')
        con = sqlite3.connect(str(d / 'library.db')); con.execute('create table t(x)'); con.commit(); con.close()
        (d / 'hero').mkdir()
        return d

    def test_writable_dirs_pass(self):
        d = self._populated()
        self.paths.check_writable_dirs({'LUMA_DATA_DIR': d, 'LUMA_CACHE_DIR': d / 'cache'})
        self.assertEqual(sorted(p.name for p in d.iterdir()), ['cache', 'hero', 'library.db'], 'temp file removed')

    def test_populated_read_only_dir_fails(self):
        d = self._populated()
        os.chmod(d, 0o555)
        with self.assertRaises(self.paths.StartupCheckError) as cm:
            self.paths.check_writable_dirs({'LUMA_CACHE_DIR': d})
        self.assertIn(f'LUMA_CACHE_DIR={d} is not writable', str(cm.exception))

    def test_read_only_database_fails(self):
        d = self._populated()
        os.chmod(d / 'library.db', 0o444)
        with self.assertRaises(self.paths.StartupCheckError) as cm:
            self.paths.check_writable_dirs({'LUMA_DATA_DIR': d})
        self.assertIn('library.db cannot be opened for write', str(cm.exception))

    def test_process_exits_nonzero_with_clear_error(self):
        data, cache = _tmpdir(self, 'data_'), self._populated()
        os.chmod(cache, 0o555)
        env = dict(os.environ, LUMA_DATA_DIR=str(data), LUMA_CACHE_DIR=str(cache))
        r = subprocess.run([sys.executable, '-c', 'from app.paths import ensure_writable_or_exit; ensure_writable_or_exit()'],
                           cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('Luma startup check failed', r.stderr)
        self.assertIn(f'LUMA_CACHE_DIR={cache} is not writable', r.stderr)


