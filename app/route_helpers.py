"""Small helpers the settings routes share: uncached replies, a server's address, and the limit on Test buttons."""
from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

URL_MAX = 512
THROTTLE_MAX, THROTTLE_WINDOW_S = 10, 60


def no_store(resp, status=200):
    resp.status_code = status
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def throttled(log: Dict[Tuple[Any, str], list], uid: Any, bucket: str) -> bool:
    """True when *uid* already made THROTTLE_MAX tries in *bucket* this minute, else counts this one. *log* is the
    caller's own, so one connector's tests don't use up another's."""
    now = time.time()
    k = (uid, bucket)
    tries = [t for t in log.get(k, []) if t > now - THROTTLE_WINDOW_S]
    over = len(tries) >= THROTTLE_MAX
    if not over:
        tries.append(now)
    log[k] = tries
    return over


def normalize_url(raw: Any) -> Optional[str]:
    """An http(s) Web UI base without a trailing slash, query, fragment or
    userinfo; None when it isn't one."""
    if not isinstance(raw, str):
        return None
    url = raw.strip()
    if not url or len(url) > URL_MAX or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port  # raises on a bad port
    except ValueError:
        return None
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        return None
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        return None
    host = parts.hostname
    if ':' in host:
        host = f'[{host}]'
    netloc = f'{host}:{port}' if port is not None else host
    path = parts.path.rstrip('/')
    return f'{parts.scheme.lower()}://{netloc}{path}'


def same_url(a: str, b: str) -> bool:
    na, nb = normalize_url(a), normalize_url(b)
    return bool(na) and na == nb
