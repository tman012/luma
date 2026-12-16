"""TV searching (v158b, v158c): the recent-releases feed, searches after an episode airs, on Add,
manual episode/season searches, and the 12-hour series refresh.

Trackers: only the owner's own, the ones on for TV in Settings > TV > Trackers
(section_trackers.ordered_ids('tv')). Nothing is preconfigured; with none on, nothing is searched.

Budget (v158c, PM): the cap is not raised. A capped tracker (a site tracker, tv_budget.capped) has
8 slots a day, one every 3 h (tv_budget.SLOT_S), spread evenly: the feed polls it in a free slot,
and an automatic search (after air, on Add) may take a free slot instead, which moves the
next poll one slot on. Those requests are purpose 'tv' (tv_budget's caps on top of the tracker
guard's limits). An indexer with no cap (generic Torznab/Newznab) is polled every 15 min (FEED_S)
and searched as needed, held to the guard's own limits only. Manual searches are interactive: the
guard's interactive budget, never the TV one.

Automatic searching runs only when TV settings' automation is on (enabled; the feed also needs
feed_enabled; see tv_safety for the no-upgrade rule; v253: a monitored, missing episode is searched
until it is grabbed, however long ago it aired), and only where a grab could follow
(tv_grab.allowed(): the 'tv_grab' job), so the shared tracker accounts
aren't spent on answers nobody can use. Manual searches always search and show what they'd pick;
the grab itself is refused while grabs are off.

Which episodes: monitored show, monitored episode, aired, no linked file, not already grabbed
(grabs downloading/importing/imported). A release must name the show (title or alias, year when
it has one), cover wanted episodes (episode, multi-episode, a season pack when it covers every
wanted episode of that season and at least two, or a daily date), and pass the show's quality
profile (allowed qualities in the owner's order, must/must-not words, seeders, MB per minute).
Blocklisted releases never.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app import tv_downloads, tv_grab, tv_match, tv_monitor, tv_release, tv_settings, tv_store

logger = logging.getLogger(__name__)

TV_CATEGORIES = [5000, 5030, 5040, 5045, 5060]
TICK_S = 60
FEED_S = 15 * 60
SLOT_BUSY = 'tv slot'
REFRESH_S = 12 * 3600
# v256 (PM, Sonarr-style): an aired, missing episode is searched at air, +1 h and +3 h (Settings: Air-time
# searches; AIR_STEPS_S), then by the slow sweep (Settings: Slow sweep for missing episodes) 1, 2 and 4 days
# after that window (SWEEP_STEPS_S), then weekly (SWEEP_WEEK_S) until it is grabbed. The sweep searches
# SWEEP_BATCH shows a pass, oldest-searched first, a pass every SWEEP_PASS_S. With no air time, the air
# searches run from the start of the air date (ET), then every AIR_NO_TIME_EVERY_S to the day's end.
# No daily search cap (v253), only the guard's pacing. (Replaces v253's every 15 min for 6 h, then hourly.)
AIR_STEPS_S = (0, 3600, 3 * 3600)
AIR_NO_TIME_EVERY_S = 3 * 3600
SWEEP_STEPS_S = (86400, 2 * 86400, 4 * 86400)
SWEEP_WEEK_S = 7 * 86400
SWEEP_BATCH = 5
SWEEP_PASS_S = 3600
MAX_QUERIES = 4                          # per show per search
MAX_ALT_TITLES = 2                       # v251: fallback titles tried when a query finds nothing
LIMIT = 100
DEFAULT_RUNTIME = 45
ACTIVE_GRABS = ('downloading', 'importing', 'imported')
FALLBACK_ORDER = ('1080p-web', '1080p-bluray', '720p-web', '1080p-hdtv', '720p-bluray', '720p-hdtv',
                  '2160p-web', '2160p-bluray', 'sd-web', 'sd-bluray', 'sd-hdtv')
NO_TRACKERS = 'No TV trackers are on'
NO_ID = 'no id search'                   # v256: a tracker that can't search this show by id (title search next)

_lock = threading.Lock()


# ------------------------------------------------------------------ trackers

def trackers() -> List[Dict[str, Any]]:
    """The owner's trackers that are on for TV, in the TV order (never any other)."""
    from app import section_trackers
    from app.tracker_search import get_search
    ids = section_trackers.ordered_ids('tv')
    if not ids:
        return []
    by_id = {c['id']: c for c in get_search().store.enabled_configs()}
    return [by_id[i] for i in ids if i in by_id]


def _log(cfg, purpose: str, sid: Optional[int], query: str, n: int, outcome: str, now: float,
         section: str = 'tv') -> None:
    from app.tracker_guard import guard_key
    # v251b: search_log's purpose CHECK (tv_store schema, never migrated) allows feed/episode/season/backlog/
    # manual; a monitor click's background lane is the owner's search, so it is logged as 'manual'.
    # v252: an automation's search (Genre roulette) is logged as 'backlog' (in its own section)
    purpose = LOG_PURPOSE.get(purpose, purpose)
    with tv_store.write() as conn:
        conn.execute('INSERT INTO search_log (ts, section, tracker_key, purpose, series_id, query, results, outcome)'
                     ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (now, section, guard_key(cfg), purpose, sid, query, n, outcome))


def _log_cap_skip(cfg, purpose: str, sid: Optional[int], query: str, now: float, reset: float,
                  section: str = 'tv') -> None:
    """v201 (PM): a daily-cap skip is logged at most once per tracker per reset window (not every pass)."""
    from app.tracker_guard import guard_key
    key = f'tv_capskip:{guard_key(cfg)}'
    if float(tv_store.get_meta(key) or 0) > now:
        return
    tv_store.set_meta(key, str(reset))
    _log(cfg, purpose, sid, query, 0, 'skipped', now, section)


#: v185 (PM): a monitor-ON click's searches past its interactive burst: background requests (the guard's
#: background bucket, never a TV automation slot), logged under this purpose.
MANUAL_BACKGROUND = 'manual-background'
#: v185.2: the owner's searches that count toward the TV tally (not its caps)
MONITOR_PURPOSES = ('manual', MANUAL_BACKGROUND)
#: v253: run_due's hourly searches for episodes past the early phase (search_log purpose 'backlog'). No daily
#: search cap (Taylor): only the guard's pacing (spacing, hourly limits, 429 backoff) holds them
BACKLOG = 'backlog'
#: v252: Settings > Automation's automatic searches (Genre roulette). No daily search cap (Taylor): only the
#: guard's pacing holds them; not part of TV's early-phase ordering (run_due)
AUTOMATION = 'automation'
#: search_log labels for purposes its CHECK constraint doesn't list (no table rebuild: the label is mapped)
LOG_PURPOSE = {MANUAL_BACKGROUND: 'manual', AUTOMATION: 'backlog', 'movie': 'backlog'}


def query_trackers(query: str, purpose: str, sid: Optional[int], interactive: bool, now: float,
                   cfgs: Optional[List[Dict[str, Any]]] = None, categories: Optional[List[int]] = None,
                   section: str = 'tv', tv_ids: Optional[Dict[str, Any]] = None, sort: str = ''
                   ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Search each TV tracker once; (items, statuses). Items are search results with a release
    link (tracker_search.to_item). Automatic searches are charged to the TV budget. *tv_ids* (v256):
    the ID tier (tracker_clients.search); a tracker that can't search by id gets status NO_ID. *sort*
    'seeders' asks for the most seeded first (only trackers with tracker_types.sorts_by_seeders)."""
    from app.tracker_clients import NoIdSearch
    from app.tracker_search import TrackerError, TrackerSkipped, _match_categories, _secret_values, get_search, search_status
    from app import tv_budget
    from app.tracker_guard import MOVIE_PURPOSE, get_guard, guard_key
    engine = get_search()
    items: List[Dict[str, Any]] = []
    statuses: List[Dict[str, Any]] = []
    for cfg in trackers() if cfgs is None else cfgs:
        cats = _match_categories(cfg, categories or TV_CATEGORIES)   # v203: the movie scanner passes its own
        if not cats:
            continue
        if purpose == 'feed' and not interactive:      # v256: paged back to the last release seen
            got, st = query_feed(cfg, now, categories, section)
            items += got
            statuses += st
            continue
        capped = tv_budget.capped(cfg)
        bg_manual = purpose == MANUAL_BACKGROUND        # v185: the owner's click, past its burst (guard background bucket)
        if purpose == 'feed' and not interactive:
            guard_purpose = 'feed'
        elif section == 'movies' and not interactive and capped and not bg_manual:
            guard_purpose = MOVIE_PURPOSE
        elif not interactive and capped and not bg_manual:
            guard_purpose = 'tv'
        else:
            guard_purpose = None
        # v196c (Taylor): post-air searches every 15 min for 6 h need only the daily cap, not a 3 h slot
        if not interactive and capped and not bg_manual and purpose != 'feed' and not tv_budget.under_daily(cfg, now):
            reset = tv_budget.daily_reset(cfg, now) or now + tv_budget.SLOT_S
            statuses.append({'id': cfg['id'], 'name': cfg['name'], 'status': SLOT_BUSY, 'reset_at': reset})
            _log_cap_skip(cfg, purpose, sid, query, now, reset, section)
            continue
        try:
            raw = engine.search_one(cfg, query, cats, LIMIT, interactive,
                                    # v185.2a (PM): a feed poll is the guard's 'feed' purpose: no cap or slot of
                                    # any kind (Sonarr-style 15-min RSS); backoff and 429/Retry-After still apply
                                    # Movie automatic title searches use purpose 'movie' and their own bucket.
                                    purpose=guard_purpose,
                                    **({'tv_ids': tv_ids} if tv_ids else {}),
                                    **({'sort': sort} if sort else {}))
        except NoIdSearch:
            statuses.append({'id': cfg['id'], 'name': cfg['name'], 'status': NO_ID})
            continue
        except TrackerSkipped as e:
            st = {'id': cfg['id'], 'name': cfg['name'], 'status': search_status(e)}
            if guard_purpose and guard_purpose != 'feed':
                try:
                    st['reset_at'] = get_guard().ready_at(guard_key(cfg), now, purpose=guard_purpose)
                except Exception:  # noqa: BLE001 - a skip still records; retry falls back to SKIP_RETRY_S
                    pass
            statuses.append(st)
            _log(cfg, purpose, sid, query, 0, 'skipped', now, section)
            continue
        except TrackerError as e:
            statuses.append({'id': cfg['id'], 'name': cfg['name'], 'status': search_status(e)})
            _log(cfg, purpose, sid, query, 0, 'failed', now, section)
            continue
        if capped and purpose in MONITOR_PURPOSES:
            # v185.2 (PM, Tester FF9): a monitor-ON / manual search on a capped tracker counts toward the
            # per-tracker and daily TV tally so automation backs off; never held to that cap itself
            # (v204b removed tv_safety's daily auto-grab ceiling, so there is no grab cap to exempt it from)
            try:
                from app.tracker_guard import guard_key
                engine.guard.note_purpose(guard_key(cfg), tv_budget.PURPOSE, now)
            except Exception:                      # noqa: BLE001 - a tally never fails a search
                logger.debug('TV tally note failed', exc_info=True)
        sv = _secret_values(cfg)
        got = [it for it in (engine.to_item(cfg, r, sv) for r in raw) if it]
        items += got
        statuses.append({'id': cfg['id'], 'name': cfg['name'], 'status': 'ok'})
        _log(cfg, purpose, sid, query, len(got), 'ok', now, section)
    engine.tokens.flush()
    return items, statuses


#: v256 (PM, Sonarr's RSS sync): a feed poll pages back (Torznab/Newznab offset) until it reaches the last
#: release it saw on that tracker, at most FEED_MAX_PAGES pages of LIMIT. A site tracker answers one page.
FEED_MAX_PAGES = 10


def _row_mark(r: Dict[str, Any]) -> Tuple[str, Optional[float]]:
    """A raw release's identity for the feed's last-seen marker: a hash of its guid or link (never the link
    itself, which can carry a passkey) and its publish time when the tracker gave one."""
    import hashlib
    from email.utils import parsedate_to_datetime
    ident = str(r.get('guid') or r.get('download_url') or r.get('magnet_url') or r.get('title') or '')
    ts: Optional[float] = None
    pub = str(r.get('pub_date') or '').strip()
    if pub:
        when: Optional[dt.datetime] = None
        try:
            when = parsedate_to_datetime(pub)
        except (TypeError, ValueError, IndexError, OverflowError):
            try:
                when = dt.datetime.fromisoformat(pub.replace('Z', '+00:00'))
            except ValueError:
                when = None
        if when is not None:
            if when.tzinfo is None:                     # '-0000' or no zone: UTC, never the box's zone
                when = when.replace(tzinfo=dt.timezone.utc)
            ts = when.timestamp()
    return hashlib.sha256(ident.encode('utf-8')).hexdigest()[:32], ts


def _feed_mark_key(cfg: Dict[str, Any], section: str) -> str:
    return f"{section}_feed_last:{cfg['id']}"


def _reached(raw: List[Dict[str, Any]], last: Dict[str, Any]) -> bool:
    """True once a page holds the last release seen (same guid), or one published at or before it."""
    lts = last.get('ts')
    for r in raw:
        h, ts = _row_mark(r)
        if h == last.get('id'):
            return True
        if lts is not None and ts is not None and ts <= float(lts):
            return True
    return False


def query_feed(cfg: Dict[str, Any], now: float, categories: Optional[List[int]] = None,
               section: str = 'tv') -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """v256: one tracker's feed poll (guard purpose 'feed': no cap, back-off still applies), paged back to
    the last release seen there (tracker_types.pages_feed; FEED_MAX_PAGES). The first poll reads one page.
    When the pages run out before that release, the gap is logged: releases in between may be missed
    until a search finds them. Returns (items, statuses) like query_trackers."""
    from app import tracker_types
    from app.tracker_search import TrackerError, TrackerSkipped, _match_categories, _secret_values, get_search, search_status
    engine = get_search()
    cats = _match_categories(cfg, categories or TV_CATEGORIES)
    if not cats:
        return [], []
    mkey = _feed_mark_key(cfg, section)
    try:
        last = json.loads(tv_store.get_meta(mkey) or 'null')
    except ValueError:
        last = None
    if not isinstance(last, dict):
        last = None
    pages = FEED_MAX_PAGES if tracker_types.pages_feed(cfg.get('type')) else 1
    raw_all: List[Dict[str, Any]] = []
    reached = last is None
    page, cut = 0, ''
    while page < pages:
        try:
            raw = engine.search_one(cfg, '', cats, LIMIT, False, purpose='feed',
                                    **({'offset': page * LIMIT} if page else {}))
        except (TrackerSkipped, TrackerError) as e:
            if not page:
                _log(cfg, 'feed', None, '', 0, 'skipped' if isinstance(e, TrackerSkipped) else 'failed', now, section)
                return [], [{'id': cfg['id'], 'name': cfg['name'], 'status': search_status(e)}]
            cut = search_status(e)
            break
        raw_all += raw
        page += 1
        if not reached and _reached(raw, last):
            reached = True
        if reached or len(raw) < LIMIT:
            break
    seen, uniq = set(), []
    for r in raw_all:
        h = _row_mark(r)[0]
        if h not in seen:
            seen.add(h)
            uniq.append(r)
    gap = not reached and bool(last) and bool(raw_all) and (bool(cut) or page >= pages)
    if gap:
        logger.warning('%s feed for tracker %s (id %s) did not reach the last release seen (%d page(s)%s): '
                       'releases in between may be missed', 'Movie' if section == 'movies' else 'TV',
                       cfg['name'], cfg['id'], page, f', stopped: {cut}' if cut else '')
    if uniq:
        newest = max(uniq, key=lambda r: _row_mark(r)[1] or 0) if any(_row_mark(r)[1] for r in uniq) else uniq[0]
        h, ts = _row_mark(newest)
        if not last or ts is None or last.get('ts') is None or ts >= float(last['ts']):
            tv_store.set_meta(mkey, json.dumps({'id': h, 'ts': ts}))
    sv = _secret_values(cfg)
    items = [it for it in (engine.to_item(cfg, r, sv) for r in uniq) if it]
    _log(cfg, 'feed', None, '', len(items), 'ok', now, section)
    engine.tokens.flush()
    return items, [{'id': cfg['id'], 'name': cfg['name'], 'status': 'ok', 'pages': page, 'gap': gap}]


# ------------------------------------------------------------------ what is wanted

def _show(conn, sid: int) -> Optional[Dict[str, Any]]:
    r = conn.execute('SELECT id, title, year, aliases, series_type, profile_id, monitored, tmdb_id, tvdb_id, imdb_id'
                     ' FROM series WHERE id = ?',
                     (sid,)).fetchone()
    if not r:
        return None
    s = dict(r)
    names = {tv_match.release_key(s['title'])}
    try:
        names |= {tv_match.release_key(a) for a in json.loads(s['aliases'] or '[]') if isinstance(a, str)}
    except ValueError:
        pass
    s['names'] = {n for n in names if n}
    pid = s['profile_id'] or tv_monitor.default_profile_id()
    p = conn.execute('SELECT * FROM quality_profiles WHERE id = ?', (pid,)).fetchone() if pid else None
    s['profile'] = dict(p) if p else None
    return s


#: v185 (PM): a monitor-ON search goes by the file on disk now: only a grab still downloading or
#: importing holds an episode back; an imported one whose file is gone is searched again. Automatic
#: paths keep ACTIVE_GRABS (imported is done), so a deliberately deleted file is never re-grabbed on its own.
OPEN_GRABS = ('downloading', 'importing')


def _grabbed(conn, sid: int, states: Tuple[str, ...] = ACTIVE_GRABS) -> set:
    out = set()
    for r in conn.execute(f'SELECT episode_ids FROM grabs WHERE series_id = ? AND state IN ({",".join("?" * len(states))})',
                          (sid, *states)):
        try:
            out |= {int(x) for x in json.loads(r['episode_ids'] or '[]')}
        except (ValueError, TypeError):
            pass
    return out


def wanted(conn, sid: int, today: Optional[str] = None, ids: Optional[Iterable[int]] = None,
           states: Tuple[str, ...] = ACTIVE_GRABS) -> List[Dict[str, Any]]:
    """Monitored, aired, no linked file, not already grabbed (optionally only *ids*)."""
    today = today or dt.date.today().isoformat()
    rows = [dict(r) for r in conn.execute(
        'SELECT e.id, e.season_number, e.episode_number, e.air_date, e.airstamp, e.runtime, e.search_attempts'
        ' FROM episodes e JOIN series s ON s.id = e.series_id'
        ' WHERE s.id = ? AND s.monitored = 1 AND e.monitored = 1 AND e.air_date IS NOT NULL AND e.air_date <= ?'
        f' AND NOT {tv_monitor._LINKED}', (sid, today))]
    got = _grabbed(conn, sid, states)
    keep = None if ids is None else {int(i) for i in ids}
    if any(not e.get('airstamp') for e in rows):
        hm = usual_times(conn, [sid]).get(sid)
        for e in rows:
            e['usual_time'] = hm
    rows = [e for e in rows if e['id'] not in got and (keep is None or e['id'] in keep)]
    days = {e['air_date'] for e in rows}
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    for r in conn.execute('SELECT id, season_number, episode_number, title, air_date FROM episodes'
                          ' WHERE series_id = ? AND air_date IS NOT NULL', (sid,)) if rows else ():
        if r['air_date'] in days:
            by_day.setdefault(r['air_date'], []).append(dict(r))
    for e in rows:
        e['same_day'] = by_day[e['air_date']]    # wanted or not: candidates() must not take one for another
    return rows


ET_ZONE = 'America/New_York'


def _et():
    from zoneinfo import ZoneInfo
    return ZoneInfo(ET_ZONE)


def usual_times(conn, sids: Optional[Iterable[int]] = None) -> Dict[int, Tuple[int, int]]:
    """v233 (PM): each show's usual air time (ET hour, minute): the most common one of its recent airstamps."""
    q = 'SELECT series_id, airstamp FROM episodes WHERE airstamp IS NOT NULL'
    args: Tuple[Any, ...] = ()
    if sids is not None:
        ids = [int(i) for i in sids]
        if not ids:
            return {}
        q += f" AND series_id IN ({','.join('?' * len(ids))})"
        args = tuple(ids)
    seen: Dict[int, List[Tuple[str, Tuple[int, int]]]] = {}
    for sid, stamp in conn.execute(q, args):
        try:
            t = dt.datetime.fromisoformat(str(stamp).replace('Z', '+00:00')).astimezone(_et())
        except ValueError:
            continue
        seen.setdefault(sid, []).append((str(stamp), (t.hour, t.minute)))
    out = {}
    for sid, xs in seen.items():
        recent = [hm for _, hm in sorted(xs, reverse=True)[:10]]
        out[sid] = max(set(recent), key=lambda hm: (recent.count(hm), recent.index(hm) * -1))
    return out


def aired_at(e: Dict[str, Any]) -> Optional[float]:
    """When to search an aired episode: its airstamp plus runtime. v233 (PM): with no airstamp (Vanderpump
    Rules S13E01), the show's usual air time on its air date (e['usual_time'], ET), else the start of the
    air date in ET, so the search and the 15-min window still run that day."""
    if e.get('airstamp'):
        try:
            return dt.datetime.fromisoformat(str(e['airstamp']).replace('Z', '+00:00')).timestamp() \
                + 60 * int(e.get('runtime') or 0)
        except ValueError:
            pass
    if e.get('air_date'):
        try:
            d = dt.date.fromisoformat(str(e['air_date']))
        except ValueError:
            return None
        hm = e.get('usual_time')
        if hm:
            start = dt.datetime(d.year, d.month, d.day, int(hm[0]), int(hm[1]), tzinfo=_et())
            return start.timestamp() + 60 * int(e.get('runtime') or 0)
        return dt.datetime(d.year, d.month, d.day, tzinfo=_et()).timestamp()
    return None


# ------------------------------------------------------------------ choosing a release

def _words(raw: Any) -> List[str]:
    try:
        v = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    return [str(w).casefold() for w in v or [] if str(w).strip()]


def _rank(profile: Optional[Dict[str, Any]], q: Optional[str]) -> Optional[int]:
    """Lower is better; None: the profile doesn't allow it."""
    if not profile:                                  # no profile at all: sensible TV sizes first, never remux
        return FALLBACK_ORDER.index(q) if q in FALLBACK_ORDER else None
    try:
        items = json.loads(profile['items'] or '[]')
    except ValueError:
        items = []
    allowed = [i['id'] for i in items if isinstance(i, dict) and i.get('allowed')]
    if q in allowed:
        return allowed.index(q)
    return None


def _rej(title: Any, why: str) -> None:
    logger.info('TV release rejected: %s (%s)', str(title or '')[:200], why)


SHORT_PACK_S = 7 * 86400


def short_seasons(conn, sid: int, now: float) -> set:
    """Seasons whose season pack came without the wanted episodes in the last week. Automatic searches take
    them episode by episode meanwhile, instead of downloading one short pack after another."""
    return {r['season_number'] for r in conn.execute(
        "SELECT DISTINCT season_number FROM grabs WHERE series_id = ? AND state = 'failed' AND error = ?"
        ' AND finished_at > ?', (sid, tv_downloads.WRONG_EPISODES, now - SHORT_PACK_S))}


def candidates(items: List[Dict[str, Any]], show: Dict[str, Any], want: List[Dict[str, Any]],
               blocked: Optional[set] = None, no_packs: Iterable[int] = ()) -> List[Dict[str, Any]]:
    """Releases for *show* covering *want*, each {item, covers (episode ids), rank, why}. *no_packs*: the
    seasons whose season packs are skipped (short_seasons)."""
    by_se = {(e['season_number'], e['episode_number']): e for e in want}
    by_id = {e['id']: e for e in want}
    by_date = {e['air_date']: e.get('same_day') or [e] for e in want if e.get('air_date')}
    seasons: Dict[int, List[int]] = {}
    for e in want:
        seasons.setdefault(e['season_number'], []).append(e['id'])
    p = show.get('profile')
    must, never = (_words(p['must_contain']), _words(p['must_not_contain'])) if p else ([], [])
    min_seeders = int(p['min_seeders']) if p else 1
    prefer_packs = bool(p['prefer_season_packs']) if p else True
    out = []
    for it in items:
        title = str(it.get('title') or '')
        if not title or title in (blocked or set()):
            _rej(title, 'blocklisted' if title else 'no title')
            continue
        rel = tv_release.parse(title)
        named, ryear = tv_match.release_reading(rel, show['names'])
        if not named:
            _rej(title, 'title does not match the show')
            continue
        if ryear and show.get('year') and ryear != show['year'] and str(ryear) not in {str(e.get('air_date') or '')[:4] for e in want}:
            _rej(title, f'year {ryear} is not {show["year"]}')
            continue
        covers: List[int] = []
        if rel.kind in ('episode', 'multi') and rel.season is not None:
            covers = [by_se[(rel.season, n)]['id'] for n in rel.episodes if (rel.season, n) in by_se]
        elif rel.kind == 'season' and rel.season in no_packs:
            _rej(title, 'a season pack lacked the wanted episodes')
            continue
        elif rel.kind == 'season' and rel.season in seasons and len(seasons[rel.season]) >= 2:
            covers = list(seasons[rel.season])
        elif rel.kind == 'daily' and rel.air_date in by_date:
            # one dated release is one episode: the one its name says, else the day's first
            covers = [e['id'] for e in tv_match.aired_on(by_date[rel.air_date], rel.air_date, title)[:1] if e['id'] in by_id]
        if not covers:
            _rej(title, 'not a wanted episode')
            continue
        low = title.casefold()
        if any(w not in low for w in must) or any(w in low for w in never):
            _rej(title, 'must or must-not words')
            continue
        if int(it.get('seeders') or 0) < min_seeders:
            _rej(title, f'seeders {it.get("seeders")} below {min_seeders}')
            continue
        q = tv_monitor.quality_of(title)
        rank = _rank(p, q)
        if rank is None:
            _rej(title, f'quality {q} not allowed by the profile')
            continue
        if p and (p['min_mb_per_min'] or p['max_mb_per_min']):
            mins = sum(int(next((e['runtime'] for e in want if e['id'] == i), 0) or DEFAULT_RUNTIME) for i in covers)
            mb = (int(it.get('size') or 0) / 1048576) / max(1, mins)
            if (p['min_mb_per_min'] and mb < p['min_mb_per_min']) or (p['max_mb_per_min'] and mb > p['max_mb_per_min']):
                _rej(title, f'size {mb:.1f} MB/min outside the profile')
                continue
        logger.info('TV release accepted: %s (quality %s)', title[:200], q)
        out.append({'item': {**it, 'quality': q}, 'covers': covers, 'rank': rank, 'proper': rel.proper,
                    'pack': rel.kind == 'season', 'prefer_packs': prefer_packs})
    return out


def _preferred() -> Dict[str, int]:
    """{group (casefolded): its place in the owner's order}; empty: no preference."""
    try:
        return {g.casefold(): i for i, g in enumerate(tv_settings.load().get('preferred_groups') or [])}
    except Exception:                               # noqa: BLE001 - ranking never fails on settings
        return {}


def _group(title: Any) -> str:
    return (tv_release.parse(str(title or '')).group or '').casefold()


def choose(cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The fewest best releases covering the most wanted episodes: quality first (profile order),
    then a season pack when the profile prefers them, PROPER/REPACK, freeleech, seeders."""
    pref = _preferred()

    def key(c):
        it = c['item']
        return (c['rank'], -(len(c['covers']) if c['prefer_packs'] else 0), -c['proper'],
                pref.get(_group(it.get('title')), len(pref)),   # v185.2a: preferred groups, in order, same quality
                -int(bool(it.get('freeleech'))), -int(it.get('seeders') or 0))
    left = sorted(cands, key=key)
    picked, done = [], set()
    for c in left:
        if set(c['covers']) & done:
            continue
        picked.append(c)
        done |= set(c['covers'])
    return picked


def _numbered(e: Dict[str, Any]) -> bool:
    return isinstance(e.get('season_number'), int) and isinstance(e.get('episode_number'), int)


def _qtitle(show: Dict[str, Any]) -> str:
    """v251: the title as sent to a tracker, Sonarr clean-title style (IPT finds nothing for
    "Special Forces: World's Toughest Test S05E05" and 9 for 'Special Forces Worlds Toughest Test S05E05')."""
    return tv_match.query_title(show['title']) or str(show['title'])


def _alt_titles(show: Dict[str, Any]) -> List[str]:
    """Fallback query titles when the clean title finds nothing: the title without a trailing year or
    country, then the aliases (each clean-title style), at most MAX_ALT_TITLES."""
    main = _qtitle(show)
    raw = [re.sub(r'\s*\((?:\d{4}|[A-Za-z]{2,3})\)\s*$', '', str(show['title'])).strip()]
    try:
        raw += [a for a in json.loads(show.get('aliases') or '[]') if isinstance(a, str)]
    except (ValueError, TypeError):
        pass
    out: List[str] = []
    for t in raw:
        q = tv_match.query_title(t)
        if q and q.casefold() != main.casefold() and q.casefold() not in {o.casefold() for o in out}:
            out.append(q)
    return out[:MAX_ALT_TITLES]


def _sxe(show: Dict[str, Any], e: Dict[str, Any]) -> str:
    return f"{_qtitle(show)} S{e['season_number']:02d}E{e['episode_number']:02d}"


_ID_TAIL_RE = re.compile(r' S(\d{2,4})(?:E(\d{2,4}))?$')


def _tv_ids(show: Dict[str, Any], q: str) -> Optional[Dict[str, Any]]:
    """v256: the ID tier for a planned season (Sxx) or episode (SxxEyy) query: the show's ids with the
    season and episode. None for a daily show's date query or a show with no id."""
    m = _ID_TAIL_RE.search(q)
    if not m or show.get('series_type') == 'daily':
        return None
    ids: Dict[str, Any] = {k: show.get(k) for k in ('tvdb_id', 'imdb_id', 'tmdb_id') if show.get(k)}
    if not ids:
        return None
    ids['season'] = int(m.group(1))
    if m.group(2):
        ids['episode'] = int(m.group(2))
    return ids


def _ask_auto(show: Dict[str, Any], q: str, purpose: str, sid: int, now: float,
              cfgs: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """v256 (PM, Sonarr's tiers): an automatic search asks each tracker by the show's id first (where its
    caps allow), and by title only where the id search answered with nothing or wasn't possible. No
    alternative titles."""
    from app import tracker_clients
    ids = _tv_ids(show, q)
    id_cfgs = [c for c in cfgs if ids and tracker_clients.tv_id_possible(c, ids)]
    by_id = {c['id']: c for c in cfgs}
    items: List[Dict[str, Any]] = []
    st: List[Dict[str, Any]] = []
    n = 0
    retry = {c['id'] for c in cfgs if c not in id_cfgs}
    if id_cfgs:
        got, s1 = query_trackers(q, purpose, sid, False, now, id_cfgs, tv_ids=ids)
        n += int(any(x['status'] != NO_ID for x in s1))      # nothing is sent to a tracker with no id search
        items += got
        found = {it.get('indexerId') for it in got}
        for x in s1:
            if x['status'] == NO_ID or (x['status'] == 'ok' and x['id'] not in found):
                retry.add(x['id'])
            else:
                st.append(x)
    title_cfgs = [by_id[c['id']] for c in cfgs if c['id'] in retry]
    if title_cfgs:
        got, s2 = query_trackers(q, purpose, sid, False, now, title_cfgs)
        n += 1
        items += got
        st += s2
    return items, st, n


def _ask(show: Dict[str, Any], q: str, purpose: str, sid: int, interactive: bool, now: float,
         cfgs: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """One planned query; (items, statuses, queries sent). Automatic (v256): ID first, then title
    (_ask_auto). The owner's searches (manual, monitor): by title, and when a tracker answered with
    nothing, the same query under each fallback title until one finds something."""
    if not interactive and purpose not in MONITOR_PURPOSES:
        return _ask_auto(show, q, purpose, sid, now, cfgs)
    got, st = query_trackers(q, purpose, sid, interactive, now, cfgs)
    n = 1
    main = _qtitle(show)
    if got or not any(x['status'] == 'ok' for x in st) or not q.startswith(main + ' '):
        return got, st, n
    tail = q[len(main):]
    for alt in _alt_titles(show):
        got, more = query_trackers(alt + tail, purpose, sid, interactive, now, cfgs)
        n += 1
        st = st + more
        if got:
            logger.info('TV search: %r found nothing; %r found %d', q, alt + tail, len(got))
            break
    return got, st, n


def _missed_ids(sid: int) -> set:
    """v233.6: episodes of *sid* a season search missed (tv.db meta), retried by SxxEyy only."""
    try:
        return {int(i) for i in json.loads(tv_store.get_meta(f'tv_season_missed:{sid}') or '[]')}
    except (ValueError, TypeError):
        return set()


def _set_missed(sid: int, ids: Iterable[int]) -> None:
    ids = sorted({int(i) for i in ids})
    if ids or _missed_ids(sid):
        tv_store.set_meta(f'tv_season_missed:{sid}', json.dumps(ids))


def _queries(show: Dict[str, Any], want: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """(purpose, query) for the wanted episodes: a season query when a season has 2+ wanted,
    else one per episode (daily shows by date and, when numbered, SxxEyy). At most MAX_QUERIES."""
    title = _qtitle(show)
    out: List[Tuple[str, str]] = []
    by_season: Dict[int, List[Dict[str, Any]]] = {}
    daily = show.get('series_type') == 'daily'
    # v233.5 (Reviewer): an episode with no season or episode number gets no SxxEyy query (a daily one still
    # gets its date query); never a format error
    for e in sorted(want, key=lambda e: (e.get('season_number') if e.get('season_number') is not None else -1,
                                         e.get('episode_number') if e.get('episode_number') is not None else -1)):
        if not daily and not _numbered(e):
            continue
        by_season.setdefault(e.get('season_number'), []).append(e)
    for s, eps in by_season.items():
        if daily:
            # v233: by date, and by SxxEyy too when the episode is numbered (many daily releases use it)
            for e in eps:
                if e.get('air_date'):
                    out.append(('episode', f"{title} {str(e['air_date']).replace('-', '.')}"))
                if _numbered(e) and s and e.get('episode_number'):
                    out.append(('episode', f"{title} S{s:02d}E{e['episode_number']:02d}"))
        elif len(eps) >= 2:
            out.append(('season', f'{title} S{s:02d}'))
        else:
            out.append(('episode', f"{title} S{s:02d}E{eps[0]['episode_number']:02d}"))
    seen: set = set()
    out = [x for x in out if not (x[1] in seen or seen.add(x[1]))]     # v233: two episodes on one date: one query
    return out[:MAX_QUERIES]


# ------------------------------------------------------------------ one search

def search_show(sid: int, episode_ids: Optional[Iterable[int]] = None, *, origin: str = 'auto',
                purpose: Optional[str] = None, interactive: bool = False, now: Optional[float] = None,
                do_grab: bool = True, queries: Optional[List[Tuple[str, str]]] = None,
                packs: Optional[bool] = None, states: Tuple[str, ...] = ACTIVE_GRABS) -> Dict[str, Any]:
    """Search the show's wanted episodes (or *episode_ids* of them); grab the picks when allowed.
    {'ok', 'searched', 'results', 'picks': [{title, quality, episodes, grabbed, error}], 'statuses', 'error'}."""
    now = time.time() if now is None else now
    with tv_store.connect() as conn:
        show = _show(conn, sid)
        if show is None:
            return {'ok': False, 'error': 'Not found'}
        want = wanted(conn, sid, ids=episode_ids, states=states if origin == 'manual' else ACTIVE_GRABS)
        blocked = {r['release_title'] for r in conn.execute('SELECT release_title FROM blocklist WHERE series_id = ?', (sid,))}
        no_packs = short_seasons(conn, sid, now) if origin == 'auto' else set()
    out: Dict[str, Any] = {'ok': True, 'searched': 0, 'results': 0, 'picks': [], 'statuses': [], 'error': None,
                           'wanted': len(want)}
    if not want:
        return out
    cfgs = trackers()
    if not cfgs:
        out.update(ok=False, error=NO_TRACKERS)
        return out
    items: List[Dict[str, Any]] = []
    answered = False
    # v233.6 (Tester FF1): episodes a season search already missed are retried by SxxEyy only, with no
    # repeat season query (else every 15-min retry re-ran the season query and the fallback: ~75 a show in 6 h)
    marked = _missed_ids(sid) & {e['id'] for e in want} if queries is None else set()
    rest = [e for e in want if e['id'] not in marked]
    plan_q = queries if queries is not None else _queries(show, rest)
    ep_q = [('episode', _sxe(show, e)) for e in want if e['id'] in marked and _numbered(e)]
    for p, q in (plan_q if queries is not None else (plan_q + ep_q)[:MAX_QUERIES]):
        got, st, n = _ask(show, q, purpose or p, sid, interactive, now, cfgs)
        out['searched'] += n
        out['statuses'] += st
        answered |= any(s['status'] == 'ok' for s in st)
        items += got
    if queries is None:
        # v233 (PM, Love Is Blind S11): a season query can stop at the tracker's cap (IPT answers 50 rows) and
        # miss episodes. Wanted episodes of a searched season that nothing found are searched one by one.
        seasons = {int(q.rsplit('S', 1)[1]) for p, q in plan_q if p == 'season'}
        covered = {i for c in candidates(items, show, want, blocked, no_packs) for i in c['covers']}
        missed = [e for e in rest if _numbered(e) and e['season_number'] in seasons and e['id'] not in covered]
        for e in missed[:MAX_QUERIES]:
            got, st, n = _ask(show, _sxe(show, e), purpose or 'episode', sid, interactive, now, cfgs)
            out['searched'] += n
            out['statuses'] += st
            answered |= any(x['status'] == 'ok' for x in st)
            items += got
        if missed:
            logger.info('TV search: %s season search missed %d episode(s); searched them one by one',
                        show['title'], len(missed))
        if answered:
            _set_missed(sid, (marked | {e['id'] for e in missed}) & {e['id'] for e in want})
    out['results'] = len(items)
    out['answered'] = answered
    cands = candidates(items, show, want, blocked, no_packs)
    if packs is not None:                    # v184: the monitor search asks for season packs only, or never
        cands = [c for c in cands if c['pack'] == packs]
    picks = choose(cands)
    for c in picks:
        it = c['item']
        row = {'title': it['title'], 'quality': it.get('quality'), 'episodes': sorted(c['covers']),
               'tracker': it.get('indexer'), 'size': it.get('size'), 'grabbed': False, 'error': None}
        if do_grab:
            season = next((e['season_number'] for e in want if e['id'] == c['covers'][0]), None)
            g = tv_grab.grab(it, sid, season, c['covers'], origin, now)
            # Ops: 'grabbed' only when this call sent something; an existing/claimed hash is not a grab
            sent = bool(g.get('ok')) and not g.get('existing')
            row['grabbed'], row['error'] = sent, g.get('error')
            if not sent:
                row['reason'] = why_not_grabbed(g)
                if not row['error']:
                    row['error'] = tv_grab.ALREADY
        out['picks'].append(row)
    _after(sid, want, out, now, automatic=not interactive and purpose != MANUAL_BACKGROUND)
    return out


def _after(sid: int, want: List[Dict[str, Any]], out: Dict[str, Any], now: float, automatic: bool) -> None:
    """Episode search state: grabbed ones stop; the rest back off (only when a tracker answered)."""
    grabbed = {i for p in out['picks'] if p['grabbed'] for i in p['episodes']}
    c = cadence() if automatic else None
    with tv_store.write() as conn:
        for e in want:
            if e['id'] in grabbed:
                conn.execute('UPDATE episodes SET last_search_at = ?, next_search_at = NULL WHERE id = ?', (now, e['id']))
            elif automatic and out['statuses'] and all(st['status'] == SLOT_BUSY for st in out['statuses']):
                # v201 (PM): every tracker is at its daily cap: wait for the earliest reset, not every pass
                reset = min(st.get('reset_at') or now for st in out['statuses'])
                # v203 (Reviewer on c7ca1d8): last_search_at is set too, so schedule() (never-searched rows
                # only) leaves this cap-reset time alone instead of pulling it back to air time next pass
                conn.execute('UPDATE episodes SET next_search_at = ?, last_search_at = COALESCE(last_search_at, ?)'
                             ' WHERE id = ?', (max(reset, now), now, e['id']))
            elif out.get('answered') and automatic:
                # v256: the next air-time search or sweep step; none when both are off (the feed alone)
                conn.execute('UPDATE episodes SET last_search_at = ?, search_attempts = search_attempts + 1,'
                             ' next_search_at = ? WHERE id = ?', (now, _next_retry(e, now, c=c), e['id']))
            elif out.get('answered'):
                conn.execute('UPDATE episodes SET last_search_at = ?, search_attempts = search_attempts + 1'
                             ' WHERE id = ?', (now, e['id']))


def cadence(auto: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """v256: the search cadence settings (TV settings' automation): air_searches, sweep_enabled, on_add."""
    a = automation() if auto is None else auto
    return {'air_searches': a.get('air_searches', True) is not False,
            'sweep_enabled': a.get('sweep_enabled', True) is not False,
            'on_add': a.get('on_add') if a.get('on_add') in tv_settings.ON_ADD_OPTIONS else 'search_now'}


def air_times(e: Dict[str, Any]) -> List[float]:
    """v256: the air-time searches: at air, +1 h, +3 h. An episode with no air time and no usual slot (searched
    from the start of its air date in ET, v233.7) is also searched every AIR_NO_TIME_EVERY_S to the day's end."""
    at = aired_at(e)
    if at is None:
        return []
    out = [at + d for d in AIR_STEPS_S]
    if not e.get('airstamp') and not e.get('usual_time'):
        try:
            d = dt.date.fromisoformat(str(e['air_date'])) + dt.timedelta(days=1)
            end = dt.datetime(d.year, d.month, d.day, tzinfo=_et()).timestamp()
            t = out[-1] + AIR_NO_TIME_EVERY_S
            while t < end:
                out.append(t)
                t += AIR_NO_TIME_EVERY_S
        except (KeyError, ValueError):
            pass
    return out


def fast_window_end(e: Dict[str, Any], c: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """When the air-time searches end (the last one), or the air time when they are off: the sweep counts
    its 1, 2 and 4 days from here."""
    c = cadence() if c is None else c
    if c['air_searches']:
        t = air_times(e)
        return t[-1] if t else None
    return aired_at(e)


def early(e: Dict[str, Any], now: float, c: Optional[Dict[str, Any]] = None) -> bool:
    """Inside the air-time searches (Air-time searches on, before the last one has run)."""
    c = cadence() if c is None else c
    if not c['air_searches']:
        return False
    end = fast_window_end(e, c)
    return end is not None and now < end + 60


def _next_retry(e: Dict[str, Any], now: float, attempts: int = 1,
                c: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """v256: the next search after one at *now*: the next air-time search, else the next sweep step (1, 2 and
    4 days after the air window), else a week on; None when neither is on (the feed alone looks for it).
    *attempts* doesn't matter."""
    c = cadence() if c is None else c
    if c['air_searches']:
        nxt = [t for t in air_times(e) if t > now]
        if nxt:
            return nxt[0]
    if not c['sweep_enabled']:
        return None
    w = fast_window_end(e, c)
    if w is None:
        return now + SWEEP_WEEK_S
    for d in SWEEP_STEPS_S:
        if w + d > now:
            return w + d
    return now + SWEEP_WEEK_S


def first_search(e: Dict[str, Any], now: float, c: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """v256: when a never-searched episode is first searched: its air time (air-time searches on and the
    window not over); else its first sweep step, or now when that has passed; None when neither is on."""
    c = cadence() if c is None else c
    at = aired_at(e)
    if at is None:
        return None
    if c['air_searches'] and now < (fast_window_end(e, c) or at):
        return at
    if not c['sweep_enabled']:
        return None
    w = fast_window_end(e, c) or at
    if not c['air_searches'] and now < w + SWEEP_STEPS_S[0]:
        return w + SWEEP_STEPS_S[0]                  # no air-time searches: the sweep's first step
    return now                                       # the sweep: due now (oldest-searched first)


def manual(sid: int, season: Optional[int] = None, episode_id: Optional[int] = None,
           now: Optional[float] = None) -> Dict[str, Any]:
    """The owner's Search for an episode or a season (interactive budget); grabs what it picks. A season
    uses the monitor search's rule (v184): a season pack first (never when an episode of the season
    already has a file), else each missing aired episode on its own, spaced."""
    if season is not None:
        with tv_store.connect() as conn:
            if not conn.execute('SELECT 1 FROM episodes WHERE series_id = ? AND season_number = ?', (sid, season)).fetchone():
                return {'ok': False, 'error': 'Not found'}
        out = run_plan(sid, plan(sid, season=season, monitored_only=False), now=now, sync=True)
        out['grabs_allowed'] = tv_grab.allowed()
        return out
    with tv_store.connect() as conn:
        if season is not None:
            ids = [r['id'] for r in conn.execute('SELECT id FROM episodes WHERE series_id = ? AND season_number = ?',
                                                 (sid, season))]
        else:
            ids = [r['id'] for r in conn.execute('SELECT id FROM episodes WHERE series_id = ? AND id = ?', (sid, episode_id))]
    if not ids:
        return {'ok': False, 'error': 'Not found'}
    out = search_show(sid, ids, origin='manual', purpose='manual', interactive=True, now=now)
    out['grabs_allowed'] = tv_grab.allowed()
    return out



# ------------------------------------------------------------------ v184 (Taylor): monitoring searches
# Turning a bookmark ON (the owner's session) searches what it monitors that has aired and has no file:
# an episode at once; a season pack first (skipped when an episode of that season already has a file),
# else each missing aired episode on its own; a show applies its Monitor option, then the same per
# season. All are manual grabs (past the 24h floor, not the 30/day cap; files and upgrades refused).
# Queries are spaced: a burst of MS_BURST, then one per MS_REFILL_S (40/h), on one worker thread.
# v185 (PM): one click's first MS_BURST searches go on the interactive bucket; the rest are background
# requests paced one per BG_GAP_S (the guard's background refill), so a show or season click can't
# drain the 40/h. A pack's per-episode fallback belongs to the same click. A
# click that would queue more than CONFIRM_OVER episode searches asks first and searches nothing.
# The bulk editor, Edit's Monitor option and every unmonitor never search.

MS_BURST = 5
MS_REFILL_S = 90.0
CONFIRM_OVER = 25
_ms_lock = threading.Lock()
_ms_bucket = [float(MS_BURST), 0.0]          # tokens, last refill
_ms_queue: List[Tuple[int, int, str, List[int], int]] = []   # (sid, season, kind 'pack'|'episode', ids, click)
_ms_worker: List[threading.Thread] = []
BG_GAP_S = 180.0                              # = tracker_guard LIMITS['refill_s'] (background, 20/h)
_ms_bg_next = [0.0]                           # when the next background-lane search may go
_ms_clicks: Dict[int, int] = {}               # click -> interactive searches it has left
_ms_seq = [0]


def plan(sid: int, season: Optional[int] = None, episode_id: Optional[int] = None,
         monitored_only: bool = True) -> List[Dict[str, Any]]:
    """[{season, ids (missing aired episodes to search), pack (a season pack may be tried)}], per season."""
    today = dt.date.today().isoformat()
    with tv_store.connect() as conn:
        eps = _episodes(conn, sid)
        mon = {r['id']: bool(r['monitored']) for r in conn.execute('SELECT id, monitored FROM episodes WHERE series_id = ?', (sid,))}
        smon = conn.execute('SELECT monitored FROM series WHERE id = ?', (sid,)).fetchone()
        got = _grabbed(conn, sid, OPEN_GRABS)
    if smon is None:
        return []
    out = []
    for n in sorted({e['season_number'] for e in eps}):
        if season is not None and n != season:
            continue
        mine = [e for e in eps if e['season_number'] == n]
        ids = [e['id'] for e in sorted(mine, key=lambda e: e['episode_number'])
               if (episode_id is None or e['id'] == episode_id) and not e['has_file'] and e['id'] not in got
               and e['air_date'] and e['air_date'] <= today and (not monitored_only or (mon.get(e['id']) and smon['monitored']))]
        if ids:
            out.append({'season': n, 'ids': ids, 'pack': episode_id is None and n > 0 and len(ids) >= 2
                        and not any(e['has_file'] for e in mine)})
    return out


def plan_count(p: List[Dict[str, Any]]) -> int:
    return sum(len(x['ids']) for x in p)


def _token(now: float) -> float:
    """0 when a query may go now (one token taken), else seconds to wait."""
    with _ms_lock:
        b = _ms_bucket
        if MS_REFILL_S <= 0:
            return 0.0
        b[0] = min(float(MS_BURST), b[0] + max(0.0, now - b[1]) / MS_REFILL_S)
        b[1] = now
        if b[0] >= 1:
            b[0] -= 1
            return 0.0
        return (1 - b[0]) * MS_REFILL_S


def _one(sid: int, season: int, kind: str, ids: List[int], now: Optional[float] = None,
         interactive: bool = True) -> Dict[str, Any]:
    with tv_store.connect() as conn:
        show = _show(conn, sid)
        live = {e['id'] for e in wanted(conn, sid, ids=ids, states=OPEN_GRABS)} if show else set()
    ids = [i for i in ids if i in live]        # files, grabs or an unmonitor since the click: not searched
    if not show or not ids:
        return {'ok': True, 'searched': 0, 'results': 0, 'picks': [], 'statuses': [], 'error': None, 'wanted': 0}
    if kind == 'pack':
        q = [('season', f"{_qtitle(show)} S{season:02d}")]
        return search_show(sid, ids, origin='manual', purpose='manual' if interactive else MANUAL_BACKGROUND,
                           interactive=interactive, now=now, queries=q, packs=True, states=OPEN_GRABS)
    return search_show(sid, ids, origin='manual', purpose='manual' if interactive else MANUAL_BACKGROUND,
                       interactive=interactive, now=now, packs=False, states=OPEN_GRABS)


def _merge(out: Dict[str, Any], r: Dict[str, Any]) -> None:
    out['searched'] += r.get('searched', 0)
    out['results'] += r.get('results', 0)
    out['picks'] += r.get('picks', [])
    out['statuses'] += r.get('statuses', [])
    out['answered'] = out.get('answered', False) or bool(r.get('answered'))
    if r.get('error') and not out['error']:
        out['error'] = r['error']
        out['ok'] = bool(r.get('ok', True)) and out['ok']


def _season_jobs(sid: int, step: Dict[str, Any], click: int = 0) -> List[Tuple[int, int, str, List[int], int]]:
    if step['pack']:
        return [(sid, step['season'], 'pack', list(step['ids']), click)]
    return [(sid, step['season'], 'episode', [i], click) for i in step['ids']]


def _new_click() -> int:
    with _ms_lock:
        _ms_seq[0] += 1
        _ms_clicks[_ms_seq[0]] = MS_BURST
        return _ms_seq[0]


def _lane(job) -> bool:
    """True: the head job goes on the interactive bucket (its click has some of its burst left)."""
    return _ms_clicks.get(job[4], 0) > 0


def _wait(job, now: float) -> float:
    """0 when *job* may run now (its lane's token taken), else seconds to wait."""
    if _lane(job):
        w = _token(now)
        if w == 0:
            with _ms_lock:
                _ms_clicks[job[4]] = _ms_clicks.get(job[4], 0) - 1
        return w
    with _ms_lock:
        if now < _ms_bg_next[0]:
            return _ms_bg_next[0] - now
        _ms_bg_next[0] = now + BG_GAP_S
        return 0.0


def _run_job(job, out: Dict[str, Any], now: Optional[float] = None, interactive: bool = True) -> None:
    sid, season, kind, ids, click = job
    r = _one(sid, season, kind, ids, now, interactive=interactive)
    _merge(out, r)
    if kind == 'pack' and not r.get('picks'):
        # no acceptable pack: each missing aired episode on its own (queued, spaced; the same click)
        with _ms_lock:
            _ms_queue[:0] = [(sid, season, 'episode', [i], click) for i in ids]
    with _ms_lock:
        if not any(j[4] == click for j in _ms_queue):
            _ms_clicks.pop(click, None)


def run_plan(sid: int, p: List[Dict[str, Any]], now: Optional[float] = None, sync: bool = False) -> Dict[str, Any]:
    """Queue the plan's searches. *sync* (the Search button): run what the bucket allows now and say what
    was queued; otherwise everything runs on the worker. Returns the sync part's outcome."""
    out: Dict[str, Any] = {'ok': True, 'searched': 0, 'results': 0, 'picks': [], 'statuses': [], 'error': None,
                           'wanted': plan_count(p), 'queued': 0}
    if not p:
        return out
    if not trackers():
        out.update(ok=False, error=NO_TRACKERS)
        return out
    click = _new_click()
    jobs = [j for step in p for j in _season_jobs(sid, step, click)]
    with _ms_lock:
        _ms_queue.extend(jobs)
    if sync:
        while True:                                # the Search button: this click's interactive part, now
            with _ms_lock:
                head = _ms_queue[0] if _ms_queue else None
            if head is None or head[4] != click or not _lane(head) or _wait(head, time.time()) > 0:
                break
            with _ms_lock:
                job = _ms_queue.pop(0) if _ms_queue else None
            if job is None:
                break
            _run_job(job, out, now, interactive=True)
    with _ms_lock:
        out['queued'] = sum(len(j[3]) for j in _ms_queue if j[0] == sid)
    _spawn()
    return out


def _clock() -> float:
    return time.time()


def _sleep(s: float) -> None:
    time.sleep(s)


def drain(max_jobs: int = 1000) -> int:
    """Run queued monitor searches as the bucket allows (the worker; tests call it directly)."""
    n = 0
    while n < max_jobs:
        with _ms_lock:
            if not _ms_queue:
                return n
            head = _ms_queue[0]
        lane = _lane(head)
        wait = _wait(head, _clock())
        if wait > 0:
            _sleep(min(wait, max(MS_REFILL_S, BG_GAP_S)))
            continue
        with _ms_lock:
            job = _ms_queue.pop(0) if _ms_queue else None
        if job is None:
            return n
        try:
            _run_job(job, {'ok': True, 'searched': 0, 'results': 0, 'picks': [], 'statuses': [], 'error': None},
                     interactive=lane)
        except Exception:                        # noqa: BLE001 - one search's trouble never stops the queue
            logger.exception('TV monitor search failed')
        n += 1
    return n


def _spawn() -> None:
    with _ms_lock:
        if not _ms_queue or (_ms_worker and _ms_worker[0].is_alive()):
            return
        t = threading.Thread(target=drain, name='tv-monitor-search', daemon=True)
        _ms_worker[:] = [t]
    t.start()


def monitor_search(sid: int, season: Optional[int] = None, episode_id: Optional[int] = None,
                   confirm: bool = False) -> Dict[str, Any]:
    """After a bookmark turned ON: {'started': n} (queued on the worker), {'confirm': n} (more than
    CONFIRM_OVER: nothing searched until the owner confirms), or {'started': 0}."""
    p = plan(sid, season=season, episode_id=episode_id)
    n = plan_count(p)
    if n > CONFIRM_OVER and not confirm:
        return {'confirm': n}
    if n:
        run_plan(sid, p)
    logger.info('TV monitor search: show %s season %s episode %s: %d episode(s)', sid, season, episode_id, n)
    return {'started': n}


# ------------------------------------------------------------------ v182: interactive search

WRONG_SHOW = 'Not this show'
WRONG_YEAR = 'Wrong year'
NOT_TARGET = 'Not the episodes searched for'
HAS_FILE = 'Already has a file'
GRABBED = 'Already grabbed'
BLOCKLISTED = 'Blocklisted'
NOT_IN_PROFILE = 'Quality not in the profile'
FEW_SEEDERS = 'Too few seeders'
MISSING_WORD = 'Missing a required word'
BLOCKED_WORD = 'Has a blocked word'
BAD_SIZE = 'Size outside the profile'
#: the reasons a release can't be grabbed at all (rule 2, the blocklist, not the show); the profile's own
#: rejections are shown but the owner may still grab it (Sonarr's interactive search does the same)
HARD = (WRONG_SHOW, WRONG_YEAR, NOT_TARGET, HAS_FILE, BLOCKLISTED)


def _episodes(conn, sid: int) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        f'SELECT e.id, e.season_number, e.episode_number, e.title, e.air_date, e.airstamp, e.runtime, {tv_monitor._LINKED} AS has_file'
        ' FROM episodes e WHERE e.series_id = ? ORDER BY e.season_number, e.episode_number', (sid,))]


def covers(title: str, show: Dict[str, Any], eps: List[Dict[str, Any]]) -> Tuple[Optional[str], List[int], Optional[int]]:
    """What a release title covers among the show's episodes: (why not, episode ids, season). A season pack
    covers every episode of that season (with a file or not: rule 2 then refuses it)."""
    rel = tv_release.parse(title)
    named, ryear = tv_match.release_reading(rel, show['names'])
    if not named:
        return WRONG_SHOW, [], None
    if ryear and show.get('year') and ryear != show['year']:
        return WRONG_YEAR, [], None
    ids: List[int] = []
    if rel.kind in ('episode', 'multi') and rel.season is not None:
        ids = [e['id'] for e in eps if e['season_number'] == rel.season and e['episode_number'] in set(rel.episodes)]
    elif rel.kind == 'season' and rel.season is not None:
        ids = [e['id'] for e in eps if e['season_number'] == rel.season]
    elif rel.kind == 'daily' and rel.air_date:
        ids = [e['id'] for e in tv_match.aired_on(eps, rel.air_date, title)]
    if not ids:
        return NOT_TARGET, [], None
    season = next(e['season_number'] for e in eps if e['id'] == ids[0])
    return None, ids, season


def judge(items: List[Dict[str, Any]], show: Dict[str, Any], eps: List[Dict[str, Any]], targets: Iterable[int],
          blocked: set, grabbed: set) -> List[Dict[str, Any]]:
    """Every release with why it would be rejected (none: the best kind). Sorted: grabbable first, then the
    profile's order, then seeders."""
    p = show.get('profile')
    must, never = (_words(p['must_contain']), _words(p['must_not_contain'])) if p else ([], [])
    min_seeders = int(p['min_seeders']) if p else 1
    by_id = {e['id']: e for e in eps}
    want = set(targets)
    out = []
    for it in items:
        title = str(it.get('title') or '')
        if not title:
            continue
        why, ids, season = covers(title, show, eps)
        rej: List[str] = [why] if why else []
        if ids and not set(ids) & want:
            rej.append(NOT_TARGET)
        if any(by_id[i]['has_file'] for i in ids):
            rej.append(HAS_FILE)
        if title in blocked:
            rej.append(BLOCKLISTED)
        if ids and set(ids) <= grabbed:
            rej.append(GRABBED)
        q = tv_monitor.quality_of(title)
        rank = _rank(p, q)
        if rank is None:
            rej.append(NOT_IN_PROFILE)
        if int(it.get('seeders') or 0) < min_seeders:
            rej.append(FEW_SEEDERS)
        low = title.casefold()
        if any(w not in low for w in must):
            rej.append(MISSING_WORD)
        if any(w in low for w in never):
            rej.append(BLOCKED_WORD)
        if p and ids and (p['min_mb_per_min'] or p['max_mb_per_min']):
            mins = sum(int(by_id[i].get('runtime') or DEFAULT_RUNTIME) for i in ids)
            mb = (int(it.get('size') or 0) / 1048576) / max(1, mins)
            if (p['min_mb_per_min'] and mb < p['min_mb_per_min']) or (p['max_mb_per_min'] and mb > p['max_mb_per_min']):
                rej.append(BAD_SIZE)
        out.append({'title': title, 'tracker': it.get('indexer'), 'size': int(it.get('size') or 0),
                    'seeders': int(it.get('seeders') or 0), 'leechers': int(it.get('leechers') or 0),
                    'quality': q, 'quality_label': tv_monitor.quality_label(q), 'published': it.get('publishDate') or None, 'freeleech': bool(it.get('freeleech')),
                    'download_url': it.get('downloadUrl'), 'season': season,
                    'episodes': [{'id': i, 'season': by_id[i]['season_number'], 'episode': by_id[i]['episode_number']} for i in ids],
                    'pack': tv_release.parse(title).kind == 'season',
                    'rejections': rej, 'grabbable': not any(r in HARD for r in rej) and bool(it.get('downloadUrl')),
                    '_rank': 999 if rank is None else rank})
    pref = _preferred()
    out.sort(key=lambda r: (not r['grabbable'], bool(r['rejections']), r['_rank'],
                            pref.get(_group(r['title']), len(pref)), -r['seeders']))
    for r in out:
        r.pop('_rank')
    return out


def interactive(sid: int, season: Optional[int] = None, episode_id: Optional[int] = None,
                now: Optional[float] = None) -> Dict[str, Any]:
    """The owner's Interactive search for a season or an episode: searches (interactive budget), grabs
    nothing, and lists every release with its rejections so the owner picks one (grab_release)."""
    now = time.time() if now is None else now
    with tv_store.connect() as conn:
        show = _show(conn, sid)
        if show is None:
            return {'ok': False, 'error': 'Not found'}
        eps = _episodes(conn, sid)
        targets = [e for e in eps if (e['season_number'] == season if season is not None else e['id'] == episode_id)]
        if not targets:
            return {'ok': False, 'error': 'Not found'}
        blocked = {r['release_title'] for r in conn.execute('SELECT release_title FROM blocklist WHERE series_id = ?', (sid,))}
        got = _grabbed(conn, sid)
    out: Dict[str, Any] = {'ok': True, 'searched': 0, 'releases': [], 'statuses': [], 'error': None,
                           'grabs_allowed': tv_grab.allowed()}
    cfgs = trackers()
    if not cfgs:
        out.update(ok=False, error=NO_TRACKERS)
        return out
    if season is not None and show.get('series_type') != 'daily':
        queries = [f"{_qtitle(show)} S{season:02d}"]
    else:
        queries = [q for _, q in _queries(show, targets)]
    items: List[Dict[str, Any]] = []
    for q in queries[:MAX_QUERIES]:
        found, st = query_trackers(q, 'manual', sid, True, now, cfgs)
        out['searched'] += 1
        out['statuses'] += st
        items += found
    seen, uniq = set(), []
    for it in items:
        k = (it.get('indexerId'), it.get('title'), it.get('size'))
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    out['releases'] = judge(uniq, show, eps, [e['id'] for e in targets], blocked, got)
    return out


def grab_release(sid: int, item: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    """v182: grab the release the owner picked in Interactive search. Owner-initiated, so origin 'manual':
    the 24 h floor doesn't apply (tv_safety rule 1 is for automatic grabs only); rule 2 still does (an
    episode with a file is refused, so is a pack that covers one), and the grab goes through tv_grab (the TV
    category and tag, the scoped add). What it covers is worked out here from the title, never taken
    from the request."""
    now = time.time() if now is None else now
    with tv_store.connect() as conn:
        show = _show(conn, sid)
        if show is None:
            return {'ok': False, 'error': 'Not found', 'status': 404}
        eps = _episodes(conn, sid)
    why, ids, season = covers(str(item.get('title') or ''), show, eps)
    if why:
        return {'ok': False, 'error': why, 'status': 400}
    g = tv_grab.grab(item, sid, season, ids, 'manual', now, tokens_only=True)
    if g.get('ok'):
        with tv_store.write() as conn:
            conn.executemany('UPDATE episodes SET last_search_at = ?, next_search_at = NULL WHERE id = ?',
                             [(now, i) for i in ids])
    out = {**g, 'episodes': ids, 'grabbed': bool(g.get('ok')) and not g.get('existing')}
    if not out['grabbed']:
        out['reason'] = why_not_grabbed(g)
    return out


def why_not_grabbed(g: Dict[str, Any]) -> str:
    """The reason a grab answer sent nothing: disabled (grabs off), existing, duplicate or send_failed."""
    if g.get('reason') == tv_grab.DISABLED or (g.get('blocked') and g.get('error') == tv_grab.OFF):
        return tv_grab.DISABLED
    if g.get('existing'):
        return 'existing'
    if g.get('claimed') or g.get('duplicate'):
        return 'duplicate'
    return 'send_failed'


# ------------------------------------------------------------------ automatic

def automation() -> Dict[str, Any]:
    return tv_settings.load()['automation']


def auto_on() -> bool:
    return bool(automation().get('enabled')) and tv_grab.allowed()


ADD_NOW_KEY = 'tv_add_now'                    # v256: shows added with "Search now", searched on the next pass


def _add_now() -> List[int]:
    try:
        v = json.loads(tv_store.get_meta(ADD_NOW_KEY) or '[]')
    except ValueError:
        return []
    return [int(x) for x in v if isinstance(x, int) and not isinstance(x, bool)] if isinstance(v, list) else []


def _set_add_now(sids: Iterable[int]) -> None:
    sids = list(dict.fromkeys(int(x) for x in sids))
    tv_store.set_meta(ADD_NOW_KEY, json.dumps(sids) if sids else None)


def on_added(sid: int, now: Optional[float] = None) -> int:
    """A show added from Search. v256 (Settings: On add): "Search now" queues its wanted episodes (its
    Monitor option) for the next pass, ahead of the sweep (the automatic plan: a season query first where a
    season has 2+ wanted, then the episodes it missed); "Wait for sweep" leaves them to schedule() and the
    sweep. Returns how many were queued now."""
    now = time.time() if now is None else now
    if not auto_on() or cadence()['on_add'] != 'search_now':
        return 0
    with tv_store.write() as conn:
        ids = [e['id'] for e in wanted(conn, sid)]   # v253: every wanted episode, however old
        for i in ids:
            conn.execute('UPDATE episodes SET next_search_at = ? WHERE id = ?', (now, i))
    if ids:
        _set_add_now(_add_now() + [sid])
        logger.info('TV search: %d episode(s) of a new show queued', len(ids))
    return len(ids)


def schedule(now: float) -> int:
    """Gives every monitored, missing episode a search time (v256: first_search, _next_retry). A never-searched
    one: its air time while the air-time searches run, else the sweep. One searched before with no search time
    (unmonitored and monitored again, a grab that failed, a cadence turned back on): its next air-time search
    while those run, else it joins the sweep (due now; the sweep goes oldest-searched first). Grabbed episodes
    (downloading, importing, imported) are left alone. With both cadences off, nothing is scheduled (the feed alone). backlog_enabled is ignored."""
    n = 0
    c = cadence()
    with tv_store.write() as conn:
        rows = [dict(r) for r in conn.execute(
            'SELECT e.id, e.series_id, e.air_date, e.airstamp, e.runtime, e.next_search_at, e.last_search_at'
            ' FROM episodes e JOIN series s ON s.id = e.series_id'
            ' WHERE s.monitored = 1 AND e.monitored = 1 AND (e.last_search_at IS NULL OR e.next_search_at IS NULL)'
            f' AND e.air_date IS NOT NULL AND NOT {tv_monitor._LINKED}')]
        usual = usual_times(conn, {e['series_id'] for e in rows if not e.get('airstamp')})
        got = {sid: _grabbed(conn, sid) for sid in {e['series_id'] for e in rows}}
        for e in rows:
            e['usual_time'] = usual.get(e['series_id'])
            if aired_at(e) is None:
                continue
            if e['id'] in got.get(e['series_id'], ()):
                continue                     # v253: grabbed: searching stopped
            if e['last_search_at'] is None:
                want = first_search(e, now, c)
                if want is None:
                    continue
                if e.get('next_search_at') is not None and float(e['next_search_at']) <= want:
                    continue
            else:
                nxt = _next_retry(e, float(e['last_search_at']), c=c)
                if nxt is None:
                    continue
                # revived (monitored again, a failed grab): its next air-time search, else it joins the sweep now
                want = max(nxt, now) if early(e, now, c) else now
            conn.execute('UPDATE episodes SET next_search_at = ? WHERE id = ?', (want, e['id']))
            n += 1
    return n


MIGRATED_KEY = 'tv_cadence_v256'


def migrate_cadence(now: float) -> int:
    """v256, once: every episode with a search time is moved onto the new cadence. One in its air-time
    searches keeps its next air-time search; every other one gets its next sweep step after its last search
    (never searched: due now), and the ones due now are spread out, show by show, oldest-searched first, at
    the sweep's own pace (SWEEP_BATCH shows a SWEEP_PASS_S), so a deploy never searches every backlog
    episode at once. With both cadences off their search times are cleared. Returns how many moved."""
    if tv_store.get_meta(MIGRATED_KEY):
        return 0
    c = cadence()
    moved: Dict[int, Optional[float]] = {}
    with tv_store.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            'SELECT id, series_id, air_date, airstamp, runtime, next_search_at, last_search_at FROM episodes'
            ' WHERE next_search_at IS NOT NULL')]
        usual = usual_times(conn, {e['series_id'] for e in rows if not e.get('airstamp')})
    due: Dict[int, List[Dict[str, Any]]] = {}
    for e in rows:
        e['usual_time'] = usual.get(e['series_id'])
        if aired_at(e) is None:
            continue
        last = e['last_search_at']
        want = first_search(e, now, c) if last is None else _next_retry(e, float(last), c=c)
        if want is not None and want <= now and not early(e, now, c):
            due.setdefault(e['series_id'], []).append(e)
        else:
            moved[e['id']] = want
    gap = SWEEP_PASS_S / SWEEP_BATCH
    order = sorted(due, key=lambda sid: (min(float(e['last_search_at'] or 0) for e in due[sid]), sid))
    for k, sid in enumerate(order):
        for e in due[sid]:
            moved[e['id']] = now + k * gap
    with tv_store.write() as conn:
        conn.executemany('UPDATE episodes SET next_search_at = ? WHERE id = ?', [(v, i) for i, v in moved.items()])
    tv_store.set_meta(MIGRATED_KEY, str(now))
    logger.info('TV search: %d episode(s) moved to the v256 cadence; %d show(s) due spread over %.1f h',
                len(moved), len(order), len(order) * gap / 3600)
    return len(moved)


def run_due(now: float, max_shows: int = 10) -> Dict[str, int]:
    """Search the shows with episodes due (next_search_at passed). v253: due episodes no longer wanted
    (unmonitored, a file, grabbed) stop (their search time is cleared). v256: shows with an episode in its
    air-time searches, or added with "Search now", go every pass (up to *max_shows*); the rest are the slow
    sweep (purpose BACKLOG): SWEEP_BATCH shows a pass, every SWEEP_PASS_S, oldest-searched first."""
    c = cadence()
    with tv_store.connect() as conn:
        due = [dict(r) for r in conn.execute(
            'SELECT series_id AS sid, id, next_search_at, last_search_at FROM episodes WHERE next_search_at IS NOT NULL'
            ' AND next_search_at <= ? ORDER BY next_search_at', (now,))]
        live: Dict[int, Dict[int, Dict[str, Any]]] = {}
        for sid in dict.fromkeys(r['sid'] for r in due):
            # any air date: one whose date hasn't come yet (an overseas airstamp) waits in search_show as before
            live[sid] = {e['id']: e for e in wanted(conn, sid, today='9999-12-31',
                                                    ids=[r['id'] for r in due if r['sid'] == sid])}
    stale = [r['id'] for r in due if r['id'] not in live.get(r['sid'], {})]
    if stale:
        with tv_store.write() as conn:
            conn.executemany('UPDATE episodes SET next_search_at = NULL WHERE id = ?', [(i,) for i in stale])
        logger.info('TV search: %d due episode(s) no longer wanted (unmonitored, a file or grabbed); not searched', len(stale))
    last = {r['id']: r['last_search_at'] or 0 for r in due}
    added = set(_add_now())
    fast, sweep = [], []
    for i, (sid, eps) in enumerate(live.items()):
        if not eps:
            continue
        if sid in added or any(early(e, now, c) for e in eps.values()):
            fast.append((i, sid, list(eps)))
        else:
            # oldest-searched first (never searched before any), so the sweep rotates through every show
            sweep.append((min(last[e] for e in eps), i, sid, list(eps)))
    out = {'shows': 0, 'grabbed': 0, 'swept': 0}
    batch: List[Tuple[bool, int, List[int]]] = [(False, sid, ids) for _, sid, ids in fast[:max_shows]]
    if sweep and now - float(tv_store.get_meta('tv_sweep_at') or 0) >= SWEEP_PASS_S:
        tv_store.set_meta('tv_sweep_at', str(now))
        sweep.sort()
        batch += [(True, sid, ids) for _, _, sid, ids in sweep[:SWEEP_BATCH]]
    for backlog, sid, ids in batch:
        res = search_show(sid, ids, origin='auto', now=now, purpose=BACKLOG if backlog else None)
        out['shows'] += 1
        out['swept'] += int(backlog)
        out['grabbed'] += sum(1 for p in res.get('picks', []) if p['grabbed'])
        if res.get('error') == NO_TRACKERS:
            break
    if added:                                        # searched, or nothing due any more: done
        waiting = {sid for _, sid, _ in fast[max_shows:]}
        _set_add_now(x for x in _add_now() if x in waiting or x not in added)
    return out


def feed_due(cfg: Dict[str, Any], now: float) -> bool:
    """An indexer with no cap: every FEED_S. A capped tracker: whenever it has a free slot (its
    daily budget spread evenly; a post-air search that took the slot moves the feed to the next)."""
    # v185.2a (Taylor): every tracker's feed (IPT's RSS included) is polled every FEED_S; a capped tracker's
    # per-tracker caps still hold (the guard refuses past them: purpose 'tv')
    return now - float(tv_store.get_meta(f"tv_feed:{cfg['id']}") or 0) >= FEED_S


def feed(now: float) -> Dict[str, int]:
    """The recent-releases feed: each TV tracker's newest TV releases (see feed_due); picks for
    any wanted episode are grabbed."""
    out = {'trackers': 0, 'grabbed': 0}
    claimed: set = set()       # episodes a grab reached qBittorrent for this run (no second tracker regrabs them)
    for cfg in trackers():
        key = f"tv_feed:{cfg['id']}"
        if not feed_due(cfg, now):
            continue
        items, st = query_trackers('', 'feed', None, False, now, [cfg])
        if not st or st[0]['status'] != 'ok':
            continue
        tv_store.set_meta(key, str(now))
        out['trackers'] += 1
        if not items:
            continue
        with tv_store.connect() as conn:
            sids = [r['id'] for r in conn.execute('SELECT id FROM series WHERE monitored = 1')]
            shows = {sid: _show(conn, sid) for sid in sids}
        names: Dict[str, List[int]] = {}
        for sid, s in shows.items():
            for n in s['names']:
                names.setdefault(n, []).append(sid)
        hits: Dict[int, List[Dict[str, Any]]] = {}
        for it in items:
            rel = tv_release.parse(str(it.get('title') or ''))
            sids = []
            for t, _y in reversed(tv_match.release_keys(rel)):   # 'Blade Runner 2099 S01E01': with its number first, then the plain title
                sids = names.get(t, [])
                if sids:
                    break
            for sid in sids:
                hits.setdefault(sid, []).append(it)
        for sid, its in hits.items():
            with tv_store.connect() as conn:
                want = [e for e in wanted(conn, sid) if e['id'] not in claimed]   # v253: however long ago it aired
                blocked = {r['release_title'] for r in conn.execute('SELECT release_title FROM blocklist WHERE series_id = ?', (sid,))}
                no_packs = short_seasons(conn, sid, now)
            if not want:
                continue
            for c in choose(candidates(its, shows[sid], want, blocked, no_packs)):
                if claimed.intersection(c['covers']):
                    continue
                season = next((e['season_number'] for e in want if e['id'] == c['covers'][0]), None)
                g = tv_grab.grab(c['item'], sid, season, c['covers'], 'auto', now)
                if g.get('ok') or not (g.get('blocked') or g.get('client')):
                    claimed.update(c['covers'])
                if g.get('ok'):
                    out['grabbed'] += 1
                    with tv_store.write() as conn:
                        conn.executemany('UPDATE episodes SET next_search_at = NULL, last_search_at = ? WHERE id = ?',
                                         [(now, i) for i in c['covers']])
    return out


def refresh(now: float) -> int:
    """Every REFRESH_S: every library show's episodes read again from TMDB (new episodes, dates)."""
    from app import tv_scan
    last = float(tv_store.get_meta('tv_series_refresh_at') or 0)
    if now - last < REFRESH_S:
        return 0
    if not tv_scan._refresh_lock.acquire(blocking=False):
        return 0                                     # a Calendar-open refresh is running: next pass
    try:
        tv_store.set_meta('tv_series_refresh_at', str(now))
        n = tv_scan.refresh_added(now, folders=True, background=True, stale_s=REFRESH_S)
    finally:
        tv_scan._refresh_lock.release()
    logger.info('TV series refresh: %d show(s) read again', n)
    return n


LOG_KEEP_S = 90 * 86400


def trim_log(now: float) -> int:
    """Once a day, drop search_log rows older than LOG_KEEP_S (about 2,400 are added a day)."""
    if now - float(tv_store.get_meta('search_log_trimmed_at') or 0) < 86400:
        return 0
    with tv_store.write() as conn:
        n = conn.execute('DELETE FROM search_log WHERE ts < ?', (now - LOG_KEEP_S,)).rowcount
    tv_store.set_meta('search_log_trimmed_at', str(now))
    if n:
        logger.info('TV search: dropped %d search log rows older than %d days', n, LOG_KEEP_S // 86400)
    return n


def tick(now: Optional[float] = None) -> Dict[str, Any]:
    """One pass: the 12 h refresh, then (automation on and grabs allowed) scheduling, the feed
    every FEED_S, and the due searches."""
    now = time.time() if now is None else now
    out: Dict[str, Any] = {'refreshed': 0, 'scheduled': 0, 'feed': None, 'due': None}
    if not _lock.acquire(blocking=False):
        return out
    try:
        try:
            migrate_cadence(now)                     # v256, once
        except Exception:                            # noqa: BLE001 - v259: one bad row never blocks every tick
            logger.exception('TV search: the v256 cadence migration failed; marked done so scheduling and the '
                             'feed run (episodes keep their search times)')
            try:
                tv_store.set_meta(MIGRATED_KEY, str(now))
            except Exception:                        # noqa: BLE001
                logger.warning('TV search: could not mark the v256 cadence migration done', exc_info=True)
        if auto_on():                                # v196b: searches first; a long TMDB refresh never delays them
            out['scheduled'] = schedule(now)
            if automation().get('feed_enabled') and now - float(tv_store.get_meta('tv_feed_at') or 0) >= FEED_S:
                tv_store.set_meta('tv_feed_at', str(now))
                out['feed'] = feed(now)
            out['due'] = run_due(now)
            from app import grab_retry
            out['pending'] = grab_retry.run_due(now, 'tv')
        trim_log(now)                                # last: it never holds up a search
    finally:
        _lock.release()
    if _refresh_running['on']:
        return out
    _refresh_running['on'] = True

    def _bg():
        try:
            refresh(time.time())
        except Exception as e:                       # noqa: BLE001 - TMDB trouble never stops searching
            logger.warning('TV series refresh failed: %s', type(e).__name__)
        finally:
            _refresh_running['on'] = False
    if os.environ.get('LUMA_SKIP_BACKGROUND_THREADS') or threading.current_thread().name != 'tv-search':
        _bg()                                        # tests and direct calls: inline
    else:
        threading.Thread(target=_bg, name='tv-refresh', daemon=True).start()
    return out


_refresh_running = {'on': False}


def status(now: Optional[float] = None) -> Dict[str, Any]:
    from app import tv_budget
    now = time.time() if now is None else now
    auto = automation()
    return {'automation': bool(auto.get('enabled')), 'feed': bool(auto.get('feed_enabled')),
            'grabs_allowed': tv_grab.allowed(),
            'trackers': [{'id': c['id'], 'name': c['name'], **tv_budget.usage(c, now), 'next_slot': tv_budget.next_slot(c, now)}
                         for c in trackers()],
            'feed_every_s': FEED_S, 'slot_s': tv_budget.SLOT_S, 'refresh_every_s': REFRESH_S}


_started = {'on': False}


def start() -> bool:
    if _started['on'] or os.environ.get('LUMA_SKIP_BACKGROUND_THREADS'):
        return False
    _started['on'] = True

    def loop():
        while True:
            time.sleep(TICK_S)
            try:
                tick()
            except Exception as e:                   # noqa: BLE001 - never let one pass end the thread
                logger.error('TV search pass failed: %s', type(e).__name__)
    threading.Thread(target=loop, name='tv-search', daemon=True).start()
    a = automation()
    logger.info('TV search started (automation %s, feed %s, grabs %s, %d TV tracker(s))',
                'on' if a.get('enabled') else 'off', 'on' if a.get('feed_enabled') else 'off',
                'allowed' if tv_grab.allowed() else 'off', len(trackers()))
    return True
