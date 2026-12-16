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

Measured with `tests/e2e/run.sh --measure` (needs the built app, about 6 minutes): a private Luma with 10,000 made-up
movies and no internet, headless Chromium in Docker, an empty Home. Middle of 7 runs (14 for search). Compare runs from the
same machine and CPU state only, and measure the version before your change too.

| | Dec 16, 2026, healthy CPU (v413) | Dec 14, CPU stuck at 800 MHz |
|---|---|---|
| First paint | 0.06 s | 0.14 s |
| Ready, first visit | 1.61 s | 1.67 s |
| Ready, reload | 1.61 s | 1.68 s |
| Open search | 46 ms | 62 ms |
| Typing to result (0.3 s is the wait for you to stop) | 0.79 s | 0.80 s |
| Open a movie (tap to first sheet content) | 74 ms | 113 ms |
| Open a show | 67 ms | 95 ms |
| Frames while opening popups: over 25 ms / worst | 0 / 17 ms | not recorded |
| Open Settings | 0.14 s | 0.32 s |
| Requests while idle, 90 s | 1 | 2 |
| Memory after 10 and 70 popup opens | 315 nodes, 361 listeners both times | same |

"Ready" barely moves with the CPU because it is mostly the splash's own entrance (0.9 s) and handoff (0.64 s), which are
fixed animation times, not waiting. The rest came from the CPU repair, not from code changes.

Memory must be flat between the two `memory_after` lines.

### Popup open, frame by frame

A per-frame recording of the sheet's position and each content group's on-screen opacity (scratch Luma, phone size, 3x).
The sheet slides up for 560 ms on Plex's blur alone, then the content fades in once:

| | Before (v413) | After (v415) |
|---|---|---|
| Content fully in | ~1,125 ms | ~990 ms |
| Reveal | 400-450 ms, `ease` (43% opacity in the first fifth), no movement | 300 ms, flat start, text settles 6 px |
| Lower sections | own fade on another curve | same reveal, 4 px settle |
| Worst frame during the open | 54 ms | 33 ms |

At 4x CPU slowdown the commit when the slide lands is the longest frame (78 ms for the movie popup). That runs on the
phone, so the server repair does not change it.

Dec 16 evening (v417), the owner's screen recording: some opens flashed the backdrop on the slide's first frames, others
showed it at full for two frames after the slide, then dark, then faded in. Recorded the same way on cold opens from a
What you're missing row (mock artwork at 1280x720, delays on details, logo, palette and images):

| | Before (v416) | After (v417) |
|---|---|---|
| Opens with art visible before the reveal, or appearing in one frame (normal and slow details) | 9 of 14 | 0 of 14 |
| Same, under rapid open/close, a failed backdrop, no logo, 4x CPU, a 2 s palette, one title 4 times | not run | 0 of 34 |
| Art, title and details in the reveal | up to 150 ms and two fades apart | the same frame, one fade from 0 |

Causes: the hold mark was set after a child had computed styles (the art started visible and faded out as the sheet
slid); the seed layer showed the final art with no hold; and the hero's box faded at the slide's end while its image
and title faded again at the reveal. SheetFrame now renders `data-sheet-hold` from its first commit and lifts it a
painted frame after the slide has ended and the content is ready; only the boxes fade.

## Server

Read-only calls against the live server, December 14, 2026 (CPU at 800 MHz).

| | First | Repeat |
|---|---|---|
| Home rows `/api/home` | 6.4 s before the fixes; not measured since | about 0.9 s after the fixes (was 5.3 s: the Watchlist row asked TMDb for every poster, 861c2e9, and decoded every stored watchlist image, b46d8e3); target under 1 s |
| TVs now playing | 5.0 s | 5 ms |
| Movie details | 0.78 s | 36 ms |
| Show details | 0.73 s | 9 ms |
| Library search | 219 ms | 211 ms |
| Biggest show's episodes (2,228), database only | | 6 ms |

Since Dec 16 every access line ends with the time Luma took to answer (`... 200 59783 "..." "..." 412ms`), so real phone
requests give the live numbers:

    docker logs luma 2>&1 | grep '"GET /api/home' | grep -oE '[0-9]+ms$'

Over the Cloudflare tunnel each request costs about 120 ms more on a reused connection (about 250-300 ms with a new
one) even when Luma answers in 1 ms: the tunnel goes straight to port 5002, so that is the network path, not Luma. Fewer
requests in a row matter more than faster ones.

### Machine (Dec 16, 2026)

Intel i5-8500 (6 cores, no hyper-threading), 31 GB RAM, swap unused, Dell BIOS 1.28.0. Turbo is on: one core reaches
4.07 GHz; all six hold about 3.4 GHz sustained (46 W, 77 C) on integer work and 2.9 GHz on AVX2 work. That all-core level
is the firmware's multi-core turbo limit, below the 65 W power limit and with no thermal or power throttling; leave it.
Linux governor: intel_pstate `powersave` with `balance_performance`, which idles low and goes straight to full speed
under load (forcing `performance` made no difference). The `luma` container has no CPU, memory or process limits; the
server runs one gunicorn worker with 8 threads, because Luma's background jobs live in that one process.

| | Healthy CPU | At 800 MHz |
|---|---|---|
| Server tests (`pytest`, 5,793 tests) | 11 min 40 s | about 31 min |
| Web app tests (`vitest`, 1,519 tests) | 69 s | |
| Web app build | 2.4 s | |
| Browser tests (`tests/e2e/run.sh`) | 2 min 37 s | |

At rest: 9.3% of one core with the health check, 337 MB. Start: 2.5 s empty.

Luma writes a line like `Resources: 337 MB, 41 threads, 60 open files` to its log about once an hour. Numbers that only climb, day
after day, are a leak. The file log is in the data volume, so these lines survive deploys (about two weeks of rotation):

    docker exec luma sh -c 'grep -h "Resources:" /app/data/logs/luma.log.1 /app/data/logs/luma.log'

Open files jump to several hundred for a moment every 10 minutes: the stale-partial sweep (`app/partial_cleanup.py`) holds
one handle per library folder so it can delete safely, then closes them all. That is expected, not a leak.
