"""search_log keeps 90 days: trimmed once a day, after the searches."""
from app import tv_search, tv_store
from tests.test_tv_foundations import db  # noqa: F401

DAY = 86400
NOW = 1_800_000_000.0


def _ages():
    with tv_store.connect() as conn:
        return [round((NOW - r[0]) / DAY) for r in conn.execute('SELECT ts FROM search_log ORDER BY ts')]


def _add(*days):
    with tv_store.write() as conn:
        for d in days:
            conn.execute("INSERT INTO search_log (ts, section, tracker_key, purpose) VALUES (?, 'tv', 't', 'feed')", (NOW - d * DAY,))


def test_only_rows_past_90_days_go_and_once_a_day(db):  # noqa: F811
    _add(200, 91, 89, 1)
    assert tv_search.trim_log(NOW) == 2 and _ages() == [89, 1]
    _add(120)
    assert tv_search.trim_log(NOW + 3600) == 0 and _ages() == [120, 89, 1]
    assert tv_search.trim_log(NOW + DAY) == 1 and _ages() == [89, 1]


def test_a_pass_trims_with_automation_off(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tv_search, 'auto_on', lambda: False)
    monkeypatch.setattr(tv_search, 'refresh', lambda now: None)
    _add(100, 10)
    tv_search.tick(NOW)
    assert _ages() == [10]
