"""Settings > Automation > Latest auto-grab, native (Dec 16, the owner: "an automation that looked at the trackers for
high seeded movies within a certain timeframe and auto grabbed them ... sometimes the Anticipated automation doesn't
get all popular movies").

Prod's latest_auto_grab.py (the Prowlarr "latest" list, then a Radarr push) rebuilt on Luma's own trackers and grab
path; no Prowlarr, no Radarr. Every scan_interval_minutes while on (the first scan FIRST_RUN_S after boot, a minute
after 4K Remux's so the two never queue on one tracker):

* list each tracker on in Settings > Movies, in the movie order: one page of its newest movie releases, plus its
  most seeded page where the tracker sorts that way (IPTorrents; search() says why) (an empty
  search, tv_search.query_trackers with the automatic movie purpose: the tracker guard's movie bucket, its 60 s
  spacing, the daily cap, backoff and the 120/h total all apply; a tracker the guard holds past a short wait is
  skipped this cycle, never pushed). The movie feed can't do this: it returns each release once, when new, before it
  has its seeders;
* keep releases with at least min_seeders seeders, published within max_age_hours, that pass the release filters
  (resolutions, sources, x265, English only, largest size: matches(); the defaults are the original's standard rule,
  ported verbatim, so out of the box it grabs what prod grabbed) and that match a TMDb movie (the tracker's IMDb id,
  else title and year within one);
* skip a release this job already tried and a movie it already grabbed; one release per movie (the most seeded, as
  on prod);
* a 1080p or 720p pick: skip a movie in any Plex movie library but the 4K one (4K Remux's setting: a film only in 4K
  still gets its standard copy, as on prod). A 2160p pick (Dec 16, the owner: "if the user wants the latest hot 4K
  Remuxes they can just enable that"): skip a movie already in the 4K library, and grab with 4K Remux's scope.
  When Plex can't be read the cycle refuses to grab;
* grab every other one through movie_scanner.grab into qBittorrent (which also skips a copy already on disk or in
  qBittorrent) with a movie_grabs row; movie_import files it under Movies.

Prod's settings.json block (automation.latest_auto_grab) is read once, at first load: on, 200 seeders, 24 hours,
every 15 minutes (its Radarr profile is the default filters). Preview runs the same cycle without grabbing or recording.
"""
from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from app.automation import remux4k
from app.automation.store import get_meta as _meta, open_db, set_meta as _set_meta

logger = logging.getLogger(__name__)

JOB = 'latest_auto_grab'
ORIGIN = 'latest_feed'
FIRST_RUN_S = 110
CHECK_S = 20
HISTORY_KEPT = 50
TRIED_KEPT = 5000
RELEASES_SHOWN = 200
LEGACY = 'automation.latest_auto_grab'

RESOLUTIONS = ('720p', '1080p', '2160p')
SOURCES = ('WEB-DL', 'WEBRip', 'BluRay', 'Remux')
DEFAULTS: Dict[str, Any] = {'enabled': False, 'min_seeders': 200, 'max_age_hours': 24, 'scan_interval_minutes': 15,
                            'resolutions': ['720p', '1080p'], 'sources': ['WEB-DL', 'WEBRip', 'BluRay'],
                            'x265': False, 'english_only': True, 'max_size_gb': 0}
_CHOICES = {'resolutions': RESOLUTIONS, 'sources': SOURCES}
#: 15 minutes at the shortest: one page per tracker four times an hour, inside the guard's 20/h movie bucket with
#: room left for 4K Remux and the movie searches that share it.
LIMITS = {'min_seeders': (1, 5000), 'max_age_hours': (1, 168), 'scan_interval_minutes': (15, 240),
          'max_size_gb': (0, 500)}

REASONS = {
    'would_grab': 'Would grab', 'grabbed': 'Grabbed', 'seeders': 'Below minimum seeders',
    'age': 'Older than max age', 'no_date': 'No publish date', 'tried': 'Already tried',
    'filtered': 'Not a release the filters allow', 'no_tmdb': 'No TMDb match', 'tmdb_error': "TMDb couldn't be reached",
    'already_grabbed': 'Already grabbed', 'same_movie': 'Another release of this movie is better',
    'in_plex': 'Already in Plex', 'refused': "Plex couldn't be read", 'duplicate': 'Already have it',
    'link': "Couldn't fetch the release", 'rejected': 'Grab refused', 'stopped': 'Not tried: grabs stopped',
}

_lock = threading.RLock()
_run = {'running': False, 'kind': None}
_boot = {'at': time.time()}
_preview: Dict[str, Any] = {'running': False, 'result': None, 'at': None}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lg_runs (
  id INTEGER PRIMARY KEY, started_at REAL NOT NULL, finished_at REAL, kind TEXT NOT NULL,
  status TEXT NOT NULL, result TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS lg_grabs (
  hash TEXT PRIMARY KEY, tmdb_id INTEGER NOT NULL, title TEXT NOT NULL, year INTEGER, release TEXT NOT NULL,
  tracker TEXT, seeders INTEGER, size INTEGER, run_id INTEGER, grabbed_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS lg_grabs_tmdb ON lg_grabs (tmdb_id);
"""


# ------------------------------------------------------------------ store (automation.db)

def connect():
    """One transaction on automation.db."""
    return open_db(remux4k.db_path(), SCHEMA, _lock)


# ------------------------------------------------------------------ settings

Invalid = remux4k.Invalid


def check(body: Any, cur: Dict[str, Any]) -> Dict[str, Any]:
    """*cur* with *body*'s known keys applied; Invalid({key: reason}) when any is bad. Unknown keys are ignored."""
    if not isinstance(body, dict):
        raise Invalid({'_': 'Send an object'})
    out, errors = dict(cur), {}
    for k, v in body.items():
        if k not in DEFAULTS:
            continue
        if k in _CHOICES:
            ok = isinstance(v, list) and v and all(isinstance(x, str) and x in _CHOICES[k] for x in v)
            if ok:
                out[k] = [x for x in _CHOICES[k] if x in v]
            else:
                errors[k] = 'Choose at least one of ' + ', '.join(_CHOICES[k])
            continue
        if k in ('enabled', 'x265', 'english_only'):
            if isinstance(v, bool):
                out[k] = v
            else:
                errors[k] = 'Must be on or off'
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and
                                                                      (not math.isfinite(v) or v != int(v))):
            errors[k] = 'Must be a whole number'
            continue
        lo, hi = LIMITS[k]
        if not lo <= int(v) <= hi:
            errors[k] = f'Must be {lo} to {hi}'
            continue
        out[k] = int(v)
    if errors:
        raise Invalid(errors)
    return out


def _legacy() -> Dict[str, Any]:
    """Prod's settings.json block, read once at first load; bad keys dropped."""
    try:
        from app.settings_manager import SettingsFile
        s = SettingsFile()
        raw = {k: s.get(f'{LEGACY}.{k}', None) for k in ('enabled', 'min_seeders', 'max_age_hours', 'scan_interval_minutes')}
    except Exception:                                   # noqa: BLE001
        return {}
    out: Dict[str, Any] = {}
    for k, v in raw.items():
        if v is None:
            continue
        try:
            out[k] = check({k: v}, DEFAULTS)[k]
        except Invalid:
            pass
    return out


def _fill(cur: Any) -> Dict[str, Any]:
    cur = cur if isinstance(cur, dict) else {}
    return {k: cur.get(k, v) for k, v in DEFAULTS.items()}


def settings() -> Dict[str, Any]:
    with connect() as conn:
        cur = _meta(conn, 'lg_settings', None)
        if not isinstance(cur, dict):
            cur = {**DEFAULTS, **_legacy()}
            _set_meta(conn, 'lg_settings', cur)
    return _fill(cur)


def save(body: Any) -> Dict[str, Any]:
    new = check(body, settings())
    with connect() as conn:
        _set_meta(conn, 'lg_settings', new)
    return new


def state() -> Dict[str, Any]:
    with connect() as conn:
        st = _meta(conn, 'lg_state', {})
    return st if isinstance(st, dict) else {}


def _put_state(**kw: Any) -> None:
    with connect() as conn:
        st = _meta(conn, 'lg_state', {})
        st = st if isinstance(st, dict) else {}
        st.update(kw)
        _set_meta(conn, 'lg_state', st)


def _tried() -> Dict[str, float]:
    t = state().get('tried')
    return t if isinstance(t, dict) else {}


def _mark_tried(guids: List[str], now: float) -> None:
    if not guids:
        return
    with connect() as conn:
        st = _meta(conn, 'lg_state', {})
        st = st if isinstance(st, dict) else {}
        t = st.get('tried') if isinstance(st.get('tried'), dict) else {}
        for g in guids:
            t[g] = now
        if len(t) > TRIED_KEPT:
            t = dict(sorted(t.items(), key=lambda kv: kv[1])[-TRIED_KEPT:])
        st['tried'] = t
        _set_meta(conn, 'lg_state', st)


def grabbed_ids() -> Set[Tuple[int, bool]]:
    """(tmdb id, 2160p?) of every grab: a movie grabbed standard can still get its 4K copy, and the other way."""
    with connect() as conn:
        return {(int(r['tmdb_id']), resolution(r['release']) == '2160p')
                for r in conn.execute('SELECT tmdb_id, release FROM lg_grabs')}


def grabs(limit: int = 50) -> List[Dict[str, Any]]:
    with connect() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM lg_grabs ORDER BY grabbed_at DESC LIMIT ?', (limit,))]


def _record_grab(h: str, c: Dict[str, Any], run_id: Optional[int], now: float) -> None:
    with connect() as conn:
        conn.execute('INSERT OR REPLACE INTO lg_grabs (hash, tmdb_id, title, year, release, tracker, seeders, size,'
                     ' run_id, grabbed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                     (h, c['tmdb_id'], c['title'], c.get('year'), c['release'], c.get('tracker'), c.get('seeders'),
                      c.get('size'), run_id, now))


def title_for(tmdb_id: int) -> Optional[Dict[str, Any]]:
    """{title, year} of a movie this job grabbed (movie_import files grabs not on the watchlist by it)."""
    try:
        with connect() as conn:
            r = conn.execute('SELECT title, year FROM lg_grabs WHERE tmdb_id = ? ORDER BY grabbed_at DESC LIMIT 1',
                             (int(tmdb_id),)).fetchone()
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return None
    return {'tmdb_id': int(tmdb_id), 'title': r['title'], 'year': r['year']} if r else None


def _start_run(kind: str, now: float) -> int:
    with connect() as conn:
        cur = conn.execute("INSERT INTO lg_runs (started_at, kind, status) VALUES (?, ?, 'running')", (now, kind))
        return int(cur.lastrowid)


def _finish_run(run_id: int, result: Dict[str, Any], now: float) -> None:
    with connect() as conn:
        conn.execute('UPDATE lg_runs SET finished_at = ?, status = ?, result = ? WHERE id = ?',
                     (now, 'error' if result.get('error') else 'ok', json.dumps(result), run_id))
        conn.execute('DELETE FROM lg_runs WHERE id NOT IN (SELECT id FROM lg_runs ORDER BY id DESC LIMIT ?)',
                     (HISTORY_KEPT,))


def interrupted(now: Optional[float] = None) -> None:
    """A run that was 'running' when the app stopped is closed as interrupted (at boot)."""
    with connect() as conn:
        conn.execute("UPDATE lg_runs SET status = 'error', finished_at = ?, result = ? WHERE status = 'running'",
                     (time.time() if now is None else now, json.dumps({'error': 'Interrupted'})))


def _slim(result: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in (result or {}).items() if k != 'releases'}


def history(limit: int = 30) -> List[Dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute('SELECT * FROM lg_runs ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
    out = []
    for r in rows:
        try:
            res = json.loads(r['result'] or '{}')
        except ValueError:
            res = {}
        out.append({'id': r['id'], 'started_at': r['started_at'], 'finished_at': r['finished_at'], 'kind': r['kind'],
                    'status': r['status'], **_slim(res)})
    return out


# ------------------------------------------------------------------ the original's release rules
# Ported verbatim from the original Luma (media-search-app 38429c0: indexer_api._parse_title, main._FOREIGN_LANG_TAGS,
# latest_auto_grab._matches_standard). The owner wants exactly the original's behaviour.

_RES_RE = re.compile(r'(2160p|1080p|720p|480p)', re.IGNORECASE)
_SOURCE_RE = re.compile(
    r'(REMUX|WEB-DL|WEB\.DL|WEBDL|WEBRip|WEB(?=[\s\.])|BluRay|Blu-Ray|BDRip|BRRip|HDRip|DVDRip|HDTV)', re.IGNORECASE)
_X265_RE = re.compile(r'(x\.?\s?265|h\.?\s?265|hevc)', re.IGNORECASE)
_FOREIGN_RE = re.compile(
    r'\b(GERMAN|FRENCH|SPANISH|ITALIAN|RUSSIAN|POLISH|TURKISH|DUTCH|DANISH|'
    r'SWEDISH|NORWEGIAN|FINNISH|HINDI|TAMIL|TELUGU|BENGALI|MARATHI|PUNJABI|'
    r'ARABIC|JAPANESE|KOREAN|CHINESE|MANDARIN|CANTONESE|PORTUGUESE|HEBREW|'
    r'CZECH|HUNGARIAN|ROMANIAN|GREEK|UKRAINIAN|BULGARIAN|CROATIAN|SERBIAN|'
    r'SLOVAK|SLOVENIAN|MULTI|MULTi|DUAL|VOSTFR|TRUEFRENCH)\b', re.IGNORECASE)


def _res_source(name: str) -> Tuple[str, str]:
    m = _RES_RE.search(name)
    res = m.group(1).lower() if m else ''
    if 'REMUX' in name.upper():
        return res, 'REMUX'
    m = _SOURCE_RE.search(name)
    if not m:
        return res, ''
    raw = m.group(1)
    up = raw.upper().replace('.', '-')
    if up in ('WEBDL', 'WEB-DL', 'WEB'):
        return res, 'WEB-DL'
    if up in ('BLURAY', 'BLU-RAY', 'BDRIP', 'BRRIP'):
        return res, 'BluRay'
    return res, raw


_SOURCE_KEY = {'WEBDL': 'WEB-DL', 'WEBRIP': 'WEBRip', 'BLURAY': 'BluRay', 'REMUX': 'Remux'}


def resolution(name: str) -> str:
    return _res_source(str(name or ''))[0]


def matches(name: str, size: Optional[int], cfg: Dict[str, Any],
            release_filters: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
    """(eligible, reason) under the release filters. With the defaults this is the original's _matches_standard plus
    its foreign-language filter and Settings > Movies release filters (hardcoded subs, CAM/TS, 3D, custom terms)."""
    from app import movie_release_filters as rf
    name = str(name or '')
    if cfg['english_only'] and _FOREIGN_RE.search(name):
        return False, 'foreign-language'
    rejected = rf.rejection_reasons(name, release_filters, ignore=('reject_non_english', 'reject_x265'))
    if rejected:
        return False, rejected[0]
    res, source = _res_source(name)
    src = _SOURCE_KEY.get(source.upper().replace(' ', '').replace('-', ''), '')
    if res not in cfg['resolutions']:
        return False, f"{res or '?'} (only {'/'.join(cfg['resolutions'])})"
    if src not in cfg['sources']:
        return False, f"{source or '?'} (only {'/'.join(cfg['sources'])})"
    if not cfg['x265'] and _X265_RE.search(name):
        return False, 'x265/HEVC'
    if cfg['max_size_gb'] and size and size > cfg['max_size_gb'] * 1024 ** 3:
        return False, f"{size / 1024 ** 3:.1f} GB (over {cfg['max_size_gb']} GB)"
    return True, ''


# ------------------------------------------------------------------ outside calls (tests swap these)

def tracker_list() -> List[Dict[str, Any]]:
    from app import movie_scanner
    return movie_scanner.trackers()


def search(cfg: Dict[str, Any], now: float) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """One page of the tracker's newest movie releases (an empty search), held to the guard's movie bucket; and, on
    a tracker that lists its most seeded first (tracker_types.sorts_by_seeders: IPTorrents), that page too.

    Dec 16 (the owner: I Play Rocky and Paper Tiger, 1.5 days old with ~2,000 seeders, never grabbed with 48 hours
    and 500 seeders set): IPT's newest page is 50 releases from the last ~1.5 hours, topping out near 50 seeders,
    so nothing older than that was ever seen and max_age_hours only ever trimmed that sliver. Its most-seeded page
    held both (2,393 and 1,952). The age and seeders settings then choose from both pages. A failed second page
    leaves the first page's answer as it was."""
    from app import tracker_types
    got, sts = _page(cfg, now)
    if not tracker_types.sorts_by_seeders(cfg.get('type')) or not sts or sts[0].get('status') != 'ok':
        return got, sts
    # The guard keeps automatic movie searches on one tracker apart (movie spacing) and refuses, never waits: the
    # second page waits for its slot like any paced search (remux4k.paced). Seen live Dec 16: sent at once, refused.
    more, st = remux4k.paced(lambda c, t: _page(c, t, sort='seeders'), cfg)
    if st.get('status') == 'ok':
        return got + more, sts
    logger.info('Latest auto-grab: %s most-seeded page not read (%s); its newest page stands', cfg.get('name'),
                st.get('status'))
    return got, sts


def _page(cfg: Dict[str, Any], now: float, sort: str = '') -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """One guarded automatic movie search of one tracker: its newest releases, or its most seeded (*sort*)."""
    from app import movie_scanner, tv_search
    return tv_search.query_trackers('', tv_search.AUTOMATION, None, False, now, [cfg],
                                    categories=movie_scanner.MOVIE_CATEGORIES, section=movie_scanner.SECTION,
                                    **({'sort': sort} if sort else {}))


def plex_index() -> Optional[Dict[str, Any]]:
    from app.automation import gr_select
    return gr_select.plex_index()


def grabs_allowed() -> bool:
    from app import instance, movie_scanner
    return instance.writes_allowed(movie_scanner.JOB) and instance.native_allowed(JOB)


def grab(item: Dict[str, Any], tmdb_id: int, movie: Dict[str, Any], now: float, uhd: bool = False) -> Dict[str, Any]:
    """*uhd*: a 2160p release, judged as 4K Remux judges its grabs (only a 4K copy on disk or in qBittorrent is a
    duplicate)."""
    from app import movie_scanner
    return movie_scanner.grab(item, tmdb_id, ORIGIN, now, movie=movie, pending=False, scope='4k' if uhd else None)


def note_origin(h: str, item: Dict[str, Any], c: Dict[str, Any]) -> None:
    try:
        from app import grab_origin
        grab_origin.record(ORIGIN, info_hash=h, guid=str(item.get('guid') or ''), tmdb_id=c['tmdb_id'],
                           media_type='movie', title=c['title'], evidence='latest_auto_grab')
    except Exception:                                   # noqa: BLE001
        logger.debug('Latest auto-grab: origin note failed', exc_info=True)


def plex_owned(section_4k: int, uhd: bool = False) -> Optional[Tuple[Set[int], Set[Tuple[str, Optional[int]]]]]:
    """(tmdb ids, (normalized title, year)) in every Plex movie library but *section_4k*, or with *uhd* in that one
    alone; None when Plex can't be read, reads empty or (*uhd*) there's no 4K library: the cycle refuses then."""
    if uhd and not section_4k:
        return None
    try:
        idx = plex_index() or {}
    except Exception:                                   # noqa: BLE001
        logger.warning('Latest auto-grab: Plex index failed', exc_info=True)
        return None
    ids: Set[int] = set()
    names: Set[Tuple[str, Optional[int]]] = set()
    for entries in (idx.get('movies_by_title') or {}).values():
        for e in entries or []:
            if not isinstance(e, dict):
                continue
            in_4k = bool(section_4k) and str(e.get('library_section_id')) == str(section_4k)
            if in_4k != uhd:
                continue
            if str(e.get('tmdb_id') or '').isdigit():
                ids.add(int(e['tmdb_id']))
            names.add((remux4k._norm(e.get('title')), remux4k._year(e.get('year'))))
    return (ids, names) if names else None


# ------------------------------------------------------------------ the cycle

def running() -> bool:
    return _run['running']


def _empty(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {'checked': 0, 'candidates': 0, 'grabbed': 0, 'would_grab': 0, 'grabbed_movies': [], 'already_grabbed': 0,
            'skipped_in_plex': 0, 'skipped_in_plex_titles': [], 'rejected': 0, 'rejected_details': [],
            'trackers': [], 'releases': [], 'error': None, 'dry': False,
            'min_seeders': cfg['min_seeders'], 'max_age_hours': cfg['max_age_hours']}


def _decide(rec: Dict[str, Any], decision: str, detail: Optional[str] = None) -> None:
    rec['decision'] = decision
    rec['reason'] = detail or REASONS.get(decision, decision)


def _rec(it: Dict[str, Any], now: float) -> Dict[str, Any]:
    pub = remux4k._pub(it)
    return {'release': str(it.get('title') or ''), 'tracker': it.get('indexer'), 'seeders': int(it.get('seeders') or 0),
            'size': int(it.get('size') or 0) or None, 'age_hours': round((now - pub) / 3600, 1) if pub else None,
            'guid': str(it.get('guid') or ''), 'decision': None, 'reason': None}


def _cycle(cfg: Dict[str, Any], now: float, dry: bool, run_id: Optional[int]) -> Dict[str, Any]:  # noqa: C901
    from app import movie_dupes, movie_release_filters as rf
    res = _empty(cfg)
    rf_cfg = rf.active()
    res['dry'] = dry
    if not dry and not grabs_allowed():
        res['error'] = 'Grabs are off on this install'
        return res
    trackers = tracker_list()
    if not trackers:
        res['error'] = 'No movie trackers are on'
        return res
    items = remux4k.search_all(trackers, res, search)
    if not any(t['status'] == 'ok' for t in res['trackers']):
        paced = all(remux4k.paced_status(t) for t in res['trackers'])
        res['error'] = 'Tracker limits reached; the next scan tries again' if paced else "Trackers couldn't be searched"
        return res
    res['checked'] = len(items)
    tried = _tried()
    mine = grabbed_ids()
    st = state()
    cache = st.get('tmdb') if isinstance(st.get('tmdb'), dict) else {}
    recs: List[Dict[str, Any]] = []
    best: Dict[Tuple[int, bool], Tuple[Dict[str, Any], Dict[str, Any]]] = {}
    max_age_s = cfg['max_age_hours'] * 3600
    tmdb_down = False
    seen: Set[str] = set()
    already: Set[Tuple[int, bool]] = set()
    for it in sorted(items, key=lambda i: -int(i.get('seeders') or 0)):
        rec = _rec(it, now)
        key = rec['guid'] or rec['release']
        if not rec['release'] or key in seen:
            continue
        seen.add(key)
        if rec['seeders'] < cfg['min_seeders']:
            continue                                    # most of a page: counted in checked, not listed
        recs.append(rec)
        pub = remux4k._pub(it)
        if pub is None:
            _decide(rec, 'no_date')
            continue
        if now - pub > max_age_s:
            _decide(rec, 'age')
            continue
        if rec['guid'] and rec['guid'] in tried:
            _decide(rec, 'tried')
            continue
        ok_rel, why = matches(rec['release'], rec['size'], cfg, rf_cfg)
        if not ok_rel:
            _decide(rec, 'filtered', f'Not allowed by the filters: {why}')
            continue
        name, year = remux4k._parse(rec['release'])
        if tmdb_down:
            _decide(rec, 'tmdb_error')
            continue
        try:
            m = remux4k.cached_match(cache, name, year, remux4k.imdb_id(it.get('imdbId')), now)
        except remux4k.TmdbDown:
            tmdb_down = True
            _decide(rec, 'tmdb_error')
            continue
        if not m:
            _decide(rec, 'no_tmdb')
            continue
        uhd = resolution(rec['release']) == '2160p'
        rec.update({'tmdb_id': m['tmdb_id'], 'title': m['title'], 'year': m['year'], 'uhd': uhd})
        if (m['tmdb_id'], uhd) in mine:
            _decide(rec, 'already_grabbed')
            already.add((m['tmdb_id'], uhd))
            continue
        # One release per movie and kind (a 4K copy and a standard one are different wants): the most seeded, as on
        # prod; releases come here most seeded first, so the first one holds.
        if (m['tmdb_id'], uhd) in best:
            _decide(rec, 'same_movie')
            continue
        best[(m['tmdb_id'], uhd)] = (rec, it)
    cache = {k: v for k, v in cache.items()
             if isinstance(v, dict) and now - float(v.get('ts') or 0) < remux4k.TMDB_TTL_S}
    _put_state(tmdb=cache)
    res['candidates'] = len(best)
    # Movies this job grabbed on an earlier run, seen again (Dec 16, the owner: "Checked 250, candidates 0, grabbed 0"
    # right after a run grabbed two read as if it never had).
    res['already_grabbed'] = len(already)
    res['releases'] = recs[:RELEASES_SHOWN]
    if not best:
        return res
    section_4k = int(remux4k.settings().get('plex_4k_section_id') or 0)
    owned = plex_owned(section_4k) if any(not k[1] for k in best) else (set(), set())
    owned_4k = plex_owned(section_4k, uhd=True) if any(k[1] for k in best) else (set(), set())
    if owned is None or owned_4k is None:
        res['error'] = ('Choose the 4K Plex library (Automation > 4K Remux) to grab 2160p'
                        if owned_4k is None and not section_4k else "Couldn't read Plex")
        for rec, _ in best.values():
            _decide(rec, 'refused', res['error'])
        return res
    todo = []
    done: List[str] = []
    for rec, it in sorted(best.values(), key=lambda b: -b[0]['seeders']):
        if remux4k.owned_in(owned_4k if rec['uhd'] else owned, rec):
            _decide(rec, 'in_plex')
            res['skipped_in_plex'] += 1
            res['skipped_in_plex_titles'].append(f"{rec['title']} ({rec['year']})" if rec.get('year') else rec['title'])
        else:
            todo.append((rec, it))
    stop: Optional[str] = None
    for rec, it in todo:
        label = f"{rec['title']} ({rec['year']})" if rec.get('year') else rec['title']
        if dry:
            _decide(rec, 'would_grab')
            res['would_grab'] += 1
            continue
        if stop:
            _decide(rec, 'stopped', f'Not tried: {stop}')
            continue
        try:
            g = grab(it, rec['tmdb_id'], {'title': rec['title'], 'year': rec['year']}, time.time(), uhd=rec['uhd'])
        except Exception:                               # noqa: BLE001
            logger.exception('Latest auto-grab: grab failed for %s', label)
            g = {'ok': False, 'error': 'Grab failed', 'client': True}
        if g.get('ok'):
            h = str(g.get('hash') or '').lower()
            _record_grab(h, rec, run_id, time.time())
            note_origin(h, it, rec)
            _decide(rec, 'grabbed')
            res['grabbed'] += 1
            res['grabbed_movies'].append(label)
            done.append(rec['guid'])
            logger.info('Latest auto-grab: grabbed %s (%s, %s seeders, %s)', label, rec['release'], rec['seeders'],
                        rec['tracker'])
            continue
        err = str(g.get('error') or 'Grab refused')
        if g.get('client') or err == movie_dupes.NO_QBIT:
            stop = "qBittorrent can't be reached"
            _decide(rec, 'stopped', f'Not tried: {stop}')
            continue
        if g.get('blocked') and not g.get('duplicate'):
            stop = 'grabs are off'
            _decide(rec, 'stopped', f'Not tried: {stop}')
            continue
        if g.get('link'):
            _decide(rec, 'link', f"Couldn't fetch the release: {err}")
            res['rejected'] += 1
            res['rejected_details'].append({'title': label, 'reason': err})
            continue
        _decide(rec, 'duplicate' if g.get('duplicate') or g.get('existing') else 'rejected', err)
        res['rejected'] += 1
        res['rejected_details'].append({'title': label, 'reason': err})
        if rec['guid']:
            done.append(rec['guid'])
    if stop:
        res['error'] = f'Grabs stopped: {stop}'
    if not dry:
        _mark_tried([g for g in done if g], now)
    return res


def run(kind: str = 'scheduled', now: Optional[float] = None) -> Dict[str, Any]:
    """One cycle. kind 'scheduled' (only while on), 'manual' (Run now: runs even when off) or 'preview' (no grabs,
    nothing recorded or marked tried)."""
    with _lock:
        if _run['running']:
            if kind == 'preview':                       # the route marked it running before this thread started
                _preview.update(running=False)
            return {'error': 'Already running'}
        _run.update(running=True, kind=kind)
    now = time.time() if now is None else now
    dry = kind == 'preview'
    cfg, run_id = dict(DEFAULTS), None
    if dry:
        _preview.update(running=True)
    try:                                                # everything that can fail is in here: _run is always released
        cfg = settings()
        run_id = None if dry else _start_run(kind, now)
        result = _cycle(cfg, now, dry, run_id)
    except Exception:                                   # noqa: BLE001
        logger.exception('Latest auto-grab: run failed')
        result = {**_empty(cfg), 'dry': dry, 'error': 'Run failed'}
    finally:
        with _lock:
            _run.update(running=False, kind=None)
    if dry:
        _preview.update(running=False, result=result, at=now)
        return result
    if run_id is not None:
        _finish_run(run_id, result, time.time())
    st = state()
    upd: Dict[str, Any] = {'last_run': now, 'last_kind': kind, 'last_result': _slim(result),
                           'cycle_count': int(st.get('cycle_count') or 0) + 1}
    if kind == 'scheduled':
        upd['last_auto_at'] = now
    _put_state(**upd)
    logger.info('Latest auto-grab: %s run: checked %s, candidates %s, grabbed %s, in Plex %s, rejected %s%s', kind,
                result['checked'], result['candidates'], result['grabbed'], result['skipped_in_plex'],
                result['rejected'], f", error: {result['error']}" if result.get('error') else '')
    return result


def preview_state() -> Dict[str, Any]:
    return {'running': bool(_preview['running']), 'at': _preview['at'], 'result': _preview['result']}


# ------------------------------------------------------------------ schedule

def next_run(cfg: Optional[Dict[str, Any]] = None, st: Optional[Dict[str, Any]] = None) -> Optional[float]:
    cfg = cfg or settings()
    if not cfg['enabled']:
        return None
    st = state() if st is None else st
    first = _boot['at'] + FIRST_RUN_S
    last = st.get('last_auto_at')
    if not last or float(last) < _boot['at']:
        return first
    return float(last) + cfg['scan_interval_minutes'] * 60


def due(now: float) -> bool:
    n = next_run()
    return n is not None and now >= n and not running()


def status() -> Dict[str, Any]:
    cfg, st = settings(), state()
    return {'running': running() and _run['kind'] != 'preview', 'enabled': bool(cfg['enabled']),
            'next_run': next_run(cfg, st), 'last_run': st.get('last_run'), 'last_kind': st.get('last_kind'),
            'last_result': st.get('last_result'), 'grabbed_total': len(grabbed_ids())}


_started = {'on': False}
_sleep: Dict[str, Callable[[float], None]] = {'fn': time.sleep}


def _loop() -> None:
    _sleep['fn'](max(0.0, _boot['at'] + FIRST_RUN_S - time.time()))
    while True:
        try:
            if due(time.time()):
                run('scheduled')
        except Exception:                               # noqa: BLE001
            logger.exception('Latest auto-grab: schedule tick failed')
        _sleep['fn'](CHECK_S)


def start() -> bool:
    if _started['on']:
        return False
    _started['on'] = True
    _boot['at'] = time.time()
    try:
        interrupted()
    except Exception:                                   # noqa: BLE001
        logger.warning('Latest auto-grab: closing interrupted runs failed', exc_info=True)
    threading.Thread(target=_loop, daemon=True, name='latest-auto-grab').start()
    logger.info('Latest auto-grab scheduler started (first scan in %s s)', FIRST_RUN_S)
    return True
