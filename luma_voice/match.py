"""Fixed-phrase understanding for Luma voice: transcript -> intent, title, room.

No AI. Tolerant of speech-recognition slips:
  - mis-heard or glued command words ("Clay jaws", "playand or", "Resumed ...")
  - titles that sound right but are spelled wrong ("Kataka" -> Gattaca),
    matched by spelling AND by sound (metaphone) against the library
  - stylised titles (Se7en, WALL·E, Alien³, 11.22.63)
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional

import jellyfish
from rapidfuzz import fuzz, process

ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t"})


def words_to_digits(s: str) -> str:
    out, toks, i = [], s.split(), 0
    while i < len(toks):
        t = toks[i]
        if t in TENS:
            n = TENS[t]
            if i + 1 < len(toks) and toks[i + 1] in ONES and ONES[toks[i + 1]] < 10:
                n += ONES[toks[i + 1]]
                i += 1
            out.append(str(n))
        elif t in ONES:
            out.append(str(ONES[t]))
        else:
            out.append(t)
        i += 1
    return " ".join(out)


def basic(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def split_title(title: str) -> str:
    """Display form: 'Bluey (2018)' -> 'Bluey' (Plex keeps years in some titles)."""
    t = re.sub(r"\s*[\(\[]\d{4}[\)\]]\s*$", "", title or "").strip()
    return t or (title or "")


ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8"}


def norm_title(s: str, numbers: bool = True) -> str:
    s = re.sub(r"\s*[\(\[]\d{4}[\)\]]\s*$", "", s or "")
    s = basic(s)
    s = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", s)
    if numbers:
        s = " ".join(ROMAN.get(t, t) if i else t for i, t in enumerate(s.split()))
        s = words_to_digits(s)
    return re.sub(r"^(the|a|an) ", "", s).strip()


def query_variants(spoken: str) -> list[str]:
    """Ways a spoken title may be written: 'seven' (Se7en) vs '7', and a
    trailing 'to/too/for' that was really a sequel number."""
    out = [norm_title(spoken), norm_title(spoken, numbers=False)]
    m = re.match(r"^(.*\S)\s+(to|too|for)$", out[0])
    if m:
        out.append(f"{m.group(1)} {'4' if m.group(2) == 'for' else '2'}")
    return [v for i, v in enumerate(out) if v and v not in out[:i]]


def phonetic(s: str) -> str:
    return "".join(t if t.isdigit() else jellyfish.metaphone(t) for t in s.split())


# ------------------------------------------------------------------ intents

INTENT_VERBS = {
    "play": ["play", "playing", "put on", "watch", "start"],
    "shuffle": ["shuffle", "shuffled"],
    "resume": ["resume", "resumed", "continue", "keep watching"],
    "download": ["download", "get", "grab", "add", "request"],
    "details": ["tell me about", "what is", "what s", "who is in", "info on"],
}
VERB_LIST = [(v, k) for k, vs in INTENT_VERBS.items() for v in vs]
SINGLE_VERBS = sorted({v for v, _ in VERB_LIST if " " not in v}, key=len, reverse=True)

FIXED = [  # whole-sentence intents with no title
    ("downloads", r"\b(what s|what is|whats|show me|how s|how are)\b.*\bdownload(ing|s)?\b|\bdownload(s)? status\b"),
    ("watchlist", r"\bwatch ?list\b|\bwaiting (on|for)\b"),
    ("calendar", r"\b(on tv|tv (this|next) week|airing|new episodes?|tv calendar|what s on)\b"),
    ("recent", r"\b(what s new|recently added|new (movies|shows|stuff)|latest)\b"),
]


@dataclass
class Parsed:
    intent: Optional[str]
    title_text: Optional[str] = None
    room: Optional[str] = None
    season: Optional[int] = None
    media_hint: Optional[str] = None
    quality: Optional[str] = None   # "4k", "1080", "remux" or "encode" when said


def _unglue(t: str) -> str:
    """'playand or' -> 'play and or', 'isseverance' -> 'is severance'."""
    first, _, rest = t.partition(" ")
    for v in SINGLE_VERBS + ["is"]:
        if first.startswith(v) and len(first) > len(v) + 2 and first not in ONES:
            return f"{v} {first[len(v):]} {rest}".strip()
    return t


def _leading_verb(t: str):
    """Return (intent, remainder) for a (possibly mis-heard) leading command."""
    for v, intent in sorted(VERB_LIST, key=lambda x: -len(x[0])):
        if t == v or t.startswith(v + " "):
            return intent, t[len(v):].strip()
    first, _, rest = t.partition(" ")
    best = process.extractOne(first, SINGLE_VERBS, scorer=fuzz.ratio)
    if best and best[1] >= 72 and rest:              # "clay jaws", "flay ..."
        return dict(VERB_LIST)[best[0]], rest
    return None, t


# "in 4K", "the remux", "1080p version"... said anywhere in the command.
QUALITY = re.compile(r"(?:\bin\s+)?(?:the\s+)?\b(4\s?k|four\s?k|uhd|ultra\s?hd|2160\s?p?|1080\s?p?|"
                     r"ten\s?eighty(?:\s?p)?|remux|full\s?rip|encode|encoded)(?:\s+(?:version|copy|one))?\b")


def _quality(word: str) -> str:
    w = word.replace(" ", "")
    if w in ("4k", "fourk", "uhd", "ultrahd") or w.startswith("2160"):
        return "4k"
    if w.startswith("1080") or w.startswith("teneighty"):
        return "1080"
    return "encode" if w.startswith("encode") else "remux"


def parse(text: str, rooms: Iterable[str]) -> Parsed:
    t = _unglue(basic(text))
    found = [_quality(m.group(1)) for m in QUALITY.finditer(t)]
    t = re.sub(r"\s+", " ", QUALITY.sub(" ", t)).strip()
    p = _parse(t, rooms)
    if found:
        p.quality = "4k" if "4k" in found else found[0]
    return p


def _parse(t: str, rooms: Iterable[str]) -> Parsed:
    rooms = list(rooms)
    room = None
    room_names = {basic(r): r for r in rooms}
    m = re.search(r"\s+(?:in|on|to) (?:the )?((?:\w+ ){0,2}\w+)$", t)
    if m:
        best = process.extractOne(m.group(1), list(room_names), scorer=fuzz.ratio)
        if best and best[1] >= 75:
            room, t = room_names[best[0]], t[: m.start()].strip()
    for intent, pat in FIXED:
        if re.search(pat, t) and not re.match(r"^(do we have|have we got|play|download)\b", t):
            return Parsed(intent, room=room)
    season = None
    sm = re.search(r"\s+season (\d+|\w+)$", t)
    if sm:
        val = words_to_digits(sm.group(1))
        if val.isdigit():
            season, t = int(val), t[: sm.start()].strip()
    m = re.match(r"^(?:\w+\s+)?(?P<t>.+?)\s+in (?:the|our|my) (?:library|collection|plex)$", t)
    if m:
        return Parsed("have", m.group("t"), room, season)
    m = re.match(r"^(?:do we have|have we got|do we own|is there|have we|got|can i watch|can we watch)\s+(?P<t>.+)$", t)
    if m:
        return Parsed("have", m.group("t"), room, season)
    m = re.match(r"^(?:\w+\s+)?me about\s+(?P<t>.+)$", t)       # "tell/how me about"
    if m:
        return Parsed("details", m.group("t"), room, season)
    intent, rest = _leading_verb(t)
    if intent and rest:
        return Parsed(intent, rest, room, season)
    if room:   # "<garbled verb> <title> in the basement" is almost always play
        words = t.split()
        return Parsed("play", " ".join(words[1:]) if len(words) > 1 else t, room, season)
    return Parsed(None, t, room, season)


# ------------------------------------------------------------------ titles

class TitleIndex:
    def __init__(self, titles: Iterable[str]):
        self.by_norm: dict[str, str] = {}
        # "the office" -> ["The Office", "The Office (US)"]: titles that only
        # differ by a trailing "(US)", "(UK)", "(2005)" ... When someone says
        # just the shared part, they could mean any of them, so Luma asks.
        self.by_base: dict[str, list[str]] = {}
        for t in titles:
            n = norm_title(t)
            if n:
                self.by_norm.setdefault(n, t)
                base = norm_title(re.sub(r"\s*\([^)]*\)\s*$", "", t))
                if base:
                    group = self.by_base.setdefault(base, [])
                    if t not in group:
                        group.append(t)
                leet = n.translate(LEET)
                if leet != n:                                 # se 7 en -> "seten" ~ "seven"
                    self.by_norm.setdefault(leet.replace(" ", ""), t)
        self.keys = list(self.by_norm)
        self.nospace = [k.replace(" ", "") for k in self.keys]
        self.phon = [phonetic(k) for k in self.keys]

    def candidates(self, spoken: str, limit: int = 3) -> list[tuple[str, float]]:
        """Best library titles for a spoken title, highest score first."""
        scores: dict[int, float] = {}
        for q in query_variants(spoken):
            group = self.by_base.get(q) or []
            if len(group) > 1:
                exact = self.by_norm.get(q)
                ordered = ([exact] if exact in group else []) + [t for t in group if t != exact]
                return [(t, 100.0) for t in ordered[:max(limit, 4)]]
            if q in self.by_norm:
                return [(self.by_norm[q], 100.0)]
            qn, qp = q.replace(" ", ""), phonetic(q)
            cand = {i for _, _, i in process.extract(q, self.keys, scorer=fuzz.ratio, limit=15)}
            cand |= {i for _, _, i in process.extract(qn, self.nospace, scorer=fuzz.ratio, limit=15)}
            if len(qp) >= 2:
                cand |= {i for _, _, i in process.extract(qp, self.phon, scorer=fuzz.ratio, limit=15)}
            for i in cand:
                text = max(fuzz.ratio(q, self.keys[i]), fuzz.ratio(qn, self.nospace[i]))
                phon = fuzz.ratio(qp, self.phon[i]) if len(qp) >= 2 and len(self.phon[i]) >= 2 else 0
                # Sound only helps when the spelling is at least loosely close.
                s = text if text < 55 else max(text, (text + phon) / 2)
                if phon == 100 and len(qp) >= 3:
                    # Same sound, different spelling ("Kitaka" / Gattaca): good
                    # enough to offer as a choice, never to act on alone.
                    s = max(s, min(AUTO - 5, (text + 2 * phon) / 3))
                # A number said aloud must match: "Babylon 5" is not "Babylon",
                # "Dune Part 2" is not "Dune Part 1".
                if set(re.findall(r"\d+", q)) != set(re.findall(r"\d+", self.keys[i])):
                    s -= 15
                scores[i] = max(scores.get(i, 0.0), s)
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        seen, out = set(), []
        for i, s in ranked:
            title = self.by_norm[self.keys[i]]
            if title not in seen:
                seen.add(title)
                out.append((title, s))
            if len(out) == limit:
                break
        return out

    def snap(self, spoken: str, threshold: float = 74) -> tuple[Optional[str], float]:
        c = self.candidates(spoken, 1)
        if not c:
            return None, 0.0
        return (c[0][0], c[0][1]) if c[0][1] >= threshold else (None, c[0][1])


AUTO = 90       # act straight away at or above this score
ASK = 70        # between ASK and AUTO: "Did you mean ...?" with the top choices


def decide(cands: list[tuple[str, float]]) -> tuple[str, list[str]]:
    """'act' (one clear title), 'ask' (show choices) or 'miss'."""
    if not cands or cands[0][1] < ASK:
        return "miss", []
    top = cands[0][1]
    runner = cands[1][1] if len(cands) > 1 else 0
    # Act only on one clear winner: an exact match beats near misses, but two
    # exact matches ("The Office" / "The Office (US)") always ask.
    if top >= AUTO and ((top == 100 and runner < 100) or top - runner >= 5):
        return "act", [cands[0][0]]
    return "ask", [t for t, s in cands if s >= ASK]
