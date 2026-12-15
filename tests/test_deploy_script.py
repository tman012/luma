"""scripts/deploy.sh stops before building when the commit isn't origin/main or GitHub's checks didn't pass.

Only the stops that come before Docker are tested here; the build, switch and rollback were tested against a throwaway
compose project (Dec 2026), never the live app.
"""
import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'deploy.sh'
pytestmark = pytest.mark.skipif(not (shutil.which('git') and shutil.which('flock')), reason='needs git and flock')


def _git(cwd, *args):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def home(tmp_path):
    """A LUMA_HOME whose src/ clone tracks a local origin with two commits; main is the second."""
    origin = tmp_path / 'origin'
    origin.mkdir()
    _git(origin, 'init', '-q', '-b', 'main')
    (origin / 'f').write_text('1')
    _git(origin, 'add', 'f')
    _git(origin, 'commit', '-qm', 'one')
    (origin / 'f').write_text('2')
    _git(origin, 'commit', '-qam', 'two')
    h = tmp_path / 'home'
    h.mkdir()
    _git(tmp_path, 'clone', '-q', str(origin), str(h / 'src'))
    return h


@pytest.fixture
def github():
    """A GitHub API whose check runs the test sets: {sha: [runs]}."""
    runs = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            sha = self.path.split('/commits/')[1].split('/')[0]
            body = json.dumps({'check_runs': runs.get(sha, [])}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_port}', runs
    srv.shutdown()


def _run(home, api, *args):
    env = {'HOME': str(home), 'LUMA_HOME': str(home), 'GITHUB_API': api, 'LUMA_IMAGE': 'luma-deploy-test:none'}
    return subprocess.run(['bash', str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60)


def _run_of(name, conclusion, started='2026-12-15T10:00:00Z', status='completed'):
    return {'name': name, 'status': status, 'conclusion': conclusion, 'started_at': started}


def test_a_commit_that_is_not_origin_main_is_refused(home, github):
    api, _ = github
    older = _git(home / 'src', 'rev-parse', 'HEAD~1')
    r = _run(home, api, older)
    assert r.returncode == 1
    assert 'is not origin/main' in r.stdout


@pytest.mark.parametrize('runs, why', [
    ([_run_of('test', 'failure'), _run_of('luma-mcp', 'success')], 'test: failure'),
    ([_run_of('luma-mcp', 'success')], 'test: no run'),
    ([_run_of('test', None, status='in_progress'), _run_of('luma-mcp', 'success')], 'test: still in_progress'),
    # A failed re-run after a pass: the latest run counts.
    ([_run_of('test', 'success'), _run_of('test', 'failure', '2026-12-15T11:00:00Z'), _run_of('luma-mcp', 'success')],
     'test: failure'),
])
def test_main_is_not_deployed_unless_its_checks_passed(home, github, runs, why):
    api, by_sha = github
    sha = _git(home / 'src', 'rev-parse', 'HEAD')
    by_sha[sha] = runs
    r = _run(home, api, sha)
    assert r.returncode == 1
    assert f'STOPPED: GitHub checks for {sha[:7]}: {why}' in r.stdout
    assert 'building' not in r.stdout


def test_overriding_a_failed_check_needs_a_reason(home, github):
    api, _ = github
    r = _run(home, api, 'HEAD', '--allow-red', ' ')
    assert r.returncode == 2
    assert 'usage' in r.stderr
