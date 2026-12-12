"""
tracker_files — which tracker did a file in the downloads folder come from?

The downloads folder is flat: several hundred top-level entries, all saved to
the same path, with nothing in a filename saying where the release came from.
The only place that knowledge lives is qBittorrent, so this module asks it and
returns the mapping keyed the way the filesystem is keyed — by top-level entry
name.

Attribution is by ANNOUNCE HOST, not by qBittorrent category. The categories
here say who *asked* for the download (radarr / tv-sonarr / the Luma app category),
which is orthogonal: a Sonarr grab and a Radarr grab can both come from
IPTorrents. The announce URL is the only field that identifies the tracker.

Two announce fields get consulted, in order:
  * ``tracker`` — the one qBittorrent is currently talking to. Blank when every
    tracker in the torrent is unreachable, which is exactly the moment a
    tracker-gated cleanup would otherwise mis-sort a file.
  * the ``tr=`` list inside ``magnet_uri`` — every announce URL the torrent
    carries, working or not. It is already in the ``torrents/info`` payload, so
    this fallback costs no extra requests.

Hosts match against a list of base domains. IPTorrents announces from several
unrelated-looking domains (stackoverflow.tech, empirehost.me, bgp.technology)
with a per-torrent subdomain in front, so a host matches when it *equals* a
base domain or is a subdomain of one — never on a bare string suffix, which
would let ``bgp.technology`` swallow every ``.technology`` host.

An unrecognised host classifies as ``None`` rather than being guessed at.
Callers that delete files must read ``None`` as "not the tracker I asked for":
a wrong guess here destroys the wrong data permanently. ``summarise()`` reports
the hosts that went unclassified, so a tracker moving to a new announce domain
surfaces as a visible gap instead of quietly reclassifying its whole back
catalogue.
"""

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)


# (key, label, base announce domains). Verified against the live qBittorrent
# instance. Add a domain to an existing row rather than opening a second row
# for the same tracker — callers key off `key`, and one tracker under two keys
# would let it be both preferred and not preferred at once.
TRACKERS = (
    ('ipt', 'IPTorrents', (
        'iptorrents.com', 'iptorrents.me',
        'stackoverflow.tech', 'empirehost.me', 'bgp.technology',
    )),
    ('beyondhd', 'BeyondHD', ('beyond-hd.me',)),
    ('morethantv', 'MoreThanTV', ('morethantv.me',)),
    ('privatehd', 'PrivateHD', ('privatehd.to',)),
    ('pixelhd', 'PixelHD', ('pixelhd.me',)),
)

LABELS: Dict[str, str] = {key: label for key, label, _ in TRACKERS}

# qBittorrent states that mean the torrent is still being fetched or verified.
# Kept here rather than in the caller because "is this torrent finished" is a
# question about qBittorrent's vocabulary, which is this module's business.
BUSY_STATES = frozenset({
    'downloading', 'stalledDL', 'metaDL', 'queuedDL', 'pausedDL', 'stoppedDL',
    'checkingDL', 'checkingUP', 'checkingResumeData', 'allocating',
    'moving', 'forcedDL',
})


def label_for(key: Optional[str]) -> str:
    """Display name for a tracker key. Unknown keys read as "unknown"."""
    if not key:
        return 'unknown'
    return LABELS.get(key, key)


def known_trackers() -> List[Dict[str, str]]:
    """The trackers this module can attribute, for the settings picker."""
    return [{'key': key, 'label': label} for key, label, _ in TRACKERS]


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def classify_host(host: str) -> Optional[str]:
    """Tracker key for an announce host, or None when it isn't recognised."""
    h = (host or '').strip().lower().rstrip('.')
    if not h:
        return None
    for key, _label, domains in TRACKERS:
        for d in domains:
            if h == d or h.endswith('.' + d):
                return key
    return None


def announce_hosts(torrent: Dict[str, Any]) -> List[str]:
    """Every announce host for a torrent, current one first, de-duplicated."""
    hosts: List[str] = []

    try:
        current = urlparse(torrent.get('tracker') or '').hostname
    except Exception:
        current = None
    if current:
        hosts.append(current)

    magnet = torrent.get('magnet_uri') or ''
    if magnet:
        try:
            for url in parse_qs(urlparse(magnet).query).get('tr', []):
                h = urlparse(url).hostname
                if h and h not in hosts:
                    hosts.append(h)
        except Exception:
            pass

    return hosts


def classify(torrent: Dict[str, Any]) -> Optional[str]:
    """Tracker key for a torrent, or None when no announce host is recognised."""
    for host in announce_hosts(torrent):
        key = classify_host(host)
        if key:
            return key
    return None


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def summarise(fetch) -> Dict[str, Any]:
    """Per-tracker torrent counts and sizes, plus what went unclassified.

    Backs the settings picker, so the trackers offered are the ones actually
    present, with the size behind each — the number that says whether a
    tracker-scoped cleanup has any runway. ``unknown_hosts`` is the important
    half: a tracker that has moved to a new announce domain shows up there
    instead of quietly dropping out of its own row.
    """
    torrents = fetch()        # storage_cleanup.fetch_torrents; None when qBittorrent can't be read
    if torrents is None:
        return {'available': False, 'trackers': [], 'unknown_hosts': [],
                'unclassified_count': 0, 'unclassified_bytes': 0, 'total_count': 0}

    counts: Dict[str, int] = {}
    sizes: Dict[str, int] = {}
    unknown: Dict[str, int] = {}
    unclassified_count = 0
    unclassified_bytes = 0

    for t in torrents:
        size = int(t.get('size') or 0)
        key = classify(t)
        if key:
            counts[key] = counts.get(key, 0) + 1
            sizes[key] = sizes.get(key, 0) + size
        else:
            unclassified_count += 1
            unclassified_bytes += size
            for h in announce_hosts(t) or ['(no announce url)']:
                unknown[h] = unknown.get(h, 0) + 1

    trackers = [
        {
            'key': key,
            'label': label,
            'count': counts.get(key, 0),
            'size_bytes': sizes.get(key, 0),
        }
        for key, label, _ in TRACKERS
    ]

    return {
        'available': True,
        'trackers': trackers,
        'unknown_hosts': [
            {'host': h, 'count': c}
            for h, c in sorted(unknown.items(), key=lambda kv: -kv[1])
        ],
        'unclassified_count': unclassified_count,
        'unclassified_bytes': unclassified_bytes,
        'total_count': len(torrents),
    }
