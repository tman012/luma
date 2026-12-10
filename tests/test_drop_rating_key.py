"""A search row for an item Plex no longer has is dropped once Plex answers 404 for it."""
import os
import tempfile
os.environ.setdefault('LUMA_CACHE_DIR', tempfile.mkdtemp(prefix="luma_test_cache_"))

from unittest.mock import patch

from app.fast_search import FastSearchIndex


def _index():
    idx = FastSearchIndex()
    idx._index = [
        {'rating_key': '94935', 'title': 'Clayface', 'media_type': 'movie', 'tmdb_id': 1},
        {'rating_key': '100', 'title': 'Other', 'media_type': 'movie', 'tmdb_id': 2},
    ]
    return idx


def test_drop_rating_key_removes_only_that_item():
    idx = _index()
    assert idx.drop_rating_key(94935) is True
    assert [i['title'] for i in idx._index] == ['Other']
    assert idx.find_by_tmdb(1, 'movie') is None
    assert idx.find_by_tmdb(2, 'movie')['rating_key'] == 100


def test_drop_rating_key_unknown_key_is_a_no_op():
    idx = _index()
    assert idx.drop_rating_key(5) is False
    assert len(idx._index) == 2


def test_item_is_gone_only_on_a_404():
    from app.plex_service import PlexService
    svc = PlexService.__new__(PlexService)

    class Resp:
        def __init__(self, code): self.status_code = code

    class Sess:
        def __init__(self, code): self.code = code
        def get(self, *a, **k): return Resp(self.code)

    with patch.object(PlexService, 'is_configured', True, create=True):
        svc.plex_url = 'http://plex'
        svc._session = Sess(404)
        assert svc.item_is_gone(1) is True
        svc._session = Sess(500)
        assert svc.item_is_gone(1) is False
        svc._session = Sess(200)
        assert svc.item_is_gone(1) is False
