/** Motion tokens (MOTION.md §0): the one place durations and easings are defined. The sheet, modal, reveal and state
 *  tokens' CSS twins are written from here (motionCss); the older press/standard ones live in index.css :root as --m-*. */

/** Phone sheet motion: the ONE place to change it (enter, exit, scrim, drag). Everything that moves the phone
 *  sheet (SheetFrame, useModalMotion, useSwipeToDismiss, AppModalHost's Back wait) reads these through
 *  MOTION. Designer tokens, MOTION.md amendment 2026-10-30 11:32 PM ET; enter 560 -> 360 ms on Dec 17, 2026 (the owner:
 *  popups as fast as Plex's, primary content fully in by about 400 ms), 360 -> 340 ms the same day (the owner's
 *  coordinated reveal: a 300-350 ms slide). */
export const SHEET_MOTION = {
  enterMs: 340, enterEase: 'cubic-bezier(0.22,0.61,0.36,1)',            // soft decelerate, no overshoot or bounce
  scrimEnterMs: 340, scrimEnterEase: 'cubic-bezier(0.4,0,0.2,1)',       // starts on the same frame as the sheet
  exitMs: 340, exitEase: 'cubic-bezier(0.4,0,1,1)',                     // sheet exit
  scrimExitMs: 340, scrimExitEase: 'cubic-bezier(0.4,0,1,1)',           // scrim exit
  dragMinMs: 220,   // drag release: same curves, duration scaled by the distance left, never below this
} as const;
/** The overlays with their own transitions (Similar, search, the remote): a decelerate in, a lighter accelerate out. */
export const MODAL_MOTION = {
  enterMs: 320, enterEase: 'cubic-bezier(0.05,0.7,0.1,1)',
  exitMs: 200, exitEase: 'cubic-bezier(0.3,0,0.8,0.15)',
} as const;
/** Content and artwork that arrive after a surface is already open fade in over this (one reveal, opacity only). */
export const REVEAL_MOTION = { ms: 320, ease: 'cubic-bezier(0.22,0.61,0.36,1)' } as const;
/** The movie and TV popups' content arriving into Plex's blur (Dec 16, the owner: "gently fade into the colorblur",
 *  then "no flashing, no staggered loading, smooth clean opening"). The sheet slides up on the blur alone; once it has
 *  settled and the content is ready, everything (art, title, details, and a blur that was not there at the tap) fades
 *  in together, once. No steps. Late details use the same reveal.
 *  Dec 16 (restored server CPU, the owner: a ~200-300 ms reveal, 4-6 px of movement, no abrupt first frames): the ease
 *  starts slowly (the old `ease` curve put 43% opacity on screen in the first fifth) and lands softly; the title and
 *  details settle up as they fade (since Dec 17 each group's own `risePx`, SHEET_REVEAL_GROUPS), the lower sections'
 *  staged mounts `sectionRisePx`; art and blur only fade. */
export const SHEET_REVEAL = { ms: 300, ease: 'cubic-bezier(0.33,0,0.2,1)', sectionRisePx: 4 } as const;
/** The movie and TV popups' opening reveal (components/layout/sheetReveal.ts): five groups that start together the
 *  moment the content is ready, each with its own small delay and length, so they overlap into one motion rather than
 *  run as steps (Dec 17, the owner: "a gentle, coordinated, progressive reveal ... one continuous, cohesive
 *  transition"; offsets of 30-70 ms and fades of 150-250 ms as a starting point). The title and its line first, the art
 *  at a slower pace of its own (opacity only), the ratings and buttons as the sheet lands, the description last. All on
 *  SHEET_REVEAL.ease, which starts slowly: no abrupt first frame. Content ready at the tap starts SHEET_REVEAL_START_MS
 *  into the slide, so the first frames show the sheet and its blur rising. */
export const SHEET_REVEAL_GROUPS = {
  title:   { delayMs: 0,   ms: 240, risePx: 6 },
  art:     { delayMs: 20,  ms: 340, risePx: 0 },
  meta:    { delayMs: 50,  ms: 240, risePx: 6 },
  actions: { delayMs: 100, ms: 240, risePx: 4 },
  rest:    { delayMs: 150, ms: 240, risePx: 4 },
} as const;
export const SHEET_REVEAL_START_MS = 50;
/** Pressed, hover, focus and selected feedback (index.css .m-press / .m-hover / .m-focus / .m-selected read the CSS twins). */
export const STATE_MOTION = { pressMs: 100, hoverMs: 160, selectedMs: 160, pressScale: 0.98 } as const;
const SHEET_ENTER = SHEET_MOTION.enterMs, SHEET_EXIT = SHEET_MOTION.exitMs;
export const MOTION = {
  dur: { instant: 0, spin: 800, fast: 120, standard: 240, emphasized: 360, sheetEnter: SHEET_ENTER, sheetExit: SHEET_EXIT, sheetDragMin: SHEET_MOTION.dragMinMs,
    sheetScrimEnter: SHEET_MOTION.scrimEnterMs, sheetScrimExit: SHEET_MOTION.scrimExitMs,
    press: STATE_MOTION.pressMs, crossfade: 200,
    hover: STATE_MOTION.hoverMs, selected: STATE_MOTION.selectedMs,
    modalEnter: MODAL_MOTION.enterMs, modalExit: MODAL_MOTION.exitMs,
    /** Reveal of content and artwork into an open surface (REVEAL_MOTION). */
    reveal: REVEAL_MOTION.ms,
    /** The popups' content into the blur, all of it at once (SHEET_REVEAL). */
    sheetReveal: SHEET_REVEAL.ms,
    /** The ambient color wash crossfading from the tap seed to the fetched palette. */
    palette: 600,
    /** Safety margin for timers that stand in for a missed animation event (never a visible delay). */
    settleSlack: 200,
    /** Sheet content (TV Calendar, Activity, Rooms): one fade of the whole block once its data is ready; row images fade on their own. */
    contentFade: 240, rowImage: 200,
    /** Back (popstate) waits for the sheet's exit. */
    dismissExit: SHEET_EXIT },
  ease: {
    standard: 'cubic-bezier(0.2,0,0,1)',
    decel: 'cubic-bezier(0.05,0.7,0.1,1)',
    accel: 'cubic-bezier(0.3,0,0.8,0.15)',
    contentFade: 'cubic-bezier(0.4,0,0.2,1)',
    sheet: SHEET_MOTION.enterEase,
    sheetExit: SHEET_MOTION.exitEase,
    sheetScrimEnter: SHEET_MOTION.scrimEnterEase,
    sheetScrimExit: SHEET_MOTION.scrimExitEase,
    reveal: REVEAL_MOTION.ease,
    sheetReveal: SHEET_REVEAL.ease,
    modalEnter: MODAL_MOTION.enterEase,
    modalExit: MODAL_MOTION.exitEase,
  },
  rise: 6, pressScale: STATE_MOTION.pressScale, scrim: 0.6,
  /** The lighter scrim of the Home sheets (Storage, Activity, TV Calendar, Rooms): their own alpha, animated on opacity only. */
  scrimLight: 0.4,
  z: { page: 0, nav: 100, overlay: 9000, sheet: 10000, sheetNested: 10050, toast: 10080, system: 10100 },
} as const;

/** Startup splash. Entrance: the L ribbon mark scales and fades in, then "uma" reveals beside it. The splash then holds
 *  (background never moves) until Home is ready and the entrance has finished. Handoff: the centered logo itself scales
 *  and translates into Home's logo while Home fades in around it (opacity and a few px of rise). index.html paints the
 *  entrance before any script runs, so its CSS repeats these values as literals (tests/startupSplash363.test.tsx keeps
 *  the two in step). */
export const SPLASH_MOTION = {
  markMs: 520, markEase: MOTION.ease.decel, markScale: 0.72,
  umaDelayMs: 340, umaMs: 560, umaEase: MOTION.ease.reveal, umaShift: 5, umaClipFrom: 41,
  /** The entrance's length: the minimum the splash stays up (the last of "uma" lands here). */
  introMs: 340 + 560,
  handoffMs: 640, handoffEase: MOTION.ease.contentFade,
  /** Home's own fade and rise during the handoff, started with the logo's flight and never longer than it. */
  homeFadeMs: 520, homeEase: MOTION.ease.contentFade, homeRisePx: MOTION.rise,
  /** Reduced motion: the entrance is a short fade and the handoff one crossfade, nothing scales, travels or rises. */
  reducedIntroMs: MOTION.dur.fast, reducedHandoffMs: MOTION.dur.crossfade,
  /** Hard cap from the start of the page load: Home is shown with whatever has loaded. */
  capMs: 7000,
  /** The logo's width on the splash and on the screen that stands in for Home (same box, so nothing jumps). */
  logoWidth: 'clamp(180px, 46vw, 340px)',
  /** The box the logo is centered in, on the splash and the loading screen: the whole screen by the large viewport. Not
   *  the fixed layer's own box: an installed iPhone app resizes that after launch and the logo jumped (Dec 16). */
  stageHeight: '100lvh',
  /** The splash and launch background: Home's own background, the manifest's background_color and theme_color. */
  bg: '#15102a',
} as const;

/** The app background behind every screen and sheet (MOTION.md §7 check 12). */
export const APP_BG = '#111318';

export const reducedMotion = (): boolean =>
  typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;


/** `transition` for opacity that follows a state change on an open surface (content hidden behind a shelf, a toast). */
export const SURFACE_FADE = 'opacity var(--m-dur-standard) var(--m-ease-standard)';

/** The CSS twins of the motion tokens above (--m-sheet-enter, --m-ease-sheet, --m-dur-reveal, ...), written from the
 *  tokens so the values live in one place. Reduced motion shortens every move to a quick opacity change. */
export const motionCss = (): string => `:root{--m-sheet-enter:${SHEET_MOTION.enterMs}ms;--m-dur-sheet-enter:${SHEET_MOTION.enterMs}ms;`
  + `--m-ease-sheet:${SHEET_MOTION.enterEase};--m-sheet-scrim-enter:${SHEET_MOTION.scrimEnterMs}ms;--m-ease-sheet-scrim:${SHEET_MOTION.scrimEnterEase};`
  + `--m-sheet-exit:${SHEET_MOTION.exitMs}ms;--m-dur-sheet-exit:${SHEET_MOTION.exitMs}ms;--m-ease-sheet-exit:${SHEET_MOTION.exitEase};`
  + `--m-dur-sheet-drag-min:${SHEET_MOTION.dragMinMs}ms;`
  + `--m-dur-modal-enter:${MODAL_MOTION.enterMs}ms;--m-dur-modal-exit:${MODAL_MOTION.exitMs}ms;`
  + `--m-ease-modal-enter:${MODAL_MOTION.enterEase};--m-ease-modal-exit:${MODAL_MOTION.exitEase};`
  + `--m-dur-reveal:${REVEAL_MOTION.ms}ms;--m-ease-reveal:${REVEAL_MOTION.ease};`
  + `--m-dur-sheet-reveal:${SHEET_REVEAL.ms}ms;--m-ease-sheet-reveal:${SHEET_REVEAL.ease};`
  + `--m-sheet-section-rise:${SHEET_REVEAL.sectionRisePx}px;`
  + `--m-dur-hover:${STATE_MOTION.hoverMs}ms;--m-dur-selected:${STATE_MOTION.selectedMs}ms}`
  + `@media (prefers-reduced-motion: reduce){:root{--m-sheet-enter:${MOTION.dur.fast}ms;--m-dur-sheet-enter:${MOTION.dur.fast}ms;--m-sheet-exit:${MOTION.dur.fast}ms;--m-dur-sheet-exit:${MOTION.dur.fast}ms;`
  + `--m-dur-modal-enter:${MOTION.dur.fast}ms;--m-dur-modal-exit:${MOTION.dur.fast}ms;--m-dur-reveal:${MOTION.dur.fast}ms;--m-dur-sheet-reveal:${MOTION.dur.fast}ms;--m-sheet-section-rise:0px;--m-dur-hover:0ms;--m-dur-selected:${MOTION.dur.fast}ms}}`;
if (typeof document !== 'undefined' && !document.getElementById('luma-sheet-motion')) {
  const el = document.createElement('style'); el.id = 'luma-sheet-motion'; el.textContent = motionCss();
  document.head.appendChild(el);
}
