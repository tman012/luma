"""Parse Android dumpsys output for room now-playing (read-only).

MediaSession `active=true` is not enough, and the Media Session service's
"Audio playback (lastly played comes first)" list is a recency list, not
proof that audio is playing now. Live playback is a PlaybackState of
playing/paused/buffering, or a dumpsys audio AudioPlaybackConfiguration
that is actually started (or paused) for that app's uid.
"""
from __future__ import annotations

import re
from typing import Optional

APP_NAMES = {
    'com.plexapp.android': 'Plex',
    'com.edde746.plezy': 'Plezy',
    'com.google.android.youtube.tv': 'YouTube',
    'com.google.android.youtube': 'YouTube',
    'com.netflix.ninja': 'Netflix',
    'com.amazon.avod.thirdpartyclient': 'Prime Video',
    'com.amazon.amazonvideo.livingroom': 'Prime Video',
    'com.hulu.plus': 'Hulu',
    'com.hulu.livingroomplus': 'Hulu',
    'com.disney.disneyplus': 'Disney+',
    'com.hbo.hbonow': 'HBO Max',
    'tv.twitch.android.app': 'Twitch',
    'com.spotify.tv.android': 'Spotify',
    'ar.tvplayer.tv': 'TiViMate',
    'com.tiviglass.iptv': 'TiviGlass',
    'com.nostalgiatv': 'NostalgiaTV',
    'org.xbmc.kodi': 'Kodi',
    'org.videolan.vlc': 'VLC',
    'com.google.android.tvlauncher': 'Home Screen',
    'com.nvidia.shield.apps': 'Shield',
    'com.google.android.apps.tv.launcherx': 'Home Screen',
}

SKIP_PACKAGES = {
    'com.google.android.tvlauncher',
    'com.nvidia.shield.apps',
    'com.google.android.apps.tv.launcherx',
    'com.google.android.tvlauncher.clock',
}

# Apps that often play without a MediaSession (IPTV). A confirmed audio
# session uses the friendly app name when no channel/program is exposed.
IPTV_PACKAGES = {
    'com.tiviglass.iptv',
    'ar.tvplayer.tv',
    'com.nostalgiatv',
}

_PACKAGE_ID = re.compile(r'[a-zA-Z][\w]*(\.[a-zA-Z][\w]*){1,}', re.ASCII)
_UID_PACKAGES = re.compile(
    r'uid\s*=\s*(\d+)[ \t]+packages=([a-zA-Z0-9._]+(?:[ \t]+[a-zA-Z0-9._]+)*)',
    re.ASCII,
)
_AUDIO_CFG = re.compile(
    r'AudioPlaybackConfiguration\s+.*?type:(\S+)\s+u/pid:(\d+)/\d+\s+state:(\w+)'
    r'\s+attr:AudioAttributes:\s+usage=(\S+)',
    re.ASCII,
)

# PlaybackState codes we treat as live.
_STATE_PLAYING = {3, 4, 5, 6, 8, 9, 10, 11}
_STATE_PAUSED = {2}

_SONIFICATION = {'USAGE_ASSISTANCE_SONIFICATION', 'USAGE_NOTIFICATION', 'USAGE_ALARM'}
_SKIP_AUDIO_TYPES = {'android.media.SoundPool', 'SoundPool'}


def is_package_id(value: str) -> bool:
    s = (value or '').strip()
    return bool(_PACKAGE_ID.fullmatch(s)) and '.' in s


def friendly_app_name(package: str) -> str:
    """A display name. Never a raw package id like com.tiviglass.iptv."""
    pkg = (package or '').strip()
    if not pkg:
        return ''
    if pkg in APP_NAMES:
        return APP_NAMES[pkg]
    if not is_package_id(pkg):
        return pkg
    parts = [p for p in pkg.split('.') if p and p.lower() not in {'com', 'org', 'net', 'tv', 'app', 'android'}]
    if not parts:
        return 'App'
    label = parts[-1].replace('_', ' ').replace('-', ' ').strip()
    if label.lower() in {'iptv', 'tv', 'main', 'player', 'lite'}:
        label = (parts[-2] if len(parts) > 1 else label).replace('_', ' ').replace('-', ' ').strip()
    return label.title() if label else 'App'


def uid_packages(media_session: str) -> dict[int, set[str]]:
    """uid → packages from the Media Session 'Audio playback' recency list."""
    out: dict[int, set[str]] = {}
    if not media_session:
        return out
    for m in _UID_PACKAGES.finditer(media_session):
        uid = int(m.group(1))
        pkgs = {p for p in m.group(2).split() if p}
        if pkgs:
            out.setdefault(uid, set()).update(pkgs)
    return out


def _metadata_from_block(lines: list[str], start: int, end: int) -> tuple[Optional[str], Optional[str]]:
    """Title and subtitle from a MediaSession metadata block."""
    title = None
    subtitle = None
    for k in range(start, end):
        line = lines[k]
        # metadata: size=N, description=Title, Artist, ...
        if 'metadata:' in line and 'description=' in line:
            dm = re.search(r'description=(.*)$', line)
            if dm:
                raw = dm.group(1).strip()
                if raw and raw not in ('null', 'MediaMetadata'):
                    # first comma-separated field is usually the title
                    first = raw.split(',')[0].strip()
                    if first and first != 'null':
                        title = title or first
        for key, holder in (
            ('displayTitle=', 'title'),
            ('displaySubtitle=', 'subtitle'),
            ('android.media.metadata.DISPLAY_TITLE=', 'title'),
            ('android.media.metadata.TITLE=', 'title'),
            ('android.media.metadata.DISPLAY_SUBTITLE=', 'subtitle'),
            ('android.media.metadata.ARTIST=', 'subtitle'),
            ('title=', 'title'),
            ('artist=', 'subtitle'),
            ('album=', 'subtitle'),
        ):
            if key in line:
                val = line.split(key, 1)[1].strip().strip('"').strip()
                # cut trailing metadata junk
                val = re.split(r'\s{2,}|,', val, 1)[0].strip()
                if val and val not in ('null', 'MediaMetadata'):
                    if holder == 'title' and not title:
                        title = val
                    elif holder == 'subtitle' and not subtitle:
                        subtitle = val
    return title, subtitle


def parse_media_session(media_session: str, current_package: str) -> Optional[dict]:
    """A live MediaSession for the foreground package, or None.

    Ignores sessions that are only `active=true` with state NONE/STOPPED,
    and never treats the lastly-played list as playback.
    """
    if not media_session or not current_package:
        return None
    lines = media_session.split('\n')
    for i, line in enumerate(lines):
        if 'package=' not in line or i == 0:
            continue
        pkg_match = re.search(r'package=([a-zA-Z0-9._]+)', line)
        session_pkg = pkg_match.group(1) if pkg_match else None
        if not session_pkg or session_pkg in SKIP_PACKAGES:
            continue
        if session_pkg != current_package:
            continue
        # Bound this session: next package= header or Audio playback section
        end = len(lines)
        for j in range(i + 1, len(lines)):
            if lines[j].startswith('Audio playback'):
                end = j
                break
            if j > i and re.search(r'^\s*(?:\S.+\s+)?package=', lines[j]) or (
                'package=' in lines[j] and j > i and re.search(r'package=([a-zA-Z0-9._]+)', lines[j])
                and 'Audio playback' not in lines[j]
            ):
                # new session header typically includes package= and ownerPid or userId nearby
                if 'ownerPid=' in lines[j] or (j > 0 and 'userId=' in lines[j]):
                    end = j
                    break
                # "package=foo" on a session header line
                if re.search(r'^\s+package=', lines[j]):
                    # could be the same session's package= line; only split on a new session tag
                    pass
        # Find a clearer end: the next "    Name package/..." session or "Audio playback"
        for j in range(i + 1, len(lines)):
            if lines[j].startswith('Audio playback'):
                end = j
                break
            if re.match(r'^\s{4}\S.+\s+[a-zA-Z0-9._]+/[^\s]+ \(userId=', lines[j]):
                end = j
                break

        state = 'stopped'
        is_live = False
        position = 0
        duration = 0
        for k in range(i, end):
            if 'state=PlaybackState' in lines[k] or 'state=PlaybackState {' in lines[k]:
                sm = re.search(r'state=(\d+)', lines[k])
                if sm:
                    sc = int(sm.group(1))
                    if sc in _STATE_PLAYING:
                        state = 'playing'
                        is_live = True
                    elif sc in _STATE_PAUSED:
                        state = 'paused'
                        is_live = True
                pm = re.search(r'position=(\d+)', lines[k])
                if pm:
                    position = int(pm.group(1))
                bm = re.search(r'buffered position=(\d+)', lines[k])
                if bm and int(bm.group(1)) > 0:
                    duration = int(bm.group(1))
        if not is_live:
            continue
        title, subtitle = _metadata_from_block(lines, i, end)
        return {
            'package': session_pkg,
            'appName': friendly_app_name(session_pkg),
            'state': state,
            'title': title,
            'subtitle': subtitle,
            'position': position,
            'duration': duration,
            'source': 'media_session',
        }
    return None


def parse_audio_state(audio_dump: str, uid: int) -> Optional[str]:
    """'playing' or 'paused' when dumpsys audio has a real media player for uid."""
    if not audio_dump or not isinstance(uid, int):
        return None
    found_paused = False
    for m in _AUDIO_CFG.finditer(audio_dump):
        typ, raw_uid, state, usage = m.group(1), int(m.group(2)), m.group(3).lower(), m.group(4)
        if raw_uid != uid:
            continue
        if typ in _SKIP_AUDIO_TYPES or typ.endswith('SoundPool'):
            continue
        if usage in _SONIFICATION:
            continue
        if state == 'started':
            return 'playing'
        if state == 'paused':
            found_paused = True
    return 'paused' if found_paused else None


def now_playing_from_dumps(
    current_package: str,
    media_session: str,
    audio_dump: str = '',
) -> Optional[dict]:
    """Now-playing for the foreground app from dumpsys media_session + audio.

    Returns None when the app is only open (or last-played) and not actually
    playing or paused. Title is a channel/program when the session exposes
    one; otherwise the friendly app name (never a raw package id, never
    'Playing in …').
    """
    pkg = (current_package or '').strip()
    if not pkg or pkg in SKIP_PACKAGES:
        return None
    app = friendly_app_name(pkg)
    sess = parse_media_session(media_session or '', pkg)
    if sess:
        title = sess.get('title') or app
        return {
            'appName': app,
            'package': pkg,
            'title': title,
            'subtitle': sess.get('subtitle'),
            'state': sess['state'],
            'position': sess.get('position') or 0,
            'duration': sess.get('duration') or 0,
            'source': 'media_session',
        }
    uids = uid_packages(media_session or '')
    uid = next((u for u, pkgs in uids.items() if pkg in pkgs), None)
    if uid is None:
        return None
    audio_state = parse_audio_state(audio_dump or '', uid)
    if not audio_state:
        return None
    return {
        'appName': app,
        'package': pkg,
        'title': app,
        'subtitle': None,
        'state': audio_state,
        'position': 0,
        'duration': 0,
        'source': 'audio',
    }
