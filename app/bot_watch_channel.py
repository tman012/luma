"""Voice / Home Assistant helper: resolve a spoken channel to a Live TV tune.

Queries tv-guide (LAN :5095) for channels/EPG and tunes via sports-hub
POST /api/rooms/<id>/watch with the 1-based playlist position (channelIndex).
The Live TV guide's playlist is the source of truth for channel numbers; its
playlist must match the one the TV player uses. TiviGlass only accepts up to 4 digits, so indexes above 9999 are skipped.

Never logs tokens, PINs, or playlist URLs. Watch POSTs are skipped when dry_run=True.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests

from app.bot_watch_game import _post_watch, resolve_hub_room

logger = logging.getLogger(__name__)

DEFAULT_GUIDE = ""        # v385: set TV_GUIDE_URL (the house TV guide)
DEFAULT_HUB = ""          # v385: set SPORTS_HUB_URL (the house sports hub); unset, the watch commands say it is not set up
MAX_DIGITS = 4
MAX_INDEX = 10**MAX_DIGITS - 1  # 9999
CACHE_TTL = 10 * 60
STATUS_CHECK_EVERY = 30  # seconds between cheap 'did the guide reload?' checks
CLARIFY_CAP = 5

# Trailing "network" is kept when it's part of the official brand name.
KEEP_NETWORK = {
    "nfl",
    "mlb",
    "nhl",
    "nba",
    "big ten",
    "big 10",
    "bigten",
    "food",
    "cartoon",
    "usa",
    "the weather",
    "weather",
    "paramount",
    "freeform",  # not a network suffix, harmless
    "christian broadcasting",
    "cbn",
}

# Preferred playlist groups, lower is better.
GROUP_RANK = {
    "local": -1,
    "usa premium": 0,
    "us sports": 1,
    "us news": 2,
    "us movies": 3,
    "us entertainment": 4,
    "us locals & regional": 5,
    "united states": 6,
    "us abc": 7,
    "us cbs": 7,
    "us nbc": 7,
    "us fox": 7,
    "us kids": 8,
    "us documentaries": 8,
}

# Broadcast networks where we prefer NY/Baltimore locals when the user
# didn't name a city.
BROADCAST = {"abc", "cbs", "nbc", "fox", "cw", "pbs", "my network", "mynetwork", "ion"}

LOCAL_MARKETS = (
    ("baltimore", 0),
    ("wbff", 0),
    ("wmar", 0),
    ("wbal", 0),
    ("wnuv", 0),
    ("washington", 1),
    ("wttg", 1),
    ("wjla", 1),
    ("wrc", 1),
    ("wusa", 1),
    (" d.c", 1),
    (" d.c.", 1),
    (" dc ", 1),
    ("new york", 2),
    (" ny ", 2),
    ("wabc", 2),
    ("wcbs", 2),
    ("wnbc", 2),
    ("wnyw", 2),
    ("wnet", 2),
    ("wwor", 2),
    ("wpix", 2),
)

# Spoken aliases -> canonical query key (spaces, no punctuation).
ALIASES = {
    "fs1": "fox sports 1",
    "fs 1": "fox sports 1",
    "fox sports 1": "fox sports 1",
    "fox sports one": "fox sports 1",
    "f s 1": "fox sports 1",
    "fs2": "fox sports 2",
    "fs 2": "fox sports 2",
    "fox sports 2": "fox sports 2",
    "fox sports two": "fox sports 2",
    "f s 2": "fox sports 2",
    "btn": "big ten network",
    "b t n": "big ten network",
    "big ten": "big ten network",
    "big 10": "big ten network",
    "big ten network": "big ten network",
    "big 10 network": "big ten network",
    "espn 2": "espn2",
    "espn2": "espn2",
    "espn two": "espn2",
    "espn too": "espn2",
    "e s p n 2": "espn2",
    "espn 3": "espn3",
    "espn3": "espn3",
    "espn u": "espnu",
    "espnu": "espnu",
    "espn you": "espnu",
    "espn news": "espn news",
    "espnews": "espn news",
    "nfl network": "nfl network",
    "nfln": "nfl network",
    "mlb network": "mlb network",
    "mlbn": "mlb network",
    "nba tv": "nba tv",
    "nbatv": "nba tv",
    "nhl network": "nhl network",
    "nhln": "nhl network",
    "cnn": "cnn",
    "c n n": "cnn",
    "msnbc": "msnbc",
    "m s n b c": "msnbc",
    "fox news": "fox news",
    "foxnews": "fox news",
    "fox news channel": "fox news",
    "fnc": "fox news",
    "f n c": "fox news",
    "fox business": "fox business",
    "fox business network": "fox business",
    "fbn": "fox business",
    "cnbc": "cnbc",
    "c n b c": "cnbc",
    "tbs": "tbs",
    "t b s": "tbs",
    "tnt": "tnt",
    "t n t": "tnt",
    "usa": "usa network",
    "usa network": "usa network",
    "fx": "fx",
    "fxx": "fxx",
    "amc": "amc",
    "hbo": "hbo",
    "h b o": "hbo",
    "showtime": "showtime",
    "starz": "starz",
    "hgtv": "hgtv",
    "h g t v": "hgtv",
    "home and garden": "hgtv",
    "home and garden television": "hgtv",
    "food network": "food network",
    "food": "food network",
    "discovery": "discovery",
    "discovery channel": "discovery",
    "history": "history",
    "history channel": "history",
    "comedy central": "comedy central",
    "bravo": "bravo",
    "syfy": "syfy",
    "sci fi": "syfy",
    "paramount": "paramount",
    "paramount network": "paramount network",
    "abc": "abc",
    "cbs": "cbs",
    "nbc": "nbc",
    "fox": "fox",
    "cw": "cw",
    "the cw": "cw",
    "pbs": "pbs",
    "ae": "a and e",
    "a and e": "a and e",
    "a e": "a and e",
    "lifetime": "lifetime",
    "hallmark": "hallmark",
    "freeform": "freeform",
    "disney channel": "disney channel",
    "disney": "disney channel",
    "nick": "nickelodeon",
    "nickelodeon": "nickelodeon",
    "cartoon network": "cartoon network",
    "cartoon": "cartoon network",
    "adult swim": "adult swim",
    "mtv": "mtv",
    "vh1": "vh1",
    "bet": "bet",
    "tcm": "tcm",
    "ifc": "ifc",
    "e": "e",
    "e entertainment": "e",
    "tlc": "tlc",
    "travel": "travel",
    "travel channel": "travel",
    "weather channel": "weather",
    "the weather channel": "weather",
    "weather": "weather",
    "national geographic": "national geographic",
    "nat geo": "national geographic",
    "natgeo": "national geographic",
    "animal planet": "animal planet",
    "motortrend": "motor trend",
    "motor trend": "motor trend",
    "golf channel": "golf channel",
    "golf": "golf channel",
    "tennis channel": "tennis channel",
    "olympic channel": "olympic channel",
    "cbs sports": "cbs sports network",
    "cbs sports network": "cbs sports network",
    "cbssn": "cbs sports network",
    "nbc sports": "nbc sports",
    "sec network": "sec network",
    "sec": "sec network",
    "acc network": "acc network",
    "acc": "acc network",
    "big 12": "big 12",
    "pac 12": "pac 12",
    "espn": "espn",
    "e s p n": "espn",
}

# Display names for well-known keys (TTS-friendly).
DISPLAY = {
    "espn": "ESPN",
    "espn2": "ESPN 2",
    "espn3": "ESPN 3",
    "espnu": "ESPNU",
    "espn news": "ESPN News",
    "espn deportes": "ESPN Deportes",
    "fox sports 1": "Fox Sports 1",
    "fox sports 2": "Fox Sports 2",
    "fox sports deportes": "Fox Sports Deportes",
    "fox news": "Fox News",
    "fox business": "Fox Business",
    "tbs": "TBS",
    "tnt": "TNT",
    "cnn": "CNN",
    "cnn international": "CNN International",
    "msnbc": "MSNBC",
    "cnbc": "CNBC",
    "hbo": "HBO",
    "hbo 2": "HBO 2",
    "hgtv": "HGTV",
    "usa": "USA",
    "usa network": "USA Network",
    "nfl network": "NFL Network",
    "mlb network": "MLB Network",
    "nba tv": "NBA TV",
    "nhl network": "NHL Network",
    "big ten network": "Big Ten Network",
    "food network": "Food Network",
    "cartoon network": "Cartoon Network",
    "comedy central": "Comedy Central",
    "discovery": "Discovery",
    "history": "History",
    "national geographic": "National Geographic",
    "abc": "ABC",
    "cbs": "CBS",
    "nbc": "NBC",
    "fox": "FOX",
    "cw": "The CW",
    "pbs": "PBS",
    "a and e": "A&E",
    "weather": "The Weather Channel",
    "amc": "AMC",
    "fx": "FX",
    "fxx": "FXX",
    "showtime": "Showtime",
    "starz": "Starz",
    "sec network": "SEC Network",
    "acc network": "ACC Network",
    "cbs sports network": "CBS Sports Network",
}

QUALITY_RE = re.compile(
    r"\b(fhd|uhd|hd|sd|4k|hevc|h265|h 265|backup|raw|feed|vip|east|west|pacific|eastern|alt)\b",
    re.I,
)
PREFIX_RE = re.compile(
    r"^\s*\(?((?:us|usa|uk|ca|can|au|aus|nfl teams)(?:a)?)\)?\s*[:|]?\s+",
    re.I,
)
MULTI_SPACE = re.compile(r"\s+")
NON_ALNUM = re.compile(r"[^a-z0-9+]+")

_cache_lock = threading.Lock()
_channels_cache: Dict[str, Any] = {"at": 0.0, "channels": []}


def _guide_base() -> str:
    return (os.environ.get("TV_GUIDE_URL") or DEFAULT_GUIDE).rstrip("/")


def _hub_base() -> str:
    return (os.environ.get("SPORTS_HUB_URL") or DEFAULT_HUB).rstrip("/")


def _get_guide(path: str, timeout: int = 25) -> Any:
    url = _guide_base() + path
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _get_hub(path: str, timeout: int = 25) -> Any:
    url = _hub_base() + path
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _fold(s: str) -> str:
    text = unicodedata.normalize("NFD", str(s or ""))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return text.lower().replace("&", " and ")


def _alnum_words(s: str) -> str:
    text = NON_ALNUM.sub(" ", _fold(s))
    return MULTI_SPACE.sub(" ", text).strip()


def normalize_spoken(s: str) -> str:
    """Normalize a spoken channel request to a canonical query key."""
    text = _alnum_words(s)
    words = text.split()
    # "A&E" is said "a and e": its "a" is no article.
    while words and words[0] in {"the", "a", "an"} and words[:3] != ["a", "and", "e"] and words[:2] != ["a", "e"]:
        words.pop(0)
    if len(words) >= 2 and words[-1] == "channel":
        words = words[:-1]
    if len(words) >= 2 and words[-1] == "network":
        base = " ".join(words[:-1])
        if base not in KEEP_NETWORK and not any(base.endswith(k) for k in KEEP_NETWORK):
            words = words[:-1]
    text = " ".join(words)
    if text in ALIASES:
        return ALIASES[text]
    # compact forms like "espn2" already handled; also "foxsports1"
    compact = text.replace(" ", "")
    for alias, dest in ALIASES.items():
        if alias.replace(" ", "") == compact:
            return dest
    return text


_DROP_PARENS = re.compile(
    r"^(?:[dahsf]|hd|fhd|sd|uhd|4k|hevc|east|west|backup|esp|max|rk|dz|tubi|prime|fox\d+)$",
    re.I,
)


def _strip_parens(text: str) -> str:
    def repl(m: re.Match) -> str:
        inner = (m.group(1) or m.group(2) or "").strip()
        if not inner or _DROP_PARENS.fullmatch(inner):
            return " "
        return " " + inner + " "

    return re.sub(r"\(([^)]*)\)|\[([^\]]*)\]", repl, text)


def _strip_prefix(s: str) -> str:
    text = _fold(s).replace("*", " ")
    text = _strip_parens(text)
    text = PREFIX_RE.sub("", text)
    # Only strip a leading 2-letter "US " country tag, never the brand "USA".
    text = re.sub(r"^us\s+", "", text)
    return text


def network_key(name: str) -> str:
    """Canonical network identity used to group feeds and match spoken names.

    Strips country prefixes, quality, East/West/Backup tags. Keeps distinguishing
    numbers and sub-brands (ESPN2, HBO 2, Fox Sports 1, CNN International).
    Trailing standalone '1' is dropped except for 'fox sports 1' / 'fs1'.
    """
    text = _strip_prefix(name)
    text = QUALITY_RE.sub(" ", text)
    text = _alnum_words(text)
    # compact common number forms
    text = re.sub(r"\bespn\s*2\b", "espn2", text)
    text = re.sub(r"\bespn\s*3\b", "espn3", text)
    text = re.sub(r"\bespn\s*u\b", "espnu", text)
    text = re.sub(r"\bespnews\b", "espn news", text)
    text = re.sub(r"\bfox\s*sports\s*1\b", "fox sports 1", text)
    text = re.sub(r"\bfox\s*sports\s*2\b", "fox sports 2", text)
    text = re.sub(r"\bfs\s*1\b", "fox sports 1", text)
    text = re.sub(r"\bfs\s*2\b", "fox sports 2", text)
    text = re.sub(r"\bnba\s*tv\b", "nba tv", text)
    # "espn 1" / "hbo 1" -> primary
    if re.search(r"(?<!sports)\s+1$", text):
        text = re.sub(r"\s+1$", "", text)
    text = re.sub(r"\b(rk|dz|tubi|prime|max|fox\d+)\b", " ", text)
    text = MULTI_SPACE.sub(" ", text).strip()
    # "Fox News Channel" is the same network as "Fox News".
    if text.endswith(" channel"):
        base = text[:-8].strip()
        if base == "the weather":
            base = "weather"
        if base in DISPLAY or base in {"fox news", "discovery", "history", "travel", "weather"}:
            text = base
    return text


def display_label(key: str, raw_name: str = "") -> str:
    if key in DISPLAY:
        return DISPLAY[key]
    # Title-case leftover words, keep short acronyms uppercase.
    # Drop FCC call signs (WBFF, WMAR) once the city is already in the key.
    words = []
    toks = (key or network_key(raw_name)).split()
    has_city = any(w in {"baltimore", "washington", "york"} or w == "ny" for w in toks)
    acronyms = {"espn", "hbo", "tbs", "tnt", "cnn", "nbc", "abc", "cbs", "fox", "cw", "pbs", "amc", "fx", "fxx", "hgtv", "cnbc", "msnbc", "nfl", "mlb", "nba", "nhl", "mtv", "tcm", "tlc", "ifc", "bet", "uhd", "hd", "wjz", "wbal", "wmar", "wbff", "wttg", "wnyw", "wabc", "wcbs", "wnbc"}
    for w in toks:
        if has_city and re.fullmatch(r"w[a-z]{2,3}", w):
            continue
        if w in acronyms or (len(w) <= 4 and w.isalpha() and w in {"espn", "hbo", "cnn"}):
            words.append(w.upper())
        elif w == "and":
            words.append("and")
        else:
            words.append(w[:1].upper() + w[1:])
    return " ".join(words) or (raw_name or "that channel")


def _group_rank(group: str) -> int:
    g = (group or "").strip().lower()
    if g in GROUP_RANK:
        return GROUP_RANK[g]
    # International / event / 24/7 groups are last.
    if any(x in g for x in ("uk ", "uk:", "canada", "australia", "24/7", "ppv", "espn plus", "ncaa", "roku", "tubi", "plex", "max", "prime", "peacock", "paramount plus")):
        return 40
    if g.startswith("us "):
        return 20
    return 30


def _is_international(name: str, group: str) -> bool:
    blob = f"{name} {group}".lower()
    if re.search(r"\b(uk|ca|can|au|aus|canada|australia|britain|british|international)\b", blob):
        # CNN International is a distinct network we may still want if asked,
        # but it should lose to US CNN when the user said "CNN".
        return True
    return False


def _is_event_or_247(name: str, group: str) -> bool:
    g = (group or "").lower()
    n = (name or "").lower()
    if "24/7" in g or g.startswith("ppv") or "espn plus" in g or g in {"ncaa", "ncaaf", "nfl", "nba", "nhl", "mlb baseball league"}:
        # League event packages, not the main linear network.
        if re.search(r"\b(ncaaf|ncaa|ppv|plus \d|plus 0)\b", n) or ":" in n and re.search(r"\d{2}:", n):
            return True
        if g in {"ncaaf", "ncaa", "ppv live events", "espn plus", "24/7 streams", "24/7 movies"}:
            return True
    return False


def _market_rank(name: str) -> int:
    n = f" { _fold(name) } "
    best = 50
    for needle, rank in LOCAL_MARKETS:
        if needle.lower() in n:
            best = min(best, rank)
    return best


def _quality_rank(name: str) -> int:
    n = _fold(name)
    if re.search(r"\b(backup|raw|alt)\b", n):
        return 8
    if re.search(r"\b(west|pacific)\b", n):
        return 5
    if re.search(r"\b(sd)\b", n) and not re.search(r"\b(fhd|uhd|hd|4k)\b", n):
        return 4
    if re.search(r"\b(east|eastern)\b", n):
        return 3
    # Unlabeled primary and HD/FHD are equal; lower channel index then wins.
    return 0


def feed_score(ch: Dict[str, Any], favorites: Optional[Iterable[str]] = None) -> Tuple:
    """Lower is better. Used to pick one feed per canonical network."""
    favs = set(favorites or [])
    num = int(ch.get("num") or ch.get("idx") or 0)
    name = ch.get("name") or ""
    group = ch.get("group") or ""
    cid = str(ch.get("id") or "")
    usable = 0 if 1 <= num <= MAX_INDEX else 1
    fav = 0 if cid and cid in favs else 1
    intl = 1 if _is_international(name, group) else 0
    event = 1 if _is_event_or_247(name, group) else 0
    guide = 0 if ch.get("guide") else 1
    # Prefer a clean primary name (no extra sub-tags already stripped into the key).
    return (
        usable,
        fav,
        event,
        _group_rank(group),
        intl,
        _market_rank(name),
        _quality_rank(name),
        guide,
        num if num > 0 else 10**6,
    )


def room_phrase(room_name: str) -> str:
    name = (room_name or "that room").strip()
    if name.lower().startswith("the "):
        return name
    return f"the {name}"


def played_message(label: str, room_name: str, now_playing: Optional[str] = None) -> str:
    msg = f"Okay, putting {label} on in {room_phrase(room_name)}."
    title = (now_playing or "").strip()
    # Skip ugly EPG titles (empty, all-caps codes, or just the channel name).
    if title and title.lower() not in {label.lower(), "off air", "tbd", "n/a"} and len(title) <= 80:
        if not re.fullmatch(r"[A-Z0-9_ \-]{12,}", title):
            msg = f"{msg.rstrip('.')} — {title} is on."
    return msg


def _index_of(ch: Dict[str, Any]) -> Optional[int]:
    try:
        n = int(ch.get("num") or ch.get("idx") or 0)
    except (TypeError, ValueError):
        return None
    if 1 <= n <= MAX_INDEX:
        return n
    return None


def _guide_stamp() -> Optional[Tuple[Any, Any]]:
    """Cheap fingerprint of what the guide has loaded (None when unreachable)."""
    try:
        st = _get_guide("/api/status", timeout=5)
        return (st.get("channels"), st.get("m3uAt"))
    except Exception:
        return None


def load_channels(force: bool = False) -> List[Dict[str, Any]]:
    now = time.time()
    with _cache_lock:
        cached = _channels_cache["channels"]
        age = now - _channels_cache["at"]
        checked = now - _channels_cache.get("checked", 0.0)
        stamp = _channels_cache.get("stamp")
    if not force and cached and age < CACHE_TTL:
        # Pick up a playlist saved in the guide's settings without waiting out the TTL.
        if checked < STATUS_CHECK_EVERY:
            return cached
        cur = _guide_stamp()
        with _cache_lock:
            _channels_cache["checked"] = time.time()
        if cur is None or stamp is None or cur == stamp:
            return cached
    stamp = _guide_stamp()
    channels: List[Dict[str, Any]] = []
    offset = 0
    total = None
    while True:
        data = _get_guide(f"/api/channels?offset={offset}&limit=1000")
        batch = data.get("channels") or []
        total = data.get("total")
        channels.extend(batch)
        offset += len(batch)
        if not batch or (total is not None and offset >= total):
            break
        if offset > 20000:
            break
    with _cache_lock:
        _channels_cache["at"] = time.time()
        _channels_cache["checked"] = _channels_cache["at"]
        _channels_cache["stamp"] = stamp
        _channels_cache["channels"] = channels
    return channels


def now_playing_map(ids: List[str]) -> Dict[str, Optional[str]]:
    out: Dict[str, Optional[str]] = {}
    clean = [i for i in ids if i and re.fullmatch(r"[a-f0-9]{10}", i)]
    if not clean:
        return out
    # /api/now default limit is 50; ask for enough to cover the shortlist.
    try:
        data = _get_guide("/api/now?ids=" + ",".join(clean) + f"&limit={max(len(clean), 50)}")
    except Exception as e:
        logger.warning("tv-guide now-playing failed: %s", e)
        return out
    for c in data.get("channels") or []:
        now = c.get("now") or {}
        title = now.get("t") if isinstance(now, dict) else None
        out[str(c.get("id") or "")] = title
    return out


def _pick_feed(feeds: List[Dict[str, Any]], favorites: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    usable = [c for c in feeds if _index_of(c)]
    if not usable:
        return None
    usable.sort(key=lambda c: feed_score(c, favorites))
    return usable[0]


def group_networks(
    channels: List[Dict[str, Any]], favorites: Optional[Iterable[str]] = None
) -> Dict[str, Dict[str, Any]]:
    """Collapse feeds into one entry per network_key, picking the best feed."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for ch in channels:
        key = network_key(ch.get("name") or "")
        if not key or len(key) < 2:
            continue
        by.setdefault(key, []).append(ch)
    networks: Dict[str, Dict[str, Any]] = {}
    for key, feeds in by.items():
        best = _pick_feed(feeds, favorites)
        if not best:
            continue
        networks[key] = {
            "key": key,
            "label": display_label(key, best.get("name") or ""),
            "channel": best,
            "channel_index": _index_of(best),
            "feeds": feeds,
        }
    return networks


def _exact_networks(query: str, networks: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    if query in networks:
        return [networks[query]]
    # "usa" should prefer "usa network" if that's the only usa* linear net? handled in fuzzy.
    return []


def _fuzzy_networks(query: str, networks: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    q = query
    if not q:
        return []
    q_compact = q.replace(" ", "")
    hits: List[Tuple[int, Dict[str, Any]]] = []
    for key, net in networks.items():
        k_compact = key.replace(" ", "")
        score = None
        if key == q or k_compact == q_compact:
            score = 0
        elif key.startswith(q + " ") or k_compact.startswith(q_compact):
            # "fox sports" -> fox sports 1 / fox sports 2 (not fox news)
            # "espn" should NOT prefix-match espn2/espnu (no space, compact starts with espn)
            if q_compact == "espn" and k_compact != "espn" and not key.startswith("espn "):
                # espn2, espnu, espn3 are compact extensions — skip in fuzzy if we
                # already treat them as different networks; they'll only match when asked.
                continue
            if len(q) >= 3:
                score = 1 + (len(key) - len(q))
        if score is None:
            continue
        # Penalize event/international leftover
        ch = net["channel"]
        score += _group_rank(ch.get("group") or "")
        score += 20 if _is_event_or_247(ch.get("name") or "", ch.get("group") or "") else 0
        hits.append((score, net))
    hits.sort(key=lambda x: (x[0], feed_score(x[1]["channel"])))
    # Unique by key, already unique.
    return [h[1] for h in hits]


def resolve_networks(
    query: str, channels: List[Dict[str, Any]], favorites: Optional[Iterable[str]] = None
) -> Tuple[str, List[Dict[str, Any]]]:
    """Return (mode, networks) where mode is exact, fuzzy, or empty."""
    q = normalize_spoken(query)
    if not q:
        return "empty", []
    networks = group_networks(channels, favorites)
    # "Fox Sports" is the family name of FS1/FS2 — never snap to a generic
    # "FOX Sports" Roku/Tubi feed, and never auto-pick FS1.
    FAMILY = {"fox sports"}
    if q in FAMILY:
        children = [n for k, n in networks.items() if re.fullmatch(re.escape(q) + r" \d+", k)]
        if children:
            children.sort(key=lambda n: (n["key"], feed_score(n["channel"], favorites)))
            return "fuzzy", children
    exact = _exact_networks(q, networks)
    # Broadcast networks: prefer a Baltimore / Washington / NY affiliate
    # over a generic or out-of-market "ABC (Buffalo)" / "FOX HD" feed.
    if q in BROADCAST:
        locals_ = [n for k, n in networks.items() if k == q or k.startswith(q + " ")]
        affiliates = []
        for n in locals_:
            key = n["key"]
            if re.search(r"\b(news|sports|business|weather|soccer|deportes)\b", key):
                continue
            affiliates.append(n)
        if affiliates:
            ranked = sorted(
                affiliates,
                key=lambda n: (
                    _market_rank(n["channel"].get("name") or ""),
                    feed_score(n["channel"], favorites),
                ),
            )
            if ranked and _market_rank(ranked[0]["channel"].get("name") or "") <= 2:
                return "exact", [ranked[0]]
            return "fuzzy", ranked[:CLARIFY_CAP]
    if exact:
        return "exact", exact
    fuzzy = _fuzzy_networks(q, networks)
    # Drop event/PPV/MAX bitrate junk; if a single good network remains, treat as exact.
    good = []
    for n in fuzzy:
        ch = n["channel"]
        if _is_event_or_247(ch.get("name") or "", ch.get("group") or ""):
            continue
        if _group_rank(ch.get("group") or "") >= 30:
            continue
        if n["key"] != q and not n["key"].startswith(q + " ") and n["key"].replace(" ", "") != q.replace(" ", ""):
            # token-contains hits are too loose (TNT inside "NHL on TNT")
            continue
        good.append(n)
    use = good or fuzzy
    if len(use) == 1:
        return "exact", use
    if use:
        return "fuzzy", use[:CLARIFY_CAP]
    return "none", []


def _candidate(net: Dict[str, Any], now_map: Optional[Dict[str, Optional[str]]] = None) -> Dict[str, Any]:
    ch = net["channel"]
    label = net["label"]
    now = None
    if now_map is not None:
        now = now_map.get(str(ch.get("id") or ""))
    return {
        "channel_index": net["channel_index"],
        "label": label,
        "name": ch.get("name"),
        "group": ch.get("group"),
        "id": ch.get("id"),
        "now_playing": now,
        "question": f"Did you mean {label}?",
    }


def handle_watch_channel(body: Dict[str, Any], luma_room: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """Resolve or tune a Live TV channel. Never tunes when dry_run is true."""
    room_name = luma_room.get("name") or "that room"
    dry_run = bool(body.get("dry_run"))
    confirm = bool(body.get("confirm_ambiguous"))
    channel_index = body.get("channel_index")
    channel_label = (body.get("channel_label") or body.get("label") or "").strip()
    spoken = (body.get("channel") or body.get("title") or body.get("name") or "").strip()

    try:
        hub_data = _get_hub("/api/rooms?all=1")
    except Exception as e:
        logger.warning("sports-hub rooms failed: %s", e)
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": "I couldn't reach the TV rooms right now.",
        }, 502
    hub_rooms = hub_data.get("rooms") if isinstance(hub_data, dict) else hub_data
    if not isinstance(hub_rooms, list):
        hub_rooms = []
    hub = resolve_hub_room(luma_room, hub_rooms)
    if not hub or not hub.get("id"):
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": f"I couldn't find a TV in {room_phrase(room_name)}.",
        }, 200
    hub_id = str(hub["id"])

    # Direct tune by playlist position (after the user picked a candidate).
    if channel_index not in (None, ""):
        try:
            idx = int(channel_index)
        except (TypeError, ValueError):
            return {
                "ok": False,
                "success": False,
                "status": "error",
                "room": room_name,
                "message": "I need a valid channel to put on.",
            }, 400
        if not (1 <= idx <= MAX_INDEX):
            return {
                "ok": False,
                "success": False,
                "status": "not_found",
                "room": room_name,
                "message": f"I can't tune channel {idx} on that TV.",
            }, 200
        label = channel_label or f"channel {idx}"
        if dry_run:
            return {
                "ok": True,
                "success": True,
                "status": "ready",
                "room": room_name,
                "room_id": hub_id,
                "channel_index": idx,
                "label": label,
                "message": played_message(label, room_name),
                "dry_run": True,
            }, 200
        try:
            _post_watch(hub_id, idx, dry_run=False)
        except Exception as e:
            logger.warning("sports-hub watch-channel failed: %s", e)
            return {
                "ok": False,
                "success": False,
                "status": "error",
                "room": room_name,
                "message": f"I couldn't put that on in {room_phrase(room_name)}.",
                "error": str(e),
            }, 502
        return {
            "ok": True,
            "success": True,
            "status": "played",
            "room": room_name,
            "room_id": hub_id,
            "channel_index": idx,
            "label": label,
            "message": played_message(label, room_name),
        }, 200

    if not spoken:
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": "I need a channel name to put on.",
        }, 400

    try:
        channels = load_channels()
    except Exception as e:
        logger.warning("tv-guide channels failed: %s", e)
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": "I couldn't reach the Live TV guide right now.",
        }, 502

    favorites = body.get("favorites") or []
    mode, nets = resolve_networks(spoken, channels, favorites)
    if mode in {"empty", "none"} or not nets:
        return {
            "ok": False,
            "success": False,
            "status": "not_found",
            "room": room_name,
            "message": f"I couldn't find a channel matching {spoken}.",
            "query": normalize_spoken(spoken),
        }, 200

    # Exact canonical network -> single clear match (even if fuzzy returned 1).
    # Fuzzy with 2+ distinct networks -> clarify when asked.
    if mode == "fuzzy" and len(nets) > 1 and confirm:
        nets = nets[:CLARIFY_CAP]
        ids = [str(n["channel"].get("id") or "") for n in nets]
        now_map = now_playing_map(ids)
        candidates = [_candidate(n, now_map) for n in nets]
        first = candidates[0]
        return {
            "ok": True,
            "success": True,
            "status": "clarify",
            "room": room_name,
            "room_id": hub_id,
            "message": first["question"],
            "candidates": candidates,
            "query": normalize_spoken(spoken),
        }, 200

    net = nets[0]
    ids = [str(net["channel"].get("id") or "")]
    now_map = now_playing_map(ids)
    cand = _candidate(net, now_map)
    if dry_run:
        return {
            "ok": True,
            "success": True,
            "status": "ready",
            "room": room_name,
            "room_id": hub_id,
            "channel_index": cand["channel_index"],
            "label": cand["label"],
            "now_playing": cand.get("now_playing"),
            "message": played_message(cand["label"], room_name, cand.get("now_playing")),
            "candidates": [cand],
            "dry_run": True,
            "query": normalize_spoken(spoken),
        }, 200
    try:
        _post_watch(hub_id, cand["channel_index"], dry_run=False)
    except Exception as e:
        logger.warning("sports-hub watch-channel failed: %s", e)
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": f"I couldn't put that on in {room_phrase(room_name)}.",
            "error": str(e),
        }, 502
    return {
        "ok": True,
        "success": True,
        "status": "played",
        "room": room_name,
        "room_id": hub_id,
        "channel_index": cand["channel_index"],
        "label": cand["label"],
        "now_playing": cand.get("now_playing"),
        "message": played_message(cand["label"], room_name, cand.get("now_playing")),
        "candidates": [cand],
    }, 200
