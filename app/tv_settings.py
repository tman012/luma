"""TV settings for luma-test (minimal) builds: tv_settings.json in the data
dir (0600), separate from file_management.json (whose path map and transfer
mode TV shares).

    {"version": 1,
     "libraries": ["p_..."], "rules": [], "fallback_path_id": null,
     "naming": {"rename_episodes": true, "standard": "{Series Title} - S{season:00}E{episode:00} - ...", ...},
     "upgrades": {"mode": "keep_both" | "replace_verified"},
     "automation": {"enabled": false, ...},
     "rescan_interval_h": 6}

* Libraries: TV has no folders of its own. Folders are added in Settings >
  Library paths; TV keeps the ids of the ones selected as TV libraries
  (app/library_selection). A Library path removed later leaves the selection;
  its shows stay in tv.db, hidden until it is selected again or a scan finds
  them in another selected library. Earlier builds' own TV paths ("paths")
  are moved over once by migrate().
* Naming (v185, app/tv_naming): Sonarr-style formats seeded from Taylor's Sonarr; a scan accepts any
  existing name; only files Luma imports (and new series folders) are named by them.
* Upgrades: keep_both (the old file stays and is listed as superseded) until
  the owner picks replace_verified (the old file goes only after the new one
  is in place and verified).
* Automation is off. The tracker caps live in app/tv_budget (code, not here).

GET /api/settings/tv             the settings ("paths": the selected TV libraries)
PUT /api/settings/tv             {"naming": {...}, "upgrades": {...}, "automation": {...}} (any subset)
GET /api/settings/tv/libraries   every Library path, with "selected"
PUT /api/settings/tv/libraries   {"selected": [Library path ids]} (signed-in owner)

Owner only, luma-test builds only.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import string
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from flask import Blueprint, jsonify, request

from app import file_management as _fm
from app import library_selection
from app import paths as _paths

logger = logging.getLogger(__name__)

bp = Blueprint('tv_settings', __name__)
_cfg: Dict[str, Any] = {}
_lock = threading.RLock()

STORE_NAME = 'tv_settings.json'
MAX_PATHS = 20
_TV_ID_RE = re.compile(r'^t_[0-9a-f]{8}$')      # an earlier build's own TV paths (migrate)
_LIB_ID_RE = re.compile(r'^p_[0-9a-f]{8}$')     # Library path ids (file_management)
UPGRADE_MODES = ('keep_both', 'replace_verified')
# v185: naming is Sonarr-style (app/tv_naming), seeded from Taylor's Sonarr NamingConfig
# import_enabled: the TV download watch on prod (off by default; on test it follows the instance's
# tv_import job, see tv_downloads.watch_enabled).
# v256 (PM, Sonarr-style searching): air_searches: an aired episode is searched at air, +1 h and +3 h;
# sweep_enabled: a missing one is then searched 1, 2 and 4 days after that window, then weekly, until it is
# grabbed (tv_search._next_retry); on_add: a show added from Search is searched on the next pass
# ('search_now') or left to the sweep ('wait_for_sweep')
AUTOMATION_FLAGS = ('enabled', 'feed_enabled', 'backlog_enabled', 'upgrades_enabled', 'import_enabled',
                    'air_searches', 'sweep_enabled')
ON_ADD_OPTIONS = ('search_now', 'wait_for_sweep')
DEFAULT_AUTOMATION = {'enabled': False, 'feed_enabled': False, 'backlog_enabled': False,
                      'upgrades_enabled': False, 'import_enabled': False, 'first_search_delay_h': 4,
                      'air_searches': True, 'sweep_enabled': True, 'on_add': 'search_now'}
INVALID = 'Invalid'
#: v259: automation keys d3b47ec removed (no daily caps). A save that still carries one ignores it (no 400), and
#: tv_settings.json drops them on the next save or load
REMOVED_AUTOMATION = ('daily_search_cap', 'daily_backlog_grab_cap')
# v185.2a (Taylor): release groups preferred at the same quality, in the owner's order; empty by default
# (nothing seeded): an empty list leaves the ranking unchanged
DEFAULT_GROUPS: tuple = ()
MAX_GROUPS = 20
_GROUP_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._ -]{0,39}$')


def groups(v: Any) -> Optional[List[str]]:
    """The list, cleaned (trimmed, deduped case-insensitively); None when invalid."""
    if not isinstance(v, list) or len(v) > MAX_GROUPS:
        return None
    out: List[str] = []
    for g in v:
        if not isinstance(g, str) or not _GROUP_RE.match(g.strip()):
            return None
        if g.strip().casefold() not in {x.casefold() for x in out}:
            out.append(g.strip())
    return out
_CTRL_RE = re.compile(r'[\x00-\x1f\x7f/\\]')


def empty() -> Dict[str, Any]:
    return {'version': 1, 'paths': [], 'libraries': [], 'rules': [], 'fallback_path_id': None,
            'naming': dict(_naming().DEFAULTS), 'upgrades': {'mode': 'keep_both'},
            'automation': dict(DEFAULT_AUTOMATION), 'rescan_interval_h': 6,
            'preferred_groups': list(DEFAULT_GROUPS)}


def store_path() -> Path:
    return Path(_cfg.get('store_path') or _paths.data_path(STORE_NAME))


def _normalize(raw: Any) -> Dict[str, Any]:
    d = empty()
    if not isinstance(raw, dict):
        return d
    if isinstance(raw.get('rules'), list):
        d['rules'] = [x for x in raw['rules'] if isinstance(x, dict)]
    if isinstance(raw.get('paths'), list):
        d['paths'] = [{'id': x['id'], 'name': x['name'], 'path': x['path']} for x in raw['paths']
                      if isinstance(x, dict) and isinstance(x.get('id'), str) and _TV_ID_RE.match(x['id'])
                      and isinstance(x.get('name'), str) and isinstance(x.get('path'), str)
                      and x['path'].startswith('/')][:MAX_PATHS]
    if isinstance(raw.get('libraries'), list):
        seen: List[str] = []
        for x in raw['libraries']:
            if isinstance(x, str) and _LIB_ID_RE.match(x) and x not in seen:
                seen.append(x)
        d['libraries'] = seen[:library_selection.MAX_SELECTED]
    if isinstance(raw.get('fallback_path_id'), str):
        d['fallback_path_id'] = raw['fallback_path_id']
    d['naming'] = _naming().normalize(raw.get('naming'))
    up = raw.get('upgrades') if isinstance(raw.get('upgrades'), dict) else {}
    if up.get('mode') in UPGRADE_MODES:
        d['upgrades']['mode'] = up['mode']
    auto = raw.get('automation') if isinstance(raw.get('automation'), dict) else {}
    for k in AUTOMATION_FLAGS:
        if isinstance(auto.get(k), bool):
            d['automation'][k] = auto[k]
    if auto.get('on_add') in ON_ADD_OPTIONS:
        d['automation']['on_add'] = auto['on_add']
    delay = auto.get('first_search_delay_h')
    if isinstance(delay, int) and not isinstance(delay, bool) and 0 <= delay <= 72:
        d['automation']['first_search_delay_h'] = delay
    if 'preferred_groups' in raw:
        g = groups(raw.get('preferred_groups'))
        if g is not None:
            d['preferred_groups'] = g
    r = raw.get('rescan_interval_h')
    if isinstance(r, int) and not isinstance(r, bool) and 1 <= r <= 168:
        d['rescan_interval_h'] = r
    # Library paths a migration interrupted mid-way added (only while it runs)
    added = raw.get('migration_added')
    if isinstance(added, list) and d['paths']:
        ids = [x for x in added if isinstance(x, str) and _LIB_ID_RE.match(x)]
        if ids:
            d['migration_added'] = ids[:MAX_PATHS]
    return d


def load() -> Dict[str, Any]:
    p = store_path()
    with _lock:
        try:
            raw = json.loads(p.read_text())
        except FileNotFoundError:
            return empty()
        except (OSError, ValueError) as e:
            logger.error('TV settings unreadable (%s); starting from defaults', type(e).__name__)
            _paths.quarantine(p, 'unreadable', logger)
            return empty()
        _drop_removed(p, raw)
        return _normalize(raw)


def _drop_removed(p: Path, raw: Any) -> None:
    """v259: rewrite the file without REMOVED_AUTOMATION when it still has any (only those keys go)."""
    auto = raw.get('automation') if isinstance(raw, dict) else None
    if not isinstance(auto, dict) or not any(k in auto for k in REMOVED_AUTOMATION):
        return
    clean = {**raw, 'automation': {k: v for k, v in auto.items() if k not in REMOVED_AUTOMATION}}
    try:
        _paths.atomic_write_json(p, clean, mode=0o600)
        logger.info('TV settings: dropped the removed keys %s', ', '.join(k for k in REMOVED_AUTOMATION if k in auto))
    except OSError as e:
        logger.warning('TV settings: could not drop the removed keys (%s)', type(e).__name__)


def save(data: Dict[str, Any]) -> None:
    with _lock:
        _paths.atomic_write_json(store_path(), _normalize(data), mode=0o600)


def apply_put(data: Dict[str, Any], body: Any) -> Dict[str, str]:
    """Apply a PUT body to *data* in place; {field: error} when anything is
    wrong (then nothing should be saved)."""
    errors: Dict[str, str] = {}
    if not isinstance(body, dict):
        return {'_': INVALID}
    if 'naming' in body:
        new, errs = _naming().apply(data['naming'], body['naming'])
        errors.update(errs)
        if not errs:
            data['naming'] = new
    if 'upgrades' in body:
        u = body['upgrades']
        if not isinstance(u, dict) or set(u) != {'mode'} or u['mode'] not in UPGRADE_MODES:
            errors['upgrades.mode'] = INVALID
        else:
            data['upgrades']['mode'] = u['mode']
    if isinstance(body.get('automation'), dict) and any(k in body['automation'] for k in REMOVED_AUTOMATION):
        # v259: an older page still sending a removed cap: ignored, never a 400
        body = {**body, 'automation': {k: v for k, v in body['automation'].items() if k not in REMOVED_AUTOMATION}}
    if 'automation' in body:
        a = body['automation']
        allowed = set(AUTOMATION_FLAGS) | {'first_search_delay_h', 'on_add'}
        if not isinstance(a, dict) or not set(a) <= allowed:
            errors['automation'] = INVALID
        else:
            for k, v in a.items():
                if k == 'first_search_delay_h':
                    if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 72:
                        errors[f'automation.{k}'] = INVALID
                        continue
                elif k == 'on_add':
                    if not isinstance(v, str) or v not in ON_ADD_OPTIONS:
                        errors[f'automation.{k}'] = INVALID
                        continue
                elif not isinstance(v, bool):
                    errors[f'automation.{k}'] = INVALID
                    continue
                data['automation'][k] = v
    if 'preferred_groups' in body:
        g = groups(body['preferred_groups'])
        if g is None:
            errors['preferred_groups'] = INVALID
        else:
            data['preferred_groups'] = g
    unknown = set(body) - {'naming', 'upgrades', 'automation', 'preferred_groups'}
    if unknown:
        errors['_'] = INVALID
    return errors


def series_folder(title: Any, year: Any, data: Optional[Dict[str, Any]] = None, tmdb_id: Any = None) -> str:
    """Folder name for a new series from the Series folder format (v185: Sonarr's '{Series Title}').
    Safe as one path part."""
    n = _naming()
    y = str(year) if isinstance(year, (str, int)) and not isinstance(year, bool) and re.fullmatch(r'\d{4}', str(year)) else None
    return n.series_folder({'title': title if isinstance(title, str) else '', 'year': y}, (data or load())['naming'])


def _naming():
    from app import tv_naming
    return tv_naming


def tv_path_status(p: Dict[str, Any]) -> str:
    """The Library path status, or 'unavailable' (v170, PM) when the last TV scan skipped it as empty
    (no show folders, or system folders only)."""
    from app import file_management as fm
    st = fm.path_status(p)
    if st != 'missing':
        from app import tv_scan
        if tv_scan.skipped(p['id']):
            return 'unavailable'
    return st


def view(data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The settings, with the selected TV libraries as 'paths' ({id, name, path, status})."""
    d = data if data is not None else load()
    out = {k: copy.deepcopy(d[k]) for k in ('naming', 'upgrades', 'automation', 'rescan_interval_h', 'preferred_groups')}
    out['paths'] = [{**p, 'status': tv_path_status(p)} for p in libraries(migrate_first=True)]
    return out


# --------------------------------------------------------------------------- TV libraries

def _drop_library(pid: str) -> None:
    """A Library path was removed: drop it from the selection. Its shows stay
    in tv.db, hidden while no selected library holds them; a scan that finds
    one of them in a selected library moves it there (tv_scan._resolve_duplicate)."""
    with _lock:
        data = load()
        if pid in data['libraries']:
            data['libraries'] = [i for i in data['libraries'] if i != pid]
            save(data)
            logger.info('TV library dropped: its Library path was removed')


def selected_ids(migrate_first: bool = True) -> List[str]:
    """The selected Library path ids. Settings reads first move an earlier
    build's TV paths over (migrate); the scan never writes, so it passes
    migrate_first=False (main migrates at start)."""
    data = load()
    if data['paths'] and migrate_first:
        migrate()
        data = load()
    return list(data['libraries'])


def libraries(migrate_first: bool = False) -> List[Dict[str, Any]]:
    """The TV libraries: the selected Library paths that still exist ({id, name, path})."""
    return library_selection.resolve(selected_ids(migrate_first), _fm.load()['paths'])


def _same_folder(a: str, b: str) -> bool:
    import os
    return os.path.realpath(os.path.normpath(a)) == os.path.realpath(os.path.normpath(b))


def _free_name(name: str, taken: List[str]) -> str:
    from app import file_management as fm
    used = {t.casefold() for t in taken}
    base = (name or 'TV').strip()[:fm.NAME_MAX] or 'TV'
    for n in [base] + [f'{base[:fm.NAME_MAX - 5]} (TV)'] + [f'{base[:fm.NAME_MAX - 8]} (TV {i})' for i in range(2, 100)]:
        if n.casefold() not in used:
            return n
    return fm._new_id('TV', used)


def _move_rows(old: str, new: str) -> None:
    """Point tv.db rows from an earlier TV path id at its Library path id.
    Rows a second copy of the same folder already holds are dropped (that
    folder is scanned once from now on)."""
    from app import tv_store
    with tv_store.write() as conn:
        for table in ('series', 'unmatched', 'episode_files'):
            conn.execute(f'UPDATE OR IGNORE {table} SET path_id = ? WHERE path_id = ?', (new, old))
            conn.execute(f'DELETE FROM {table} WHERE path_id = ?', (old,))


def migrate() -> Dict[str, str]:
    """Turn an earlier build's own TV paths into Library path selections.
    A TV path whose folder is already a Library path (same folder after
    normalizing) selects it; any other is added to Library paths (name kept,
    "(TV)" added if the name is taken) and selected. tv.db rows follow to the
    Library path's id. Running it again changes nothing. {old id: new id}."""
    from app import file_management as fm
    with _lock, fm.lock():
        data = load()
        if not data['paths']:
            return {}
        lib = fm.load()
        ours = set(data.get('migration_added') or [])          # a rerun after a crash
        movies_before = [p for p in fm.movies_only(lib)['paths'] if p['id'] not in ours]
        # Before adding any path, pin the fallback to the previous effective one
        # (an implicit single-path fallback would otherwise vanish or move).
        pinned = False
        adds = [r for r in data['paths'] if not any(_same_folder(p['path'], r['path']) for p in lib['paths'])]
        # A legacy TV folder that is the only Movies path stays with Movies: it
        # isn't selected for TV (Movies would silently stop); the owner decides (F4).
        movies_only_path = movies_before[0]['id'] if len(movies_before) == 1 else None
        if adds and lib['fallback_path_id'] is None and movies_only_path:
            lib['fallback_path_id'] = movies_only_path
            pinned = True
        added, mapping = 0, {}
        for rec in data['paths']:
            hit = next((p for p in lib['paths'] if _same_folder(p['path'], rec['path'])), None)
            if hit is None:
                # Library paths' checks, without the write probe; never blocks.
                _p, err = fm.check_library_path(rec['path'], lib['paths'], probe=False)
                logger.info('TV path %r added to Library paths (%s)', rec['name'], err or 'checks passed')
                hit = {'id': fm._new_id('p', {p['id'] for p in lib['paths']}),
                       'name': _free_name(rec['name'], [p['name'] for p in lib['paths']]), 'path': rec['path']}
                lib['paths'].append(hit)
                added += 1
            mapping[rec['id']] = hit['id']
        if added or pinned:
            if added:                     # remembered first: a rerun never takes them for Movies' own
                save({**data, 'migration_added': sorted(ours | {mapping[r['id']] for r in adds})})
            fm.save(lib)                  # then: a rerun after a crash matches these
        for old, new in mapping.items():
            if old != new:
                _move_rows(old, new)
        chosen = set(data['libraries']) | (set(mapping.values()) - {movies_only_path})
        data['libraries'] = [p['id'] for p in lib['paths'] if p['id'] in chosen]
        data['rules'] = [dict(r, path_id=mapping.get(r.get('path_id'), r.get('path_id'))) for r in data['rules']]
        if data['fallback_path_id'] in mapping:
            data['fallback_path_id'] = mapping[data['fallback_path_id']]
        data['paths'] = []
        data.pop('migration_added', None)
        save(data)
    logger.info('TV paths moved to Library paths: %d selected, %d added', len(set(mapping.values())), added)
    return mapping


def migrate_on_start() -> None:
    try:
        migrate()
    except Exception as e:            # the next read tries again
        logger.warning('TV paths not moved to Library paths yet: %s', type(e).__name__)


# --------------------------------------------------------------------------- routes

def init(*, owner_or_error: Callable, signed_in_owner: Optional[Callable] = None,
         store_path: Optional[str] = None) -> None:
    _cfg.update(owner_or_error=owner_or_error)
    if signed_in_owner is not None:
        _cfg['signed_in_owner'] = signed_in_owner
    if store_path:
        _cfg['store_path'] = store_path


def _no_store(resp, status=200):
    resp.status_code = status
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def _owner_or_service():
    """v378 (Taylor 2026-12-10): None for the signed-in owner, or in minimal mode for Luma's service key (SmartHome's
    Movies page: add a show to Luma's TV, see whether it is there, grab a season from its Sources). Everything else on
    Settings > TV stays owner-only; with minimal off the key gets the usual 404 from _guard."""
    from app import minimal, start_flow
    if minimal.enabled() and start_flow.service_key_request():
        return None
    return _guard() or _signed_in_owner()


def _guard():
    from app import minimal
    if not minimal.enabled():
        return jsonify({'error': 'Not found'}), 404
    _user, err = _cfg['owner_or_error']()
    return err


_fm.on_path_removed(lambda pid: _drop_library(pid))


def _forget_mount(pid: str) -> None:
    from app import tv_scan
    tv_scan.forget_mount(pid)


_fm.on_path_removed(_forget_mount)          # v170: a removed or repointed path drops its mount record
_fm.on_path_repointed(_forget_mount)


def _repointed(pid: str) -> None:
    from app import tv_scan
    n = tv_scan.detach_path(pid)
    if n:
        logger.info('Library path %s repointed: %d TV shows hidden until a scan finds them (history kept)', pid, n)


_fm.on_path_repointed(_repointed)


def _resaved(pid: str) -> None:
    from app import tv_scan
    tv_scan.rebaseline(pid)


_fm.on_path_resaved(_resaved)                # v175 (PM): same folder saved again: new baseline at the next scan
library_selection.claim('tv', lambda: selected_ids(migrate_first=False))   # never Movie destinations


@bp.route('/api/settings/tv', methods=['GET'])
def tv_settings_get():
    err = _guard()
    if err:
        return err
    return _no_store(jsonify(view()))


def _signed_in_owner():
    """None, or the 404 (full builds), 401 (sign_in) or 403 for a change by
    anyone but the signed-in owner."""
    from app import minimal
    if not minimal.enabled():
        return jsonify({'error': 'Not found'}), 404
    fn = _cfg.get('signed_in_owner')
    if fn is None:
        from app import start_flow
        fn = start_flow.require_signed_in_owner
    return fn()[1]


def _set_libraries(ids: List[str]) -> None:
    data = load()
    data['libraries'] = ids
    save(data)


def _libraries_changed(before: List[str], after: List[str]) -> None:
    logger.info('TV libraries: %d selected', len(after))


library_selection.register(bp, '/api/settings/tv/libraries', endpoint='tv_libraries',
                           get_ids=selected_ids, set_ids=_set_libraries, read_guard=_guard,
                           write_guard=_signed_in_owner, section_lock=_lock, on_change=_libraries_changed,
                           status_of=lambda p: tv_path_status(p))


@bp.route('/api/settings/tv', methods=['PUT'])
def tv_settings_put():
    err = _guard()
    if err:
        return err
    with _lock:
        data = load()
        errors = apply_put(data, request.get_json(silent=True))
        if errors:
            return _no_store(jsonify({'errors': errors}), 400)
        save(data)
    return _no_store(jsonify(view(data)))


@bp.route('/api/settings/tv/naming/preview', methods=['POST'])
def tv_naming_preview():
    """v185: the live example under each naming field, for the formats being typed (nothing is
    saved): {examples: {field: name}, errors: {naming.field: text}}. The owner's."""
    err = _guard() or _signed_in_owner()
    if err:
        return err
    body = request.get_json(silent=True)
    n = _naming()
    cur = load()['naming']
    raw = body.get('naming') if isinstance(body, dict) else None
    if not isinstance(raw, dict) or set(raw) - set(n.DEFAULTS):
        return _no_store(jsonify({'error': INVALID})), 400
    _, errors = n.apply(cur, raw)
    cfg = {**cur, **{k: v for k, v in raw.items() if f'naming.{k}' not in errors}}
    ex = n.preview(cfg)
    for k in errors:
        f = k.split('.', 1)[1]
        if f in ex:
            ex[f] = ''
        if f == 'standard':
            ex['multi_episode_style'] = ''
    return _no_store(jsonify({'examples': ex, 'errors': errors}))
