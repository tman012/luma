"""US digital (TMDb type-4) release dates and posters for watchlist movies.

Fetches GET /3/movie/{id} with its release_dates, picks iso_3166_1 == "US" and
type == 4 (Digital), earliest date if multiple. Persists under
data/digital_release_cache.json keyed by tmdb_id. Refreshes entries older
than CACHE_TTL_SEC (daily). Used by Home's Watchlist row and the voice watchlist.
TV is out of scope — do not call for series.

Stickiness: when TMDb has no US type-4 date (or the fetch fails) a previously
known date is never replaced by None. TMDb pulled Resident Evil's US digital
row after we had seen Nov 3 and the next refresh blanked it.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")
TMDB_BASE = "https://api.themoviedb.org/3"
CACHE_TTL_SEC = 24 * 3600
ERROR_RETRY_SEC = 600   # a lookup that failed says nothing about the film: ask again soon
FETCH_WORKERS = 4
REQUEST_PAUSE = 0.05

_lock = threading.Lock()
_mem: Optional[Dict[str, Any]] = None


def _data_dir() -> Path:
    docker_data = Path("/app/data")
    if docker_data.is_dir():
        return docker_data
    db_path = os.environ.get("DATABASE_PATH", "")
    if db_path:
        return Path(db_path).parent
    return Path(__file__).resolve().parent.parent / "data"


def _cache_path() -> Path:
    return _data_dir() / "digital_release_cache.json"


def _api_key() -> str:
    key = (os.environ.get("TMDB_API_KEY") or "").strip()
    if key:
        return key
    try:
        from app.settings_manager import SettingsManager
        return (SettingsManager().get("apis.tmdb.api_key") or "").strip()
    except Exception:
        return ""


def _empty_cache() -> Dict[str, Any]:
    return {"entries": {}, "updated_at": 0}


def _load_cache() -> Dict[str, Any]:
    global _mem
    with _lock:
        if _mem is not None:
            return _mem
    path = _cache_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                with _lock:
                    _mem = data
                return data
    except Exception as e:
        logger.warning("digital_release_cache: bad cache, starting fresh: %s", e)
    empty = _empty_cache()
    with _lock:
        _mem = empty
    return empty


def _save_cache(data: Dict[str, Any]) -> None:
    global _mem
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = time.time()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp.replace(path)
    with _lock:
        _mem = data


def _tmdb_movie(tmdb_id: int, api_key: str) -> Optional[Dict[str, Any]]:
    """TMDb's answer; None when it doesn't know the film. Raises when there was no usable answer."""
    def ask():
        return requests.get(f"{TMDB_BASE}/movie/{tmdb_id}", timeout=10,
                            params={"api_key": api_key, "append_to_response": "release_dates"})
    resp = ask()
    if resp.status_code == 429:
        time.sleep(min(int(resp.headers.get("Retry-After", "2")), 15))
        resp = ask()
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def _parse_us_digital(movie: Optional[Dict[str, Any]]) -> Optional[str]:
    """Return earliest US Digital (type 4) date as YYYY-MM-DD, or None."""
    if not movie:
        return None
    dates: List[str] = []
    for country in (movie.get("release_dates") or {}).get("results") or []:
        if country.get("iso_3166_1") != "US":
            continue
        for rel in country.get("release_dates") or []:
            if rel.get("type") != 4:
                continue
            raw = (rel.get("release_date") or "")[:10]
            if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
                dates.append(raw)
    if not dates:
        return None
    return min(dates)


_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')   # not locale-dependent


def format_digital_label(iso_date: Optional[str]) -> Optional[str]:
    """Compact label: 3-letter month + day, e.g. 'Jan 9' (v173: sentence case, was 'JAN 9').

    No year and no 'Digital release' prefix — shown centered above the title under the poster (not as an on-poster overlay).
    """
    if not iso_date or len(iso_date) < 10:
        return None
    try:
        dt = datetime.strptime(iso_date[:10], "%Y-%m-%d")
    except ValueError:
        return None
    return f"{_MONTHS[dt.month - 1]} {dt.day}"

def _fetch_one(tmdb_id: int, api_key: str) -> Tuple[Optional[str], Optional[str]]:
    movie = _tmdb_movie(tmdb_id, api_key)
    time.sleep(REQUEST_PAUSE)
    return _parse_us_digital(movie), (movie or {}).get("poster_path")


def get_entries(tmdb_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """Return {tmdb_id: {date: YYYY-MM-DD|None, poster: path|None}} for the given ids, using cache.

    Stale or missing entries are fetched from TMDb in a small thread pool.
    "No date" is stored for a day too, so we do not re-hit every open; a lookup
    that failed is tried again after ERROR_RETRY_SEC.
    """
    ids = [int(i) for i in tmdb_ids if i]
    if not ids:
        return {}

    cache = _load_cache()
    entries: Dict[str, Any] = cache.setdefault("entries", {})
    now = time.time()
    result: Dict[int, Dict[str, Any]] = {}
    to_fetch: List[int] = []

    for tid in ids:
        key = str(tid)
        ent = entries.get(key)
        if (
            isinstance(ent, dict)
            and (now - float(ent.get("fetched_at") or 0)) < CACHE_TTL_SEC
            and "date" in ent
            and "poster" in ent            # absent in files from before posters were kept
        ):
            result[tid] = ent
        else:
            to_fetch.append(tid)

    if to_fetch:
        api_key = _api_key()
        fetched: Dict[int, Tuple[Optional[str], Optional[str]]] = {}
        if not api_key:
            # Still fall through to the known-date keep below.
            logger.warning("digital_release_cache: no TMDB API key")
        else:
            with ThreadPoolExecutor(max_workers=min(FETCH_WORKERS, len(to_fetch))) as pool:
                futs = {pool.submit(_fetch_one, tid, api_key): tid for tid in to_fetch}
                for fut in as_completed(futs):
                    tid = futs[fut]
                    try:
                        fetched[tid] = fut.result()
                    except Exception as e:
                        logger.debug("digital_release_cache fetch %s: %s", tid, type(e).__name__)   # the text has the key

        for tid in to_fetch:
            prior = entries.get(str(tid))
            prior_date = prior.get("date") if isinstance(prior, dict) else None
            prior_poster = prior.get("poster") if isinstance(prior, dict) else None
            answered = tid in fetched
            tmdb_date, poster = fetched.get(tid, (None, prior_poster))
            if tmdb_date:
                date, source = tmdb_date, "tmdb"
            elif prior_date:
                # Never let a failed/empty fetch clobber a date we already knew.
                date = prior_date
                source = (prior.get("source") if isinstance(prior, dict) else None) or "sticky"
                logger.info(
                    "digital_release_cache: no date from TMDb for %s — "
                    "keeping known %s", tid, prior_date)
            else:
                date, source = None, None
            entry = {"date": date, "poster": poster, "fetched_at": now if answered else now - CACHE_TTL_SEC + ERROR_RETRY_SEC}
            if source:
                entry["source"] = source
            entries[str(tid)] = entry
            result[tid] = entry

        if to_fetch:
            try:
                _save_cache(cache)
            except Exception as e:
                logger.warning("digital_release_cache: save failed: %s", e)

    return result


def enrich_watchlist_items(items: List[Dict[str, Any]]) -> None:
    """Mutate watchlist movie dicts with digital_release_date + label and the poster.

    Adds:
      digital_release_date: ISO YYYY-MM-DD or None
      digital_release_label: human string or None
      poster_path: TMDb poster path or None
    """
    ids = [m.get("tmdb_id") for m in items if m.get("tmdb_id")]
    entries = get_entries(ids)
    for m in items:
        tid = m.get("tmdb_id")
        entry = (entries.get(int(tid)) if tid else None) or {}
        iso = entry.get("date")
        m["digital_release_date"] = iso
        m["digital_release_label"] = format_digital_label(iso)
        m["poster_path"] = entry.get("poster")
