"""Plex not answering is not "you own none of it": the ownership routes say so (502)
and nothing partial is remembered."""
import xml.etree.ElementTree as ET

import pytest

import app.main
from app.plex_service import PlexService
from tests.test_home_rails import REMOTE, _client

SEASONS = ('<MediaContainer><Directory title="All episodes" key="/x/allLeaves"/>'
           '<Directory ratingKey="11" index="1" title="Season 1" leafCount="2"/>'
           '<Directory ratingKey="12" index="2" title="Season 2" leafCount="1"/></MediaContainer>')
EPS = {
    11: '<MediaContainer><Video ratingKey="111" index="1" parentIndex="1" title="a"/><Video ratingKey="112" index="2" parentIndex="1" title="b"/></MediaContainer>',
    12: '<MediaContainer><Video ratingKey="121" index="1" parentIndex="2" title="c"/></MediaContainer>',
}


@pytest.fixture
def plex(monkeypatch):
    """A PlexService whose answers the test controls: down holds the paths that don't answer."""
    svc = PlexService('http://plex.test:32400', 'tok')
    monkeypatch.setattr(svc, '_episodes_cache', {})
    svc.down, svc.asked = set(), []

    def get(path, params=None, timeout=15):
        svc.asked.append(path)
        rk = int(path.split('/')[3])
        if rk in svc.down:
            return None
        return ET.fromstring(SEASONS if rk == 10 else EPS[rk])
    monkeypatch.setattr(svc, '_get', get)
    return svc


def test_a_full_answer_is_complete_and_kept(plex):
    eps = plex.all_show_episodes(10)
    assert [(e['season_number'], e['episode_number']) for e in eps] == [(1, 1), (1, 2), (2, 1)]
    n = len(plex.asked)
    assert plex.all_show_episodes(10) == eps and plex.get_show_episodes(10) == eps
    assert len(plex.asked) == n


@pytest.mark.parametrize('down', [10, 12])
def test_the_show_or_one_season_not_answering_is_unknown_and_not_kept(plex, down):
    plex.down = {down}
    assert plex.all_show_episodes(10) is None
    assert len(plex.get_show_episodes(10)) == (0 if down == 10 else 2)     # what did arrive, for the season lists
    plex.down = set()
    assert len(plex.all_show_episodes(10)) == 3


@pytest.fixture
def routes(test_app, monkeypatch, plex):
    monkeypatch.setattr(app.main, 'plex_service', plex)
    monkeypatch.setattr(plex, 'build_ownership_index', lambda force=False: {'tv_by_tvdb': {77: {'rating_key': 10}}})
    saved = {}
    monkeypatch.setattr(app.main.library_cache, 'get_tv_episode_ownership', lambda k, max_age_seconds=0: saved.get(k))
    monkeypatch.setattr(app.main.library_cache, 'update_tv_episode_ownership', lambda k, v, *a, **kw: saved.__setitem__(k, v))
    return plex, saved, _client(test_app)


@pytest.mark.parametrize('url', ['/api/tv/ownership/77', '/api/tv/ownership/77/cached'])
def test_routes_answer_502_and_then_recover(routes, url):
    plex, saved, c = routes
    plex.down = {12}
    r = c.get(url, environ_base=REMOTE)
    assert r.status_code == 502 and r.get_json()['success'] is False
    assert 'episodes' not in r.get_json() and saved == {}
    plex.down = set()
    r = c.get(url, environ_base=REMOTE)
    assert r.status_code == 200
    assert sorted(r.get_json()['episodes']) == ['s1e1', 's1e2', 's2e1'] and r.get_json()['is_owned'] is True


def test_a_show_plex_does_not_have_is_still_none(routes):
    _, _, c = routes
    r = c.get('/api/tv/ownership/78/cached', environ_base=REMOTE)
    assert r.status_code == 200
    assert r.get_json()['is_owned'] is False and r.get_json()['episodes'] == {}


def test_the_library_index_failing_is_unknown(routes, monkeypatch):
    plex, _, c = routes

    def down(force=False):
        raise RuntimeError('plex down')
    monkeypatch.setattr(plex, 'build_ownership_index', down)
    assert c.get('/api/tv/ownership/77/cached', environ_base=REMOTE).status_code == 502
