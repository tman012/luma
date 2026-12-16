"""Dec 15, 2026: the popup's colour blur is Plex's, exactly: Plex's colours for every title (Plex's colour service on
the TMDb backdrop for titles outside the library), Plex's own render of them, and the colours on Home's cards."""
import xml.etree.ElementTree as ET

import pytest
from flask import Flask

from app import home_rails, ultrablur_routes as ub

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 100
UB = '<UltraBlurColors topLeft="0A3245" topRight="1360a2" bottomRight="071932" bottomLeft="0d3044"/>'


class FakeResp:
    def __init__(self, status=200, body=b'', data=None):
        self.status_code, self.content, self._data = status, body, data

    def json(self):
        return self._data


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return FakeResp(200, PNG)


class FakePlex:
    plex_url = 'http://plex'
    is_configured = True

    def __init__(self, root=None):
        self.root, self.gets, self._session = root, [], FakeSession()

    def _get(self, path, params=None, timeout=15):
        self.gets.append((path, params))
        return self.root


class Settings:
    def get(self, key, default=None):
        return 'key' if key == 'apis.tmdb.api_key' else default


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('LUMA_CACHE_DIR', str(tmp_path))
    ub._tmdb_colors_cache.clear()
    ub._ultrablur_cache.clear()
    app = Flask(__name__)
    app.register_blueprint(ub.bp)
    return app.test_client()


def use(plex):
    ub.init(plex=plex, settings_manager=Settings(), cache_put=lambda c, k, v, limit=500: c.__setitem__(k, v))


def test_tmdb_colours_are_plexs_colour_service_on_the_tmdb_backdrop(client, monkeypatch):
    plex = FakePlex(ET.fromstring(f'<MediaContainer>{UB}</MediaContainer>'))
    use(plex)
    monkeypatch.setattr(ub.requests, 'get', lambda url, params=None, timeout=None: FakeResp(200, data={'backdrop_path': '/bd.jpg'}))
    body = client.get('/api/tmdb/colors/603').get_json()
    assert plex.gets == [('/services/ultrablur/colors', {'url': 'https://image.tmdb.org/t/p/w780/bd.jpg'})]
    assert (body['topLeft'], body['topRight'], body['bottomRight'], body['bottomLeft']) == ('#0A3245', '#1360a2', '#071932', '#0d3044')
    assert ub.tmdb_colors_cached('movie', '603')['topLeft'] == '#0A3245'


def test_a_plex_failure_is_not_cached_as_no_colours(client, monkeypatch):
    plex = FakePlex(None)
    use(plex)
    monkeypatch.setattr(ub.requests, 'get', lambda url, params=None, timeout=None: FakeResp(200, data={'backdrop_path': '/bd.jpg'}))
    assert client.get('/api/tmdb/colors/603').get_json()['topLeft'] is None
    assert ub._tmdb_colors_cache == {}
    assert ub._fetch_ultrablur_colors(11)['topLeft'] is None
    assert 11 not in ub._ultrablur_cache


def test_the_render_is_plexs_at_48x104_without_noise_and_kept_on_disk(client, tmp_path):
    plex = FakePlex()
    use(plex)
    q = '?topLeft=0a3245&topRight=1360A2&bottomRight=071932&bottomLeft=0d3044'
    r = client.get('/api/plex/ultrablur/image' + q)
    assert r.status_code == 200 and r.data == PNG and 'immutable' in r.headers['Cache-Control']
    (url, params), = plex._session.calls
    assert url == 'http://plex/services/ultrablur/image'
    assert params == {'topLeft': '0a3245', 'topRight': '1360A2', 'bottomRight': '071932', 'bottomLeft': '0d3044',
                      'width': 48, 'height': 104, 'noise': 0}
    assert client.get('/api/plex/ultrablur/image' + q).data == PNG
    assert len(plex._session.calls) == 1                     # the second answer came from the disk copy
    assert (tmp_path / 'ultrablur' / '0a3245-1360a2-071932-0d3044.png').is_file()


def test_the_render_wants_four_colours(client):
    use(FakePlex())
    assert client.get('/api/plex/ultrablur/image?topLeft=0a3245').status_code == 400
    assert client.get('/api/plex/ultrablur/image?topLeft=zz&topRight=1&bottomRight=2&bottomLeft=3').status_code == 400


def test_home_cards_carry_plexs_colours_for_the_title_they_open():
    movie = ET.fromstring(f'<Video ratingKey="5" type="movie" title="Avatar" year="2009">{UB}</Video>')
    episode = ET.fromstring(f'<Video ratingKey="6" type="episode" title="Pilot" grandparentRatingKey="9" grandparentTitle="Show">{UB}</Video>')
    assert home_rails._card(movie)['ultrablur'] == {'topLeft': '#0a3245', 'topRight': '#1360a2', 'bottomRight': '#071932', 'bottomLeft': '#0d3044'}
    assert 'ultrablur' not in home_rails._card(episode)       # an episode's colours are its own art's, not its show's


def test_other_cards_get_the_colours_the_server_already_holds_and_nothing_is_fetched(client):
    use(FakePlex())
    pal = ub._palette_from_corners({'topLeft': '#111111', 'topRight': '#222222', 'bottomRight': '#333333', 'bottomLeft': '#444444'})
    ub._ultrablur_cache[9] = {'colors': pal, 'ts': 1e12}
    ub._tmdb_colors_cache['movie:603'] = {'colors': pal, 'ts': 1e12}
    ep = {'key': '6', 'type': 'episode', 'show_key': '9'}
    tmdb = {'key': 'tmdb-movie-603', 'type': 'movie', 'tmdb_id': 603}
    unknown = {'key': 'tmdb-movie-604', 'type': 'movie', 'tmdb_id': 604}
    assert home_rails.with_colors(ep)['ultrablur']['topLeft'] == '#111111'
    assert home_rails.with_colors(tmdb)['ultrablur']['bottomLeft'] == '#444444'
    assert 'ultrablur' not in home_rails.with_colors(unknown)


def test_episode_cards_shows_are_read_in_one_background_batch_for_the_next_home(client):
    root = ET.fromstring(f'<MediaContainer><Directory ratingKey="81598" type="show">{UB}</Directory>'
                         f'<Directory ratingKey="28488" type="show"/></MediaContainer>')
    plex = FakePlex(root)
    use(plex)
    ub.fill_colors_later(['81598', '28488', '81598', 'x'])
    ub._fill_pool.submit(lambda: None).result(timeout=5)      # the one worker has finished the batch
    assert plex.gets == [('/library/metadata/81598,28488', None)]
    assert ub._ultrablur_cache[81598]['colors']['topLeft'] == '#0A3245'
    assert 28488 not in ub._ultrablur_cache                    # no colours from Plex: nothing made up
    ub.fill_colors_later(['81598'])                            # held now: not asked again
    ub._fill_pool.submit(lambda: None).result(timeout=5)
    assert len(plex.gets) == 1
    assert home_rails.with_colors({'key': '6', 'type': 'episode', 'show_key': '81598'})['ultrablur']['topLeft'] == '#0a3245'


def test_a_failed_background_read_stores_nothing():
    use(FakePlex(None))
    ub._ultrablur_cache.clear()
    ub.fill_colors_later(['5'])
    ub._fill_pool.submit(lambda: None).result(timeout=5)
    assert ub._ultrablur_cache == {} and ub._filling == set()


def test_home_cards_outside_the_library_get_their_colours_read_in_the_background(client, monkeypatch):
    """Dec 16 (the owner's recording): a What you're missing card the phone had not warmed opened on the plain dark
    sheet; its colours are now read in the background, so the next Home load carries them."""
    plex = FakePlex(ET.fromstring(f'<MediaContainer>{UB}</MediaContainer>'))
    use(plex)
    asked = []
    monkeypatch.setattr(ub.requests, 'get', lambda url, params=None, timeout=None: asked.append(url) or FakeResp(200, data={'backdrop_path': '/bd.jpg'}))
    wym = {'key': 'tmdb-movie-603', 'type': 'movie', 'tmdb_id': 603, 'title': 'The Matrix'}
    show = {'key': 'tmdb-tv-1399', 'type': 'tv', 'tmdb_id': 1399, 'title': 'Show'}
    home_rails._fill_missing_colors([], [{'items': [wym, show, dict(wym)]}])
    ub._fill_pool.submit(lambda: None).result(timeout=5)
    assert asked == ['https://api.themoviedb.org/3/movie/603', 'https://api.themoviedb.org/3/tv/1399']
    assert home_rails.with_colors(wym)['ultrablur']['topLeft'] == '#0a3245'
    assert home_rails.with_colors(show)['ultrablur']['topLeft'] == '#0a3245'
    home_rails._fill_missing_colors([], [{'items': [wym]}])         # held now: not asked again
    ub._fill_pool.submit(lambda: None).result(timeout=5)
    assert len(asked) == 2 and ub._tmdb_filling == set()


def test_a_failed_background_tmdb_read_stores_nothing(client, monkeypatch):
    use(FakePlex(None))
    monkeypatch.setattr(ub.requests, 'get', lambda url, params=None, timeout=None: FakeResp(200, data={'backdrop_path': '/bd.jpg'}))
    ub.fill_tmdb_colors_later([('movie', 603)])
    ub._fill_pool.submit(lambda: None).result(timeout=5)
    assert ub._tmdb_colors_cache == {} and ub._tmdb_filling == set()
