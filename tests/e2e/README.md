# Browser tests (Playwright, Python)

A private Luma against a mock Plex and TMDb: no keys, no real services, nothing shared with a running Luma.
GitHub runs them on every push (`.github/workflows/ci.yml`).

    pip install -r requirements.txt pytest playwright && python -m playwright install chromium
    (cd frontend && npm ci && npm run build)      # also copies the build to static/spa
    tests/e2e/run.sh                              # or: tests/e2e/run.sh test_app_flows.py -k settings

`run.sh` starts both servers in a temporary folder on ports 6299 and 6399 (`LUMA_E2E_PORT`, `MOCK_PORT`), creates the
`qa` user, seeds a TV show for the calendar, runs the tests and cleans up. `LUMA_E2E_SHOTS=<folder>` keeps the
screenshots.

`test_settings_trackers_qbit.py` also needs a mock tracker and qBittorrent (see its docstring) and is skipped without them.
