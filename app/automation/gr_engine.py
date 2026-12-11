"""Genre Roulette: one run. v380: N movies at random from What you're missing's list.

The list (gr_select.list_films: automation/wym_full.py at IMDb 6.5+ with 25,000+ votes, minus owned, downloading,
watchlisted, dismissed, recently grabbed and parked films) is the only rule: the run shuffles it and tries
films in that order until movies_per_night grab. No genres, years, IMDb floors or collection rules any more.

Kept from v252-v303: each try searches the trackers on in Settings > Movies (tv_search.query_trackers, the
movie scanner's automatic budget), ranks by the chosen quality profile and minimum seeders, and grabs through
the movie scanner's qBittorrent path; tracker pacing waits (v303); a grab that reports the film already in the
library or in qBittorrent is never retried with another release; a film with no usable release is parked for
30 days; an outage leaves the run unrecorded in state.
"""
from __future__ import annotations

import logging
import random
import threading
import time
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional

from app.automation import gr_select as sel, gr_store

logger = logging.getLogger(__name__)

SEARCH_PAUSE = 1.0
MAX_RELEASE_ATTEMPTS = 4
MAX_SEARCH_FAILURES = 3
# v303: when every tracker is paced (tv spacing / SLOT_BUSY / rate), wait for the
# next Luma spacing slot (~AUTO_MIN_GAP_S) and keep searching remaining films
# instead of aborting the night at 1/3. Cap waits so a real long rate backoff
# still ends the run as trackers_capped (label kept from v297).
MAX_PACE_WAITS = 12            # ~12 min of pure spacing waits; enough for movies_per_night=3 overnight
# The guard's ready_at() reports one spacing gap plus 1 s; a wait up to the gap plus this slack is still
# spacing (wait it out). Anything farther is a real backoff and ends the run as trackers_capped.
PACE_SLACK_S = 5.0
PICK_KEYS = ('tmdb_id', 'title', 'year', 'genre', 'poster_path', 'votes')

STOP_TEXT = {
    'target_met': 'Target met', 'attempt_budget': 'Search limit reached', 'time_budget': 'Time limit reached',
    'pool_exhausted': 'No more candidates', 'tracker_unreachable': "Trackers couldn't be reached",
    'trackers_capped': 'Tracker limits reached', 'qbit_unreachable': "qBittorrent couldn't be reached",
    'grabs_off': 'Grabs are off', 'error': 'Error', 'interrupted': 'Interrupted',
}


def pace_wait_seconds(sts: List[Dict[str, Any]], now: float, cfgs: Optional[List[Dict[str, Any]]] = None) -> float:
    """How long to sleep when every tracker is paced.

    Prefers the earliest status ``reset_at`` when present. Otherwise waits a full
    ``AUTO_MIN_GAP_S`` (Luma tv spacing). Returns > AUTO_MIN_GAP_S when reset_at is
    farther out (past one gap plus PACE_SLACK_S) so the caller aborts as trackers_capped
    instead of sleeping through a multi-hour rate/ban backoff. ``cfgs`` kept for call-site compatibility.
    """
    from app import tv_budget
    gap = float(tv_budget.AUTO_MIN_GAP_S)
    resets = [float(s['reset_at']) for s in sts if s.get('reset_at') is not None]
    if not resets:
        return gap
    raw = min(resets) - now
    if raw > gap + PACE_SLACK_S:
        return raw
    if raw <= 0:
        return 1.0
    return max(1.0, raw)


_status: Dict[str, Any] = {'running': False, 'run_id': None, 'kind': None}
_lock = threading.Lock()


def running() -> Dict[str, Any]:
    with _lock:
        return dict(_status)


# ------------------------------------------------------------------ outside services (mocked in tests)

def trackers() -> List[Dict[str, Any]]:
    from app import movie_scanner
    return movie_scanner.trackers()


def profile(pid: Optional[int]) -> Optional[Dict[str, Any]]:
    from app import movie_scanner, movie_settings as ms
    with ms.connect() as conn:
        return movie_scanner._profile(conn, pid)


def grabs_allowed() -> bool:
    from app import instance, movie_scanner
    return movie_scanner.on_test() and instance.writes_allowed(movie_scanner.JOB)


def search(film: Dict[str, Any], cfgs: List[Dict[str, Any]], now: float):
    from app import movie_scanner as sc, tv_search
    # its own purpose (logged as 'backlog' in the movies section); no daily search cap, only the guard's pacing
    return tv_search.query_trackers(f"{film['title']} {film['year']}", tv_search.AUTOMATION, None, False, now, cfgs,
                                    categories=sc.MOVIE_CATEGORIES, section=sc.SECTION)


def rank(items, movie, prof, cfgs, min_seeders):
    from app import movie_scanner as sc
    return [c for c in sc.candidates(items, movie, prof, set(), [x['id'] for x in cfgs])
            if int(c['item'].get('seeders') or 0) >= min_seeders]


def grab(item: Dict[str, Any], movie: Dict[str, Any], now: float) -> Dict[str, Any]:
    from app import movie_scanner as sc
    return sc.grab(item, int(movie['tmdb_id']), 'auto', now, movie=movie, pending=False)


def note_origin(info_hash: str, film: Dict[str, Any], item: Dict[str, Any]) -> None:
    from app import grab_origin
    grab_origin.record('genre_roulette', info_hash=info_hash, tmdb_id=film['tmdb_id'], media_type='movie',
                       title=film['title'], download_url='', evidence='genre_roulette')


def notify(title: str, body: str) -> None:
    """Legacy admin Web Push hook (kept for tests/monkeypatches).

    v296: Genre Roulette no longer pushes at run finish/grab. Movie-name Web Push
    matches prod AutoRenamer via library_notify on movie_import (import-complete only).
    """
    try:
        from app import user_auth
        from app.push_service import send_push_to_user
        for u in user_auth.list_users():
            if u.get('is_admin') and u.get('id') is not None:
                send_push_to_user(int(u['id']), title, body, tag='genre-roulette', url='/settings/automation')
    except Exception as e:                       # noqa: BLE001
        logger.warning('Genre Roulette: push failed: %s', type(e).__name__)


def push_body(r: Dict[str, Any]) -> str:
    """Movie-name body for a run (Title (Year) list). Kept for logs/cards; not sent at grab.

    Grabbed picks only. Year omitted when empty. Shortfall appends " · N of M".
    Errors / zero grabs keep the reason text (same ideas as summary()).
    """
    if r.get('error'):
        return str(r['error'])
    picks = r.get('picks') or []
    got = [p for p in picks if p.get('grabbed')]
    wanted = int(r.get('wanted') or 0)
    grabbed = int(r.get('grabbed') or 0)
    if got:
        names = ', '.join(
            f"{p['title']} ({p['year']})" if p.get('year') not in (None, '') else str(p.get('title') or 'Unknown')
            for p in got
        )
        if wanted and grabbed < wanted:
            return f'{names} · {grabbed} of {wanted}'
        return names
    stop = r.get('stop_reason')
    reason = STOP_TEXT.get(stop, '') if stop else ''
    if reason:
        return f'Nothing added · {reason}'
    return summary(r)


# ------------------------------------------------------------------ the run

def run(kind: str = 'manual', dry: Optional[bool] = None, cfg: Optional[Dict[str, Any]] = None,
        now: Optional[float] = None, rng: Optional[random.Random] = None, record: bool = True,
        sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """One run. kind: 'scheduled' | 'manual' | 'preview' (always dry, never recorded)."""
    cfg = cfg or gr_store.settings()
    dry = True if kind == 'preview' else (bool(cfg.get('dry_run')) if dry is None else dry)
    record = record and kind != 'preview'
    with _lock:
        if _status['running'] and kind != 'preview':
            return {'error': 'Already running', 'status': 'busy'}
        if kind != 'preview':
            _status.update(running=True, kind=kind)
    run_id = gr_store.start_run(kind, dry, now) if record else None
    if run_id:
        with _lock:
            _status['run_id'] = run_id
    try:
        result = _run(cfg, dry, kind, now, rng or random.Random(), run_id, sleep, clock)
    except Exception as e:                       # noqa: BLE001
        logger.exception('Genre Roulette run failed')
        result = {'error': f'Run failed ({type(e).__name__})', 'stop_reason': 'error', 'wanted': 0, 'grabbed': 0}
    finally:
        if kind != 'preview':
            with _lock:
                _status.update(running=False, run_id=None, kind=None)
    result['dry'] = dry
    result['kind'] = kind
    result['status'] = 'error' if result.get('error') else 'done'
    if run_id:
        gr_store.finish_run(run_id, result, None if now is None else now + 1)
        result['run_id'] = run_id
        try:
            gr_store.prune(int(cfg.get('history_days') or 90), now)
        except Exception:                        # noqa: BLE001
            logger.exception('Genre Roulette: history prune failed')
    # v296: no Web Push at grab/run-finish (standing rule: library import only).
    # Movie names go out via library_notify on movie_import import-complete (prod copy).
    # push_body() keeps a movie-name line for logs when picks exist; summary() stays counts.
    if record and not dry and (result.get('picks') or result.get('error')):
        logger.info('Genre Roulette push_body: %s', push_body(result))
    logger.info('Genre Roulette: %s', summary(result))
    return result


def summary(r: Dict[str, Any]) -> str:
    if r.get('error'):
        return str(r['error'])
    verb = 'Would add' if r.get('dry') else 'Added'
    return f"{verb} {int(r.get('grabbed') or 0)} of {int(r.get('wanted') or 0)}"


def _run(cfg, dry, kind, now, rng, run_id, sleep, clock) -> Dict[str, Any]:
    """v380: movies_per_night films at random from What you're missing's list (gr_select.list_films)."""
    now = time.time() if now is None else now
    started = clock()
    st = gr_store.state()
    base: Dict[str, Any] = {'started_at': now, 'genres': [], 'picks': [], 'skips': {}, 'failures': [],
                            'grabbed': 0, 'wanted': 0, 'stats': {}}

    def fail(msg: str, stop: str = 'error') -> Dict[str, Any]:
        return {**base, 'error': msg, 'stop_reason': stop}

    if not dry and not grabs_allowed():
        return fail('Grabs are off on this install', 'grabs_off')
    cfgs = trackers()
    if not cfgs:
        return fail('No movie trackers are on')
    prof = profile(cfg.get('profile_id'))
    if not prof:
        return fail('No quality profile')
    own = sel.owned(cfg)
    if own['error']:
        return fail(own['error'])
    cand = sel.list_films(own, st)
    if cand.get('error'):
        return fail(cand['error'])
    films: List[Dict[str, Any]] = list(cand['films'])
    rng.shuffle(films)
    want = max(1, int(cfg.get('movies_per_night') or 3))
    base['wanted'] = want
    min_seeders = int(cfg.get('min_seeders') or 0)
    attempt_budget = int(cfg.get('attempt_budget') or 60)
    time_budget = int(cfg.get('time_budget_min') or 45) * 60

    details_cache: Dict[str, Any] = dict(st.get('details_cache') or {})
    ctr = {'attempts': 0, 'search_fail': 0, 'tried': 0}
    skips: Dict[str, List[Dict[str, Any]]] = {}
    picks: List[Dict[str, Any]] = []
    parked_now: List[int] = []
    got = {'n': 0}
    tried: set = set()
    grabbed_now: set = set()
    abort: List[Optional[str]] = [None]
    pace_waits = {'n': 0}   # v303: spacing waits this run (not a hard fail counter)
    now_box = [now]         # advanced after a pace wait so the next search sees a fresh slot

    def note(genre: str, what: str) -> None:
        pass                                          # v380: no per-genre slots any more

    def skip(film: Dict[str, Any], reason: str, **extra: Any) -> None:
        skips.setdefault(reason, []).append({k: film.get(k) for k in ('tmdb_id', 'title', 'year', 'genre')} | extra)

    def budget_left() -> Optional[str]:
        if abort[0]:
            return abort[0]
        if got['n'] >= want:
            return 'target_met'
        if ctr['attempts'] >= attempt_budget:
            return 'attempt_budget'
        if clock() - started >= time_budget:
            return 'time_budget'
        return None

    def pick_row(film, c=None, grabbed=False) -> Dict[str, Any]:
        it = (c or {}).get('item') or {}
        return {**{k: film.get(k) for k in PICK_KEYS}, 'borrowed': False, 'rating': film.get('rating'),
                'release': it.get('title'), 'quality': it.get('quality'), 'size': it.get('size'),
                'seeders': it.get('seeders'), 'tracker': it.get('indexer'), 'grabbed': grabbed}

    def attempt(film: Dict[str, Any]) -> str:
        tid = int(film['tmdb_id'])
        if tid in tried:
            return 'none'
        tried.add(tid)
        ctr['tried'] += 1
        if film.get('runtime') is None:
            d = sel.details(tid, details_cache)
            film['runtime'] = (d or {}).get('runtime')
        from app import tv_search
        paced = {tv_search.SLOT_BUSY, 'rate'}
        items: List[Dict[str, Any]] = []
        sts: List[Dict[str, Any]] = []
        while True:
            if budget_left():
                return 'abort' if abort[0] else 'none'
            ctr['attempts'] += 1
            items, sts = search(film, cfgs, now_box[0])
            if any(s.get('status') == 'ok' for s in sts):
                break
            # Slot/daily cap, purpose spacing, and rate backoff are pacing — never
            # "Trackers couldn't be reached" (v297). v303: wait for next_slot and
            # continue the same run instead of aborting mid-night when films remain.
            if sts and all(s.get('status') in paced for s in sts):
                from app import tv_budget as _tvb
                # The guard's reset_at is wall-clock time: measure it from the real now, not the run's
                # start (a search a few seconds in made every spacing wait look like a long backoff).
                now_box[0] = max(now_box[0], now + (clock() - started))
                wait_s = pace_wait_seconds(sts, now_box[0], cfgs)
                remaining = time_budget - (clock() - started)
                if (wait_s > float(_tvb.AUTO_MIN_GAP_S) + PACE_SLACK_S
                        or pace_waits['n'] >= MAX_PACE_WAITS
                        or wait_s > remaining):
                    abort[0] = 'trackers_capped'
                    return 'abort'
                pace_waits['n'] += 1
                logger.info(
                    'Genre Roulette: all trackers paced; waiting %.0fs for next slot (%s/%s)',
                    wait_s, pace_waits['n'], MAX_PACE_WAITS,
                )
                sleep(wait_s)
                now_box[0] = now_box[0] + wait_s
                continue
            ctr['search_fail'] += 1
            if ctr['search_fail'] >= MAX_SEARCH_FAILURES:
                abort[0] = 'tracker_unreachable'
                return 'abort'
            note(film['genre'], 'search_failed')
            sleep(SEARCH_PAUSE)
            return 'none'
        ctr['search_fail'] = 0
        movie = {'tmdb_id': tid, 'title': film['title'], 'year': film['year'], 'runtime': film.get('runtime')}
        ranked = rank(items, movie, prof, cfgs, min_seeders)
        if not ranked:
            if items:
                parked_now.append(tid)
            skip(film, 'no_release')
            sleep(SEARCH_PAUSE)
            return 'none'
        if dry:
            picks.append(pick_row(film, ranked[0], False))
            got['n'] += 1
            sleep(SEARCH_PAUSE)
            return 'grabbed'
        for c in ranked[:MAX_RELEASE_ATTEMPTS]:
            g = grab(c['item'], movie, now)
            if g.get('ok'):
                h = str(g.get('hash') or '')
                gr_store.record_grab(h, tid, film['title'], film['year'], run_id, now)
                note_origin(h, film, c['item'])
                picks.append(pick_row(film, c, True))
                got['n'] += 1
                grabbed_now.add(tid)
                sleep(SEARCH_PAUSE)
                return 'grabbed'
            if g.get('duplicate') or g.get('existing'):   # already in the library or qBittorrent: never retried
                skip(film, 'owned', detail=str(g.get('error') or ''))
                return 'skip'
            if g.get('client'):
                abort[0] = 'qbit_unreachable'
                return 'abort'
            if g.get('blocked'):
                abort[0] = 'grabs_off'
                return 'abort'
        parked_now.append(tid)
        skip(film, 'refused')
        sleep(SEARCH_PAUSE)
        return 'none'

    for film in films:
        if budget_left():
            break
        attempt(dict(film))

    stop = budget_left() or 'pool_exhausted'
    result = {**base, 'picks': picks, 'grabbed': got['n'], 'skips': skips, 'failures': [],
              'stop_reason': stop, 'borrowed_genres': [],
              'stats': {'attempts': ctr['attempts'], 'tried': ctr['tried'], 'list_size': len(films),
                        'elapsed_s': round(clock() - started, 1),
                        'skipped': {k: len(v) for k, v in skips.items()}}}
    if stop in ('tracker_unreachable', 'qbit_unreachable', 'trackers_capped', 'grabs_off') and not picks:
        result['error'] = STOP_TEXT[stop]
    if dry:
        return result
    if result.get('error'):
        return result
    st = gr_store.state()
    today = date.today().isoformat()
    st['grabbed_tmdb_ids'] = sorted(set(st.get('grabbed_tmdb_ids') or []) | grabbed_now)[-5000:]
    parked = dict(st.get('parked') or {})
    for tid in parked_now:
        parked[str(tid)] = today
    st['parked'] = parked
    st['details_cache'] = dict(list(details_cache.items())[-sel.DETAILS_CACHE_MAX:])
    gr_store.save_state(st)
    return result
