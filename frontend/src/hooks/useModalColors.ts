/** Color blur for the detail popup, settled before the backdrop shows: the
 * popup keeps its loading state until the palette is ready or COLOR_WAIT_MS
 * passes, so the blur fades in with the backdrop and never pops in after. A
 * palette that arrives after the wait is dropped for this opening.
 *
 * `fetched` is the fetched palette, null until it has answered; never the tapped poster's seed, so the sheets' blur is
 * the neutral color and then the final palette once. */
import { useEffect, useState } from 'react';
import { modalColors, getSeedColors, peekModalColors, type ColorKind } from '@/services/modalColors';
import { remainingCap } from '@/services/modalPrefetch';
import type { UltraBlurColors } from '@/utils/modalParsers';

export const COLOR_WAIT_MS = 600;

export function useModalColors(
  kind: ColorKind, ratingKey: number | undefined, tmdbId: number | undefined, enabled = true,
): { settled: boolean; fetched: UltraBlurColors | null } {
  // A poster-derived seed (set by the tap that opened the popup) means there is nothing to wait for.
  const seedNow = getSeedColors(kind, ratingKey, tmdbId);
  const [settled, setSettled] = useState(!!seedNow);
  const [fetched, setFetched] = useState<UltraBlurColors | null>(() => (enabled ? peekModalColors(kind, ratingKey, tmdbId) ?? null : null));

  useEffect(() => {
    const seed = getSeedColors(kind, ratingKey, tmdbId);
    setFetched(enabled ? peekModalColors(kind, ratingKey, tmdbId) ?? null : null);
    if (!enabled) { setSettled(!!seed); return; }
    if (!ratingKey && !tmdbId) { setSettled(true); return; }
    setSettled(!!seed);
    let live = true;
    let current = true;
    let waiting = !seed;
    const t = window.setTimeout(() => { if (live && waiting) { waiting = false; if (!seed) live = false; setSettled(true); } }, remainingCap(COLOR_WAIT_MS));
    modalColors(kind, ratingKey, tmdbId).then(c => {
      if (!current) return;
      // The phone sheet's palette still lands after the popup's wait: it only ever fades in, once.
      setFetched(c ?? null);
      if (!live) return;
      live = false;
      window.clearTimeout(t);
      setSettled(true);
    });
    return () => { live = false; current = false; window.clearTimeout(t); };
  }, [kind, ratingKey, tmdbId, enabled]);

  return { settled, fetched };
}
