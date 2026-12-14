"""What the movie and TV popups read is open in the app's allow list; what nothing uses stays closed."""


def test_popup_read_paths_in_minimal():
    from app import minimal
    assert minimal.path_allowed('/api/plex/episode/123', 'GET')
    assert minimal.path_allowed('/settings/home-screen', 'GET')
    # v217: prod's reviews are on (keyless RT); OMDb ratings stay off (no OMDb connector on test).
    assert not minimal.path_allowed('/api/ratings/Heat', 'GET')
    for on in ('/api/reviews/top', '/api/rt/reviews'):
        assert minimal.path_allowed(on, 'GET'), on


def test_the_removed_slideshow_and_voice_paths_are_closed():
    from app import minimal
    for path in ('/api/hero/content', '/api/home/kiosk', '/api/settings/hero', '/api/kiosk/settings',
                 '/api/screensaver/content', '/api/voice/local', '/api/voice/local/status', '/api/voice/local/text'):
        assert not minimal.path_allowed(path, 'GET') and not minimal.path_allowed(path, 'POST'), path
