"""The artwork disk cache (app/art_cache.py) and the image proxies that use it (app/image_routes.py)."""
import threading
import time
from unittest import mock

import pytest
import requests

from app import art_cache, image_routes
from app.art_cache import ArtCache

JPG = b'\xff\xd8\xff\xe0' + b'J' * 2000
PNG = b'\x89PNG\r\n\x1a\n' + b'P' * 2000


def jpg(n: int, size: int = 2000) -> bytes:
    return b'\xff\xd8\xff\xe0' + n.to_bytes(4, 'big') + b'J' * size


@pytest.fixture
def cache(tmp_path):
    return ArtCache(tmp_path / 'art', budget_bytes=10 ** 9, min_free_bytes=0)


def test_stores_atomically_and_reads_back(cache):
    assert cache.put('k', JPG)
    assert cache.get('k') == ('image/jpeg', JPG)
    assert list((cache.root / 'tmp').iterdir()) == []            # nothing left behind by the write


def test_refuses_what_is_not_an_image(cache):
    assert not cache.put('html', b'<html>error page</html>')
    assert not cache.put('empty', b'')
    assert cache.get('html') is None and cache.total_bytes() == 0


def test_identical_images_share_one_file(cache):
    cache.put('tmdb|a', JPG)
    cache.put('plex|b', JPG)
    assert cache.total_bytes() == len(JPG)
    assert sum(1 for p in (cache.root / 'blobs').rglob('*') if p.is_file()) == 1
    cache._drop_key('tmdb|a')
    assert cache.get('plex|b') == ('image/jpeg', JPG)              # the shared file stays while a URL names it
    cache._drop_key('plex|b')
    assert cache.total_bytes() == 0
    assert not any(p.is_file() for p in (cache.root / 'blobs').rglob('*'))


def test_over_budget_evicts_non_library_least_recently_used_first(tmp_path):
    c = ArtCache(tmp_path / 'art', budget_bytes=5 * 2010, min_free_bytes=0)
    c.put('lib-old', jpg(1), library=True)
    for i in range(2, 6):
        c.put(f'web-{i}', jpg(i))
        time.sleep(0.01)
    c.get('web-2')                                                 # used again: kept over web-3
    c.put('web-new', jpg(9))                                       # over budget now
    assert c.total_bytes() <= 5 * 2010
    assert c.get('lib-old') is not None                            # library art outlives older web art
    assert c.get('web-3') is None
    assert c.get('web-new') is not None and c.get('web-2') is not None


def test_disk_floor_refuses_and_never_grows_past_it(tmp_path):
    c = ArtCache(tmp_path / 'art', budget_bytes=10 ** 9, min_free_bytes=10 ** 15)   # more than any disk has free
    assert not c.put('k', JPG)
    assert c.total_bytes() == 0


def test_reconcile_repairs_interrupted_and_corrupted_state(cache):
    cache.put('good', JPG)
    cache.put('gone', PNG)
    (cache.root / 'tmp' / 'half-written').write_bytes(b'\xff\xd8')
    gone = cache._blob_path(cache._conn().execute("SELECT blob FROM entries WHERE key='gone'").fetchone()[0])
    gone.unlink()
    stray = cache.root / 'blobs' / 'ab' / ('ab' + '0' * 62)
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_bytes(JPG)
    out = cache.reconcile()
    assert out == {'tmp_removed': 1, 'rows_removed': 1, 'orphans_removed': 1}
    assert cache.get('good') == ('image/jpeg', JPG) and cache.get('gone') is None
    assert cache.total_bytes() == len(JPG)


def test_a_file_corrupted_on_disk_is_a_miss_not_bad_bytes(cache):
    cache.put('k', JPG)
    h = cache._conn().execute("SELECT blob FROM entries WHERE key='k'").fetchone()[0]
    cache._blob_path(h).write_bytes(b'garbage')
    assert cache.get('k') is None
    assert cache.get('k') is None and cache.total_bytes() == 0


def test_concurrent_misses_make_one_upstream_fetch(cache):
    calls = []
    gate = threading.Event()

    def upstream():
        calls.append(1)
        gate.wait(2)
        return 200, 'image/jpeg', JPG
    results = []
    threads = [threading.Thread(target=lambda: results.append(cache.fetch('k', upstream))) for _ in range(8)]
    for t in threads:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1
    assert len(results) == 8 and all(r[0] == (200, 'image/jpeg', JPG) for r in results)


def test_a_failed_fetch_is_not_stored_and_an_expired_copy_answers_an_outage(cache):
    with pytest.raises(requests.ConnectionError):
        cache.fetch('k', mock.Mock(side_effect=requests.ConnectionError()))
    assert cache.get('k') is None
    cache.fetch('k', lambda: (404, '', b''))
    assert cache.get('k') is None
    cache.put('k', JPG, ttl_s=-1)                                  # stored, already expired
    assert cache.get('k') is None
    (st, ct, body), src = cache.fetch('k', mock.Mock(side_effect=requests.Timeout()))
    assert (st, body, src) == (200, JPG, 'stale')
    (st, ct, body), src = cache.fetch('k', lambda: (200, 'image/png', PNG))
    assert (body, src) == (PNG, 'miss') and cache.get('k') == ('image/png', PNG)


def test_store_follows_the_configured_directory_and_limits(tmp_path, monkeypatch):
    monkeypatch.setenv('LUMA_ART_CACHE_DIR', str(tmp_path / 'x'))
    monkeypatch.setenv('LUMA_ART_CACHE_GB', '2.5')
    monkeypatch.setenv('LUMA_ART_CACHE_MIN_FREE_GB', '7')
    s = art_cache.store()
    assert s.root == tmp_path / 'x' and s.budget == int(2.5 * 1024 ** 3) and s.min_free == 7 * 1024 ** 3


def test_default_location_is_the_cache_volume(monkeypatch, tmp_path):
    monkeypatch.delenv('LUMA_ART_CACHE_DIR', raising=False)
    monkeypatch.setenv('LUMA_CACHE_DIR', str(tmp_path))
    assert art_cache.store_root() == tmp_path / 'art'
    assert art_cache.DEFAULT_BUDGET_GB == 30


# -- through the proxies ---------------------------------------------------------------------------------------------

def test_tmdb_proxy_serves_repeats_from_disk_and_is_immutable_for_browsers(test_app, signed_in_gate):
    with mock.patch.object(image_routes, '_img_fetch', return_value=(200, 'image/jpeg', JPG)) as f:
        c = test_app.test_client()
        r1 = c.get('/api/img/tmdb?path=/b.jpg&size=w1280')
        r2 = c.get('/api/img/tmdb?path=/b.jpg&size=w1280')
    assert r1.data == r2.data == JPG and f.call_count == 1
    assert r2.headers['Cache-Control'] == 'public, max-age=31536000, immutable'


def test_tmdb_proxy_caches_backdrops_too(test_app, signed_in_gate):
    """The old memory LRU skipped anything over 256 KB: every popup backdrop went to TMDb on every request."""
    big = jpg(1, 400_000)
    with mock.patch.object(image_routes, '_img_fetch', return_value=(200, 'image/jpeg', big)) as f:
        c = test_app.test_client()
        c.get('/api/img/tmdb?path=/big.jpg&size=w1280')
        assert c.get('/api/img/tmdb?path=/big.jpg&size=w1280').data == big
    assert f.call_count == 1


class _PlexResp:
    def __init__(self, body=JPG, status=200, ctype='image/jpeg'):
        self.status_code, self._body = status, body
        self.headers = {'Content-Type': ctype, 'Content-Length': str(len(body))}

    def iter_content(self, chunk_size=65536):
        yield self._body

    def close(self):
        pass


@pytest.fixture
def plex_proxy(test_app, monkeypatch, signed_in_gate):
    plex = mock.Mock(plex_url='http://plex.test:32400', plex_token='tok')
    monkeypatch.setattr(image_routes, '_plex_for_request', lambda: plex)
    return test_app.test_client()


def test_plex_proxy_serves_repeats_from_disk_and_versioned_paths_are_immutable(plex_proxy, monkeypatch):
    get = mock.Mock(return_value=_PlexResp())
    monkeypatch.setattr(image_routes.requests, 'get', get)
    u = '/api/img/plex?url=/library/metadata/5/art/1797393463&w=1280&h=720'
    r1, r2 = plex_proxy.get(u), plex_proxy.get(u)
    assert r1.data == r2.data == JPG and get.call_count == 1
    assert r2.headers['Cache-Control'] == 'private, max-age=31536000, immutable'
    assert r2.headers['Vary'] == 'Cookie'
    # Another size is another image.
    plex_proxy.get('/api/img/plex?url=/library/metadata/5/art/1797393463&w=500')
    assert get.call_count == 2


def test_plex_unversioned_path_keeps_a_day_in_the_browser(plex_proxy, monkeypatch):
    monkeypatch.setattr(image_routes.requests, 'get', mock.Mock(return_value=_PlexResp()))
    r = plex_proxy.get('/api/img/plex?url=/library/metadata/5/thumb&w=500')
    assert r.headers['Cache-Control'] == 'private, max-age=86400'


def test_plex_refusals_are_not_stored(plex_proxy, monkeypatch):
    get = mock.Mock(return_value=_PlexResp(b'<html/>', ctype='text/html'))
    monkeypatch.setattr(image_routes.requests, 'get', get)
    u = '/api/img/plex?url=/library/metadata/6/thumb/1'
    assert plex_proxy.get(u).status_code == 502
    assert plex_proxy.get(u).status_code == 502
    # Only this test's own Plex requests (another test's background warm-up could call the patched requests.get too).
    own = [c for c in get.call_args_list if '/library/metadata/6/thumb/1' in str(c)]
    assert len(own) == 2 and art_cache.store().total_bytes() == 0


def test_plex_images_count_as_library_art(plex_proxy, monkeypatch):
    monkeypatch.setattr(image_routes.requests, 'get', mock.Mock(return_value=_PlexResp()))
    plex_proxy.get('/api/img/plex?url=/library/metadata/7/thumb/1&w=500')
    assert art_cache.store().report()['library_urls'] == 1
