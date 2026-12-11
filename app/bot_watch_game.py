"""Voice / Home Assistant helper: resolve a spoken team to a Game Day channel.

Calls sports-hub over the LAN for schedules and (optionally) Watch on TV.
Never logs tokens, PINs, or playlist URLs. Watch POSTs are skipped when dry_run=True.
"""
from __future__ import annotations

import logging
import os
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
DEFAULT_HUB = ""          # v385: set SPORTS_HUB_URL (the house sports hub); unset, the watch commands say it is not set up
MAX_DIGITS = 4
STOP_WORDS = {"the", "a", "an", "game", "games", "team", "football", "soccer"}
LEAGUE_WORDS = {
    "nfl": "nfl",
    "pro": "nfl",
    "pros": "nfl",
    "college": "cfb",
    "cfb": "cfb",
    "ncaaf": "cfb",
    "ncaa": "cfb",
}


def _hub_base() -> str:
    return (os.environ.get("SPORTS_HUB_URL") or DEFAULT_HUB).rstrip("/")


def _get(path: str, timeout: int = 25) -> Any:
    url = _hub_base() + path
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _post_watch(room_id: str, channel_index: int, dry_run: bool) -> Dict[str, Any]:
    if dry_run:
        logger.info("dry_run: skip sports-hub watch room=%s channel=%s", room_id, channel_index)
        return {"ok": True, "dry_run": True, "room": room_id, "channel": str(channel_index)}
    url = f"{_hub_base()}/api/rooms/{room_id}/watch"
    r = requests.post(
        url,
        json={"channelIndex": int(channel_index)},
        headers={"Content-Type": "application/json"},
        timeout=120,
    )
    try:
        body = r.json()
    except Exception:
        body = {"ok": False, "error": f"HTTP {r.status_code}"}
    if r.status_code >= 400 or body.get("ok") is False:
        raise RuntimeError(body.get("error") or body.get("message") or f"Watch failed (HTTP {r.status_code})")
    return body


def normalize_query(s: str) -> str:
    text = unicodedata.normalize("NFD", str(s or ""))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    words = text.split()
    while words and words[0] in STOP_WORDS:
        words.pop(0)
    while words and words[-1] in STOP_WORDS:
        words.pop()
    return " ".join(words)



def display_query(s: str) -> str:
    n = normalize_query(s)
    return n.title() if n else "that team"

def extract_league(s: str, explicit: Optional[str] = None) -> Optional[str]:
    if explicit:
        e = str(explicit).strip().lower()
        if e in ("nfl", "cfb", "ncaaf", "college"):
            return "nfl" if e == "nfl" else "cfb"
    words = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split()
    for w in words:
        if w in LEAGUE_WORDS:
            return LEAGUE_WORDS[w]
    return None


def _team_terms(team: Dict[str, Any]) -> List[str]:
    vals = [
        team.get("location"),
        team.get("name"),
        team.get("mascot"),
        team.get("abbr"),
        team.get("full"),
        team.get("shortName"),
    ]
    for a in team.get("aliases") or []:
        vals.append(a)
    out: List[str] = []
    seen = set()
    for v in vals:
        n = normalize_query(v or "")
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def match_teams(query: str, teams: List[Dict[str, Any]], league: Optional[str] = None) -> List[Dict[str, Any]]:
    q = normalize_query(query)
    if not q:
        return []
    scored: List[Tuple[int, Dict[str, Any]]] = []
    for team in teams:
        if league and team.get("league") != league:
            continue
        terms = _team_terms(team)
        score = 0
        if q in terms:
            score = 100
        else:
            for term in terms:
                if not term:
                    continue
                if q == term:
                    score = max(score, 100)
                elif len(q) >= 3 and (q in term.split() or term in q.split()):
                    # "ravens" in "baltimore ravens"; "kansas city" vs "kansas"
                    if q in term.split() or set(q.split()).issubset(set(term.split())):
                        score = max(score, 80 if set(q.split()).issubset(set(term.split())) else 70)
                elif len(q) >= 4 and (term.startswith(q) or q.startswith(term)):
                    score = max(score, 50)
        if score >= 70:
            scored.append((score, team))
    scored.sort(key=lambda x: (-x[0], (x[1].get("full") or x[1].get("name") or "")))
    # Keep exact/strong matches; if any 100s exist, only those
    if any(s == 100 for s, _ in scored):
        scored = [x for x in scored if x[0] == 100]
    # De-dupe by league+id
    out = []
    seen = set()
    for _, team in scored:
        key = (team.get("league"), str(team.get("id")))
        if key in seen:
            continue
        seen.add(key)
        out.append(team)
    return out


def _parse_dt(iso: Optional[str]) -> Optional[datetime]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(ET)
    except Exception:
        return None


def format_when(iso: Optional[str]) -> str:
    dt = _parse_dt(iso)
    if not dt:
        return "the scheduled time"
    # Linux supports %-d / %-I; fall back if needed
    try:
        return dt.strftime("%A, %B %-d at %-I:%M %p ET")
    except ValueError:
        return dt.strftime("%A, %B %d at %I:%M %p ET").replace(" 0", " ").replace(" at 0", " at ")


def is_today(iso: Optional[str], now: Optional[datetime] = None) -> bool:
    dt = _parse_dt(iso)
    if not dt:
        return False
    now = now or datetime.now(ET)
    return dt.date() == now.date()


def is_live(game: Dict[str, Any]) -> bool:
    return (game.get("state") or "") == "in"


def spoken_team_name(team: Dict[str, Any], query: Optional[str] = None, *, formal: bool = False) -> str:
    if formal and team.get("full"):
        return team["full"]
    q = normalize_query(query or "")
    # Prefer the term the user used when it maps cleanly, else short name.
    name = team.get("name") or team.get("location") or team.get("full") or "that team"
    if q:
        for cand in (team.get("name"), team.get("location"), team.get("mascot"), team.get("abbr")):
            if cand and normalize_query(cand) == q:
                return cand
        for a in team.get("aliases") or []:
            if normalize_query(a) == q:
                return team.get("name") or team.get("location") or a
    return name


def _side_name(side: Optional[Dict[str, Any]], *, prefer_location: bool = False) -> str:
    if not side:
        return "their opponent"
    if prefer_location and side.get("location"):
        return side["location"]
    return side.get("name") or side.get("location") or side.get("mascot") or side.get("abbr") or "their opponent"


def game_sides(game: Dict[str, Any], team: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """Return (this_team_side, opponent_side, us_label)."""
    tid = str(team.get("id"))
    home = game.get("home") if isinstance(game.get("home"), dict) else None
    away = game.get("away") if isinstance(game.get("away"), dict) else None
    if home or away:
        if home and str(home.get("id")) == tid:
            return home, away or {}, spoken_team_name(team)
        if away and str(away.get("id")) == tid:
            return away, home or {}, spoken_team_name(team)
    # teamSchedule shape: home is bool, opponent is the other side
    if isinstance(game.get("opponent"), dict):
        opp = game["opponent"]
        return team, opp, spoken_team_name(team)
    return team, {}, spoken_team_name(team)


def _channel_ok(ch: Optional[Dict[str, Any]], max_digits: int) -> bool:
    if not ch:
        return False
    num = str(ch.get("number") or "").strip()
    return bool(num.isdigit() and 1 <= len(num) <= max_digits and int(num) >= 1)


def playable_channel(iptv: Optional[Dict[str, Any]], max_digits: int = MAX_DIGITS) -> Tuple[Optional[Dict[str, Any]], bool, List[Dict[str, Any]]]:
    iptv = iptv or {}
    streaming_only = bool(iptv.get("streamingOnly"))
    ordered: List[Dict[str, Any]] = []
    seen = set()

    def add(ch: Optional[Dict[str, Any]]):
        if not ch:
            return
        key = str(ch.get("number") or "") or ch.get("name")
        if not key or key in seen:
            return
        seen.add(key)
        ordered.append(ch)

    add(iptv.get("primary"))
    for ch in iptv.get("alternates") or []:
        add(ch)
    for ch in iptv.get("channels") or []:
        add(ch)
    playable = [c for c in ordered if _channel_ok(c, max_digits)]
    return (playable[0] if playable else None), streaming_only, playable


def _game_involves(game: Dict[str, Any], team: Dict[str, Any]) -> bool:
    tid = str(team.get("id"))
    league = team.get("league")
    if game.get("league") and league and game.get("league") != league:
        return False
    home = game.get("home")
    away = game.get("away")
    if isinstance(home, dict) or isinstance(away, dict):
        return str((home or {}).get("id")) == tid or str((away or {}).get("id")) == tid
    if isinstance(game.get("opponent"), dict):
        # schedule entries belong to the requested team already
        return True
    return False


def pick_best_game(games: List[Dict[str, Any]], now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    now = now or datetime.now(ET)
    upcoming = [g for g in games if (g.get("state") or "") != "post"]
    if not upcoming:
        return None
    live = [g for g in upcoming if is_live(g)]
    if live:
        return live[0]
    today = [g for g in upcoming if is_today(g.get("date"), now)]
    if today:
        today.sort(key=lambda g: _parse_dt(g.get("date")) or datetime.max.replace(tzinfo=ET))
        return today[0]
    future = []
    for g in upcoming:
        dt = _parse_dt(g.get("date"))
        if dt and dt >= now.replace(hour=0, minute=0, second=0, microsecond=0):
            future.append(g)
        elif (g.get("state") or "") == "pre":
            future.append(g)
    if not future:
        return None
    future.sort(key=lambda g: _parse_dt(g.get("date")) or datetime.max.replace(tzinfo=ET))
    return future[0]


def _network_of(game: Dict[str, Any], channel: Optional[Dict[str, Any]] = None) -> Optional[str]:
    broadcasts = [(b.get("name") or b.get("raw") or "").strip() for b in (game.get("broadcasts") or [])]
    broadcasts = [b for b in broadcasts if b]
    chname = ((channel or {}).get("name") or "").upper()
    if chname and broadcasts:
        # Prefer the listed network that actually matches the playable channel (ESPN vs ABC).
        hits = [b for b in broadcasts if b.upper() in chname]
        if hits:
            hits.sort(key=len, reverse=True)
            return hits[0]
    if broadcasts:
        return broadcasts[0]
    nets = (game.get("iptv") or {}).get("networks") or []
    if nets:
        return nets[0].get("network") or nets[0].get("name")
    if channel:
        return channel.get("why") or channel.get("name")
    return None


def _schedule_game_to_week_shape(game: Dict[str, Any], team: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(game.get("home"), dict) or isinstance(game.get("away"), dict):
        return game
    opp = game.get("opponent") or {}
    us = {
        "id": team.get("id"),
        "name": team.get("name"),
        "location": team.get("location"),
        "abbr": team.get("abbr"),
        "mascot": team.get("mascot") or team.get("name"),
    }
    if game.get("home") is True:
        home, away = us, opp
    else:
        home, away = opp, us
    out = dict(game)
    out["home"] = home
    out["away"] = away
    out["shortName"] = out.get("shortName") or f"{away.get('abbr') or away.get('name')} @ {home.get('abbr') or home.get('name')}"
    return out


def _candidate(
    team: Dict[str, Any],
    game: Dict[str, Any],
    room_name: str,
    query: str,
    max_digits: int,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now = now or datetime.now(ET)
    game = _schedule_game_to_week_shape(game, team)
    us, opp, us_label = game_sides(game, team)
    opp_label = _side_name(opp, prefer_location=True)
    channel, streaming_only, playable = playable_channel(game.get("iptv"), max_digits)
    network = _network_of(game, channel)
    live = is_live(game)
    today = is_today(game.get("date"), now)
    when = format_when(game.get("date"))
    label = f"{us_label} vs {opp_label}"
    if live:
        question = f"Did you mean the {us_label} game against {opp_label} on {network or 'TV'}?"
    elif today:
        question = f"Did you mean the {us_label} game against {opp_label} on {network or 'TV'}?"
    else:
        question = (
            f"Did you mean the {us_label} game against {opp_label} on {network or 'TV'}?"
        )
    # Future-day and streaming questions are applied later when it's the only candidate.
    return {
        "label": label,
        "team": us_label,
        "team_id": str(team.get("id")),
        "opponent": opp_label,
        "league": game.get("league") or team.get("league"),
        "network": network,
        "channel_index": int(channel["number"]) if channel and str(channel.get("number")).isdigit() else None,
        "channel_name": (channel or {}).get("name"),
        "is_live": live,
        "is_today": today,
        "streaming_only": streaming_only,
        "game_id": str(game.get("id")) if game.get("id") is not None else None,
        "date": game.get("date"),
        "when": when,
        "game_label": f"the {us_label} game" + (f" on {network}" if network else ""),
        "question": question,
        "playable": bool(channel),
        "alt_name": playable[0].get("name") if streaming_only and playable else (playable[1].get("name") if len(playable) > 1 else None),
    }


def future_question(c: Dict[str, Any], room_name: str) -> str:
    team = c.get("team") or "that team"
    network = c.get("network") or "that channel"
    when = c.get("when") or "the scheduled time"
    return f"The {team} don't play until {when} on {network}. Want me to put {network} on in the {room_name} anyway?"


def streaming_question(c: Dict[str, Any], room_name: str) -> str:
    matchup = c.get("label") or "that"
    network = c.get("network") or "a streaming service"
    alt = c.get("channel_name") or c.get("alt_name") or "team feed"
    return (
        f"The {matchup} game is on {network}, which isn't a regular TV channel. "
        f"Want me to try the {alt} feed in the {room_name} instead?"
    )


def played_message(c: Dict[str, Any], room_name: str, *, game_label: Optional[str] = None, network: Optional[str] = None) -> str:
    label = game_label or c.get("game_label") or (f"the {c.get('team')} game" if c.get("team") else "that")
    net = network or c.get("network")
    if net and " on " not in label:
        return f"Okay, putting {label} on in the {room_name} on {net}."
    if game_label and not c:
        return f"Okay, putting {game_label} on in the {room_name}."
    if net:
        return f"Okay, putting {label} on in the {room_name}."
    return f"Okay, putting {label} on in the {room_name}."


def resolve_hub_room(luma_room: Dict[str, Any], hub_rooms: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    luma_id = str(luma_room.get("id") or "")
    name = (luma_room.get("name") or "").strip().lower()
    hosts = set()
    for d in luma_room.get("devices") or []:
        if isinstance(d, dict) and d.get("host"):
            hosts.add(str(d["host"]))
    for r in hub_rooms:
        if luma_id and str(r.get("id")) == luma_id:
            return r
        if luma_id and str(r.get("lumaId") or "") == luma_id:
            return r
    for r in hub_rooms:
        if (r.get("name") or "").strip().lower() == name:
            return r
    for r in hub_rooms:
        dev = str(r.get("device") or "")
        if dev in hosts:
            return r
    for r in hub_rooms:
        rn = (r.get("name") or "").strip().lower()
        if name and rn and (name in rn or rn in name):
            return r
    return None


def _collect_catalog() -> Dict[str, Any]:
    teams = (_get("/api/teams").get("teams") or [])
    live = _get("/api/live")
    week0 = _get("/api/week?offset=0")
    try:
        week1 = _get("/api/week?offset=1")
    except Exception as e:
        logger.warning("sports-hub week offset=1 failed: %s", e)
        week1 = {}
    games: List[Dict[str, Any]] = []
    games.extend(live.get("games") or [])
    for block in (week0, week1):
        for key in ("cfb", "nfl"):
            games.extend((block.get(key) or {}).get("games") or [])
    # de-dupe by league+id, prefer entries that already have iptv
    by = {}
    for g in games:
        key = (g.get("league"), str(g.get("id")))
        prev = by.get(key)
        if not prev or (g.get("iptv") and not prev.get("iptv")):
            by[key] = g
    return {"teams": teams, "games": list(by.values()), "live": live}


def _team_schedule_games(team: Dict[str, Any]) -> List[Dict[str, Any]]:
    league = team.get("league")
    tid = team.get("id")
    if not league or not tid:
        return []
    data = _get(f"/api/team/{league}/{tid}")
    out = []
    for g in data.get("games") or []:
        if (g.get("state") or "") == "post":
            continue
        out.append(_schedule_game_to_week_shape(g, team))
    return out


def handle_watch_game(body: Dict[str, Any], luma_room: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    room_name = (luma_room.get("name") or body.get("room") or "that room").strip()
    dry_run = bool(body.get("dry_run") or body.get("dryRun"))
    confirm = bool(body.get("confirm_ambiguous") if body.get("confirm_ambiguous") is not None else body.get("confirmAmbiguous"))
    team_q = (body.get("team") or body.get("title") or "").strip()
    channel_index = body.get("channel_index") if body.get("channel_index") is not None else body.get("channelIndex")
    game_label = (body.get("game_label") or body.get("gameLabel") or "").strip() or None
    network = (body.get("network") or "").strip() or None
    league = extract_league(team_q, body.get("league"))

    try:
        hub = _get("/api/rooms?all=1")
    except Exception as e:
        logger.warning("sports-hub rooms failed: %s", e)
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": "I couldn't reach the sports app to find a TV room.",
            "error": "sports-hub rooms failed",
        }, 502

    hub_room = resolve_hub_room(luma_room, hub.get("rooms") or [])
    if not hub_room:
        return {
            "ok": False,
            "success": False,
            "status": "not_found",
            "room": room_name,
            "message": f"I couldn't find a TV to use in the {room_name}.",
            "error": "sports-hub room not found",
        }, 404

    hub_id = hub_room.get("id")
    max_digits = int(hub_room.get("maxDigits") or MAX_DIGITS)

    # ----- Direct tune after clarification -----
    if channel_index is not None and str(channel_index).strip() != "":
        try:
            ch = int(str(channel_index).strip())
        except (TypeError, ValueError):
            return {
                "ok": False,
                "success": False,
                "status": "error",
                "room": room_name,
                "message": "I need a valid channel to put that game on.",
                "error": "bad channel_index",
            }, 400
        if ch < 1:
            return {
                "ok": False,
                "success": False,
                "status": "error",
                "room": room_name,
                "message": "I need a valid channel to put that game on.",
                "error": "bad channel_index",
            }, 400
        if max_digits and len(str(ch)) > max_digits:
            return {
                "ok": False,
                "success": False,
                "status": "unavailable",
                "room": room_name,
                "message": f"I can't tune that channel on the {room_name} TV.",
                "error": "channel exceeds max digits",
            }, 422
        label = game_label or network or "that game"
        if dry_run:
            return {
                "ok": True,
                "success": True,
                "status": "ready",
                "room": room_name,
                "room_id": hub_id,
                "channel_index": ch,
                "network": network,
                "message": played_message({}, room_name, game_label=label, network=network),
                "dry_run": True,
            }, 200
        try:
            _post_watch(hub_id, ch, dry_run=False)
        except Exception as e:
            logger.warning("sports-hub watch failed: %s", e)
            return {
                "ok": False,
                "success": False,
                "status": "error",
                "room": room_name,
                "message": f"I couldn't put that on in the {room_name}.",
                "error": str(e),
            }, 502
        return {
            "ok": True,
            "success": True,
            "status": "played",
            "room": room_name,
            "room_id": hub_id,
            "channel_index": ch,
            "network": network,
            "message": played_message({}, room_name, game_label=label, network=network),
        }, 200

    if not team_q:
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": "I need a team name to find a game.",
            "error": "team is required",
        }, 400

    try:
        catalog = _collect_catalog()
    except Exception as e:
        logger.warning("sports-hub catalog failed: %s", e)
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": "I couldn't reach the sports app for the schedule.",
            "error": "sports-hub catalog failed",
        }, 502

    matches = match_teams(team_q, catalog["teams"], league=league)
    if not matches:
        spoken = display_query(team_q)
        return {
            "ok": False,
            "success": False,
            "status": "not_found",
            "room": room_name,
            "message": f"I couldn't find an upcoming {spoken} game on the schedule.",
            "candidates": [],
        }, 200

    now = datetime.now(ET)
    candidates: List[Dict[str, Any]] = []
    for team in matches:
        games = [g for g in catalog["games"] if _game_involves(g, team)]
        best = pick_best_game(games, now)
        if not best:
            try:
                sched = _team_schedule_games(team)
                best = pick_best_game(sched, now)
            except Exception as e:
                logger.warning("team schedule %s %s failed: %s", team.get("league"), team.get("id"), e)
        if not best:
            continue
        candidates.append(_candidate(team, best, room_name, team_q, max_digits, now))

    def _cand_dt(c):
        return _parse_dt(c.get("date")) or datetime.max.replace(tzinfo=ET)
    candidates.sort(key=lambda c: (0 if c.get("is_live") else 1, 0 if c.get("is_today") else 1, _cand_dt(c)))
    if len(candidates) > 1:
        # Use official names so "Miami" can be distinguished as Dolphins vs Hurricanes.
        by_id = {(t.get("league"), str(t.get("id"))): t for t in matches}
        for c in candidates:
            src = by_id.get((c.get("league"), str(c.get("team_id"))))
            if src and src.get("full"):
                c["team"] = src["full"]
                c["label"] = f"{src['full']} vs {c.get('opponent')}"
                c["question"] = f"Did you mean the {src['full']} game against {c.get('opponent')} on {c.get('network') or 'TV'}?"

    spoken = spoken_team_name(matches[0], team_q) if len(matches) == 1 else display_query(team_q)
    if not candidates:
        return {
            "ok": False,
            "success": False,
            "status": "not_found",
            "room": room_name,
            "message": f"I couldn't find an upcoming {spoken} game on the schedule.",
            "candidates": [],
        }, 200

    # Multiple distinct teams/games
    if confirm and len(candidates) > 1:
        msg = f"I found {len(candidates)} games that could match {spoken}."
        return {
            "ok": True,
            "success": True,
            "status": "clarify",
            "room": room_name,
            "room_id": hub_id,
            "message": msg,
            "candidates": candidates,
        }, 200

    c = candidates[0]

    # Streaming-only
    if c.get("streaming_only") and not (c.get("playable") and not confirm):
        if c.get("playable") and c.get("channel_index") is not None:
            c["question"] = streaming_question(c, room_name)
            if confirm:
                return {
                    "ok": True,
                    "success": True,
                    "status": "clarify",
                    "room": room_name,
                    "room_id": hub_id,
                    "message": c["question"],
                    "candidates": [c],
                }, 200
        else:
            net = c.get("network") or "a streaming service"
            label = c.get("label") or spoken
            return {
                "ok": False,
                "success": False,
                "status": "unavailable",
                "room": room_name,
                "message": f"The {label} game is only on {net}, and I don't have a TV channel for it.",
                "candidates": [c],
            }, 200

    if not c.get("playable") or c.get("channel_index") is None:
        net = c.get("network")
        label = c.get("label") or spoken
        if net:
            msg = f"The {label} game is only on {net}, and I don't have a TV channel for it."
        else:
            msg = f"I couldn't find a TV channel for the {spoken} game."
        return {
            "ok": False,
            "success": False,
            "status": "unavailable",
            "room": room_name,
            "message": msg,
            "candidates": [c],
        }, 200

    # Future day (not today, not live)
    if confirm and not c.get("is_live") and not c.get("is_today"):
        c["question"] = future_question(c, room_name)
        return {
            "ok": True,
            "success": True,
            "status": "clarify",
            "room": room_name,
            "room_id": hub_id,
            "message": c["question"],
            "candidates": [c],
        }, 200

    # Live or same-day with a playable channel — or confirm_ambiguous is false
    if dry_run:
        return {
            "ok": True,
            "success": True,
            "status": "ready",
            "room": room_name,
            "room_id": hub_id,
            "channel_index": c["channel_index"],
            "network": c.get("network"),
            "message": played_message(c, room_name),
            "candidates": [c],
            "dry_run": True,
        }, 200
    try:
        _post_watch(hub_id, c["channel_index"], dry_run=False)
    except Exception as e:
        logger.warning("sports-hub watch failed: %s", e)
        return {
            "ok": False,
            "success": False,
            "status": "error",
            "room": room_name,
            "message": f"I couldn't put that on in the {room_name}.",
            "error": str(e),
        }, 502
    return {
        "ok": True,
        "success": True,
        "status": "played",
        "room": room_name,
        "room_id": hub_id,
        "channel_index": c["channel_index"],
        "network": c.get("network"),
        "message": played_message(c, room_name),
        "candidates": [c],
    }, 200
