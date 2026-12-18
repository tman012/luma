"""Release filters for movie grabs (Settings > Movies > Release filters).

Blocks unwanted release types (hardcoded subtitles like HC/KORSUB, CAM/TS/Screener, 3D, upscaled,
samples/extras, foreign/non-English, x265/HEVC, Dolby Vision without HDR10 fallback, AV1) plus
custom must-not-contain and must-contain keyword lists.

Short or ambiguous tags (HC, CAM, TS, TC, 3D, SBS, AV1, DV, SAMPLE) are matched in the release
tail (after the year or resolution, or a leading 'HC.' prefix) so ordinary movie titles are never
false-matched; unambiguous tags (KORSUB, HARDSUB, HARDCODED, HDCAM, HDTS, TELESYNC, HSBS, etc.)
match anywhere in the release title.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

FLAGS: Tuple[str, ...] = (
    'reject_hardcoded_subs',
    'reject_cam_ts',
    'reject_3d',
    'reject_upscaled',
    'reject_samples',
    'reject_non_english',
    'reject_x265',
    'reject_dv_only',
    'reject_av1',
)

DEFAULTS: Dict[str, Any] = {
    'reject_hardcoded_subs': True,
    'reject_cam_ts': True,
    'reject_3d': True,
    'reject_upscaled': True,
    'reject_samples': True,
    'reject_non_english': False,
    'reject_x265': False,
    'reject_dv_only': False,
    'reject_av1': False,
    'must_not_contain': [],
    'must_contain': [],
}

MAX_BLOCKED_TERMS = 40
MAX_REQUIRED_TERMS = 20
MAX_TERM_LEN = 60

_CTRL_RE = re.compile(r'[\x00-\x1f\x7f]')
_SEP_RE = re.compile(r'[._()\[\]{}\-]+')
_TAIL_START = re.compile(r'\b(?:(?:19|20)\d{2}|2160p|1080[pi]|720p|576[pi]|480[pi])\b', re.I)

# --- Built-in release tag patterns ---------------------------------------------------------------

_HC_ANY = re.compile(
    r'\b(?:korsub|hardsub(?:bed)?|hardcoded|hc[\s._-]*(?:rip|web|hdrip|hd|sub|subs)|'
    r'hcsubs?|chnsub|engsubs?|subbed|vostfr)\b|^hc[._\s-]+',
    re.I,
)
_HC_TAIL = re.compile(r'\bhc\b', re.I)

_CAM_ANY = re.compile(
    r'\b(?:hdcam|camrip|hd[\s._-]?ts|hd[\s._-]?tc|telesync|telecine|workprint|'
    r'dvdscr|webscr|bdscr|screener|pdvd|tsrip|tcrip)\b',
    re.I,
)
_CAM_TAIL = re.compile(r'\b(?:cam|ts|tc|wp|scr|r5|r6)\b', re.I)

_3D_ANY = re.compile(
    r'\b(?:hsbs|half[\s._-]?sbs|full[\s._-]?sbs|hou|half[\s._-]?ou|half[\s._-]?tab|'
    r'3d[\s._-]?sbs|3d[\s._-]?ou|mvc)\b',
    re.I,
)
_3D_TAIL = re.compile(r'\b(?:3d|sbs)\b', re.I)

_UPSCALE_ANY = re.compile(
    r'\b(?:upscal(?:e|ed|ing)|ai[\s._-]?upscal(?:e|ed|ing)?|regrade|ai[\s._-]?remaster)\b',
    re.I,
)

_SAMPLE_TAIL = re.compile(r'\b(?:sample|trailer|extras|bonus|featurettes?)\b', re.I)

_FOREIGN_ANY = re.compile(
    r'\b(?:german|french|spanish|italian|russian|polish|turkish|dutch|danish|'
    r'swedish|norwegian|finnish|hindi|tamil|telugu|bengali|marathi|punjabi|'
    r'arabic|japanese|korean|chinese|mandarin|cantonese|portuguese|hebrew|'
    r'czech|hungarian|romanian|greek|ukrainian|bulgarian|croatian|serbian|'
    r'slovak|slovenian|multi|dual|vostfr|truefrench|dubbed|subfrench|subita|subspa)\b',
    re.I,
)

_X265_ANY = re.compile(r'\b(?:x\.?\s?265|h\.?\s?265|hevc)\b', re.I)

_DV_TAIL = re.compile(r'\b(?:dv|dovi|dolby[\s._-]?vision)\b', re.I)
_HDR_TAIL = re.compile(r'\b(?:hdr10\+?|hdr)\b', re.I)

_AV1_TAIL = re.compile(r'\bav1\b', re.I)


# --- Validation & normalization ------------------------------------------------------------------

def clean_terms(raw: Any, limit: int) -> Optional[List[str]]:
    """Validate and deduplicate a list of custom filter terms; None when invalid."""
    if not isinstance(raw, list) or len(raw) > limit:
        return None
    out: List[str] = []
    seen = set()
    for item in raw:
        if not isinstance(item, str):
            return None
        t = item.strip()
        if not t or len(t) > MAX_TERM_LEN or _CTRL_RE.search(t):
            return None
        key = t.casefold()
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def normalize(raw: Any) -> Dict[str, Any]:
    """Return a complete release_filters dict filled with DEFAULTS for any missing/invalid keys."""
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    if not isinstance(raw, dict):
        return out
    for k in FLAGS:
        if isinstance(raw.get(k), bool):
            out[k] = raw[k]
    mnc = clean_terms(raw.get('must_not_contain'), MAX_BLOCKED_TERMS)
    if mnc is not None:
        out['must_not_contain'] = mnc
    mc = clean_terms(raw.get('must_contain'), MAX_REQUIRED_TERMS)
    if mc is not None:
        out['must_contain'] = mc
    return out


def validate_patch(body: Any, current: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate a partial or full release_filters update against *current*.
    Returns (merged_dict, None) on success or (None, error_message) on failure."""
    if not isinstance(body, dict) or not body or set(body) - set(DEFAULTS):
        return None, 'Invalid'
    merged = normalize(current)
    for k, v in body.items():
        if k in FLAGS:
            if not isinstance(v, bool):
                return None, 'Invalid'
            merged[k] = v
        elif k == 'must_not_contain':
            terms = clean_terms(v, MAX_BLOCKED_TERMS)
            if terms is None:
                return None, 'Invalid'
            merged[k] = terms
        elif k == 'must_contain':
            terms = clean_terms(v, MAX_REQUIRED_TERMS)
            if terms is None:
                return None, 'Invalid'
            merged[k] = terms
    return merged, None


# --- Matching ------------------------------------------------------------------------------------

def _split_release(title: str) -> Tuple[str, str]:
    """(normalized_full, normalized_tail) with dots/underscores/brackets turned into spaces."""
    raw = str(title or '').strip()
    norm = ' ' + _SEP_RE.sub(' ', raw) + ' '
    m = _TAIL_START.search(norm)
    tail = norm[m.start():] if m else norm
    return norm, tail


def _term_matches(term: str, norm_full: str, raw_title: str) -> bool:
    """Case-insensitive token-boundary match (handles multi-word and punctuation-separated terms)."""
    norm_term = _SEP_RE.sub(' ', term.strip()).strip()
    if norm_term:
        pat = r'(?<![A-Za-z0-9])' + re.escape(norm_term) + r'(?![A-Za-z0-9])'
        if re.search(pat, norm_full, re.I):
            return True
    # Fallback for purely symbolic terms (e.g. '+' or '!')
    return not norm_term and term.strip().casefold() in raw_title.casefold()


_FLAG_CHECKS: Tuple[Tuple[str, str, Any], ...] = (
    ('reject_hardcoded_subs', 'Hardcoded subtitles', lambda raw, full, tail: bool(_HC_ANY.search(raw) or _HC_ANY.search(full) or _HC_TAIL.search(tail))),
    ('reject_cam_ts', 'CAM / Telesync', lambda _raw, full, tail: bool(_CAM_ANY.search(full) or _CAM_TAIL.search(tail))),
    ('reject_3d', '3D release', lambda _raw, full, tail: bool(_3D_ANY.search(full) or _3D_TAIL.search(tail))),
    ('reject_upscaled', 'Upscaled', lambda _raw, full, _tail: bool(_UPSCALE_ANY.search(full))),
    ('reject_samples', 'Sample / Extras', lambda _raw, _full, tail: bool(_SAMPLE_TAIL.search(tail))),
    ('reject_non_english', 'Non-English', lambda _raw, _full, tail: bool(_FOREIGN_ANY.search(tail))),
    ('reject_x265', 'x265 / HEVC', lambda _raw, full, _tail: bool(_X265_ANY.search(full))),
    ('reject_dv_only', 'Dolby Vision only', lambda _raw, _full, tail: bool(_DV_TAIL.search(tail) and not _HDR_TAIL.search(tail))),
    ('reject_av1', 'AV1', lambda _raw, _full, tail: bool(_AV1_TAIL.search(tail))),
)


def rejection_reasons(
    title: str,
    cfg: Optional[Dict[str, Any]] = None,
    *,
    ignore: Iterable[str] = (),
) -> List[str]:
    """List human-readable rejection reasons for *title* under *cfg* (empty list = allowed).
    When *cfg* is None, reads the saved Settings > Movies release_filters (falling back to DEFAULTS)."""
    resolved = active() if cfg is None else normalize(cfg)
    skip = set(ignore)
    raw = str(title or '').strip()
    if not raw:
        return []
    full, tail = _split_release(raw)
    why = [
        label for key, label, test in _FLAG_CHECKS
        if key not in skip and resolved[key] and test(raw, full, tail)
    ]
    if 'must_not_contain' not in skip:
        for term in resolved['must_not_contain']:
            if _term_matches(term, full, raw):
                why.append(f'Blocked term: {term}')
                break
    if 'must_contain' not in skip and resolved['must_contain']:
        if not any(_term_matches(term, full, raw) for term in resolved['must_contain']):
            why.append('Missing required term')
    return why


def active() -> Dict[str, Any]:
    """Current saved movie release filters from Settings > Movies, or DEFAULTS if unreadable."""
    try:
        from app import movie_settings as ms
        return ms.release_filters()
    except Exception:  # noqa: BLE001 - safe fallback when store isn't initialized
        return normalize(None)


_VIDEO_EXTS = frozenset({'.mkv', '.mp4', '.avi', '.mov', '.m4v', '.ts', '.m2ts', '.wmv'})


def _btext(raw: Any) -> str:
    if isinstance(raw, bytes):
        try:
            return raw.decode('utf-8')
        except UnicodeDecodeError:
            return raw.decode('latin-1', errors='replace')
    return str(raw) if isinstance(raw, str) else ''


def _largest_video_name(files: Any) -> str:
    if not isinstance(files, list):
        return ''
    best_size, best_name = -1, ''
    for f in files:
        if not isinstance(f, dict):
            continue
        parts = f.get(b'path')
        if not isinstance(parts, list) or not parts:
            continue
        base = _btext(parts[-1]).strip()
        if not base or os.path.splitext(base)[1].lower() not in _VIDEO_EXTS:
            continue
        sz = f[b'length'] if isinstance(f.get(b'length'), int) else 0
        if sz > best_size:
            best_size, best_name = sz, base
    return best_name


def payload_names(kind: str, payload: Any) -> List[str]:
    """Extract the real torrent root name + largest video filename from a .torrent payload or magnet dn=."""
    names: List[str] = []
    if kind == 'magnet' and isinstance(payload, str):
        for dn in parse_qs(urlsplit(payload).query).get('dn') or []:
            s = dn.strip()
            if s and s not in names:
                names.append(s)
        return names
    if kind != 'torrent' or not isinstance(payload, (bytes, bytearray)):
        return names
    try:
        from app.torrent_submit import _bdecode
        root, end = _bdecode(bytes(payload), 0)
    except (ValueError, IndexError, OverflowError):
        return names
    info = root.get(b'info') if end == len(payload) and isinstance(root, dict) else None
    if not isinstance(info, dict):
        return names
    top = _btext(info.get(b'name')).strip()
    if top:
        names.append(top)
    main_vid = _largest_video_name(info.get(b'files'))
    if main_vid and main_vid not in names:
        names.append(main_vid)
    return names


def file_rejection_reasons(
    names: Iterable[str],
    cfg: Optional[Dict[str, Any]] = None,
    *,
    ignore: Iterable[str] = (),
) -> List[str]:
    """Check one or more real torrent/video filenames against active release filters.
    Skips must_contain so filenames that omit a tracker-only token are never false-rejected."""
    skip = set(ignore) | {'must_contain'}
    resolved = active() if cfg is None else normalize(cfg)
    reasons: List[str] = []
    for n in names:
        for r in rejection_reasons(n, resolved, ignore=skip):
            if r not in reasons:
                reasons.append(r)
    return reasons


def payload_rejection_reasons(
    kind: str,
    payload: Any,
    cfg: Optional[Dict[str, Any]] = None,
    *,
    ignore: Iterable[str] = (),
) -> List[str]:
    """Check the internal torrent name and main video filename before sending to qBittorrent.
    Catches releases where the tracker listing omitted tags like 'HC' that appear in the .mkv name."""
    names = payload_names(kind, payload)
    if not names:
        return []
    return file_rejection_reasons(names, cfg, ignore=ignore)
