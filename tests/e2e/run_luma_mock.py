"""Launch Luma locally against mock upstreams (tests/e2e/mock_upstreams.py).

Rewrites any https://api.themoviedb.org/3 request to the mock, because
TMDBClient.BASE_URL is hard-coded. Writes a throwaway settings.json.
"""
import json, os, runpy, sys
from pathlib import Path
MOCK = os.environ.get("LUMA_MOCK_URL")
PORT = os.environ.get("LUMA_E2E_PORT")
if not MOCK or not PORT:
    sys.exit("Set LUMA_MOCK_URL and LUMA_E2E_PORT (spare port); no shared 5199/5299 defaults.")
data = Path(os.environ["DATABASE_PATH"]).parent
data.mkdir(parents=True, exist_ok=True)
import requests
_orig = requests.Session.request
def _req(self, method, url, *a, **k):
    if isinstance(url, str) and url.startswith("https://api.themoviedb.org/3"):
        url = MOCK + "/tmdb" + url[len("https://api.themoviedb.org/3"):]
    return _orig(self, method, url, *a, **k)
requests.Session.request = _req
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.settings_manager import SettingsManager
s = SettingsManager()
ok, errs = s.update({"plex": {"url": MOCK, "token": "mock-token"},
                     "network": {"flask_port": int(PORT)},
                     "apis": {"tmdb": {"api_key": "mock-key", "connector_saved": True, "base_url": MOCK + "/tmdb"}}})
print("settings update:", ok, errs, flush=True)


def seed_tv_week():
    """A TV library whose one show airs an episode every day of this week, for the calendar."""
    import datetime as dt
    from app import file_management as fm, tv_settings, tv_store
    root = data.parent / "tv"
    (root / "Breaking Bad").mkdir(parents=True, exist_ok=True)
    fm.save({**fm.load(), "paths": [{"id": "p_e2e00001", "name": "TV", "path": str(root)}]})
    tv_settings.save({**tv_settings.load(), "libraries": ["p_e2e00001"]})
    tv_store.init()
    sunday = dt.date.today() - dt.timedelta(days=(dt.date.today().weekday() + 1) % 7)
    with tv_store.write() as conn:
        conn.execute("INSERT INTO series (id, tmdb_id, title, year, path_id, folder, added_at, monitored)"
                     " VALUES (1, 1396, 'Breaking Bad', 2008, 'p_e2e00001', 'Breaking Bad', 1, 1)")
        conn.executemany("INSERT INTO episodes (series_id, season_number, episode_number, title, air_date, monitored)"
                         " VALUES (1, 1, ?, ?, ?, 1)",
                         [(n + 1, f"Episode {n + 1}", (sunday + dt.timedelta(days=n)).isoformat()) for n in range(7)])


seed_tv_week()
runpy.run_module("app.main", run_name="__main__", alter_sys=True)
