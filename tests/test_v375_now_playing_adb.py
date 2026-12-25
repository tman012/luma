"""v375: now-playing from dumpsys must not treat a last-played app as playing,
must never return a raw package id, and must use real audio/session state."""
from app.now_playing_adb import (
    friendly_app_name,
    now_playing_from_dumps,
    parse_audio_state,
    uid_packages,
)

# Captured shapes from the Basement TV (TiviGlass actually playing) and the
# Family Room SHIELD (Plezy open, nothing playing) on 2026-11-30.

BASEMENT_SESSION = """
MEDIA SESSION SERVICE (dumpsys media_session)
6 sessions listeners.
Global priority session is null
User Records:
Record for full_user=0, profile_user=10
  Last MediaButtonReceiver: null
  Media button session is org.xbmc.kodi/XBMC_session (userId=0)
  Sessions Stack - have 3 sessions:
    BluetoothMediaBrowserService com.android.bluetooth/BluetoothMediaBrowserService (userId=0)
      ownerPid=16520, ownerUid=1002, userId=0
      package=com.android.bluetooth
      active=false
      state=PlaybackState {state=ERROR(7), position=0, buffered position=0, speed=0.0, updated=71265222, actions=0, custom actions=[], active item id=-1, error=Bluetooth audio disconnected}
      metadata: null
    OsMediaControls com.edde746.plezy/OsMediaControls (userId=0)
      ownerPid=25992, ownerUid=10048, userId=0
      package=com.edde746.plezy
      active=false
      state=null
      metadata: null
    XBMC_session org.xbmc.kodi/XBMC_session (userId=0)
      ownerPid=26366, ownerUid=10126, userId=0
      package=org.xbmc.kodi
      active=false
      state=null
      metadata: null
Audio playback (lastly played comes first)
  uid=10127 packages=com.tiviglass.iptv
  uid=10053 packages=com.google.android.tts
  uid=10126 packages=org.xbmc.kodi
"""

BASEMENT_AUDIO_PLAYING = """
Audio Focus stack entries (last is top of stack):
  AudioPlaybackConfiguration piid:71 deviceId:0 type:android.media.SoundPool u/pid:1000/779 state:idle attr:AudioAttributes: usage=USAGE_ASSISTANCE_SONIFICATION content=CONTENT_TYPE_SONIFICATION flags=0x800 tags= bundle=null sessionId:0 mutedState:none
  AudioPlaybackConfiguration piid:687 deviceId:1 type:android.media.AudioTrack u/pid:10127/25842 state:started attr:AudioAttributes: usage=USAGE_MEDIA content=CONTENT_TYPE_MOVIE flags=0xA00 tags= bundle=null sessionId:729 mutedState:none
"""

FAMILY_SESSION = """
MEDIA SESSION SERVICE (dumpsys media_session)
6 sessions listeners.
User Records:
Record for full_user=0
  Media button session is com.edde746.plezy/OsMediaControls (userId=0)
  Sessions Stack - have 3 sessions:
    OsMediaControls com.edde746.plezy/OsMediaControls (userId=0)
      ownerPid=11782, ownerUid=10082, userId=0
      package=com.edde746.plezy
      active=false
      state=PlaybackState {state=0, position=0, buffered position=0, speed=0.0, updated=75257548, actions=0, custom actions=[], active item id=-1, error=null}
      metadata: size=0, description=null
    spotify-android-tv-media-session com.spotify.tv.android/spotify-android-tv-media-session (userId=0)
      ownerPid=5014, ownerUid=10093, userId=0
      package=com.spotify.tv.android
      active=false
      state=PlaybackState {state=0, position=0, buffered position=0, speed=1.0, updated=27720, actions=2368383, custom actions=[], active item id=-1, error=null}
      metadata: null
    Netflix media session com.netflix.ninja/Netflix media session (userId=0)
      ownerPid=1397, ownerUid=10091, userId=0
      package=com.netflix.ninja
      active=false
      state=null
      metadata: null
Audio playback (lastly played comes first)
  uid=10082 packages=com.edde746.plezy
"""

FAMILY_AUDIO_IDLE = """
Audio Focus stack entries (last is top of stack):
  AudioPlaybackConfiguration piid:15 type:android.media.SoundPool u/pid:1000/3706 state:idle attr:AudioAttributes: usage=USAGE_ASSISTANCE_SONIFICATION content=CONTENT_TYPE_SONIFICATION flags=0x800 tags= bundle=null
  AudioPlaybackConfiguration piid:31 type:OpenSL ES AudioPlayer (Buffer Queue) u/pid:10093/5014 state:idle attr:AudioAttributes: usage=USAGE_MEDIA content=CONTENT_TYPE_UNKNOWN flags=0x0 tags= bundle=null
"""


def test_friendly_name_never_returns_raw_tiviglass_package():
    assert friendly_app_name('com.tiviglass.iptv') == 'TiviGlass'
    assert friendly_app_name('com.edde746.plezy') == 'Plezy'
    assert friendly_app_name('ar.tvplayer.tv') == 'TiViMate'
    assert friendly_app_name('com.unknown.fooplayer') == 'Fooplayer'
    assert 'com.' not in friendly_app_name('com.brand.newapp.iptv')


def test_family_room_idle_plezy_is_not_playing():
    # The lastly-played list still names Plezy, and Plezy is in front, but
    # the session is state=0 / active=false and audio is idle.
    assert now_playing_from_dumps('com.edde746.plezy', FAMILY_SESSION, FAMILY_AUDIO_IDLE) is None
    assert now_playing_from_dumps('com.edde746.plezy', FAMILY_SESSION, '') is None


def test_old_audio_playback_list_alone_is_not_enough():
    # Pre-v375 used this list as "playing". It must not be enough.
    assert now_playing_from_dumps('com.edde746.plezy', FAMILY_SESSION) is None
    assert now_playing_from_dumps('com.tiviglass.iptv', BASEMENT_SESSION) is None


def test_basement_tiviglass_playing_via_audio():
    np = now_playing_from_dumps('com.tiviglass.iptv', BASEMENT_SESSION, BASEMENT_AUDIO_PLAYING)
    assert np is not None
    assert np['state'] == 'playing'
    assert np['appName'] == 'TiviGlass'
    assert np['title'] == 'TiviGlass'
    assert np['package'] == 'com.tiviglass.iptv'
    assert np['source'] == 'audio'
    assert 'com.tiviglass' not in np['title']
    assert not np['title'].lower().startswith('playing in')


def test_media_session_title_and_channel():
    session = """
  Sessions Stack - have 1 sessions:
    foo com.google.android.youtube.tv/yt (userId=0)
      ownerPid=1, ownerUid=2, userId=0
      package=com.google.android.youtube.tv
      active=true
      state=PlaybackState {state=3, position=15000, buffered position=60000, speed=1.0, updated=1, actions=0, custom actions=[], active item id=-1, error=null}
      metadata: size=2, description=Grand Final, Sports Center
Audio playback (lastly played comes first)
  uid=7 packages=com.google.android.youtube.tv
"""
    np = now_playing_from_dumps('com.google.android.youtube.tv', session, '')
    assert np['state'] == 'playing'
    assert np['title'] == 'Grand Final'
    assert np['appName'] == 'YouTube'
    assert np['position'] == 15000


def test_paused_media_session_is_paused_not_idle():
    session = """
  Sessions Stack - have 1 sessions:
    OsMediaControls com.edde746.plezy/OsMediaControls (userId=0)
      ownerPid=1, ownerUid=2, userId=0
      package=com.edde746.plezy
      active=true
      state=PlaybackState {state=2, position=8000, buffered position=40000, speed=1.0, updated=1, actions=0, custom actions=[], active item id=-1, error=null}
      metadata: size=1, description=The Station
Audio playback (lastly played comes first)
  uid=10082 packages=com.edde746.plezy
"""
    np = now_playing_from_dumps('com.edde746.plezy', session, FAMILY_AUDIO_IDLE)
    assert np['state'] == 'paused'
    assert np['title'] == 'The Station'
    assert np['appName'] == 'Plezy'


def test_active_true_state_none_is_idle():
    session = """
  Sessions Stack - have 1 sessions:
    OsMediaControls com.edde746.plezy/OsMediaControls (userId=0)
      ownerPid=1, ownerUid=2, userId=0
      package=com.edde746.plezy
      active=true
      state=PlaybackState {state=0, position=0, buffered position=0, speed=0.0, updated=1, actions=0, custom actions=[], active item id=-1, error=null}
      metadata: size=0, description=null
Audio playback (lastly played comes first)
  uid=10082 packages=com.edde746.plezy
"""
    assert now_playing_from_dumps('com.edde746.plezy', session, FAMILY_AUDIO_IDLE) is None


def test_launcher_is_ignored():
    assert now_playing_from_dumps('com.google.android.tvlauncher', BASEMENT_SESSION, BASEMENT_AUDIO_PLAYING) is None


def test_soundpool_is_not_playback():
    audio = """
  AudioPlaybackConfiguration piid:15 type:android.media.SoundPool u/pid:10082/9 state:started attr:AudioAttributes: usage=USAGE_ASSISTANCE_SONIFICATION content=CONTENT_TYPE_SONIFICATION flags=0x800 tags= bundle=null
"""
    assert parse_audio_state(audio, 10082) is None


def test_uid_map_from_lastly_played_list():
    assert uid_packages(BASEMENT_SESSION)[10127] == {'com.tiviglass.iptv'}
    assert uid_packages(FAMILY_SESSION)[10082] == {'com.edde746.plezy'}


def test_android14_named_playback_state_is_parsed():
    session = """
MEDIA SESSION SERVICE (dumpsys media_session)
  Sessions Stack - have 1 sessions:
    OsMediaControls com.edde746.plezy/OsMediaControls (userId=0)
      package=com.edde746.plezy
      active=true
      state=PlaybackState {state=PLAYING(3), position=300175, buffered position=0, speed=1.0}
      metadata: size=5, description=Grilled, Breaking Bad • S2 E2, null
"""
    np = now_playing_from_dumps('com.edde746.plezy', session, '')
    assert np is not None
    assert np['state'] == 'playing'
    assert np['position'] == 300175
    assert np['title'] == 'Grilled'
