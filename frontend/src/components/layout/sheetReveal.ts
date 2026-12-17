/** The movie and TV popups' opening reveal: their content comes in as a few groups that start together and overlap
 *  (theme/motion.ts SHEET_REVEAL_GROUPS), played by SheetFrame the moment the content is ready, also while the sheet
 *  is still rising.
 *
 *  Dec 17, 2026 (the owner: "a gentle, coordinated, progressive reveal where individual elements appear at slightly
 *  different times, overlapping naturally", replacing the single fade of Dec 16):
 *  - art: the backdrop (and a blur that was not there at the tap), longer, opacity only: a slower, cinematic pace;
 *  - title: the logo or the title; meta: the year, runtime and genres line;
 *  - actions: ratings, the primary button, the round buttons and the file info button;
 *  - rest: the description and everything below it.
 *
 *  Web Animations, never CSS transitions: WebKit replays CSS opacity transitions that ran under the sheet's slide when
 *  the slide's animation ends (a dip to ~40% on the landing frame, Dec 17), which is why the single fade had to end
 *  exactly as the sheet landed. An animation is played once on the element and owned by nothing React renders, so a
 *  later render, a ratings answer or an image load cannot restart it; the element's own style (opacity 1) is what
 *  stays once it ends. Each animation runs from 0 to the element's own resting value, read once when it starts (1, or
 *  0.9 for the ratings row); a group waiting for its delay is held at 0 by the animation itself.
 *
 *  Each one fills both ways and is cancelled once it has finished. WebKit, live (never when paused and sought), gave a
 *  running animation on its last frame the value it would have with no animation at all, before the end was reached:
 *  the title box read 0.29 at 239 of its 240 ms, then 1, a one-frame flash (Dec 17 recordings; a bare page with eight
 *  boxes flashed in 6-8 of 320 runs with fill 'backwards' or none, whatever the easing; 0 of 640 with fill 'both',
 *  cancelled when finished or not). Cancelled, it leaves the element's own style in charge, so later changes (the
 *  sources shelf hiding the details) are not held by a finished reveal. */
import { SHEET_REVEAL, SHEET_REVEAL_GROUPS, reducedMotion } from '@/theme/motion';

/** On the sheet root from its first commit until the reveal plays: index.css keeps the content at opacity 0 under it. */
export const SHEET_HOLD_ATTR = 'data-sheet-hold';
/** Marks an element as one of the reveal's groups (data-reveal-group="meta" | "actions" | "rest" | "title"). */
export const REVEAL_GROUP_ATTR = 'data-reveal-group';

export type RevealGroup = keyof typeof SHEET_REVEAL_GROUPS;

const SELECTORS: Record<RevealGroup, string> = {
  art: '[data-backdrop-loaded],[data-seed-layer],[data-blur-late]',
  title: '[data-title-box],[data-reveal-group="title"]',
  meta: '[data-reveal-group="meta"]',
  actions: '[data-reveal-group="actions"],[data-file-info-button]',
  rest: '[data-reveal-group="rest"]',
};

/** The elements of each group in the sheet, outermost only (an element inside another group's moves with it),
 *  skipping the hidden scroll-top scrim replica and the seed's placeholders (they leave with the seed). */
export function revealGroups(root: ParentNode): Array<[RevealGroup, HTMLElement]> {
  const found: Array<[RevealGroup, HTMLElement]> = [];
  const seen = new Set<Element>();
  for (const g of Object.keys(SELECTORS) as RevealGroup[]) {
    for (const el of Array.from(root.querySelectorAll<HTMLElement>(SELECTORS[g]))) {
      if (seen.has(el) || el.closest('[data-top-scrim]') || (g !== 'art' && el.closest('[data-seed-layer]'))) continue;
      seen.add(el);
      found.push([g, el]);
    }
  }
  return found.filter(([, el]) => !found.some(([, o]) => o !== el && o.contains(el)));
}

/** From 0 (and `risePx` lower) to where the element rests now. Read before any animation of the batch starts. */
function fadeFrames(el: HTMLElement, risePx = 0): Keyframe[] {
  const cs = getComputedStyle(el);
  const to = Number.parseFloat(cs.opacity);
  // The settle moves only boxes that have no transform of their own (it would replace theirs while it runs).
  if (!risePx || el.style.transform || (cs.transform && cs.transform !== 'none')) return [{ opacity: 0 }, { opacity: Number.isFinite(to) ? to : 1 }];
  return [{ opacity: 0, transform: `translate3d(0, ${risePx}px, 0)` }, { opacity: Number.isFinite(to) ? to : 1, transform: 'none' }];
}

/** One fade, held at both ends while it runs (WebKit, above) and gone once it has finished. */
function playOnce(el: HTMLElement, frames: Keyframe[], timing: KeyframeAnimationOptions): Animation {
  const a = el.animate(frames, { ...timing, fill: 'both' });
  a.finished.then(() => a.cancel(), () => { /* cancelled first: nothing left to end */ });
  return a;
}

/** Plays the reveal on every group in `root`. Call in the same task that takes the hold off (no frame in between). */
export function playSheetReveal(root: HTMLElement): Animation[] {
  if (reducedMotion() || typeof root.animate !== 'function') return [];
  const plan = revealGroups(root).map(([g, el]) => [el, SHEET_REVEAL_GROUPS[g], fadeFrames(el, SHEET_REVEAL_GROUPS[g].risePx)] as const);
  return plan.map(([el, t, frames]) => playOnce(el, frames, { duration: t.ms, delay: t.delayMs, easing: SHEET_REVEAL.ease }));
}

/** For content that appears after the reveal (ratings that answer late, a blur painted late, reviews): one fade from 0
 *  to its own opacity (with an optional subtle vertical settle). Nothing while the sheet is still held: the reveal
 *  brings it in with its group. */
export function fadeInAfterReveal(el: HTMLElement | null, ms: number, easing: string, risePx = 0): Animation | null {
  if (!el || el.closest(`[${SHEET_HOLD_ATTR}]`)) return null;
  return fadeIn(el, ms, easing, risePx);
}

/** One fade in from 0 to the element's own opacity. */
export function fadeIn(el: HTMLElement, ms: number, easing: string, risePx = 0): Animation | null {
  if (reducedMotion() || typeof el.animate !== 'function') return null;
  // Its group's reveal may still run on it, towards the value it had then (0 for ratings that had not answered).
  el.getAnimations?.().forEach((a) => a.cancel());
  return playOnce(el, fadeFrames(el, risePx), { duration: ms, easing });
}
