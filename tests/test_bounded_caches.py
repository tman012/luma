"""The detail, colors and thumbnail caches in app.main drop their oldest entries past a limit."""
import inspect
import re

import app.main as m


def test_the_oldest_entries_go_and_a_refreshed_one_stays():
    cache = {}
    for i in range(3):
        m._cache_put(cache, i, i, limit=3)
    m._cache_put(cache, 0, 'again', limit=3)
    m._cache_put(cache, 3, 3, limit=3)
    assert cache == {2: 2, 0: 'again', 3: 3}


def test_those_caches_are_only_written_through_the_limit():
    src = inspect.getsource(m)
    for name in ('_person_credits_cache', '_tmdb_colors_cache', '_kodi_poster_cache', '_yt_thumb_cache'):
        assert not re.search(rf'{name}\[[^\]]+\] = ', src) and f'_cache_put({name}, ' in src
