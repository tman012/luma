"""Whether an episode has a file is looked up by episode: each check must use the index, not read every link."""
import pytest

from app import tv_monitor, tv_store
from tests.test_tv_foundations import db  # noqa: F401


@pytest.mark.parametrize('where', ['e.series_id = ?', "e.air_date < '2026-01-01' AND e.id <> ?"])
def test_has_file_checks_use_the_episode_index(db, where):  # noqa: F811
    with tv_store.connect() as conn:
        plan = [r[3] for r in conn.execute(
            f'EXPLAIN QUERY PLAN SELECT e.id, {tv_monitor._LINKED} FROM episodes e WHERE {where}', (1,))]
    assert any('episode_file_links_episode' in p for p in plan), plan
    assert not any(p.startswith('SCAN l') for p in plan), plan


def test_a_v14_file_gets_the_index(db):  # noqa: F811
    with tv_store.connect() as conn:
        conn.execute('DROP INDEX episode_file_links_episode')
        conn.execute('PRAGMA user_version = 14')
    tv_store.init()
    with tv_store.connect() as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'episode_file_links_episode'").fetchone()
    assert tv_store.schema_version() == tv_store.SCHEMA_VERSION
