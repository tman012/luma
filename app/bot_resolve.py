"""Voice title/version resolution for the Luma Bot API.

Turns a spoken title into either a single ready-to-play copy or a list of
title/version candidates for Home Assistant to clarify. This module never
starts playback.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.fast_search import fuzzy_match_score, normalize_text

# Libraries, preferred first, for version ordering and spoken format hints.
LIBRARY_ORDER = ("4K Movies", "Full Rips", "Recently Released", "Movies")
_FORMAT_LIBRARIES = {
    "4k": ("4K Movies",),
    "remux": ("Full Rips",),
    "full_rip": ("Full Rips",),
    "1080p": ("Full Rips", "Recently Released"),
}
# Longer patterns first so "full rips" wins over a stray word.
_FORMAT_PATTERNS: Sequence[Tuple[re.Pattern, str]] = (
    (re.compile(r"\b(?:in\s+)?4\s*k(?:\s+movies?)?\b", re.I), "4k"),
    (re.compile(r"\bfull\s*rips?\b", re.I), "full_rip"),
    (re.compile(r"\bremux(?:es)?\b", re.I), "remux"),
    (re.compile(r"\b1080\s*p\b", re.I), "1080p"),
)
_YEAR_RE = re.compile(r"\b(?:from\s+)?((?:19|20)\d{2})\b", re.I)
_PART_ONE_REST = re.compile(r"^part\s+(one|1|i)\b", re.I)

STRONG_KINDS = frozenset({"exact", "part_one", "prefix", "token"})


def parse_voice_query(title: str) -> Dict[str, Any]:
    """Strip optional year and format hint from a spoken title."""
    raw = (title or "").strip()
    rest = raw
    format_hint = None
    for pattern, hint in _FORMAT_PATTERNS:
        if pattern.search(rest):
            format_hint = hint
            rest = pattern.sub(" ", rest)
            break
    rest = " ".join(rest.split())
    year = None
    # Prefer a trailing year ("Dune 2021", "Dune 2021 in 4k" after strip).
    year_matches = list(_YEAR_RE.finditer(rest))
    if year_matches:
        last = year_matches[-1]
        # Only treat it as a year filter if it is at the end or the last token.
        after = rest[last.end():].strip(" ,.-")
        before = " ".join(rest[:last.start()].split())
        if not after and before:
            year = int(last.group(1))
            rest = before
        elif not after:
            rest = last.group(1)   # nothing but the year: the title itself ("1917", "2012")
    return {
        "raw": raw,
        "query": rest or raw,
        "year": year,
        "format_hint": format_hint,
        "libraries": _FORMAT_LIBRARIES.get(format_hint) if format_hint else None,
    }


def year_in_title(parsed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The same request with its year read as part of the title ("Blade Runner 2049"), or None when it has no year."""
    if not parsed.get("year"):
        return None
    return {**parsed, "query": f"{parsed['query']} {parsed['year']}", "year": None}


def titles_with_year(items: Sequence[Dict[str, Any]], year: int) -> List[Dict[str, Any]]:
    return [i for i in items if str(year) in normalize_text(i.get("title") or "").split()]


def version_label(library: str) -> str:
    name = (library or "").strip() or "the library"
    return name


def tts_title(title: str) -> str:
    text = (title or "").strip()
    text = text.replace("&", "and")
    text = re.sub(r"[!]+$", "", text).strip()
    return text


def work_label(title: str, year: Optional[int]) -> str:
    name = tts_title(title)
    if year:
        return f"{name} from {year}"
    return name


def _library_rank(library: str) -> int:
    name = (library or "").strip()
    try:
        return LIBRARY_ORDER.index(name)
    except ValueError:
        return len(LIBRARY_ORDER)


def _library_allowed(library: str, allowed: Optional[Sequence[str]]) -> bool:
    if not allowed:
        return True
    name = (library or "").strip().lower()
    return any(name == a.lower() for a in allowed)


def match_kind(query: str, title: str) -> str:
    """Classify how a title relates to the (already stripped) spoken query."""
    q_norm = normalize_text(query or "")
    t_norm = normalize_text(title or "")
    if not q_norm or not t_norm:
        return "weak"
    if t_norm == q_norm:
        return "exact"
    q_tokens = q_norm.split()
    t_tokens = t_norm.split()
    if t_norm.startswith(q_norm + " ") or t_norm.startswith(q_norm + ":"):
        rest = t_norm[len(q_norm):].lstrip(" :")
        if _PART_ONE_REST.match(rest):
            return "part_one"
        return "prefix"
    if q_tokens and t_tokens[: len(q_tokens)] == q_tokens:
        rest_tokens = t_tokens[len(q_tokens):]
        if rest_tokens and rest_tokens[0] == "part" and len(rest_tokens) > 1 and rest_tokens[1] in {"one", "1", "i"}:
            return "part_one"
        return "prefix"
    if q_tokens and all(tok in t_tokens for tok in q_tokens):
        return "token"
    # Fuzzy fallback — used only as a weak signal, not "strong".
    score, typ = fuzzy_match_score(query, title, q_norm, t_norm)
    if typ in {"exact", "prefix"}:
        return typ
    if score >= 0.85:
        return "token"
    return "weak"


def _kind_tier(kind: str) -> int:
    return {"part_one": 0, "exact": 1, "prefix": 2, "token": 3, "weak": 4}.get(kind, 5)


def _as_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _item_fields(item: Dict[str, Any]) -> Dict[str, Any]:
    title = item.get("title") or ""
    year = _as_int(item.get("year"))
    media_type = (item.get("media_type") or item.get("type") or "movie")
    if media_type in ("tv", "series"):
        media_type = "show"
    library = item.get("library_name") or item.get("section_name") or item.get("library") or ""
    rk = item.get("rating_key") or item.get("ratingKey")
    return {
        "title": title,
        "year": year,
        "media_type": "show" if media_type == "show" else "movie",
        "library": library,
        "rating_key": str(rk) if rk is not None else "",
        "viewCount": _as_int(item.get("viewCount")) or 0,
        "tmdb_id": item.get("tmdb_id"),
    }


def _work_key(fields: Dict[str, Any]) -> Tuple[str, str, Optional[int]]:
    return (
        fields["media_type"],
        normalize_text(fields["title"]),
        fields["year"],
    )


def group_works(items: Iterable[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Group library copies of the same work and score each group against query."""
    groups: Dict[Tuple[str, str, Optional[int]], Dict[str, Any]] = {}
    order: List[Tuple[str, str, Optional[int]]] = []
    for index, item in enumerate(items):
        fields = _item_fields(item)
        if not fields["title"] or not fields["rating_key"]:
            continue
        key = _work_key(fields)
        if key not in groups:
            kind = match_kind(query, fields["title"])
            groups[key] = {
                "title": fields["title"],
                "year": fields["year"],
                "media_type": fields["media_type"],
                "label": work_label(fields["title"], fields["year"]),
                "kind": kind,
                "viewCount": fields["viewCount"],
                "first_index": index,
                "versions": [],
            }
            order.append(key)
        work = groups[key]
        work["viewCount"] = max(work["viewCount"], fields["viewCount"])
        work["versions"].append({
            "rating_key": fields["rating_key"],
            "library": fields["library"],
            "label": version_label(fields["library"]),
        })
    works: List[Dict[str, Any]] = []
    for key in order:
        work = groups[key]
        work["versions"].sort(key=lambda v: (_library_rank(v["library"]), v["library"], v["rating_key"]))
        works.append(work)
    return works


def _filter_versions(work: Dict[str, Any], allowed: Optional[Sequence[str]]) -> Optional[Dict[str, Any]]:
    if not allowed:
        return work
    versions = [v for v in work["versions"] if _library_allowed(v["library"], allowed)]
    if not versions:
        return None
    filtered = dict(work)
    filtered["versions"] = versions
    return filtered


def order_works(works: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Part One / remake first, then exact older titles, then other sequels."""
    return sorted(
        works,
        key=lambda w: (
            _kind_tier(w.get("kind") or "weak"),
            -int(w.get("viewCount") or 0),
            -(w.get("year") or 0),
            int(w.get("first_index") or 0),
        ),
    )


def _strong_works(works: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    strong = [w for w in works if (w.get("kind") or "weak") in STRONG_KINDS]
    return strong or list(works)


def decide_candidates(
    items: Sequence[Dict[str, Any]],
    query: str,
    *,
    year: Optional[int] = None,
    libraries: Optional[Sequence[str]] = None,
    shuffle: bool = False,
    media_type: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Filter, group, and order works for a spoken query."""
    hint = (media_type or "").lower().strip()
    if hint in ("tv", "series"):
        hint = "show"
    if shuffle and not hint:
        hint = "show_preferred"

    filtered_items: List[Dict[str, Any]] = []
    for item in items:
        fields = _item_fields(item)
        if year is not None and fields["year"] != year:
            continue
        if hint in ("show", "movie") and fields["media_type"] != hint:
            continue
        if libraries and not _library_allowed(fields["library"], libraries):
            continue
        filtered_items.append(item)

    # Shuffle: if any shows survived (or would match), drop movies.
    if hint == "show_preferred":
        show_items = [i for i in filtered_items if _item_fields(i)["media_type"] == "show"]
        if show_items:
            filtered_items = show_items

    works = group_works(filtered_items, query)
    if libraries:
        works = [w for w in (_filter_versions(w, libraries) for w in works) if w]
    return order_works(works)


def resolve_candidates(
    items: Sequence[Dict[str, Any]],
    title: str,
    *,
    shuffle: bool = False,
    media_type: Optional[str] = None,
    parsed: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a resolver payload (no room / message wrapping)."""
    parsed = parsed or parse_voice_query(title)
    query = parsed.get("query") or (title or "").strip()
    works = decide_candidates(
        items,
        query,
        year=parsed.get("year"),
        libraries=parsed.get("libraries"),
        shuffle=shuffle,
        media_type=media_type,
    )
    if not works:
        return {"status": "not_found", "candidates": [], "query": query, "parsed": parsed}

    strong = _strong_works(works)
    # Unambiguous if exactly one *strong* work (weak leftovers like
    # "The Blues Brothers" for "blues clues" are ignored).
    if len(strong) == 1:
        chosen = strong[0]
        versions = chosen["versions"]
        if len(versions) == 1:
            return {
                "status": "ready",
                "candidates": [chosen],
                "chosen": chosen,
                "version": versions[0],
                "query": query,
                "parsed": parsed,
            }
        return {
            "status": "clarify",
            "candidates": [chosen],
            "query": query,
            "parsed": parsed,
        }
    return {
        "status": "clarify",
        "candidates": strong,
        "query": query,
        "parsed": parsed,
    }


def public_candidate(work: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": work.get("title"),
        "year": work.get("year"),
        "media_type": work.get("media_type"),
        "label": work.get("label"),
        "versions": [
            {
                "rating_key": v.get("rating_key"),
                "library": v.get("library"),
                "label": v.get("label"),
            }
            for v in (work.get("versions") or [])
        ],
    }


def clarify_message(works: Sequence[Dict[str, Any]]) -> str:
    if not works:
        return "I couldn't find that in your library."
    if len(works) == 1:
        work = works[0]
        labels = [v.get("label") or v.get("library") for v in work.get("versions") or []]
        labels = [l for l in labels if l]
        if len(labels) == 1:
            return f"I have {work.get('label')} in {labels[0]}."
        if len(labels) == 2:
            return f"I have {work.get('label')} in {labels[0]} and {labels[1]}."
        listed = ", ".join(labels[:-1]) + f", and {labels[-1]}"
        return f"I have {work.get('label')} in {listed}."
    labels = [w.get("label") for w in works if w.get("label")]
    if len(labels) == 2:
        return f"I found a few matches: {labels[0]} and {labels[1]}."
    listed = ", ".join(labels[:-1]) + f", and {labels[-1]}"
    return f"I found a few matches: {listed}."


def ready_message(work: Dict[str, Any], version: Dict[str, Any], room_name: str, *, playing: bool) -> str:
    label = work.get("label") or work.get("title") or "that"
    room = room_name or "that room"
    lib = version.get("label") or version.get("library")
    verb = "Playing" if playing else "Ready to play"
    if work.get("media_type") == "show":
        return f"{verb} {label} in {room}."
    if lib:
        return f"{verb} {label} in {room}, {lib} version."
    return f"{verb} {label} in {room}."
