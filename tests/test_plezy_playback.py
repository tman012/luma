"""Room playback through Plezy (plezy://play links over ADB)."""
from app import main


class FakeAdb:
    def __init__(self, installed=True, focus='', start_replies=None, media_sessions=None, dispatch_reply=None):
        self.installed = installed
        self.focus = focus
        self.calls = []
        self.start_replies = list(start_replies or [])
        self.media_sessions = list(media_sessions or [])
        self.dispatch_reply = dispatch_reply

    def __call__(self, argv, timeout=None):
        self.calls.append(argv)
        line = ' '.join(argv)
        if argv[-2:] == ['echo', 'ok']:
            return {'ok': True, 'stdout': 'ok\n'}
        if 'pm path' in line:
            return {'ok': True, 'stdout': 'package:/data/app/x/base.apk\n' if self.installed else ''}
        if 'dumpsys window' in line:
            return {'ok': True, 'stdout': self.focus}
        if 'dumpsys media_session' in line:
            out = self.media_sessions.pop(0) if self.media_sessions else ''
            return {'ok': True, 'stdout': out}
        if 'cmd media_session dispatch previous' in line and self.dispatch_reply is not None:
            return self.dispatch_reply
        if self.start_replies and (line.startswith('am start') or (argv and str(argv[-1]).startswith('am start'))):
            return self.start_replies.pop(0)
        return {'ok': True, 'stdout': 'Starting: Intent { }\n'}

    def starts(self):
        return [a[-1] for a in self.calls if a[-1].startswith('am start')]

    def shell_cmds(self):
        return [a[-1] for a in self.calls if len(a) >= 2 and a[-2] == 'shell']


def _run(monkeypatch, adb, sessions, **kw):
    monkeypatch.setattr('time.sleep', lambda s: None)
    # each look at the TV: nothing, one session, or everything Plex lists for it
    looks = [s if isinstance(s, list) else [s] if s else [] for s in sessions]
    seq = iter(looks)
    monkeypatch.setattr(main, '_plex_sessions_on', lambda ip: next(seq, looks[-1]))
    with main.app.test_request_context():
        return main._plezy_play_deeplink(adb, '10.0.0.5:5555', '10.0.0.5', 'abc123', kw.pop('rk', '501'),
                                          'Family Room', **kw)


def test_link_format():
    assert main._plezy_link('abc123', 501) == 'plezy://play?server=abc123&id=501'
    assert main._plezy_link('abc123', 77, shuffle=True) == 'plezy://play?server=abc123&id=77&mode=shuffle'


def test_movie_plays_in_plezy_and_confirms_session(monkeypatch):
    adb = FakeAdb()
    r = _run(monkeypatch, adb, [None, None, {'ratingKey': '501', 'state': 'playing', 'title': 'Dune'}])
    j = r.get_json()
    assert j['success'] and j['method'] == 'plezy' and j['verified'] == 'session'
    assert j['message'] == 'Playing in Family Room'
    starts = adb.starts()
    assert len(starts) == 1
    assert "'plezy://play?server=abc123&id=501'" in starts[0] and starts[0].endswith('com.edde746.plezy')
    assert 'am start -S' in starts[0]
    assert '-f 0x14000000' in starts[0]
    assert '--activity-new-task' not in starts[0] and '--activity-clear-top' not in starts[0]
    assert any('force-stop' in ' '.join(a) and 'com.plexapp.android' in a for a in adb.calls)


def test_shuffle_sends_show_with_mode_shuffle(monkeypatch):
    monkeypatch.setattr(main, '_playqueue_lineage', lambda pq: ({'9001'}, '77'))
    adb = FakeAdb()
    r = _run(monkeypatch, adb, [None, {'ratingKey': '9001', 'state': 'playing',
                                       'parentRatingKey': '77', 'title': 'Ep'}], rk='9001',
             play_queue_id=55, source_rating_key='77')
    j = r.get_json()
    assert j['success'] and j['message'] == 'Shuffling in Family Room'
    assert "'plezy://play?server=abc123&id=77&mode=shuffle'" in adb.starts()[0]


def test_not_installed_falls_back_to_plex(monkeypatch):
    adb = FakeAdb(installed=False)
    assert _run(monkeypatch, adb, [None]) is None
    assert adb.starts() == []


def test_foreground_without_session_is_not_enough(monkeypatch):
    adb = FakeAdb(focus='  mCurrentFocus=Window{1 u0 com.edde746.plezy/com.edde746.plezy.PlezyActivity}')
    resp, code = _run(monkeypatch, adb, [None])
    assert code == 409 and resp.get_json()['success'] is False


def test_nothing_started_is_an_error(monkeypatch):
    adb = FakeAdb(focus='  mCurrentFocus=Window{1 u0 com.google.android.tvlauncher/.MainActivity}')
    resp, code = _run(monkeypatch, adb, [None])
    assert code == 409 and resp.get_json()['message'] == 'Plezy playback failed in Family Room'


def test_player_app_setting(monkeypatch):
    monkeypatch.setattr(main.settings, 'get', lambda k, d=None: 'plex' if k == 'plex.player_app' else d)
    assert main._plezy_wanted() is False
    monkeypatch.setattr(main.settings, 'get', lambda k, d=None: None)
    assert main._plezy_wanted() is True

def test_shuffle_accepts_another_season_of_the_same_show(monkeypatch):
    monkeypatch.setattr(main, '_requested_show_rating_key', lambda *a, **k: '90531')
    monkeypatch.setattr(main, '_playqueue_lineage', lambda pq: (set(), '90531'))
    adb = FakeAdb()
    j = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '90629', 'state': 'playing', 'parentRatingKey': '90623',
                'grandparentRatingKey': '90531', 'title': 'A Blue Christmas with You!'}],
        rk='90671', play_queue_id=23943, source_rating_key='90655',
    ).get_json()
    assert j['success'] and j['verified'] == 'session'
    assert j['start_title'] == 'A Blue Christmas with You!'
    assert j['start_rating_key'] == '90629'


def test_shuffle_rejects_a_session_from_another_show(monkeypatch):
    monkeypatch.setattr(main, '_requested_show_rating_key', lambda *a, **k: '90531')
    monkeypatch.setattr(main, '_playqueue_lineage', lambda pq: (set(), '90531'))
    adb = FakeAdb()
    resp, code = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '33852', 'state': 'playing', 'parentRatingKey': '33844',
                'grandparentRatingKey': '33843', 'title': "What's for Dinner?",
                'grandparentTitle': 'Severance'}],
        rk='90671', play_queue_id=23943, source_rating_key='90655',
    )
    assert code == 409
    assert resp.get_json()['success'] is False


def test_shuffle_accepts_an_episode_from_the_requested_season(monkeypatch):
    monkeypatch.setattr(main, '_requested_show_rating_key', lambda *a, **k: '90531')
    monkeypatch.setattr(main, '_playqueue_lineage', lambda pq: ({'90671'}, '90531'))
    adb = FakeAdb()
    j = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '90671', 'state': 'playing', 'parentRatingKey': '90655',
                'grandparentRatingKey': '90531', 'title': "Tickety's Big Musical Morning!"}],
        rk='90671', play_queue_id=23943, source_rating_key='90655',
    ).get_json()
    assert j['success'] and j['verified'] == 'session'
    assert j['start_title'] == "Tickety's Big Musical Morning!"
    assert j['start_rating_key'] == '90671'


def test_already_running_plezy_is_forcibly_relaunched(monkeypatch):
    adb = FakeAdb(start_replies=[
        {'ok': True, 'stdout': 'Warning: Activity not started, its current task has been brought to the front\n'},
        {'ok': True, 'stdout': 'Starting: Intent { }\n'},
    ])
    j = _run(monkeypatch, adb, [None, {'ratingKey': '501', 'state': 'playing', 'title': 'Dune'}]).get_json()
    assert j['success'] and j['verified'] == 'session'
    assert len(adb.starts()) == 2
    assert any('force-stop' in ' '.join(a) and 'com.edde746.plezy' in ' '.join(a) for a in adb.calls)


def test_am_start_falls_back_when_activity_flags_unknown(monkeypatch):
    adb = FakeAdb(start_replies=[
        {'ok': False, 'stdout': '', 'stderr': "Exception occurred while executing 'start':\njava.lang.IllegalArgumentException: Unknown option: --activity-new-task\n"},
        {'ok': True, 'stdout': 'Starting: Intent { }\n'},
    ])
    j = _run(monkeypatch, adb, [None, {'ratingKey': '501', 'state': 'playing', 'title': 'Dune'}]).get_json()
    assert j['success'] and j['verified'] == 'session'
    assert len(adb.starts()) == 2
    assert '-f 0x14000000' in adb.starts()[0]
    assert '-f 0x14000000' not in adb.starts()[1]
    assert 'am start -S' in adb.starts()[1]
    assert "'plezy://play?server=abc123&id=501'" in adb.starts()[1]



OPEN = {'ratingKey': '501', 'state': 'playing', 'title': 'Dune', 'sessionKey': '7', 'viewOffset': 1000}


def test_the_same_title_already_open_on_the_tv_counts_once_it_plays_again(monkeypatch):
    """A new Plex session, or the position moving after the launch, is playback."""
    for after in ([{**OPEN, 'sessionKey': '8'}], [OPEN, OPEN, {**OPEN, 'viewOffset': 11000}]):
        assert _run(monkeypatch, FakeAdb(), [OPEN, *after]).get_json()['success']


def test_a_leftover_session_of_the_same_title_is_not_playback(monkeypatch, caplog):
    """The old session Plex hasn't dropped yet, even when its last report landed as the app was closed."""
    late = {**OPEN, 'viewOffset': 2000}
    for after in ([OPEN], [late], [OPEN, {**OPEN, 'state': 'paused', 'viewOffset': 3000}]):
        caplog.clear()
        _, code = _run(monkeypatch, FakeAdb(), [OPEN, *after])
        assert code == 409 and 'Plex last saw rk=501' in caplog.text


def test_a_shuffle_that_keeps_the_old_episode_playing_is_not_a_new_shuffle(monkeypatch):
    monkeypatch.setattr(main, '_playqueue_lineage', lambda pq: ({'501'}, '77'))
    kw = dict(play_queue_id=55, source_rating_key='77')
    _, code = _run(monkeypatch, FakeAdb(), [OPEN, OPEN, {**OPEN, 'viewOffset': 11000}], **kw)
    assert code == 409
    assert _run(monkeypatch, FakeAdb(), [OPEN, {**OPEN, 'sessionKey': '8'}], **kw).get_json()['success']


def test_the_new_title_counts_while_plex_still_lists_the_old_one(monkeypatch):
    """In either order: Plex lists a closed player's session for a while."""
    new = {'ratingKey': '900', 'state': 'playing', 'title': 'Jaws', 'sessionKey': '8', 'viewOffset': 0}
    for listed in ([OPEN, new], [new, OPEN]):
        assert _run(monkeypatch, FakeAdb(), [OPEN, [OPEN], listed], rk='900').get_json()['start_title'] == 'Jaws'


def test_a_new_shuffle_counts_while_plex_still_lists_the_old_episode(monkeypatch):
    monkeypatch.setattr(main, '_playqueue_lineage', lambda pq: ({'501', '502'}, '77'))
    new = {**OPEN, 'ratingKey': '502', 'title': 'Next', 'sessionKey': '8'}
    j = _run(monkeypatch, FakeAdb(), [OPEN, [OPEN, new]], play_queue_id=55, source_rating_key='77').get_json()
    assert j['success'] and j['start_title'] == 'Next'


def test_every_session_on_the_tv_is_read_and_no_other(monkeypatch):
    xml = '<MediaContainer>' + ''.join(
        f'<Video sessionKey="{k}" ratingKey="{rk}" viewOffset="5"><Player address="{ip}" state="playing"/></Video>'
        for k, rk, ip in (('1', '501', '10.0.0.5'), ('2', '7', '10.0.0.9'), ('3', '900', '10.0.0.5'))) + '</MediaContainer>'
    monkeypatch.setattr(main.requests, 'get', lambda *a, **k: type('R', (), {'status_code': 200, 'content': xml.encode()}))
    assert [s['ratingKey'] for s in main._plex_sessions_on('10.0.0.5')] == ['501', '900']
    assert main._plex_session_of('10.0.0.5', 900)['sessionKey'] == '3' and main._plex_session_of('10.0.0.5', 7) is None


def _media_session_dump(state_expr, pos_ms):
    return (
        "MEDIA SESSION SERVICE (dumpsys media_session)\n"
        "  Media button session is com.edde746.plezy/OsMediaControls (userId=0)\n"
        "  Sessions Stack - have 1 sessions:\n"
        "    OsMediaControls com.edde746.plezy/OsMediaControls (userId=0)\n"
        "      package=com.edde746.plezy\n"
        "      active=true\n"
        f"      state=PlaybackState {{state={state_expr}, position={pos_ms}, buffered position=0, speed=1.0}}\n"
        "      metadata: size=3, description=Grilled, Breaking Bad • S2 E2, null\n"
    )


def test_play_from_beginning_restarts_resumed_item_to_zero(monkeypatch):
    adb = FakeAdb(media_sessions=[
        _media_session_dump('PLAYING(3)', 300175),
        _media_session_dump('PLAYING(3)', 42),
    ])
    j = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '501', 'state': 'playing', 'title': 'Grilled', 'viewOffset': 300050}],
        offset_ms=0, existing_offset_ms=300000,
    ).get_json()
    assert j['success'] and j['resume_offset'] == 0 and j['restarted_from_beginning'] is True
    cmds = adb.shell_cmds()
    assert [c for c in cmds if 'dispatch previous' in c] == ['cmd media_session dispatch previous']
    assert not any('KEYCODE_MEDIA_PREVIOUS' in c for c in cmds)


def test_resume_does_not_restart_to_beginning(monkeypatch):
    adb = FakeAdb(media_sessions=[_media_session_dump('PLAYING(3)', 300175)])
    j = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '501', 'state': 'playing', 'title': 'Grilled', 'viewOffset': 300050}],
        offset_ms=300000, existing_offset_ms=300000,
    ).get_json()
    assert j['success'] and j['resume_offset'] == 300000
    assert 'restarted_from_beginning' not in j
    assert not any('previous' in c.lower() for c in adb.shell_cmds())


def test_play_from_beginning_skips_previous_when_already_near_zero(monkeypatch):
    """Safety guard: never dispatch previous at <= 3.5 s, or an episode would jump to the prior episode."""
    adb = FakeAdb(media_sessions=[_media_session_dump('PLAYING(3)', 1200)])
    j = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '501', 'state': 'playing', 'title': 'Grilled', 'viewOffset': 0}],
        offset_ms=0, existing_offset_ms=300000,
    ).get_json()
    assert j['success'] and j['restarted_from_beginning'] is True
    assert not any('previous' in c.lower() for c in adb.shell_cmds())


def test_play_from_beginning_falls_back_to_keyevent(monkeypatch):
    adb = FakeAdb(
        media_sessions=[
            _media_session_dump('3', 180000),
            _media_session_dump('3', 120),
        ],
        dispatch_reply={'ok': False, 'stdout': '', 'stderr': 'Unknown service media_session'},
    )
    j = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '501', 'state': 'playing', 'title': 'Dune', 'viewOffset': 180000}],
        offset_ms=0, existing_offset_ms=180000,
    ).get_json()
    assert j['success'] and j['restarted_from_beginning'] is True
    cmds = adb.shell_cmds()
    assert any('cmd media_session dispatch previous' in c for c in cmds)
    assert any('input keyevent KEYCODE_MEDIA_PREVIOUS' in c for c in cmds)


def test_shuffle_does_not_dispatch_previous(monkeypatch):
    monkeypatch.setattr(main, '_playqueue_lineage', lambda pq: ({'9001'}, '77'))
    adb = FakeAdb(media_sessions=[_media_session_dump('PLAYING(3)', 180000)])
    j = _run(
        monkeypatch, adb,
        [None, {'ratingKey': '9001', 'state': 'playing', 'parentRatingKey': '77', 'title': 'Ep', 'viewOffset': 180000}],
        rk='9001', play_queue_id=55, source_rating_key='77', offset_ms=0, existing_offset_ms=180000,
    ).get_json()
    assert j['success'] and 'restarted_from_beginning' not in j
    assert not any('previous' in c.lower() for c in adb.shell_cmds())


def test_play_via_plex_forwards_offsets_to_plezy(monkeypatch):
    seen = {}
    monkeypatch.setattr(main, '_plezy_wanted', lambda: True)
    monkeypatch.setattr(main, '_adb_target', lambda ip, port: f'{ip}:{port}')
    monkeypatch.setattr(main.settings, 'get', lambda k, d=None: 'mid-1' if k == 'plex.machine_id' else d)
    monkeypatch.setattr(main.plex_service, 'get_metadata', lambda rk: {'title': 'Dune', 'viewOffset': 240000})

    def _fake_plezy(run_adb, target, device_ip, machine_id, rk, room_name, **kw):
        seen.update(kw)
        return main.jsonify({'success': True, 'method': 'plezy'})

    monkeypatch.setattr(main, '_plezy_play_deeplink', _fake_plezy)
    with main.app.test_request_context():
        r = main._play_via_plex({}, '501', 0, 'Living Room', '10.0.0.5', 5555, 'android_tv')
    assert r.get_json()['success']
    assert seen['offset_ms'] == 0
    assert seen['existing_offset_ms'] == 240000
