"""
Canon Index — a durable "great films" ranking, built once and refreshed weekly.

Every existing discovery input in this app is recency- or heat-biased (Trakt
trending, Trakt anticipated, the Prowlarr latest feed). None of them will ever
surface Seven Samurai. This module is the missing counterweight: a stable,
opinionated list of films that are worth owning regardless of what dropped
this week.

Two sources, blended:

  1. A curated static seed (below) tagged by which canon lists a film appears
     on — AFI 100, Sight & Sound, Best Picture, Palme d'Or, National Film
     Registry, Criterion. Static beats scraping here: these lists barely move
     year to year, and a committed list can't break because a page redesigned.
  2. TMDb ratings/vote counts, pulled per film at build time, which separate
     "on one list" from "universally regarded".

Scoring deliberately rewards age. The user's read is that most new films are
not worth premium disk, so a pre-1980 title gets a bonus that a 2019 title
doesn't — otherwise TMDb's popularity skew drags the whole ranking modern.

Storage is its own SQLite file (data/canon.db). Nothing here writes to
upgrade_library.db or any automation's state; ownership is read from
upgrade_library.db READ-ONLY.
"""

import logging
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict

import requests

logger = logging.getLogger(__name__)

TMDB_BASE = 'https://api.themoviedb.org/3'

# Weight per canon list, tuned for "great films you'd actually put on" rather
# than "films critics rank highest". Those are different lists: the Sight &
# Sound poll's #1 is Jeanne Dielman, a 3.5-hour structuralist film nobody
# picks for movie night. So the critic-poll lists (sight_sound, palme,
# criterion) are treated as weak corroborating signals, while the
# audience-facing lists (imdb_top, afi100) carry the weight.
LIST_WEIGHTS = {
    'imdb_top': 26,       # audience canon — closest proxy for "watchable great"
    'afi100': 24,         # mainstream American canon
    'letterboxd': 20,     # modern cinephile-audience canon
    'best_picture': 16,
    'afi_genre': 14,      # AFI's Westerns/Sci-Fi/Gangster/etc. top tens
    'nfr': 10,
    'sight_sound': 10,    # critic polls skew hard to arthouse — kept weak
    'oscar_director': 10,
    'bp_nominee': 8,      # nominee is a much weaker signal than winner
    'tspdt': 8,           # aggregated critical canon; arthouse-leaning
    'palme': 6,
    'criterion': 5,
}

# Accessibility gate. TMDb vote count is the best available proxy for "people
# actually watch this". A film under this floor is a cinephile deep cut, not a
# Friday pick, and gets pushed down hard.
LOW_VOTE_FLOOR = 3000
LOW_VOTE_PENALTY = 40

# TMDb's ISO-639-1 code for English. The canon is full of foreign-language
# greats, and consumers that grab into an English-only Radarr profile have to
# be able to filter on this.
ENGLISH_LANG = 'en'

# Quality tiers, mirroring upgrade_finder's ladder so the two agree.
TIER_720P = 1
TIER_1080P = 2
TIER_1080P_REMUX = 3
TIER_2160P = 4
TIER_2160P_REMUX = 5


# ── Curated seed ──────────────────────────────────────────────────────────
# Lives in canon_seed.py — pure data, and long enough that keeping it here
# would bury the scoring logic.
from app.canon_seed import CANON_SEED  # noqa: E402


# ── Paths ─────────────────────────────────────────────────────────────────

def _data_dir() -> Path:
    docker_data = Path('/app/data')
    if docker_data.is_dir():
        return docker_data
    db_path = os.environ.get('DATABASE_PATH', '')
    if db_path:
        return Path(db_path).parent
    return Path(__file__).resolve().parent.parent / 'data'


def _db_path() -> Path:
    return _data_dir() / 'canon.db'


def _upgrade_db_path() -> Path:
    """upgrade_finder's DB. Opened READ-ONLY — this module never writes it."""
    return _data_dir() / 'upgrade_library.db'


# ── Schema ────────────────────────────────────────────────────────────────

def _init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_db_path()))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS canon_films (
            tmdb_id       INTEGER PRIMARY KEY,
            title         TEXT NOT NULL,
            year          INTEGER,
            lists         TEXT,
            tmdb_rating   REAL,
            tmdb_votes    INTEGER,
            runtime       INTEGER,
            poster_path   TEXT,
            canon_score   REAL,
            original_language TEXT,
            resolved_at   TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS unresolved (
            title TEXT, year INTEGER, reason TEXT
        )
    """)
    # Added after the first builds shipped. An install created before this has
    # the column missing rather than NULL, and every read below would raise.
    cols = {r['name'] for r in conn.execute('PRAGMA table_info(canon_films)')}
    if 'original_language' not in cols:
        conn.execute('ALTER TABLE canon_films ADD COLUMN original_language TEXT')
        logger.info('canon.db: added original_language column')
    conn.commit()
    return conn


# ── Scoring ───────────────────────────────────────────────────────────────

RATING_WEIGHT = 4.0
VOTE_WEIGHT = 7.0
AGE_BONUS_PRE_1970 = 5.0
AGE_BONUS_PRE_1990 = 3.0


# ── Build ─────────────────────────────────────────────────────────────────

def _norm_title(t: str) -> str:
    """Lowercase, strip punctuation and leading articles for comparison."""
    t = (t or '').lower().strip()
    t = re.sub(r'[^a-z0-9 ]+', '', t)
    t = re.sub(r'^(the|a|an) ', '', t)
    return re.sub(r'\s+', ' ', t).strip()


# Making-of docs and companion pieces share a year and most of a title with the
# film they're about, and TMDb happily returns them. Never a canon entry.
_COMPANION_SUBSTRINGS = ('making of', 'behind the scenes', 'documentary about')
# Prefix-only: "Around Jeanne Dielman" is a companion piece, but
# "The Shop Around the Corner" is not — substring matching conflates them.
_COMPANION_PREFIXES = ('around ', 'notes on ', 'a look at ', 'revisiting ')


# ── Read API ──────────────────────────────────────────────────────────────

def _owned_tiers() -> Dict[int, Dict[str, Any]]:
    """tmdb_id → best owned tier, read READ-ONLY from upgrade_finder's DB.

    Returns {} if that DB isn't present or hasn't been synced yet, in which
    case every canon film reads as unowned — the caller decides what to do
    with that (movie_night refuses to run rather than mass-grabbing).
    """
    p = _upgrade_db_path()
    if not p.exists():
        return {}
    out: Dict[int, Dict[str, Any]] = {}
    try:
        conn = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT tmdb_id,
                   MAX(current_tier) AS best_tier,
                   COUNT(*)          AS copies
            FROM library_movies
            GROUP BY tmdb_id
        """).fetchall()
        for r in rows:
            try:
                out[int(r['tmdb_id'])] = {
                    'tier': int(r['best_tier'] or 0),
                    'copies': int(r['copies'] or 0),
                }
            except (TypeError, ValueError):
                continue
        conn.close()
    except Exception as e:
        logger.warning(f'Could not read ownership from upgrade_library.db: {e}')
    return out


def owned_tmdb_ids() -> set:
    """Every tmdb_id in the Plex movie library, per upgrade_finder's DB.

    Despite living in canon_index this is the *whole* library, not the canon
    subset — it is simply where the READ-ONLY reader for that DB lives. Other
    automations use it to answer "do I already have this film".

    An empty set means the DB is missing or unsynced, not that the library is
    empty. Callers that decide what to download from this must tell those apart
    or they will try to grab everything.
    """
    return set(_owned_tiers().keys())

