"""Episodes TMDB stops listing (Raw, Dec 2026: a special moved out of season 34, leaving S34E53 as a copy of E52)
go on the next refresh unless a file or a group numbering holds them; an empty season is unknown, so nothing goes.
Air times that don't fit an episode's date are another episode's and are never stored."""
from app import tv_airtimes, tv_scan, tv_store
from tests import tv_fake
from tests.test_tv_calendar import aired, scanned  # noqa: F401
from tests.test_tv_libraries import owner, tv_env  # noqa: F401
from tests.test_tv_scan import lib, rows, select  # noqa: F401
from tests.tv_fake import fake_tmdb  # noqa: F401
from tests.test_file_management import store  # noqa: F401


def _s2(sid):
    return sorted(r['episode_number'] for r in rows(
        'SELECT episode_number FROM episodes WHERE series_id = ? AND season_number = 2', sid))


def _link(sid, number):
    with tv_store.write() as c:
        eid = c.execute('SELECT id FROM episodes WHERE series_id = ? AND season_number = 2 AND episode_number = ?',
                        (sid, number)).fetchone()['id']
        c.execute('DELETE FROM episode_file_links WHERE episode_id = ?', (eid,))
        fid = c.execute("INSERT INTO episode_files (series_id, path_id, rel_path, origin, added_at)"
                        " VALUES (?, 'p', ?, 'scan', 1.0)",
                        (sid, f'S02E{number:02d}.mkv')).lastrowid
        c.execute('INSERT INTO episode_file_links (file_id, episode_id) VALUES (?, ?)', (fid, eid))


def test_an_episode_tmdb_dropped_goes_unless_a_file_holds_it(scanned, fake_tmdb, monkeypatch):  # noqa: F811
    sid = rows("SELECT id FROM series WHERE tmdb_id = 95396")[0]['id']
    assert _s2(sid) == list(range(1, 11))
    with tv_store.write() as c:
        c.execute('DELETE FROM episode_file_links WHERE episode_id IN (SELECT id FROM episodes WHERE series_id = ?'
                  ' AND season_number = 2 AND episode_number = 9)', (sid,))
    _link(sid, 10)
    sev = dict(tv_fake.SHOWS[95396])
    monkeypatch.setitem(tv_fake.SHOWS, 95396, {**sev, 'seasons': {1: 9, 2: 8}})
    tv_scan.refresh_episodes(sid, 95396, 2000.0)
    assert _s2(sid) == list(range(1, 9)) + [10]                    # E09 went; E10 has a file and stays
    assert len(rows('SELECT id FROM episodes WHERE series_id = ? AND season_number = 1', sid)) == 9


def test_an_empty_season_answer_removes_nothing(scanned, fake_tmdb, monkeypatch):  # noqa: F811
    sid = rows("SELECT id FROM series WHERE tmdb_id = 95396")[0]['id']
    sev = dict(tv_fake.SHOWS[95396])
    monkeypatch.setitem(tv_fake.SHOWS, 95396, {**sev, 'seasons': {1: 9, 2: 0}})
    tv_scan.refresh_episodes(sid, 95396, 2000.0)
    assert _s2(sid) == list(range(1, 11))


def test_an_air_time_for_another_date_is_not_stored(scanned):  # noqa: F811
    r = rows('SELECT e.id, e.series_id, e.air_date, s.tmdb_id FROM episodes e JOIN series s ON s.id = e.series_id'
             ' WHERE s.tmdb_id = 95396 AND e.season_number = 2 AND e.episode_number = 1')[0]
    good = f"{r['air_date']}T23:00:00+00:00"
    assert tv_airtimes.store(r['series_id'], r['tmdb_id'], None, {(2, 1): {'airstamp': good}}, 1.0)
    assert tv_airtimes.store(r['series_id'], r['tmdb_id'], None, {(2, 1): {'airstamp': '2001-01-01T01:00:00+00:00'}}, 1.0)
    assert rows('SELECT airstamp FROM episodes WHERE id = ?', r['id'])[0]['airstamp'] == good   # a week off: kept the saved one
