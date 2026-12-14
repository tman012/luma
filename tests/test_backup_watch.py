"""The backup's phone notice: failed or overdue, to admins only, once a day, never at night."""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from app import backup_watch as bw, push_service, user_auth

DAY = 86400
NOON = datetime(2026, 12, 14, 12, tzinfo=bw.TZ).timestamp()


@pytest.fixture
def luma(tmp_path, monkeypatch):
    class L:
        now, sent, on = NOON, [], True

        def status(self, **times):
            (tmp_path / bw.STATUS).write_text(json.dumps(times))

        def check(self):
            self.sent = []
            bw.check()
            return self.sent
    x = L()
    x.dir = tmp_path
    monkeypatch.setenv('LUMA_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(bw.time, 'time', lambda: x.now)
    monkeypatch.setattr(user_auth, 'list_users', lambda: [{'id': 1, 'is_admin': 1}, {'id': 6, 'is_admin': 0}])
    monkeypatch.setattr(push_service, 'send_push_to_user',
                        lambda uid, title, body, **k: x.sent.append((uid, title, body)) or x.on)
    return x


def test_nothing_is_watched_until_a_backup_reports(luma):
    assert luma.check() == [] and list(luma.dir.iterdir()) == []


def test_a_good_recent_backup_is_quiet(luma):
    luma.status(ok=NOON - DAY, failed=NOON - 3 * DAY)
    assert luma.check() == []


def test_a_failed_backup_reaches_the_admin_once_a_day(luma):
    luma.status(ok=NOON - DAY, failed=NOON - 60)
    assert luma.check() == [(1, 'Luma backup failed', 'The last good backup is from Dec 13.')]
    luma.now += 600
    assert luma.check() == []
    luma.now += DAY
    assert len(luma.check()) == 1


def test_a_new_problem_after_a_good_backup_is_told_the_same_day(luma):
    luma.status(ok=NOON - DAY, failed=NOON - 60)
    luma.check()
    luma.status(ok=NOON + 60, failed=NOON + 120)
    luma.now += 600
    assert len(luma.check()) == 1


def test_an_overdue_backup(luma):
    luma.status(ok=NOON - 2 * DAY + 60)
    assert luma.check() == []
    luma.now += 120
    assert luma.check() == [(1, 'Luma backup is overdue', 'The last good backup is from Dec 12.')]


def test_the_night_waits_for_the_morning(luma):
    luma.status(ok=NOON - DAY, failed=NOON + 16 * 3600)
    luma.now = NOON + 16.5 * 3600                                          # 4:30
    assert luma.check() == []
    luma.now = NOON + 21 * 3600                                            # 9:00
    assert len(luma.check()) == 1


@pytest.mark.parametrize('damaged', ['', '[]', '{"ok": null}', '{"ok": "soon"}'])
def test_a_damaged_status_is_a_problem_not_silence(luma, damaged):
    (luma.dir / bw.STATUS).write_text(damaged)
    assert luma.check() == [(1, 'Luma backup is overdue', 'There is no good backup yet.')]


def test_no_phone_to_reach_is_logged(luma, caplog):
    luma.on = False
    luma.status(failed=NOON)
    luma.check()
    assert 'No admin has notifications on' in caplog.text


def test_the_report_keeps_the_last_good_time(tmp_path):
    def run(*args):
        return subprocess.run([sys.executable, '-m', 'app.backup_watch', *args], cwd=Path(__file__).parents[1],
                              env={'LUMA_DATA_DIR': str(tmp_path), 'PATH': '/usr/bin'}, capture_output=True).returncode
    assert run('ok') == 0
    ok = json.loads((tmp_path / bw.STATUS).read_text())['ok']
    assert run('failed') == 0
    status = json.loads((tmp_path / bw.STATUS).read_text())
    assert status['ok'] == ok < status['failed']
    assert run('maybe') != 0
