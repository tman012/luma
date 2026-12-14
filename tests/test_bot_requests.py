"""The bot's download, watchlist and recently-added routes (voice and Home Assistant, through the MCP server):
who may use them, and what a request does to Luma's own watchlist and TV. No network: fake TMDB, tmp databases."""
import xml.etree.ElementTree as ET

import pytest

from app import bot_requests as br, movie_scanner, movie_settings as ms, movie_watchlist as mw, tv_search, tv_store
from tests.test_file_management import HDR, minimal as minimal_app, store  # noqa: F401
from tests.test_home_rails import REMOTE, _client
from tests.test_tv_calendar import aired, scanned  # noqa: F401
from tests.test_tv_libraries import tv_env  # noqa: F401
from tests.test_tv_scan import lib, rows, select  # noqa: F401
from tests.tv_fake import fake_tmdb  # noqa: F401

KEY = 'test-service-key'
DL = '/api/bot/download'
PAY, SEV = 6001, 95396            # only on TMDB; in the library


@pytest.fixture
def bot(minimal_app, scanned, monkeypatch, tmp_path):  # noqa: F811
    import app.main
    from app import digital_release_cache as drc
    owner = _client(minimal_app)
    monkeypatch.setattr(app.main, '_SERVICE_API_KEY', KEY)
    monkeypatch.setitem(ms._cfg, 'db_path', str(tmp_path / 'movies.db'))
    monkeypatch.setattr(drc, 'get_entries', lambda ids: {2: {'date': '2026-12-20', 'poster': None}})
    kicked, searched = [], []
    monkeypatch.setattr(movie_scanner, 'on_watchlist_added', lambda tid, now=None: kicked.append(tid))
    monkeypatch.setattr(tv_search, 'run_plan', lambda sid, p, **k: searched.append([(x['season'], len(x['ids'])) for x in p]))

    def call(method='POST', url=DL, body=None, key=KEY, **q):
        headers = dict(HDR, **({'X-API-Key': key} if key else {}))
        return minimal_app.test_client().open(url, method=method, json=body, query_string=q, environ_base=REMOTE,
                                              headers=headers)
    call.kicked, call.searched, call.owner = kicked, searched, owner
    return call


def _eps(tmdb_id):
    return {(r['season_number'], r['episode_number']) for r in rows(
        'SELECT e.season_number, e.episode_number FROM episodes e JOIN series s ON s.id = e.series_id'
        ' WHERE s.tmdb_id = ? AND s.monitored = 1 AND e.monitored = 1', tmdb_id)}


def test_signed_out_and_wrong_key_are_refused(bot):
    body = {'media_type': 'movie', 'tmdb_id': 348, 'title': 'Alien'}
    for key in (None, 'wrong'):
        assert bot(body=body, key=key).status_code == 401
        assert bot('GET', '/api/bot/watchlist', key=key).status_code == 401
        assert bot('GET', '/api/bot/recent', key=key).status_code == 401
    assert mw.tmdb_ids() == []


def test_a_signed_in_user_who_is_not_the_owner_cannot_download(minimal_app, bot):  # noqa: F811
    import app.user_auth as ua
    uid = ua.create_user('guest', '4321', is_admin=False)
    c = minimal_app.test_client()
    r = c.post('/api/auth/login', json={'name': 'guest', 'pin': '4321'}, environ_base=REMOTE, headers=HDR)
    assert uid and r.status_code == 200, r.get_json()
    r = c.post(DL, json={'media_type': 'movie', 'tmdb_id': 348, 'title': 'Alien'}, environ_base=REMOTE, headers=HDR)
    assert r.status_code == 403 and mw.tmdb_ids() == []


def test_the_orb_says_who_is_the_owner(minimal_app, bot, monkeypatch):  # noqa: F811
    import app.user_auth as ua
    from types import SimpleNamespace
    from app import local_voice
    sent = []
    monkeypatch.setenv('LUMA_LOCAL_VOICE_URL', 'http://voice.fake')
    monkeypatch.setenv('LUMA_LOCAL_VOICE_KEY', 'k')
    monkeypatch.setattr(local_voice.requests, 'post', lambda url, **k: sent.append(k['headers']['X-Voice-Owner'])
                        or SimpleNamespace(status_code=200, json=lambda: {'ok': True}))
    ua.create_user('guest', '4321', is_admin=False)
    guest = minimal_app.test_client()
    guest.post('/api/auth/login', json={'name': 'guest', 'pin': '4321'}, environ_base=REMOTE, headers=HDR)
    for c in (bot.owner, guest):
        r = c.post('/api/voice/local/text', json={'text': 'download alien'}, environ_base=REMOTE, headers=HDR)
        assert r.status_code == 200, r.get_json()
    assert sent == ['1', '0']


def test_movie_joins_the_watchlist_and_asking_again_keeps_its_profile(bot):
    r = bot(body={'media_type': 'movie', 'tmdb_id': 348, 'title': ' Alien ', 'year': 1979}).get_json()
    assert r['success'] and r['already_exists'] is False and r['message'].startswith('Added Alien to the watchlist.')
    other = ms.save_profile({**ms.profiles()[0], 'name': 'Remux'})['id'] if len(ms.profiles()) < 2 else ms.profiles()[1]['id']
    name = next(p['name'] for p in ms.profiles() if p['id'] == other)
    assert bot(body={'media_type': 'movie', 'tmdb_id': 348, 'title': 'Alien', 'quality_profile': name.upper()}).get_json()['success']
    r = bot(body={'media_type': 'movie', 'tmdb_id': 348, 'title': 'Alien'}).get_json()
    assert r['already_exists'] is True and [m['profile_id'] for m in mw.movies()] == [other]
    assert bot.kicked == [348, 348, 348]                                       # searched again each time
    r = bot(body={'media_type': 'movie', 'tmdb_id': 5, 'title': 'X', 'quality_profile': 'nope'}).get_json()
    assert r['success'] is False and 'nope' in r['message'] and mw.tmdb_ids() == [348]


@pytest.mark.parametrize('body', [
    {}, {'media_type': 'book', 'tmdb_id': 1, 'title': 'X'}, {'media_type': 'movie', 'title': 'X'},
    {'media_type': 'movie', 'tmdb_id': True, 'title': 'X'}, {'media_type': 'movie', 'tmdb_id': 1, 'title': ' '},
    {'media_type': 'movie', 'tmdb_id': 1, 'title': 'X', 'season': 1}, {'media_type': 'movie', 'tmdb_id': 1, 'title': 'X', 'year': 'x'},
    {'media_type': 'tv', 'tmdb_id': 1, 'title': 'X', 'season': '1'}, {'media_type': 'tv', 'tmdb_id': 1, 'title': 'X', 'episode': 1}])
def test_bad_requests_change_nothing(bot, body):
    assert bot(body=body).status_code == 400
    assert mw.tmdb_ids() == []


def test_one_season_of_a_new_show(bot):
    r = bot(body={'media_type': 'tv', 'tmdb_id': PAY, 'title': 'Severance Pay', 'season': 1, 'episode': 44}).get_json()
    assert r == {'success': False, 'message': 'Severance Pay has no season 1 episode 44'}
    r = bot(body={'media_type': 'tv', 'tmdb_id': PAY, 'title': 'Severance Pay', 'season': 4}).get_json()
    assert r == {'success': False, 'message': 'Severance Pay has no season 4'}
    assert not rows('SELECT id FROM series WHERE tmdb_id = ?', PAY)                   # nothing left behind
    r = bot(body={'media_type': 'tv', 'tmdb_id': PAY, 'title': 'Severance Pay', 'season': 1}).get_json()
    assert r['success'] and _eps(PAY) == {(1, 1), (1, 2), (1, 3)} and r['already_exists'] is False


def test_a_whole_new_show(bot):
    r = bot(body={'media_type': 'tv', 'tmdb_id': PAY, 'title': 'Severance Pay'}).get_json()
    assert r['success'] and r['message'].startswith('Added Severance Pay.') and _eps(PAY) == {(1, 1), (1, 2), (1, 3)}


def test_a_season_and_an_episode_of_a_show_luma_has(bot):
    with tv_store.write() as conn:
        conn.execute('UPDATE episodes SET monitored = 0')
        conn.execute("UPDATE episodes SET air_date = '2026-01-01'")
    r = bot(body={'media_type': 'tv', 'tmdb_id': SEV, 'title': 'Severance', 'season': 2, 'episode': 3}).get_json()
    assert r['message'] == 'Looking for Severance season 2 episode 3 now.' and _eps(SEV) == {(2, 3)}
    assert bot.searched == [[(2, 1)]]
    r = bot(body={'media_type': 'tv', 'tmdb_id': SEV, 'title': 'Severance', 'season': 2}).get_json()
    assert r['already_exists'] and {s for s, _ in _eps(SEV)} == {2} and len(_eps(SEV)) == 10
    assert bot(body={'media_type': 'tv', 'tmdb_id': SEV, 'title': 'Severance', 'season': 9}).get_json()['success'] is False
    assert bot(body={'media_type': 'tv', 'tmdb_id': SEV, 'title': 'Severance', 'season': 2, 'episode': 99}).get_json()['success'] is False
    assert len(_eps(SEV)) == 10
    with tv_store.write() as conn:                              # a show left off stays off when there's no such season
        conn.execute('UPDATE series SET monitored = 0')
    bot(body={'media_type': 'tv', 'tmdb_id': SEV, 'title': 'Severance', 'season': 9})
    assert not rows('SELECT id FROM series WHERE monitored = 1')


def test_a_whole_show_with_many_gaps_is_left_to_the_sweep(bot, monkeypatch):
    monkeypatch.setattr(tv_search, 'CONFIRM_OVER', 1)
    with tv_store.write() as conn:
        conn.execute("UPDATE episodes SET air_date = '2026-01-01'")
    r = bot(body={'media_type': 'tv', 'tmdb_id': SEV, 'title': 'Severance'}).get_json()
    assert r['success'] and 'over the next few nights' in r['message'] and bot.searched == []
    assert {s for s, _ in _eps(SEV)} == {1, 2}


def test_watchlist_lists_films_and_unpremiered_shows(bot):
    for tid, t in ((1, 'Later'), (2, 'Soon')):
        mw.add({'tmdb_id': tid, 'title': t, 'year': 2026})
    with tv_store.write() as conn:
        conn.execute('UPDATE series SET monitored = 1')
        conn.execute("UPDATE episodes SET air_date = '2026-01-01'")
        conn.execute("UPDATE episodes SET air_date = '2099-01-01' WHERE series_id = (SELECT id FROM series WHERE tmdb_id = 70523)")
    d = bot('GET', '/api/bot/watchlist').get_json()
    assert [m['title'] for m in d['movies']] == ['Soon', 'Later'] and 'profile_id' not in d['movies'][0]
    assert [(s['tmdb_id'], s['premiere_date']) for s in d['shows']] == [(70523, '2099-01-01')]


class Plex:
    is_configured = True
    silent = ()

    def _get(self, path, params=None, timeout=15):
        if path in self.silent:
            return None
        return ET.fromstring({
            '/library/sections': '<M><Directory key="1" type="movie" title="4K"/><Directory key="2" type="movie" title="Movies"/>'
                                 '<Directory key="3" type="show" title="TV"/><Directory key="4" type="artist" title="Music"/></M>',
            '/library/sections/1/all': '<M><Video ratingKey="10" title="Dune" year="2021" addedAt="500"/></M>',
            '/library/sections/2/all': '<M><Video ratingKey="20" title="Dune" year="2021" addedAt="400"/>'
                                       '<Video ratingKey="21" title="Heat" year="1995" addedAt="300"/></M>',
            '/library/sections/3/all': '<M><Video grandparentRatingKey="30" grandparentTitle="Bluey" title="Dad" addedAt="450"/>'
                                       '<Video grandparentRatingKey="30" grandparentTitle="Bluey" title="Bike" addedAt="440"/></M>',
        }[path])


def test_recent_is_one_entry_a_title_newest_first():
    got = br.recent(Plex(), None, 20)
    assert [(r['title'], r['media_type'], r['rating_key']) for r in got] == [
        ('Dune', 'movie', '10'), ('Bluey', 'tv', '30'), ('Heat', 'movie', '21')]
    assert [r['title'] for r in br.recent(Plex(), 'movie', 1)] == ['Dune']
    for path in ('/library/sections', '/library/sections/2/all'):
        p = Plex()
        p.silent = (path,)
        assert br.recent(p, None, 20) is None                                 # never a partial list


def test_recent_route(bot, monkeypatch):
    from app import plex_service as ps
    monkeypatch.setattr(ps, 'plex_service', Plex())
    assert len(bot('GET', '/api/bot/recent', limit='2').get_json()['items']) == 2
    assert bot('GET', '/api/bot/recent', limit='0').status_code == 400
    p = Plex()
    p.silent = ('/library/sections',)
    monkeypatch.setattr(ps, 'plex_service', p)
    assert bot('GET', '/api/bot/recent').status_code == 502
