# Luma: rules for coding agents

Luma is live and used daily by a household. Protect what works; change only what was asked.
(AGENTS.md holds one line pointing here, so every agent reads the same rules.)

## Layout
- `app/` Flask server. `main.py` is a legacy hub: see "Where code goes".
- `frontend/src/` React app, installed on phones (PWA). On a computer it is only the place to set Luma up and run it (Get
  Started, sign-in, Settings, and TV shows, a list or a calendar, to manage like Sonarr, no startup splash; `hooks/useDesktop.ts` decides): no Home, posters or popups there. Tablets get the phone
  layout. Only Settings and TV shows have a wide layout; SmartHome covers wall screens.
- `luma_mcp/` a separate service with its own image (Home Assistant, AI clients); it talks to Luma only through `/api`.
- `docs/` how trackers and file management work; `docs/design/` approved designs. README and DEPLOY: install and run.

## Before you write
- Read the code you are changing and everything that calls it. Outside callers count: SmartHome, sports-hub, Home
  Assistant and luma_mcp (`tests/test_external_clients.py` lists the routes that must stay).
- Search for an existing helper, component, service or package before adding one. Start with `route_helpers.py`,
  `paths.py`, `settings_manager.py` and, in the web app, `src/utils`, `src/hooks` and `src/components`.
- For a bug, find the cause and show the evidence first. No speculative fixes.

## While you write
- One source of truth per fact. Don't copy state into a second store and then keep the two in step.
- Replacing something means deleting the old version in the same change, unless a named caller still needs it; then say
  so in a comment with the condition for removing it.
- No abstraction with one user, no fallback behind a fallback, no new dependency without saying why nothing existing fits.
- A failed read is "unknown", never "empty": never save, delete or grab on the strength of one (`paths.read_store`).
- Never hide an error to look stable. Catch what you can handle, log the rest (no keys or tokens in logs).
- Every timer, listener, subscription, thread and request has an owner that ends it. Polling stops when nobody can see the
  result (`document.hidden`, closed sheet). Prefer an event or a cached answer to a new poll.
- A request handler never makes a row of outside calls one after another. Cache, batch or do it in the background.
- Keep the look, the wording and the behaviour of everything outside the request.
- Durations and easings come only from `theme/motion.ts` (and its CSS twins). There is one motion system: extend it,
  never start a second one.

## Where code goes
- No new routes or helpers in `app/main.py`. New work goes in a module with its own blueprint (pattern: `tv_library_routes.py`,
  `tracker_routes.py`).
- Changing a feature that lives in `main.py`: move that feature out first, as its own commit with no behaviour change.
- Modules never import `app.main`. Three do today; that number only goes down, like the number of routes in main.py
  (`tests/test_architecture.py` holds both). A bug fix may add lines to main.py: never squeeze or split code to fit a number.
- Never import `app.main` inside the live container: it starts a second set of background jobs.

## Before you call it done
- Remove what your change left unused: imports, styles, assets, functions, files, tests of deleted code.
- No scratch files, reports, logs or backups in the repository.
- Tests: add one that fails without your fix. Never loosen, skip or delete a test to get a pass. A flaky test is a bug.
- Run: `npm test` and `npm run build` in `frontend/`; `pytest` (as a normal user, with git, Node and the built app present,
  or tests skip silently); `ruff check .`; `npm run knip` in `frontend/`; `tests/e2e/run.sh` for anything visible. Then check
  that GitHub Actions is green.
- A change to the web app needs `python3 scripts/sw_stamp.py --bump`.
- A `tv.db` schema change needs a backup step and a written way back: older builds refuse a newer schema.
- Stay inside the size and speed budgets (`docs/performance.md`). A warning level asks for a look, not a rewrite; raise a
  limit only on purpose, in its own commit that says what the extra weight buys. Correct, readable code comes before a number.
- Browser memory checks: wait with `page.wait_for_function`, not locator or selector waits. Those keep DevTools handles that
  pin closed sheets and look like a leak.
- Say plainly what you did not or could not verify.

## Shipping
Finish the job without stopping to ask: commit, push, merge to `main` and deploy once the tests and GitHub's checks pass.
Deploy only with `scripts/deploy.sh <commit>` (DEPLOY.md), never with a hand-typed build: it refuses anything but
`origin/main` with passed checks and rolls back a failed start. Then check the live app and say what shipped.

GitHub CI: a read-only token (Actions and Contents: read) is in `$LUMA_HOME/.github-token`, beside the repository, never
in it (the same file `deploy.sh` reads). Use it to read check status, workflow runs and job logs
(`/repos/tman012/luma/actions/runs/<id>/logs`); when a check fails, read its log before reproducing the failure locally.
Never print, log, commit or copy the token's value; pass it only as an `Authorization` header read from the file. If
GitHub answers 401 or 403 with it, tell the owner the token has expired or been revoked.

Ask the owner first only for: deleting data or backups, `--allow-red` (deploying over a failed check), and changing
another machine or service (Plex, Home Assistant, the tunnel). Everything else, decide and do. A `tv.db` schema change
still needs its backup step and written way back (above), not a question.

Leave the area you touched at least as clean as you found it.
