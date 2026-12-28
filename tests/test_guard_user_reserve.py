"""On an AvistaZ-family site automation leaves the owner room to search; the site's own cap does not grow."""
from app import tracker_guard as tg

T0 = 2e9
PHD = 'site:privatehd'


def _guard(tmp_path):
    return tg.TrackerGuard(tmp_path / 'g.json')


def _auto(g, t, purpose='movie'):
    return g.take(PHD, False, True, now=t, purpose=purpose)


def test_automation_stops_where_the_owners_searches_begin(tmp_path):
    g = _guard(tmp_path)
    assert [_auto(g, T0 + 61 * i) for i in range(2)] == [None, None]
    t = T0 + 122
    assert _auto(g, t) == 'rate limit (bucket empty)'
    assert [g.take(PHD, True, True, now=t + i) for i in range(3)] == [None] * 3


def test_nonstop_automation_never_shuts_the_owner_out(tmp_path):
    g = _guard(tmp_path)
    sent = sum(_auto(g, T0 + 61 * i, p) is None for i in range(240) for p in ('tv', 'movie'))
    hours = 240 * 61 / 3600
    assert 20 * hours - 2 <= sent <= 20 * hours + 5          # automation still gets the whole hourly rate
    t = T0 + 240 * 61
    assert [g.take(PHD, True, True, now=t + i) for i in range(3)] == [None] * 3


def test_a_refused_automatic_search_is_told_when_it_can_go(tmp_path):
    for purpose in ('movie', 'tv'):
        g = _guard(tmp_path / purpose)
        (tmp_path / purpose).mkdir()
        for i in range(4):
            assert g.take(PHD, True, True, now=T0 + i) is None
        at = g.ready_at(PHD, T0 + 4, purpose=purpose)
        assert _auto(g, at - 5, purpose) == 'rate limit (bucket empty)'
        assert _auto(g, at, purpose) is None


def test_a_download_after_its_search_and_other_sites_have_no_reserve(tmp_path):
    g = _guard(tmp_path)
    assert [g.take(PHD, False, True, now=T0 + i, spacing=False) for i in range(5)] == [None] * 5
    assert [g.take('site:beyondhd', False, False, now=T0 + 61 * i, purpose='movie') for i in range(5)] == [None] * 5
