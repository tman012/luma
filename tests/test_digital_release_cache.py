"""US digital release dates: a lookup that failed is not stored as "no date" for a day."""
import json

import pytest
import requests

from app import digital_release_cache as drc

US = {'poster_path': '/p5.jpg', 'release_dates': {'results': [
    {'iso_3166_1': 'US', 'release_dates': [{'type': 4, 'release_date': '2026-11-03T00:00:00Z'}]}]}}


def dates(ids):
    return {i: e['date'] for i, e in drc.get_entries(ids).items()}


class Resp:
    def __init__(self, status, js=None):
        self.status_code, self._js, self.headers = status, js, {'Retry-After': '0'}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        return self._js


@pytest.fixture
def tmdb(tmp_path, monkeypatch):
    class T:
        now, answer, calls = 1_000_000.0, None, 0
    t = T()
    monkeypatch.setattr(drc, '_mem', None)
    monkeypatch.setattr(drc, '_cache_path', lambda: tmp_path / 'dates.json')
    monkeypatch.setattr(drc, '_api_key', lambda: 'k')
    monkeypatch.setattr(drc.time, 'time', lambda: t.now)
    monkeypatch.setattr(drc.time, 'sleep', lambda s: None)

    def get(url, **_k):
        t.calls += 1
        if isinstance(t.answer, Exception):
            raise t.answer
        return t.answer
    monkeypatch.setattr(drc.requests, 'get', get)
    return t


@pytest.mark.parametrize('failure', [requests.ConnectionError('down'), Resp(500), Resp(429), Resp(401)])
def test_a_failed_lookup_is_tried_again_soon(tmdb, failure):
    tmdb.answer = failure
    assert dates([5]) == {5: None}
    n = tmdb.calls
    tmdb.answer = Resp(200, US)
    assert dates([5]) == {5: None} and tmdb.calls == n                 # not at once
    tmdb.now += drc.ERROR_RETRY_SEC + 1
    assert dates([5]) == {5: '2026-11-03'}


@pytest.mark.parametrize('answer', [Resp(404), Resp(200, {'release_dates': {'results': []}})])
def test_no_date_is_remembered_for_a_day(tmdb, answer):
    tmdb.answer = answer
    dates([5])
    tmdb.now += drc.CACHE_TTL_SEC - 1
    assert dates([5]) == {5: None} and tmdb.calls == 1
    tmdb.now += 2
    dates([5])
    assert tmdb.calls == 2


def test_a_known_date_outlives_a_failure(tmdb, tmp_path):
    tmdb.answer = Resp(200, US)
    dates([5])
    tmdb.now += drc.CACHE_TTL_SEC + 1
    tmdb.answer = requests.ConnectionError('down')
    assert dates([5]) == {5: '2026-11-03'}
    assert json.loads((tmp_path / 'dates.json').read_text())['entries']['5']['date'] == '2026-11-03'


def test_the_poster_comes_with_the_date_and_is_kept(tmdb):
    tmdb.answer = Resp(200, US)
    rows = [{'tmdb_id': 5}]
    drc.enrich_watchlist_items(rows)
    assert rows[0]['poster_path'] == '/p5.jpg' and rows[0]['digital_release_label'] == 'Nov 3'
    drc.enrich_watchlist_items(rows)
    assert tmdb.calls == 1                                                             # Home loads don't ask again
    tmdb.now += drc.CACHE_TTL_SEC + 1
    tmdb.answer = requests.ConnectionError('down')
    drc.enrich_watchlist_items(rows)
    assert rows[0]['poster_path'] == '/p5.jpg'


def test_a_file_from_before_posters_were_kept_is_filled_in_once(tmdb, tmp_path):
    (tmp_path / 'dates.json').write_text(json.dumps({'entries': {'5': {'date': '2026-11-03', 'fetched_at': tmdb.now}}}))
    tmdb.answer = Resp(200, {'poster_path': '/p5.jpg', 'release_dates': {'results': []}})
    assert drc.get_entries([5])[5]['poster'] == '/p5.jpg' and dates([5]) == {5: '2026-11-03'} and tmdb.calls == 1
