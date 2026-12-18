"""Backend tests for GET /api/library/sections and GET /api/library/browse/<section_id>."""
import xml.etree.ElementTree as ET

import pytest

from app import home_rails

SECTIONS = """<MediaContainer>
<Directory key="1" type="movie" title="Movies"/>
<Directory key="2" type="show" title="TV Shows"/>
<Directory key="3" type="artist" title="Music"/>
<Directory key="4" type="movie" title="4K Movies"/>
</MediaContainer>"""

MOVIES_XML = """<MediaContainer totalSize="2">
<Video ratingKey="21" type="movie" title="Heat" year="1995" contentRating="R" duration="10200000"
 thumb="/library/metadata/21/thumb/3" art="/library/metadata/21/art/3">
  <Genre tag="Crime"/><Genre tag="Drama"/>
  <Guid id="tmdb://949"/>
  <UltraBlurColors topLeft="112233" topRight="223344" bottomRight="334455" bottomLeft="445566"/>
</Video>
</MediaContainer>"""

SHOWS_XML = """<MediaContainer totalSize="1">
<Directory ratingKey="31" type="show" title="Severance" year="2022" contentRating="TV-MA" studio="Apple TV+"
 childCount="2" thumb="/library/metadata/31/thumb/4" art="/library/metadata/31/art/4">
  <Genre tag="Drama"/><Genre tag="Sci-Fi"/>
  <Guid id="tmdb://95396"/>
</Directory>
</MediaContainer>"""

FIRST_CHAR_XML = """<MediaContainer>
<Directory key="%23" title="#" size="5"/>
<Directory key="A" title="A" size="12"/>
<Directory key="M" title="M" size="8"/>
</MediaContainer>"""

GENRES_XML = """<MediaContainer>
<Directory key="49" title="Action"/>
<Directory key="94" title="Comedy"/>
</MediaContainer>"""

YEARS_XML = """<MediaContainer>
<Directory key="2010" title="2010"/>
<Directory key="2026" title="2026"/>
<Directory key="8771" title="8771"/>
<Directory key="1200" title="1200"/>
</MediaContainer>"""


class FakeBrowsePlex:
    is_configured = True

    def __init__(self):
        self.calls = []
        self.fail = False

    def _get(self, path, params=None, timeout=15):
        self.calls.append((path, list(params) if isinstance(params, list) else dict(params or {})))
        if self.fail:
            return None
        if path == '/library/sections':
            return ET.fromstring(SECTIONS)
        if path == '/library/sections/1/firstCharacter':
            return ET.fromstring(FIRST_CHAR_XML)
        if path == '/library/sections/1/genre':
            return ET.fromstring(GENRES_XML)
        if path == '/library/sections/1/year':
            return ET.fromstring(YEARS_XML)
        if path == '/library/sections/1/all':
            return ET.fromstring(MOVIES_XML)
        if path == '/library/sections/2/all':
            return ET.fromstring(SHOWS_XML)
        return ET.fromstring('<MediaContainer totalSize="0"/>')


@pytest.fixture
def browse_plex(test_app):
    fake = FakeBrowsePlex()
    old = dict(home_rails._cfg)
    home_rails._cfg['get_plex'] = lambda: fake
    try:
        home_rails.save_prefs({'order': ['4', '1', '2'], 'hidden': ['4']})
        yield fake
    finally:
        home_rails._cfg.clear()
        home_rails._cfg.update(old)


def _client(test_app):
    import secrets
    from app import user_auth
    u = user_auth.create_user(f'lib{secrets.token_hex(3)}', secrets.token_urlsafe(12), is_admin=False)
    c = test_app.test_client()
    c.set_cookie('luma_auth_session', user_auth.create_session(u['id']))
    return c


def test_library_sections_orders_enabled_before_hidden_and_excludes_music(test_app, browse_plex):
    c = _client(test_app)
    r = c.get('/api/library/sections')
    assert r.status_code == 200
    secs = r.get_json()['sections']
    # Music (type='artist') excluded; enabled sections ('1', '2') come before hidden ('4')
    assert [(s['id'], s['title'], s['type'], s['enabled']) for s in secs] == [
        ('1', 'Movies', 'movie', True),
        ('2', 'TV Shows', 'show', True),
        ('4', '4K Movies', 'movie', False),
    ]


def test_library_browse_movies_shows_sorting_pagination_and_title_filter(test_app, browse_plex):
    c = _client(test_app)
    r = c.get('/api/library/browse/1?sort=titleSort:asc&offset=0&limit=1&q=Heat')
    assert r.status_code == 200
    body = r.get_json()
    assert body['section']['id'] == '1'
    assert body['total'] == 2
    assert body['has_more'] is True
    assert len(body['items']) == 1
    item = body['items'][0]
    assert item['key'] == '21'
    assert item['title'] == 'Heat'
    assert item['tmdb_hint'] == 949
    assert item['content_rating'] == 'R'
    assert item['genres'] == ['Crime', 'Drama']
    assert item['ultrablur']['topLeft'] == '#112233'
    assert '/api/img/plex?' in item['poster']

    # Verify Plex query params forwarded accurately
    _, params = browse_plex.calls[-1]
    assert ('type', 1) in params
    assert ('sort', 'titleSort:asc') in params
    assert ('title', 'Heat') in params
    assert ('X-Plex-Container-Start', 0) in params
    assert ('X-Plex-Container-Size', 1) in params

    # Invalid sort falls back safely to addedAt:desc; TV section passes type=2
    r_tv = c.get('/api/library/browse/2?sort=evil;drop')
    assert r_tv.status_code == 200
    tv_body = r_tv.get_json()
    assert tv_body['items'][0]['title'] == 'Severance'
    assert tv_body['items'][0]['seasons_count'] == 2
    assert tv_body['items'][0]['network'] == 'Apple TV+'
    _, tv_params = browse_plex.calls[-1]
    assert ('type', 2) in tv_params
    assert ('sort', 'addedAt:desc') in tv_params


def test_library_browse_404_and_503(test_app, browse_plex):
    c = _client(test_app)
    assert c.get('/api/library/browse/999').status_code == 404
    browse_plex.fail = True
    assert c.get('/api/library/sections').status_code == 503
    assert c.get('/api/library/browse/1').status_code == 503


def test_library_browse_returns_az_letters_index_only_for_alphabetical_unfiltered(test_app, browse_plex):
    c = _client(test_app)
    r = c.get('/api/library/browse/1?sort=titleSort:asc&include_index=1')
    assert r.status_code == 200
    assert r.get_json()['letters'] == [
        {'letter': '#', 'offset': 0, 'count': 5},
        {'letter': 'A', 'offset': 5, 'count': 12},
        {'letter': 'M', 'offset': 17, 'count': 8},
    ]

    # Not included for non-alphabetical sort or filtered search
    assert 'letters' not in c.get('/api/library/browse/1?sort=addedAt:desc&include_index=1').get_json()
    assert 'letters' not in c.get('/api/library/browse/1?sort=titleSort:asc&q=Heat&include_index=1').get_json()


def test_home_watchlist_ids_returns_movie_and_tv_tmdb_ids(test_app, tmp_path, monkeypatch):
    from app import movie_scanner, movie_settings, movie_watchlist, tv_store
    monkeypatch.setitem(movie_settings._cfg, 'db_path', str(tmp_path / 'mdb' / 'movies.db'))
    monkeypatch.setitem(movie_settings._cfg, 'seed_path', str(movie_settings.SEED_FILE))
    monkeypatch.setattr(movie_scanner, 'on_watchlist_added', lambda *a, **k: None)
    monkeypatch.setitem(tv_store._cfg, 'db_path', str(tmp_path / 'tvdb' / 'tv.db'))

    movie_watchlist.add({'tmdb_id': 11111, 'title': 'Digger', 'year': 2026})
    with tv_store.connect() as conn:
        conn.execute(
            "INSERT INTO series (tmdb_id, title, sort_title, monitored, added_at) VALUES (?, ?, ?, 1, 1000.0)",
            (22222, 'Severance', 'severance'),
        )

    c = _client(test_app)
    r = c.get('/api/home/watchlist-ids')
    assert r.status_code == 200
    body = r.get_json()
    assert 11111 in body['movies']
    assert 22222 in body['tv']


def test_library_filters_and_multi_select_browse(test_app, browse_plex):
    c = _client(test_app)
    r = c.get('/api/library/filters/1')
    assert r.status_code == 200
    assert r.get_json() == {
        'genres': [{'id': '49', 'title': 'Action'}, {'id': '94', 'title': 'Comedy'}],
        'years': [2026, 2010],
    }

    r2 = c.get('/api/library/browse/1?sort=audienceRating:desc&genre=49,94&year=2010,2011&decade=2010&min_rating=7&include_index=1')
    assert r2.status_code == 200
    assert 'letters' not in r2.get_json()
    _, params = browse_plex.calls[-1]
    assert ('sort', 'audienceRating:desc') in params
    assert ('genre', '49') in params
    assert ('genre', '94') in params
    assert ('year', '2010,2011') in params
    assert ('decade', '2010') in params
    assert ('audienceRating>>', '7') in params
