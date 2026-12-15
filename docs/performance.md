# Speed and size

The limits fail the build. The speeds are for comparing by hand: GitHub's machines vary too much for a pass or fail.

## Limits (compressed, checked by `frontend/check-start-size.sh`)

| | December 2026 | Warning | Limit |
|---|---|---|---|
| Scripts at the start | 227 KB | 240 KB | 260 KB |
| Styles | 7 KB | 9 KB | 11 KB |
| Loaded later (Settings, TV shows, calendar) | 91 KB | 100 KB | 110 KB |

Past a warning the build still passes and GitHub shows a note: check the growth is intended. Past a limit it fails. Raise a
limit only on purpose, in its own commit that says what the extra weight buys.

## Web app

Measured with `tests/e2e/run.sh --measure` (needs the built app, about 15 minutes): a private Luma with 10,000 made-up
movies and no internet, headless Chromium in Docker, 5 cores, an empty Home. Middle of 7 runs, December 14, 2026.

| | Phone size |
|---|---|
| First paint | 0.14 s |
| Ready, first visit | 1.67 s |
| Ready, reload | 1.68 s |
| Open search | 62 ms |
| Typing to result (0.3 s is the wait for you to stop) | 0.80 s |
| Open a movie | 113 ms |
| Open a show | 95 ms |
| Open Settings | 0.32 s |
| Requests while idle, 90 s | 2 |

Memory must be flat between the two `memory_after` lines. Compare runs from the same machine only, and measure the
version before your change too.

## Server

Read-only calls against the live server, December 14, 2026.

| | First | Repeat |
|---|---|---|
| Home rows `/api/home` | 6.4 s before the fixes; not measured since | about 0.9 s after the fixes (was 5.3 s: the Watchlist row asked TMDb for every poster, 861c2e9, and decoded every stored watchlist image, b46d8e3); target under 1 s |
| TVs now playing | 5.0 s | 5 ms |
| Movie details | 0.78 s | 36 ms |
| Show details | 0.73 s | 9 ms |
| Library search | 219 ms | 211 ms |
| Biggest show's episodes (2,228), database only | | 6 ms |

At rest: 9.3% of one core with the health check, 337 MB. Start: 2.5 s empty.

Luma writes a line like `Resources: 337 MB, 41 threads, 60 open files` to its log about once an hour. Numbers that only climb, day
after day, are a leak.
