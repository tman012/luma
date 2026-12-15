/** The detail popup's colour blur: Plex's palette for the title. One already answered (a warm-up, or the tapped card's
 * own Plex colours, primeModalColors) is there on the first render; otherwise it lands when fetched and the blur
 * fades in on its own (PlexBlur). It never holds the details back. */
import { useEffect, useState } from 'react';
import { modalColors, peekModalColors, type ColorKind } from '@/services/modalColors';
import type { UltraBlurColors } from '@/utils/modalParsers';

export function useModalColors(
  kind: ColorKind, ratingKey: number | undefined, tmdbId: number | undefined, enabled = true,
): { fetched: UltraBlurColors | null } {
  const [fetched, setFetched] = useState<UltraBlurColors | null>(() => (enabled ? peekModalColors(kind, ratingKey, tmdbId) ?? null : null));

  useEffect(() => {
    setFetched(enabled ? peekModalColors(kind, ratingKey, tmdbId) ?? null : null);
    if (!enabled || (!ratingKey && !tmdbId)) return;
    let current = true;
    modalColors(kind, ratingKey, tmdbId).then(c => { if (current) setFetched(c ?? null); });
    return () => { current = false; };
  }, [kind, ratingKey, tmdbId, enabled]);

  return { fetched };
}
