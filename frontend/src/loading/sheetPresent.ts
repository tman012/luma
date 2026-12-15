/** Detail sheets answer the tap at once (Taylor 12/15: "the user should never question whether their click registered").
 *
 *  A tapped movie/TV sheet starts its open motion on its first render, whatever is loaded. A title the warm-up
 *  already fetched reveals within a few frames, during the slide; any other opens on a neutral dark card (never the
 *  purple sheet color, APP_BG) with every row's box reserved, and its details, backdrop, logo or title, meta and
 *  buttons reveal into it in one fade when they land (useOneReveal); Plex's colour blur is there from the first frame, or fades in on its own when it lands (PlexBlur).
 *  Nothing waits on the network before the sheet moves. (Nov 25 to Dec 15 a sheet was held hidden until its reveal,
 *  up to 1.2 s, plus up to 250 ms for its palette: a title the warm-up had not fetched, any rail past the first
 *  screen on an iPhone, showed nothing for about a second.)
 *
 *  SheetFrame still mounts a sheet hidden while its `go` is false, or when it is closed before it ever entered:
 *  its root then carries `data-sheet-held`. */

export const SHEET_HELD_ATTR = 'data-sheet-held';

/** Finishes every finite animation and transition inside `root` (the reveal fades that ran while the sheet was
 *  held), so the open motion starts on the final pixels. Infinite ones (spinners, shimmer) are left alone. */
export function settleAnimations(root: Element | null | undefined): void {
  if (!root || typeof (root as Element & { getAnimations?: unknown }).getAnimations !== 'function') return;
  for (const a of root.getAnimations({ subtree: true })) {
    const end = a.effect?.getComputedTiming().endTime;
    if (typeof end === 'number' && Number.isFinite(end)) { try { a.finish(); } catch { /* not finishable */ } }
  }
}

/** True when a held (not yet shown) detail sheet is mounted. */
export function heldSheetMounted(): boolean {
  return typeof document !== 'undefined' && !!document.querySelector(`[${SHEET_HELD_ATTR}]`);
}
