/** The app's image loader: one fetch and one decode per URL, the decoded image kept in memory (an LRU of
 *  IMAGE_LOADER_MAX entries) so every surface paints it at once. Memory only: nothing is stored on the device. */
export const IMAGE_LOADER_MAX = 150;

import { afterSheetPriority, onSheetPriority, sheetOpening } from './sheetPriority';

/** An image's src once it was stopped: an empty data URL, so nothing is fetched. */
export const CANCELLED_SRC = 'data:,';
/** Stops an off-page image's download and settles its pending decode(). Chromium keeps an image whose src was removed
 *  (or set to '') with its decode() pending for good, so the image and the decode's callbacks were never freed: one per
 *  popup open whose art had failed (Dec 2026). A new src rejects a pending decode at once (the HTML rule for a changed
 *  src). Its handlers are cleared first: the stopped image's error is nobody's result. */
export function cancelImage(img: HTMLImageElement): void {
  img.onload = null;
  img.onerror = null;
  img.src = CANCELLED_SRC;
}

/** Background (low priority) art: at most LOW_CAP downloads at once, none while a sheet opens; an open drops the
 *  ones in flight (requeued), so the tapped title's art never waits behind a warm-up. */
export const LOW_CAP = 2;

interface Entry { img: HTMLImageElement; ready: Promise<void>; done: boolean }
interface Low { url: string; entry: Entry; start: (p: 'high' | 'low', l?: Low) => void; img?: HTMLImageElement }
const lowQueue: Low[] = [];
const lowActive = new Set<Low>();
const lowByUrl = new Map<string, Low>();

function pumpLow(): void {
  if (sheetOpening()) { afterSheetPriority(pumpLow); return; }
  while (lowActive.size < LOW_CAP && lowQueue.length) {
    const l = lowQueue.shift()!;
    lowActive.add(l);
    l.start('low', l);
  }
}
onSheetPriority(() => {
  for (const l of Array.from(lowActive).reverse()) {
    lowActive.delete(l);
    // Stopping it cancels the download; the warm-up goes back to the queue's front.
    if (l.img) { cancelImage(l.img); l.img = undefined; }
    lowQueue.unshift(l);
  }
  afterSheetPriority(pumpLow);
});
const entries = new Map<string, Entry>();

function touch(url: string, e: Entry): void {
  entries.delete(url);
  entries.set(url, e);
  while (entries.size > IMAGE_LOADER_MAX) entries.delete(entries.keys().next().value as string);
}

/** Loads and decodes `url`; resolves when it is ready to paint, or has failed (a failure is forgotten, so the
 *  next request retries). */
export function loadImage(url: string | null | undefined, priority?: 'high' | 'low'): Promise<void> {
  if (!url || typeof Image === 'undefined') return Promise.resolve();
  const hit = entries.get(url);
  if (hit) {
    touch(url, hit);
    // A queued or in-flight warm-up asked for now (the tap): it starts at once, at high priority.
    const l = lowByUrl.get(url);
    if (l && l.entry === hit && priority !== 'low') { const q = lowQueue.indexOf(l); if (q >= 0) lowQueue.splice(q, 1); lowActive.delete(l); lowByUrl.delete(url); if (l.img) { cancelImage(l.img); l.img = undefined; } l.start('high'); pumpLow(); }
    return hit.ready;
  }
  const entry: Entry = { img: new Image(), ready: Promise.resolve(), done: false };
  let settle: (ok: boolean) => void = () => {};
  const settled = new Promise<boolean>((res) => { settle = res; });
  // `low`: the queue slot this load holds; it is freed by this load's own image only (never by a lookup, so an
  // evicted-and-requested-again URL or an aborted image can't leak or free another load's slot).
  const start = (p: 'high' | 'low', low?: Low) => {
    const img = new Image();
    entry.img = img;
    img.decoding = 'async';
    (img as HTMLImageElement & { fetchPriority?: string }).fetchPriority = p;
    img.src = url;
    if (low) low.img = img;
    // decode() waits for the load itself and rejects on a broken image; without it, the load event.
    (typeof img.decode === 'function'
      ? img.decode().then(() => true, () => false)
      : new Promise<boolean>((res) => { img.onload = () => res(true); img.onerror = () => res(false); })
    ).then((ok) => {
      // An image an open dropped (low.img cleared, the load requeued) or one superseded by a restart at high:
      // its result (an abort's error included) is never the entry's, and it holds no slot.
      if (low && low.img !== img) return;
      if (low) { low.img = undefined; lowActive.delete(low); if (lowByUrl.get(url) === low) lowByUrl.delete(url); pumpLow(); }
      if (entry.img !== img) return;
      settle(ok);
    });
  };
  entry.ready = settled.then((ok) => { entry.done = ok; if (!ok && entries.get(url) === entry) entries.delete(url); });
  touch(url, entry);
  if (priority === 'low') {
    const l: Low = { url, entry, start };
    lowByUrl.set(url, l);
    lowQueue.push(l);
    pumpLow();
  } else start(priority ?? 'auto' as 'high');
  return entry.ready;
}

/** True when the loader already has `url` (queued, loading or decoded): a surface that needs it then reuses that
 *  load (loadImage promotes a queued one to high priority) instead of starting its own download. */
export function hasLoad(url: string | null | undefined): boolean {
  return !!url && entries.has(url);
}

/** True once `url` is decoded and held in memory. */
export function isDecoded(url: string | null | undefined): boolean {
  return !!url && !!entries.get(url)?.done;
}

/** Records an image decoded outside `loadImage` (e.g. a sheet hero's own decode on a cold open) so surfaces
 *  checking `isDecoded(url)` paint it on their very first frame instead of waiting for an `onLoad` re-render. */
export function markDecoded(url: string | null | undefined, img: HTMLImageElement): void {
  if (!url) return;
  const hit = entries.get(url);
  if (hit?.done) { touch(url, hit); return; }
  touch(url, { img, ready: Promise.resolve(), done: true });
}

/** The decoded image for `url`, once isDecoded (a canvas draws it: PlexBlur), else null. */
export function decodedImage(url: string | null | undefined): HTMLImageElement | null {
  const e = url ? entries.get(url) : undefined;
  return e?.done ? e.img : null;
}

export function _resetImageLoader(): void {
  entries.clear(); lowQueue.length = 0; lowActive.clear(); lowByUrl.clear();
}
