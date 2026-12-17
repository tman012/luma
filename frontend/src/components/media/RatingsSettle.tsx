/** The sheet's ratings row: a reserved box that fades the settled badges in once (useRatingsSettle), with the
 *  content-settle fade (MOTION.dur.contentFade, MOTION.ease.contentFade). The fade starts once the row's own icon
 *  elements have decoded (bundled and decoded at boot, so normally at once; at most RATINGS_ELEMENT_DECODE_MS), so
 *  text and icons first paint in the same frame. The row's 0.9 dim is on this box, not on each badge, so text and
 *  icons share one opacity.
 *  Dec 17: a Web Animation, not a CSS transition (sheetReveal.ts: WebKit replays transitions that ran under the slide);
 *  a row that is ready before the popup's reveal takes no fade of its own, the reveal's 'actions' group brings it in. */
import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import type { Ratings } from '@/utils/modalParsers';
import { MOTION } from '@/theme/motion';
import { fadeInAfterReveal } from '@/components/layout/sheetReveal';
import { RatingsBar } from '@/components/media/RatingsBar';
import { buildRatingItems, ratingIconDecoded } from '@/utils/ratingIcons';
import type { RatingsSettleState } from '@/hooks/useRatingsSettle';

/** The last wait for the row's own <img> elements, past the shared deadline (decoded icons resolve at once). */
export const RATINGS_ELEMENT_DECODE_MS = 150;
const SLOT_OPACITY = 0.9;

export function RatingsSettle({ settle, reserve, barStyle }: {
  settle: RatingsSettleState; reserve: number; barStyle?: CSSProperties;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [painted, setPainted] = useState<Ratings | null | undefined>(undefined);
  // Bundled rating icons are decoded at boot: when already decoded, render visible on the very first commit so
  // cached ratings reveal cohesively inside the opening choreography instead of waiting an extra decode tick.
  const predecoded = !settle.ratings || buildRatingItems(settle.ratings).every((i) => ratingIconDecoded(i.icon));
  const visible = settle.shown && (predecoded || painted === settle.ratings);
  useLayoutEffect(() => {
    if (!settle.shown || predecoded) return;
    const imgs = Array.from(box.current?.querySelectorAll('img') ?? []);
    const decodes = imgs.filter(i => typeof i.decode === 'function');
    if (!decodes.length) { setPainted(settle.ratings); return; }
    let live = true;
    const done = () => { if (live) setPainted(settle.ratings); };
    const t = window.setTimeout(done, RATINGS_ELEMENT_DECODE_MS);
    Promise.all(decodes.map(i => i.decode().catch(() => {}))).then(done);
    return () => { live = false; window.clearTimeout(t); };
  }, [settle.shown, settle.ratings, predecoded]);
  useLayoutEffect(() => {
    if (visible) fadeInAfterReveal(box.current, MOTION.dur.contentFade, MOTION.ease.contentFade);
  }, [visible]);
  return (
    <div ref={box} data-ratings-slot="" data-reveal-group="actions" data-ratings={visible ? 'shown' : 'hold'}
      // flow-root: the bar's top margin stays inside the slot (no margin collapse), so the box is the same before and
      // after the reveal.
      style={{ display: 'flow-root', minHeight: reserve ? `${reserve}px` : 0,
        opacity: visible ? SLOT_OPACITY : 0 }}>
      {settle.ratings && <RatingsBar ratings={settle.ratings} style={barStyle} />}
    </div>
  );
}
