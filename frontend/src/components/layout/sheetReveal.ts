/** Web Animation fade-in helper for late-arriving content inside an open detail sheet
 *  (e.g. late ratings in RatingsSettle, late reviews in TopReviews, late PlexBlur texture).
 *  Uses Web Animations with fill 'both' cancelled on finish to avoid WebKit transition replay. */
import { reducedMotion } from '@/theme/motion';

function fadeFrames(el: HTMLElement, risePx = 0): Keyframe[] {
  const cs = getComputedStyle(el);
  const to = Number.parseFloat(cs.opacity);
  if (!risePx || el.style.transform || (cs.transform && cs.transform !== 'none')) {
    return [{ opacity: 0 }, { opacity: Number.isFinite(to) ? to : 1 }];
  }
  return [
    { opacity: 0, transform: `translate3d(0, ${risePx}px, 0)` },
    { opacity: Number.isFinite(to) ? to : 1, transform: 'none' },
  ];
}

function playOnce(el: HTMLElement, frames: Keyframe[], timing: KeyframeAnimationOptions): Animation {
  const a = el.animate(frames, { ...timing, fill: 'both' });
  a.finished.then(() => a.cancel(), () => { /* cancelled first */ });
  return a;
}

/** Fade in content that arrives after a sheet is open. */
export function fadeInAfterReveal(el: HTMLElement | null, ms: number, easing: string, risePx = 0): Animation | null {
  if (!el) return null;
  return fadeIn(el, ms, easing, risePx);
}

/** One fade in from 0 to the element's own opacity. */
export function fadeIn(el: HTMLElement, ms: number, easing: string, risePx = 0): Animation | null {
  if (reducedMotion() || typeof el.animate !== 'function') return null;
  el.getAnimations?.().forEach((a) => a.cancel());
  return playOnce(el, fadeFrames(el, risePx), { duration: ms, easing });
}
