"""Turn a transcript into MCP tool calls and a spoken reply.

Everything Luma-side goes through the Luma MCP server's tools; this module
never talks to Luma, Plex or TMDb directly. No AI: fixed phrases
(match.parse) plus library-aware title matching (match.TitleIndex).

A reply says something, may show items and may offer choices. A choice
carries a fully resolved request that comes back through handle_choice, so a
tap never goes through speech or matching again.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from . import match

log = logging.getLogger("luma_voice")

OWNER_ONLY = "Only Luma's owner can download."

ToolCall = Callable[[str, dict], Awaitable[dict]]


class ToolFailed(Exception):
    """An MCP tool returned an error; the message is safe to show."""


EXAMPLES = [
    "Do we have Bluey?",
    "Play Bluey in the family room",
    "Download Severance season 2",
    "What's downloading?",
    "What's on the watchlist?",
    "What's on TV this week?",
]


@dataclass
class Reply:
    say: str
    intent: Optional[str] = None
    heading: Optional[str] = None
    items: list[dict] = field(default_factory=list)
    choices: list[dict] = field(default_factory=list)
    ok: bool = True
    transcript: Optional[str] = None
    hints: list[str] = field(default_factory=list)
    detail: Optional[str] = None
    done: bool = False      # the action happened: say it, then close the orb

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if v not in (None, [], "")}
        d["ok"] = self.ok
        return d


FEATURE_NAMES = {
    "watchlist": "The watchlist", "calendar": "The TV calendar", "downloads": "Download status",
    "recent": "Recently added", "download": "Downloading", "details": "Title details",
}


def failure_reply(exc: Exception, intent: Optional[str]) -> Reply:
    """Short spoken sentence; the technical message goes on screen only."""
    msg = str(exc)
    low = msg.lower()
    what = FEATURE_NAMES.get(intent or "", "That")
    if "not available on this luma" in low:
        say = f"{what} isn't turned on in this Luma."
    elif "connect " in low and "settings" in low:
        say = f"{what} needs a service connected in Luma's settings first."
    elif "not reachable" in low or "lost the connection" in low or "cannot reach" in low:
        say = "I can't reach Luma right now. Try again in a moment."
    elif "unknown tool" in low:
        say = "Voice isn't allowed to do that here."
    else:
        say = "Sorry, that didn't work."
    return Reply(say, intent=intent, ok=False, detail=msg)


def _label(title: str, year: Any = None, media_type: Optional[str] = None) -> str:
    kind = {"show": "TV", "tv": "TV"}.get(media_type or "", "")
    yr = f" ({year})" if year else ""
    return f"{match.split_title(title)}{yr}{' · ' + kind if kind else ''}"


def _first_sentence(text: str, limit: int = 220) -> str:
    text = (text or "").strip()
    for end in (". ", "! ", "? "):
        i = text.find(end)
        if 0 < i < limit:
            return text[: i + 1]
    return text[:limit].rsplit(" ", 1)[0] + ("…" if len(text) > limit else "")


def _day(date_str: str, today: dt.date) -> str:
    try:
        d = dt.date.fromisoformat(str(date_str)[:10])
    except ValueError:
        return str(date_str or "")
    delta = (d - today).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if 1 < delta < 7:
        return d.strftime("%A")
    return d.strftime("%b %-d")


def _join(parts: list[str], word: str = "and") -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + f" {word} " + parts[-1]


def _version_label(v: dict, all_versions: list[dict]) -> str:
    """'4K remux · HDR · 89 GB'; the library name is added when two
    versions would otherwise read the same."""
    q = v.get("quality") or v.get("library") or "Version"
    same = sum(1 for o in all_versions if (o.get("quality") or o.get("library")) == q) > 1
    bits = [q]
    if v.get("size_gb"):
        bits.append(f"{v['size_gb']:.0f} GB")
    if same and v.get("library"):
        bits.append(str(v["library"]))
    return " · ".join(bits)


def _fit_quality(versions: list[dict], quality: Optional[str]) -> list[dict]:
    """The versions matching what was said ("in 4K", "the remux", "1080p",
    "the encode"); all of them when nothing was said."""
    if not quality:
        return versions
    def ok(v: dict) -> bool:
        q = (v.get("quality") or "").lower()
        return {"4k": "4k" in q, "1080": "1080p" in q, "remux": bool(v.get("remux")) or "remux" in q,
                "encode": "encode" in q}.get(quality, True)
    return [v for v in versions if ok(v)] or versions


class Brain:
    def __init__(self, call_tool: ToolCall, *, default_room: str = "", refresh_seconds: int = 600):
        self._call = call_tool
        self.default_room = default_room
        self.refresh_seconds = refresh_seconds
        self.index: Optional[match.TitleIndex] = None
        self.rows_by_title: dict[str, list[dict]] = {}
        self.rows_by_tmdb: dict[Any, list[dict]] = {}   # one movie's copies across library sections
        self.rooms: list[str] = []
        self.loaded_at = 0.0
        self._refresh_lock = asyncio.Lock()

    # ------------------------------------------------------------ data

    async def tool(self, name: str, args: Optional[dict] = None) -> dict:
        return await self._call(name, args or {})

    async def refresh(self, force: bool = False) -> None:
        if not force and self.index and time.monotonic() - self.loaded_at < self.refresh_seconds:
            return
        async with self._refresh_lock:
            if not force and self.index and time.monotonic() - self.loaded_at < self.refresh_seconds:
                return
            rows, offset = [], 0
            while True:
                # 1000 per page keeps each MCP response well under the client's
                # 1 MB limit (a result travels as both JSON and text).
                page = await self.tool("get_library_titles", {"offset": offset, "limit": 1000})
                rows += page.get("titles") or []
                if page.get("next_offset") is None:
                    break
                offset = page["next_offset"]
            by_title: dict[str, list[dict]] = {}
            for r in rows:
                if r.get("title"):
                    by_title.setdefault(r["title"], []).append(r)
            rooms = await self.tool("list_rooms")
            self.rows_by_title = by_title
            by_tmdb: dict[Any, list[dict]] = {}
            for r in rows:
                if r.get("tmdb_id"):
                    by_tmdb.setdefault((r["tmdb_id"], r.get("media_type")), []).append(r)
            self.rows_by_tmdb = by_tmdb
            self.index = match.TitleIndex(by_title)
            self.rooms = [r["name"] for r in rooms.get("rooms") or [] if r.get("name")]
            self.loaded_at = time.monotonic()
            log.info("voice index: %d titles, rooms %s", len(by_title), self.rooms)

    def _row(self, title: str, rating_key: Any = None) -> Optional[dict]:
        rows = self.rows_by_title.get(title) or []
        if rating_key is not None:
            for r in rows:
                if str(r.get("rating_key")) == str(rating_key):
                    return r
        return rows[0] if rows else None

    def _row_by_key(self, rating_key: Any) -> Optional[dict]:
        for rows in self.rows_by_tmdb.values():
            for r in rows:
                if str(r.get("rating_key")) == str(rating_key):
                    return r
        return None

    def _versions(self, title: str) -> list[dict]:
        """Library rows with this exact title but a different year or kind
        (a remake, or a movie and a show with one name), one per version."""
        seen, out = set(), []
        for r in self.rows_by_title.get(title) or []:
            k = (r.get("year"), r.get("media_type"))
            if k not in seen:
                seen.add(k)
                out.append(r)
        return out

    def _ask_version(self, intent: str, title: str, room: Any, quality: Any = None) -> Optional[Reply]:
        versions = self._versions(title)
        if len(versions) < 2:
            return None
        return Reply(
            "Which one?", intent=intent,
            choices=[{"label": _label(title, r.get("year"), r.get("media_type")),
                      "request": {"intent": intent, "title": title, "room": room, "quality": quality,
                                  "rating_key": r.get("rating_key")}} for r in versions[:4]],
        )

    # ------------------------------------------------------------ entry points

    # *owner*: the person speaking is Luma's owner (the proxy says so). The tools
    # run with Luma's service key, so downloading is refused here for anyone else.

    async def handle_text(self, text: str, owner: bool = False) -> Reply:
        text = (text or "").strip()
        if not text:
            return Reply("I didn't hear anything. Tap the orb and try again.", ok=False, hints=EXAMPLES)
        try:
            await self.refresh()
        except ToolFailed as exc:
            if not self.index:
                return Reply(f"I can't reach your library right now ({exc}).", ok=False, transcript=text)
        p = match.parse(text, self.rooms)
        try:
            reply = await self._dispatch(p, owner)
        except ToolFailed as exc:
            reply = failure_reply(exc, p.intent)
        reply.transcript = text
        return reply

    async def handle_choice(self, req: dict, owner: bool = False) -> Reply:
        try:
            await self.refresh()
        except ToolFailed as exc:
            if not self.index:
                return Reply(f"I can't reach your library right now ({exc}).", ok=False)
        intent = req.get("intent")
        try:
            if intent in ("have", "play", "shuffle", "resume", "details") and req.get("title"):
                row = self._row(req["title"], req.get("rating_key"))
                if not row:
                    return Reply(f"I can't find {req['title']} in the library any more.", ok=False)
                if req.get("rating_key") is None:
                    asked = self._ask_version(intent, req["title"], req.get("room"), req.get("quality"))
                    if asked:
                        return asked
                if intent == "have":
                    return await self._have_reply(req["title"], row)
                if intent == "details":
                    return await self._details(req["title"], row.get("year"), row.get("media_type"), owner)
                return await self._play(req["title"], row, req.get("room"), intent,
                                        quality=req.get("quality"), versioned=bool(req.get("versioned")))
            if intent == "play_room" and req.get("title") and req.get("room"):
                row = self._row(req["title"], req.get("rating_key"))
                if row:
                    return await self._play(req["title"], row, req["room"], req.get("mode") or "play",
                                            versioned=bool(req.get("versioned")))
            if intent == "download" and req.get("tmdb_id"):
                if not owner:
                    return Reply(OWNER_ONLY, intent=intent, ok=False)
                return await self._download(req)
        except ToolFailed as exc:
            return failure_reply(exc, intent)
        return Reply("Sorry, I lost track of that. Try asking again.", ok=False)

    # ------------------------------------------------------------ dispatch

    async def _dispatch(self, p: match.Parsed, owner: bool) -> Reply:
        if p.intent == "downloads":
            return await self._downloads()
        if p.intent == "watchlist":
            return await self._watchlist()
        if p.intent == "calendar":
            return await self._calendar()
        if p.intent == "recent":
            return await self._recent()
        if not p.title_text or p.intent is None:
            return Reply("Sorry, I didn't catch that. You can say things like:", ok=False, hints=EXAMPLES)
        if p.intent == "download":
            if not owner:
                return Reply(OWNER_ONLY, intent=p.intent, ok=False)
            return await self._download_search(p.title_text, p.season)
        if p.intent == "details":
            kind, picks = match.decide(self.index.candidates(p.title_text))
            if kind == "act":
                row = self._row(picks[0])
                return await self._details(picks[0], row.get("year"), row.get("media_type"), owner)
            if kind == "ask":
                return self._ask(p, picks)
            return await self._details(p.title_text, None, None, owner)

        # have / play / shuffle / resume: library titles
        cands = self.index.candidates(p.title_text)
        kind, picks = match.decide(cands)
        if kind == "ask":
            picks = self._same_movie(picks)
            if len(picks) == 1:
                kind = "act"
        if kind == "act":
            row = self._row(picks[0])
            if p.intent != "have":
                asked = self._ask_version(p.intent, picks[0], p.room, p.quality)
                if asked:
                    return asked
            if p.intent == "have":
                return await self._have_reply(picks[0], row)
            return await self._play(picks[0], row, p.room, p.intent, quality=p.quality)
        if kind == "ask":
            return self._ask(p, picks)
        return await self._not_in_library(p.title_text, p.intent, owner)

    def _same_movie(self, picks: list[str]) -> list[str]:
        """Drop picks that are another copy of an earlier pick (same tmdb id):
        'The LEGO Movie' and 'The Lego Movie' are one film in two sections."""
        seen, out = set(), []
        for t in picks:
            r = self._row(t) or {}
            key = (r.get("tmdb_id"), r.get("media_type")) if r.get("tmdb_id") else ("title", t)
            if key not in seen:
                seen.add(key)
                out.append(t)
        return out

    def _ask(self, p: match.Parsed, picks: list[str]) -> Reply:
        return Reply(
            "Did you mean one of these?", intent=p.intent,
            choices=[{"label": _label(t, (self._row(t) or {}).get("year"), (self._row(t) or {}).get("media_type")),
                      "request": {"intent": p.intent, "title": t, "room": p.room, "quality": p.quality}}
                     for t in picks],
        )

    async def _copies(self, row: dict) -> list[dict]:
        """The versions of this title (4K remux, 1080p remux, encode...), best
        first, from the MCP server; [] when there is only one copy."""
        if len(self.rows_by_tmdb.get((row.get("tmdb_id"), row.get("media_type"))) or []) < 2:
            return []
        res = await self.tool("get_versions", {"rating_key": str(row["rating_key"])})
        vs = res.get("versions") or []
        return vs if len({v.get("rating_key") for v in vs}) > 1 else []

    # ------------------------------------------------------------ library

    async def _have_reply(self, title: str, row: dict) -> Reply:
        rows = self.rows_by_title.get(title) or [row]
        shown = match.split_title(title)
        vs = await self._copies(row)
        if vs:
            return Reply(
                f"Yes, we have {shown} in {_join([v.get('quality') or 'another version' for v in vs])}.",
                intent="have",
                choices=[{"label": f"Play {_version_label(v, vs)}",
                          "request": {"intent": "play", "title": title, "rating_key": v["rating_key"],
                                      "versioned": True}} for v in vs[:4]],
            )
        return Reply(
            f"Yes, we have {shown}.", intent="have",
            choices=[{"label": f"Play {shown}", "request": {"intent": "play", "title": title}}],
        )

    async def _not_in_library(self, spoken: str, intent: str, owner: bool) -> Reply:
        found = await self.tool("find_title", {"query": spoken, "check_library": False})
        results = found.get("results") or []
        if not results:
            return Reply(f"I couldn't find {spoken} in the library or on TMDb.", intent=intent, ok=False)
        top = results[0]
        word = "No," if intent == "have" else "I couldn't find that in the library."
        return Reply(
            f"{word} {top['title']} isn't in the library.{' Want me to download it?' if owner else ''}",
            intent=intent, heading="Not in your library",
            items=[{"title": top["title"], "year": top.get("year"), "media_type": top.get("media_type")}],
            choices=[{"label": f"Download {_label(r['title'], r.get('year'), r.get('media_type'))}",
                      "request": {"intent": "download", "tmdb_id": r["tmdb_id"], "media_type": r["media_type"],
                                  "title": r["title"], "year": r.get("year")}}
                     for r in results[:3] if owner and r.get("tmdb_id")],
        )

    async def _play(self, title: str, row: dict, room: Optional[str], mode: str,
                    quality: Optional[str] = None, versioned: bool = False) -> Reply:
        room = room or self.default_room
        shown = match.split_title(title)
        if not versioned:
            vs = await self._copies(row)
            if vs:
                fits = _fit_quality(vs, quality)
                if len(fits) == 1:
                    row = {**row, **{k: v for k, v in (self._row_by_key(fits[0]["rating_key"]) or {}).items()},
                           "rating_key": fits[0]["rating_key"]}
                else:
                    opts = fits or vs
                    return Reply(
                        f"Which version of {shown}: {_join([_version_label(v, opts) for v in opts[:4]], 'or')}?",
                        intent=mode,
                        choices=[{"label": _version_label(v, opts),
                                  "request": {"intent": mode, "title": title, "room": room,
                                              "rating_key": v["rating_key"], "versioned": True}}
                                 for v in opts[:4]],
                    )
        if not room and len(self.rooms) > 1:
            return Reply(
                f"Which room should I play {shown} in?", intent=mode,
                choices=[{"label": r, "request": {"intent": "play_room", "title": title, "room": r, "mode": mode,
                                                  "rating_key": row.get("rating_key"), "versioned": True}}
                         for r in self.rooms],
            )
        args: dict[str, Any] = {"rating_key": str(row["rating_key"]),
                                "shuffle": mode == "shuffle", "resume": mode == "resume"}
        if room:
            args["room"] = room
        if row.get("media_type") in ("show", "movie"):
            args["media_type"] = "tv" if row["media_type"] == "show" else "movie"
        res = await self.tool("play", args)
        where = res.get("room") or room
        if not res.get("success", True):
            return Reply(f"I couldn't play {shown}: {res.get('message') or 'the TV did not respond'}.",
                         intent=mode, ok=False)
        verb = {"shuffle": "Shuffling", "resume": "Resuming"}.get(mode, "Playing")
        # done: the action happened, so the orb says so and closes.
        return Reply(f"{verb} {shown}{' in the ' + where if where else ''}.", intent=mode, done=True)

    async def _details(self, title: str, year: Any, media_type: Optional[str], owner: bool) -> Reply:
        found = await self.tool("find_title", {"query": match.split_title(title), "check_library": True,
                                               **({"media_type": "tv" if media_type == "show" else "movie"}
                                                  if media_type else {})})
        results = found.get("results") or []
        if not results:
            return Reply(f"I couldn't find anything about {title}.", intent="details", ok=False)
        want = match.norm_title(title)
        pick = next((r for r in results if match.norm_title(r["title"]) == want
                     and (not year or not r.get("year") or abs(int(r["year"]) - int(year)) <= 1)), results[0])
        d = await self.tool("get_title_details", {"tmdb_id": pick["tmdb_id"], "media_type": pick["media_type"]})
        bits = [d.get("title") or pick["title"]]
        yr = str(d.get("release_date") or d.get("first_air_date") or "")[:4]
        if yr:
            bits[0] += f" ({yr})"
        say = f"{bits[0]}. {_first_sentence(d.get('overview', ''))}".strip()
        if d.get("directors"):
            say += f" Directed by {_join(d['directors'][:2])}."
        if d.get("in_library"):
            say += " It's in your library."
        item = {"title": d.get("title") or pick["title"], "year": yr or None, "media_type": pick["media_type"],
                "overview": d.get("overview"), "genres": d.get("genres"),
                "cast": [c.get("name") for c in d.get("cast") or []][:5], "rating": d.get("vote_average")}
        choices = []
        if owner and not d.get("in_library"):
            choices.append({"label": f"Download {item['title']}",
                            "request": {"intent": "download", "tmdb_id": pick["tmdb_id"],
                                        "media_type": pick["media_type"], "title": item["title"], "year": yr}})
        return Reply(say, intent="details", items=[item], choices=choices)

    # ------------------------------------------------------------ downloads

    async def _download_search(self, spoken: str, season: Optional[int]) -> Reply:
        found = await self.tool("find_title", {"query": spoken, "check_library": True,
                                               **({"media_type": "tv"} if season else {})})
        results = [r for r in found.get("results") or [] if r.get("tmdb_id")]
        if not results:
            return Reply(f"I couldn't find {spoken} on TMDb.", intent="download", ok=False)
        top = results[0]
        exact = match.norm_title(top["title"]) == match.norm_title(spoken)
        runner_same = len(results) > 1 and match.norm_title(results[1]["title"]) == match.norm_title(top["title"])
        if exact and not runner_same:
            if top.get("in_library") and not season:
                return Reply(f"We already have {top['title']}.", intent="download",
                             choices=[{"label": f"Play {top['title']}",
                                       "request": {"intent": "play", "title": self._library_title(top)}}]
                             if self._library_title(top) else [])
            return await self._download({**top, "season": season})
        return Reply(
            "Which one should I download?", intent="download",
            choices=[{"label": _label(r["title"], r.get("year"), r.get("media_type")) + (" · in library" if r.get("in_library") else ""),
                      "request": {"intent": "download", "tmdb_id": r["tmdb_id"], "media_type": r["media_type"],
                                  "title": r["title"], "year": r.get("year"), "season": season}}
                     for r in results[:4]],
        )

    def _library_title(self, tmdb_row: dict) -> Optional[str]:
        want = match.norm_title(tmdb_row["title"])
        for t in self.rows_by_title:
            if match.norm_title(t) == want:
                return t
        return None

    async def _download(self, req: dict) -> Reply:
        args: dict[str, Any] = {"media_type": req["media_type"], "title": req["title"], "tmdb_id": int(req["tmdb_id"])}
        year = str(req.get("year") or "")[:4]
        if year.isdigit():
            args["year"] = int(year)
        if req.get("season") and req["media_type"] == "tv":
            args["season"] = int(req["season"])
        res = await self.tool("request_download", args)
        what = req["title"] + (f" season {args['season']}" if "season" in args else "")
        if not res.get("success"):
            return Reply(f"I couldn't download {what}: {res.get('message') or 'the request failed'}.",
                         intent="download", ok=False)
        return Reply(
            res.get("message") or f"Downloading {what}.",
            intent="download", items=[{"title": req["title"], "year": year or None, "media_type": req["media_type"]}],
        )

    async def _downloads(self) -> Reply:
        d = await self.tool("get_downloads")
        rows = d.get("downloads") or []
        if not rows:
            return Reply("Nothing is downloading right now.", intent="downloads")
        parts = []
        for r in rows[:3]:
            eta = f", {r['eta']} left" if r.get("eta") and r.get("status") != "stalled" else ""
            state = " (stalled)" if r.get("status") == "stalled" else ""
            parts.append(f"{r['title']} is {round(r.get('progress_pct') or 0)}% done{eta}{state}")
        more = f" Plus {len(rows) - 3} more." if len(rows) > 3 else ""
        n = len(rows)
        return Reply(f"{n} download{'s' if n != 1 else ''}. {_join(parts)}.{more}", intent="downloads",
                     heading="Downloading",
                     items=[{"title": r["title"], "subtitle": f"{round(r.get('progress_pct') or 0)}%"
                             + (f" · {r['eta']}" if r.get("eta") else "")} for r in rows[:10]])

    # ------------------------------------------------------------ other reads

    async def _watchlist(self) -> Reply:
        w = await self.tool("get_watchlist")
        movies, tv = w.get("movies") or [], w.get("tv") or []
        if not movies and not tv:
            return Reply("The watchlist is empty.", intent="watchlist")
        today = dt.date.today()
        soon = sorted((m for m in movies if str(m.get("digital_release_date") or "")[:10] >= today.isoformat()),
                      key=lambda m: m["digital_release_date"])[:3]
        say = f"You're waiting on {len(movies)} movie{'s' if len(movies) != 1 else ''}"
        say += f" and {len(tv)} show{'s' if len(tv) != 1 else ''}." if tv else "."
        if soon:
            say += " Coming soonest: " + _join([f"{m['title']} {_day(m['digital_release_date'], today)}" for m in soon]) + "."
        items = [{"title": m["title"], "year": m.get("year"), "media_type": "movie",
                  "subtitle": m.get("digital_release_label") or m.get("digital_release_date")} for m in movies[:12]]
        items += [{"title": s["title"], "year": s.get("year"), "media_type": "show",
                   "subtitle": str(s.get("premiere_date") or "")[:10]} for s in tv[:6]]
        return Reply(say, intent="watchlist", heading="Watchlist", items=items)

    async def _calendar(self) -> Reply:
        c = await self.tool("get_tv_calendar", {"days": 7, "limit": 30})
        eps = c.get("episodes") or []
        if not eps:
            return Reply("Nothing new on TV this week.", intent="calendar")
        today = dt.date.today()
        parts = [f"{e['series_title']} {_day(e.get('air_date_local') or e.get('air_date_utc'), today)}" for e in eps[:4]]
        return Reply(f"{len(eps)} new episode{'s' if len(eps) != 1 else ''} this week, including {_join(parts)}.",
                     intent="calendar", heading="This week on TV",
                     items=[{"title": e["series_title"],
                             "subtitle": f"S{e.get('season')}E{e.get('episode')} · "
                                         f"{_day(e.get('air_date_local') or e.get('air_date_utc'), today)}"}
                            for e in eps[:12]])

    async def _recent(self) -> Reply:
        r = await self.tool("get_recently_added", {"limit": 8})
        rows = r.get("results") or []
        if not rows:
            return Reply("Nothing has been added recently.", intent="recent")
        return Reply("Recently added: " + _join([x["title"] for x in rows[:4]]) + ".", intent="recent",
                     heading="Recently added",
                     items=[{"title": x["title"], "year": x.get("year"), "media_type": x.get("media_type")} for x in rows])
