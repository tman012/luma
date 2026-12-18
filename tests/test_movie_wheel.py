"""Popcorn Movie Wheel routes and editable Home Pills preferences."""

import secrets
import xml.etree.ElementTree as ET

import pytest

REMOTE = {'REMOTE_ADDR': '203.0.113.9'}

SECTIONS = """<MediaContainer>
<Directory key="2" type="movie" title="Movies"/>
<Directory key="3" type="show" title="TV Shows"/>
<Directory key="19" type="movie" title="Christmas"/>
</MediaContainer>"""

MOVIES_ALL = """<MediaContainer>
<Video ratingKey="101" type="movie" title="Toy Story" year="1995" contentRating="G" audienceRating="8.3" duration="4860000"
 thumb="/library/metadata/101/thumb/1" art="/library/metadata/101/art/1">
  <Genre tag="Animation"/><Genre tag="Family"/>
</Video>
<Video ratingKey="102" type="movie" title="Inception" year="2010" contentRating="PG-13" audienceRating="8.8" viewCount="2"
 duration="8880000" thumb="/library/metadata/102/thumb/1" art="/library/metadata/102/art/1">
  <Genre tag="Action"/><Genre tag="Sci-Fi"/>
</Video>
<Video ratingKey="103" type="movie" title="Heat" year="1995" contentRating="R" audienceRating="7.9"
 duration="10200000" thumb="/library/metadata/103/thumb/1" art="/library/metadata/103/art/1">
  <Genre tag="Action"/><Genre tag="Crime"/>
</Video>
<Video ratingKey="104" type="movie" title="Bogus Future" year="8771" contentRating="PG" audienceRating="5.4"
 thumb="/library/metadata/104/thumb/1">
  <Genre tag="Comedy"/>
</Video>
</MediaContainer>"""

ACTORS_XML = """<MediaContainer>
<Directory key="55" title="Tom Hanks" thumb="https://metadata-static.plex.tv/5/people/5e82f02a8ff4941fd879962b525fa4db.jpg"/>
<Directory key="66" title="Al Pacino" thumb="/:/resources/actor-icon.png?t=123"/>
<Directory key="77" title="Leonardo DiCaprio" thumb="https://metadata-static.plex.tv/a/people/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.jpg"/>
</MediaContainer>"""

ACTOR_55_MOVIES = """<MediaContainer>
<Video ratingKey="101" type="movie" title="Toy Story"/>
</MediaContainer>"""


class FakePlex:
    is_configured = True

    def _get(self, path, params=None, timeout=15):
        if path == '/library/sections':
            return ET.fromstring(SECTIONS)
        if path == '/library/sections/2/actor':
            return ET.fromstring(ACTORS_XML)
        if path == '/library/sections/2/all':
            if params and params.get('actor') == '55':
                return ET.fromstring(ACTOR_55_MOVIES)
            return ET.fromstring(MOVIES_ALL)
        return ET.fromstring('<MediaContainer/>')


@pytest.fixture
def wheel_plex(test_app):
    from app import home_rails, movie_wheel
    fake = FakePlex()
    old_hr = dict(home_rails._cfg)
    old_mw = dict(movie_wheel._cfg)
    home_rails._cfg['get_plex'] = lambda: fake
    movie_wheel._cfg['get_plex'] = lambda: fake
    movie_wheel.clear_cache()
    try:
        home_rails._pill_prefs_path().unlink()
    except OSError:
        pass
    yield fake
    home_rails._cfg.update(old_hr)
    movie_wheel._cfg.update(old_mw)
    movie_wheel.clear_cache()
    try:
        home_rails._pill_prefs_path().unlink()
    except OSError:
        pass


def _client(test_app, admin=True, name='owner'):
    from app import user_auth
    u = user_auth.create_user(f'{name}{secrets.token_hex(3)}', secrets.token_urlsafe(12), is_admin=admin)
    c = test_app.test_client()
    c.set_cookie('luma_auth_session', user_auth.create_session(u['id']))
    return c


def test_wheel_libraries_options_actors_and_deal_filters(test_app, wheel_plex):
    c = _client(test_app)

    # Libraries lists only movie libraries (not TV Shows)
    r_libs = c.get('/api/movie-wheel/libraries', environ_base=REMOTE)
    assert r_libs.status_code == 200
    assert [l['title'] for l in r_libs.json['libraries']] == ['Movies', 'Christmas']

    # Options clamps bogus year 8771 and returns genres + decades
    r_opts = c.get('/api/movie-wheel/options?section_id=2', environ_base=REMOTE)
    assert r_opts.status_code == 200
    body = r_opts.json
    assert body['library'] == 'Movies'
    assert body['total'] == 4
    assert any(g['name'] == 'Action' and g['n'] == 2 for g in body['genres'])
    assert [d['decade'] for d in body['decades']] == [2010, 1990]

    # Actors search ranks matches and proxies only valid plex people URLs
    r_act = c.get('/api/movie-wheel/actors?section_id=2&q=tom', environ_base=REMOTE)
    assert r_act.status_code == 200
    assert len(r_act.json['actors']) == 1
    assert r_act.json['actors'][0]['name'] == 'Tom Hanks'
    assert r_act.json['actors'][0]['photo'].startswith('/api/img/plex?url=https%3A%2F%2Fmetadata-static.plex.tv')

    r_act2 = c.get('/api/movie-wheel/actors?section_id=2&q=pacino', environ_base=REMOTE)
    assert r_act2.json['actors'][0]['photo'] == ''  # placeholder icon omitted

    # Deal filtering: kids, unwatched, genre, decade, actor
    kids = c.get('/api/movie-wheel/deal?section_id=2&rated=kids', environ_base=REMOTE).json
    assert {m['rk'] for m in kids['movies']} == {'101', '104'}

    unw = c.get('/api/movie-wheel/deal?section_id=2&genre=action&unwatched=1', environ_base=REMOTE).json
    assert [m['rk'] for m in unw['movies']] == ['103']

    dec90 = c.get('/api/movie-wheel/deal?section_id=2&decade=1990', environ_base=REMOTE).json
    assert {m['rk'] for m in dec90['movies']} == {'101', '103'}

    by_actor = c.get('/api/movie-wheel/deal?section_id=2&actor=55', environ_base=REMOTE).json
    assert [m['rk'] for m in by_actor['movies']] == ['101']

    # IMDb / audience rating filter
    hi_rated = c.get('/api/movie-wheel/deal?section_id=2&min_rating=8', environ_base=REMOTE).json
    assert {m['rk'] for m in hi_rated['movies']} == {'101', '102'}
    assert all(m['rating'] >= 8.0 for m in hi_rated['movies'])


def test_home_pills_editable_server_side_and_returned_in_home(test_app, wheel_plex):
    c = _client(test_app)
    r0 = c.get('/api/home/pills', environ_base=REMOTE)
    assert r0.status_code == 200
    assert [p['id'] for p in r0.json['pills']] == ['storage', 'popcorn', 'libraries', 'activity', 'tv-calendar', 'rooms']
    assert all(p['enabled'] for p in r0.json['pills'])

    # Reorder, hide storage, rename popcorn
    r1 = c.put('/api/home/pills', json={'pills': [
        {'id': 'popcorn', 'enabled': True, 'custom_title': 'Movie Night'},
        {'id': 'libraries', 'enabled': True},
        {'id': 'storage', 'enabled': False},
        {'id': 'activity', 'enabled': True},
        {'id': 'tv-calendar', 'enabled': True},
        {'id': 'rooms', 'enabled': True},
    ]}, environ_base=REMOTE, headers={'Origin': 'http://localhost'})
    assert r1.status_code == 200, r1.json
    pills = r1.json['pills']
    assert [p['id'] for p in pills] == ['popcorn', 'libraries', 'storage', 'activity', 'tv-calendar', 'rooms']
    assert pills[0]['title'] == 'Movie Night'
    assert pills[0]['custom_title'] == 'Movie Night'
    assert pills[0]['default_title'] == 'Popcorn'
    assert pills[2]['enabled'] is False

    # Included in /api/home
    home = c.get('/api/home', environ_base=REMOTE).json
    assert [p['id'] for p in home['pills'][:3]] == ['popcorn', 'libraries', 'storage']
    assert home['pills'][0]['title'] == 'Movie Night'

    # Non-admin rejected
    guest = _client(test_app, admin=False, name='guest')
    assert guest.put('/api/home/pills', json={'pills': []}, environ_base=REMOTE,
                     headers={'Origin': 'http://localhost'}).status_code == 403

    # Invalid custom_title rejected
    assert c.put('/api/home/pills', json={'pills': [
        {'id': 'popcorn', 'enabled': True, 'custom_title': 'x' * 41},
    ]}, environ_base=REMOTE, headers={'Origin': 'http://localhost'}).status_code == 400
