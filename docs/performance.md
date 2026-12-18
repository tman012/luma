# Speed and size

The limits fail the build. The speeds are for comparing by hand: GitHub's machines vary too much for a pass or fail.

## Limits (compressed, checked by `frontend/check-start-size.sh`)

| | December 2026 | Warning | Limit |
|---|---|---|---|
| Scripts at the start | 284 KB | 300 KB | 320 KB |
| Styles | 7 KB | 9 KB | 11 KB |
| Loaded later (Settings, TV shows, calendar, library, wheel) | 115 KB | 125 KB | 135 KB |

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

### Popup open, tap to complete (Dec 17, 2026)

What a tap waited on before, measured on the live server log and the scratch Luma (phone size, 120 ms added to every
request for the tunnel):

| Step | Cost | Now |
|---|---|---|
| The sheet held its content until its 560 ms slide had ended, then faded it in (300 ms) | ~0.9 s on every open, even a repeat one | The slide is 340 ms; content ready while it rises comes in as overlapping groups from then on (see "Popup reveal choreography") |
| Every movie/TV detail reply waited up to 0.6 s (`RATINGS_BUDGET_S`) for OMDb and a Rotten Tomatoes scrape | detail replies 0.4-1.0 s live | The reply carries the ratings at hand (waits 50 ms at most); the sheet completes the rest from `/api/ratings/inline` into the row it reserved |
| TMDb details lived 30 minutes in memory, gone at every restart | 110-180 ms TMDb call per cold open | Kept on disk (`app/meta_cache.py`, 24 h fresh, 30 days served while refreshed), warmed for Home's rails and the library |
| An iPhone warms only the first 8 Home titles (no Network Information API) | later titles opened cold | Titles past the cap warm their metadata (no artwork) |

WebKit replays an opacity transition that ran under the sheet's slide when the slide's animation ends (recorded: the
content dipped from 100% to ~40% on the landing frame, then back). Since v421 the reveal uses no CSS transitions at all
(below).

Benchmark: a Home rail of 20 movie cards, tap, record every frame (scratch Luma, 390x844 at 3x, 120 ms added to every
request). "Meaningful": art or title at half opacity. "Complete": art, title and details fully in and the sheet landed.
Warm: a title Home had warmed; repeat: opened before; cold: scrolled into view just before the tap. p50 / p95 in ms:

| Chromium | Meaningful before | after | Complete before | after |
|---|---|---|---|---|
| Warm | 791 / 995 | 241 / 258 | 958 / 1162 | 424 / 442 |
| Repeat | 763 / 778 | 224 / 263 | 930 / 944 | 424 / 441 |
| Cold | 776 / 959 | 575 / 579 | 943 / 1126 | 742 / 747 |

| WebKit | Meaningful before | after | Complete before | after |
|---|---|---|---|---|
| Warm | 849 / 1390 | 363 / 837 | 954 / 1390 | 449 / 1086 |
| Repeat | 865 / 868 | 347 / 386 | 955 / 971 | 428 / 463 |
| Cold (past the 8-title cap) | 875 / 1335 | 372 / 670 | 981 / 1401 | 502 / 794 |

The first tap to respond on screen (the sheet has moved): ~90 ms in Chromium, ~100-130 ms in WebKit, unchanged.
Playwright's WebKit on this Linux server renders in software (100-200 ms frames, a first open that blocks ~1 s), so its
frame times and p95s are not an iPhone's; the iPhone numbers come from the live server log.

### Popup reveal choreography (Dec 17, 2026, v421)

The owner asked for a coordinated, overlapping reveal instead of one fade. How it works:

- SheetFrame renders `data-sheet-hold` from the first commit; index.css keeps the backdrop, seed, title box, file info
  button and the details at opacity 0 under it. Plex's blur is on the card from the first frame and is never held.
- The sheet slides up at once (340 ms, `SHEET_MOTION.enterMs`). What decides "ready" is unchanged: details in, the
  backdrop decoded and the logo decision made (`useOneReveal`, `useSheetHero`).
- When it is ready, and no sooner than `SHEET_REVEAL_START_MS` (50 ms) into the slide, SheetFrame lifts the hold and
  `playSheetReveal` (`components/layout/sheetReveal.ts`) starts every group in the same task. The groups come from
  marks in the layouts: the title box, `[data-backdrop-loaded]` (art), `data-reveal-group="meta" | "actions" | "rest"`.
- `SHEET_REVEAL_GROUPS` (theme/motion.ts): title at 0 ms, art at +20 ms, meta at +50, actions at +100 (ratings, the
  primary button, the round buttons) and rest at +150 (the description and everything below). Each lasts 240 ms (art
  340 ms, opacity only), on `SHEET_REVEAL.ease` (flat start, no overshoot), and text settles 4-6 px. Each group starts
  before the one before it has ended.
- Each group is one Web Animation from 0 to the element's resting opacity (read once when it starts: 1, or 0.9 for the
  ratings row), with fill `both`, cancelled once finished. React owns none of it, so a later render, a ratings answer
  or a late image cannot restart it. Content that arrives after the reveal (ratings, a late blur) fades itself in once
  (`fadeInAfterReveal`); while the sheet is held, its group brings it in.
- Why fill `both`: live WebKit sometimes gives a running animation, on its last frame, the value it would have with no
  animation (the title box read 0.29 at 239 of its 240 ms, then 1). On a bare page with eight boxes this happened in
  6-8 of 320 runs with fill `backwards` or none, whatever the easing, and in 0 of 640 with fill `both`. A paused,
  sought animation never showed it.

Recorded per frame (scratch Luma, 390x844 at 3x, 120 ms added to every request, 150 ms more on details), p50 in ms
from the tap:

| | Sheet moving | Landed | Title starts | Art | Meta | Actions | Rest starts | All in |
|---|---|---|---|---|---|---|---|---|
| Chromium, warm movie | 92 | 392 | 159 | 197 | 209 | 259 | 310 | 492 |
| Chromium, TV | 82 | 391 | 149 | 186 | 201 | 248 | 298 | 482 |
| Chromium, cold movie | 93 | 391 | 175 | 208 | 225 | 275 | 325 | 508 |
| WebKit, warm movie | 134 | 465 | 201 | 292 | 298 | 310 | 360 | 536 |
| WebKit, TV | 121 | 457 | 185 | 236 | 249 | 283 | 337 | 505 |
| WebKit, cold movie | 131 | 421 | 287 | 322 | 381 | 381 | 426 | 656 |

Compared with v420 (one fade): the first content is on screen sooner (Chromium warm, half opacity at 209 ms instead of
241 ms), and everything is in ~70 ms later (492 ms instead of 424 ms), because the last group starts 150 ms after the
first. Flicker check, 45 opens per browser (movies and TV, cold, warm, repeat, a rail fling then a tap, and opens after
churn), counting any group that drops more than 0.1 after reaching 0.3, and any visible detail outside a group: 0 in
Chromium, 0 in WebKit (2 of 29 WebKit opens before fill `both`). Two runs of 30 rapid open/close cycles, half closed
mid-reveal, left no popup, running animation or hold mark behind. Playwright's WebKit here draws a frame about every
100 ms, so its group starts are coarse; it is the same engine as the iPhone, not the same machine.

### Popup open, frame by frame

A per-frame recording of the sheet's position and each content group's on-screen opacity (scratch Luma, phone size, 3x).
Until Dec 17 the sheet slid up for 560 ms on Plex's blur alone, then the content faded in once:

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

Dec 17 (v418): the owner's iPhone still flashed on some opens after v417, which had shown 0 of 48 bad opens in
Chromium. Cause: the popup's backdrop `<img>` was the one revealed image without `decoding="sync"`. WebKit draws a
large image that has no decoded bitmap at that moment asynchronously, so the first frame after the reveal is empty and
the art pops in a frame or two later; it does not draw layers held at opacity 0, so the hold never pre-paints it. The
loader's `decode()` only keeps a bitmap while iOS lets it: iOS drops decoded images under memory pressure (Home holds
about 100 decoded posters), which is why it varied by title and from one open to the next. Chromium paints these
synchronously either way, so no Chromium recording could show it.

| Playwright WebKit, a 2560x1440 JPEG revealed from a masked opacity-0 box (4 runs each, recorded frames) | Blank frame after the reveal |
|---|---|
| No `decoding` attribute, bitmap not decoded (what iOS does after it drops one) | 4 of 4 |
| No `decoding` attribute, bitmap decoded beforehand on a detached Image (what the loader does) | 0 of 4 |
| `decoding="async"`, not decoded | 4 of 4 |
| `decoding="sync"`, decoded or not | 0 of 4 |

Fix: `decoding="sync"` on BackdropHero's backdrop and poster (the logo and the seed poster already had it). Not yet
confirmed on the iPhone itself: desktop WebKit is the same engine, not the same memory pressure.

## Artwork delivery (Dec 17, 2026)

Every image Luma proxies (`/api/img/plex`, `/api/img/tmdb`, TheTVDB through the same route) is kept on the server's
own SSD by `app/art_cache.py`: `<LUMA_CACHE_DIR>/art`, the `luma_cache` volume, so it survives restarts, rebuilds and
deploys. Limits: `LUMA_ART_CACHE_GB` (default 30) and `LUMA_ART_CACHE_MIN_FREE_GB` (default 20 free on that disk).
Library (Plex) art is kept longest; then the most used and most recent. Identical images share one file. Writes are
temp file, check, rename; start-up removes leftovers. One upstream fetch per image however many ask at once; an
upstream outage serves the stored copy.

`app/art_warm.py` fills it before anyone taps: Continue Watching first, then the other Home rails after every Home
load, then every library title's poster and popup art once a day, three workers that wait whenever a person is
loading an image. Its maintenance line, every 10 minutes:

    docker logs luma 2>&1 | grep 'Art cache:'

Browser caching: TMDb paths and stamped Plex paths (`/thumb/1797393463`) name one image for good, so they are
`immutable` for a year (TMDb public, Plex private with `Vary: Cookie`); bare Plex paths keep a day.

| Before (live v417, Dec 16-17) | |
|---|---|
| Server-side image cache | TMDb: a 24 MB memory LRU of images under 256 KB only (every popup backdrop went to TMDb on every request); Plex: none (every request went to Plex); lost on every restart |
| Browser cache | TMDb a week; Plex a day |
| Logo warm-up | fetched w300 and the original; the popup loads w500, so neither was ever used |
| Live image answers (175 requests from the iPhone and a desktop) | Plex median 48 ms (p90 211), Plex popup art 62 ms (p90 303), TMDb 63 ms (p90 173), TMDb backdrops 84 ms |

Formats: measured on 25 real TMDb backdrops at 1280x720, the JPEG originals are 146 KB median; re-encoded, WebP q85 is
99 KB and AVIF q65 75 KB, but both lose quality on the way and decode 2-3 times slower in software (3.6 / 10.7 / 6.9 ms
here), while the iPhone decodes JPEG in hardware. Luma serves the provider's bytes as they are; sizes come from
TMDb's own size steps and Plex's transcoder, chosen per surface (cards at 2x, popup art at 1280, logos w500).

### New titles (Dec 17, 2026)

`app/library_watch.py` prepares a title Plex adds or changes without waiting for anyone to load Home or open it.
Every 30 s it reads `/library/sections` (one request, ~16 ms); for a library whose `contentChangedAt` moved (every
library every 10 minutes) it asks `/library/sections/<id>/all?updatedAt>=<cursor>` per type (15-50 ms each; Plex
answers with the TMDb id and the blur colours). Each title's card poster, popup art, blur render, TMDb details and
logo are queued ahead of all routine warming, and the title is checked every 5 s until all are stored; each logs
`ready N s after Plex added it`. Cursor and pending titles survive restarts (`library_watch.json` in the cache
folder). The daily library pass stays as the reconciliation.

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
