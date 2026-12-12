"""v173 (PM ruling, Tester FF-6): a manual grab counts toward the tracker's daily automation tally
(8/day) so automation backs off; manual grabs are never blocked by that cap, while the rate limits
and backoffs still apply. Fake trackers, a fake clock."""
import time as _real_time
import types

import pytest

from app import tracker_guard, tracker_sources, tv_budget
from app.tracker_guard import guard_key
from tests.test_tracker_sources import R, IPT_HTML, _search, env, ipt, signed_in, torrent_bytes  # noqa: F401


@pytest.fixture
def clock(monkeypatch):
    c = {'t': 1_800_000_000.0}
    fake = types.SimpleNamespace(time=lambda: c['t'], sleep=lambda s: None, monotonic=_real_time.monotonic)
    monkeypatch.setattr(tracker_guard, 'time', fake)
    monkeypatch.setattr(tv_budget, 'time', fake)
    return c


def _setup(signed_in, env):  # noqa: F811
    rec = ipt(env['store'])
    env['mock'].set('ipt.example', R(body=IPT_HTML), *[R(body=torrent_bytes()) for _ in range(12)])
    rel = _search(signed_in)[0]
    tok = tracker_sources.release_token(rel['download_url'])
    cfg = env['store'].config(env['store'].get(rec['id']))
    return tok, cfg


def test_manual_grabs_still_obey_backoff_and_rate_limits(signed_in, env, clock):  # noqa: F811
    tok, cfg = _setup(signed_in, env)
    gk = guard_key(cfg)
    env['guard'].cooldown[gk] = [clock['t'] + 600, 'rate']           # the tracker said slow down
    with pytest.raises(tracker_sources.GrabError) as e:
        tracker_sources.fetch_release(tok)
    assert e.value.status == 429
    assert tv_budget.usage(cfg, now=clock['t'])['used'] == 0          # a refused grab isn't counted


def test_a_redirected_manual_grab_counts_once(signed_in, env, clock):  # noqa: F811
    rec = ipt(env['store'])
    env['mock'].set('ipt.example', R(body=IPT_HTML), R(302, headers={'Location': 'https://ipt.example/f/2'}),
                    R(body=torrent_bytes()))
    rel = _search(signed_in)[0]
    tok = tracker_sources.release_token(rel['download_url'])
    cfg = env['store'].config(env['store'].get(rec['id']))
    tracker_sources.fetch_release(tok)
    assert tv_budget.usage(cfg, now=clock['t'])['used'] == 1
