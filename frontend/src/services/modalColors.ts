/** Detail popup color blur: Plex's UltraBlurColors, fetched once and cached, so a card can warm it before the popup
 * opens. A library title (a Plex key) uses Plex's own colours for it (/api/plex/ultrablur); any other title uses
 * Plex's colours for its TMDb backdrop (/api/tmdb/colors runs Plex's colour service on it). A Home card that carries
 * Plex's colours primes them at the tap (primeModalColors), so the popup has them on its first render. */
import { apiFetch } from '@/apiClient';
import { withBase } from '@/urlHelpers';
import type { UltraBlurColors } from '@/utils/modalParsers';

export type ColorKind = 'movie' | 'tv';
const MAX_ENTRIES = 300;
// Cached per source URL, so a card that only knows its Plex key (a TV show
// before its TMDb id is known) still warms what the popup will ask for.
const cache = new Map<string, Promise<UltraBlurColors | null>>();

const has = (c: UltraBlurColors | null | undefined): c is UltraBlurColors =>
  !!c && !!(c.topLeft || c.topRight || c.bottomRight || c.bottomLeft);

/** A definite "no palette" answer (HTTP error or an empty palette) is kept
 *  this long, so one popup open asks once instead of once per caller; a
 *  network failure isn't kept at all. */
export const MISS_TTL_MS = 60_000;
const missAt = new Map<string, number>();

/** Palettes that have already answered (null: a definite miss), so a hook can read one on its first render. */
const answered = new Map<string, UltraBlurColors | null>();

/** Palette requests in flight (abortable): a tap drops other titles' ones so they never hold the connections the
 *  opened title's art needs (v341l: four background /api/tmdb/colors calls behind a slow TMDb starved the art). */
const inflight = new Map<string, AbortController | null>();
export function dropOtherColors(keepIds: number[]): void {
  const keep = keepIds.map((x) => new RegExp(`/${x}(?:[/?&]|$)`));
  for (const [url, ac] of Array.from(inflight)) {
    if (keep.some((re) => re.test(url))) continue;
    inflight.delete(url); cache.delete(url); missAt.delete(url); answered.delete(url); ac?.abort();
  }
}

function cached(url: string): Promise<UltraBlurColors | null> {
  let p = cache.get(url);
  const miss = missAt.get(url);
  if (p && miss !== undefined && Date.now() - miss > MISS_TTL_MS) {
    cache.delete(url); missAt.delete(url); answered.delete(url); p = undefined;
  }
  if (!p) {
    const ac = typeof AbortController === 'undefined' ? null : new AbortController();
    if (ac) { inflight.set(url, ac); }
    const done = () => { if (inflight.get(url) === ac) inflight.delete(url); };
    p = apiFetch(url, ac ? { signal: ac.signal } : undefined)
      .then(r => (r.ok ? (r.json() as Promise<UltraBlurColors>) : null))
      .then(c => {
        if (has(c)) { answered.set(url, c); return c; }
        missAt.set(url, Date.now()); // answered, but nothing to show
        answered.set(url, null);
        return null;
      }, () => {
        if (cache.get(url) === p) cache.delete(url); // offline / aborted: may work on the next try
        return null;
      });
    p.then(done, done);
    cache.set(url, p);
    if (cache.size > MAX_ENTRIES) {
      const k = cache.keys().next().value as string;
      cache.delete(k); missAt.delete(k); answered.delete(k);
    }
  }
  return p;
}

const tmdbUrl = (kind: ColorKind, id: number) => `/api/tmdb/colors/${id}${kind === 'tv' ? '?type=tv' : ''}`;
const plexUrl = (rk: number) => `/api/plex/ultrablur/${rk}`;

/** The one source of a title's palette: Plex's colours for a library title, else Plex's for its TMDb backdrop. */
function sourceUrl(kind: ColorKind, ratingKey?: number, tmdbId?: number): string | null {
  return ratingKey ? plexUrl(ratingKey) : tmdbId ? tmdbUrl(kind, tmdbId) : null;
}

/** The palette for an item; null when it has none. */
export async function modalColors(kind: ColorKind, ratingKey?: number, tmdbId?: number): Promise<UltraBlurColors | null> {
  const url = sourceUrl(kind, ratingKey, tmdbId);
  return url ? cached(url) : null;
}

/** The palette `modalColors` would answer right now without waiting, or undefined while it is still being fetched.
 *  Lets a sheet that opens after the warm-up (or a primed tap) start on the final palette. */
export function peekModalColors(kind: ColorKind, ratingKey?: number, tmdbId?: number): UltraBlurColors | null | undefined {
  const url = sourceUrl(kind, ratingKey, tmdbId);
  return url ? answered.get(url) : undefined;
}

/** Plex's own render of a palette (the popup's background, PlexBlur); null without all four corners. */
export function plexBlurUrl(c: UltraBlurColors | null | undefined): string | null {
  const hex = (v: string | null | undefined) => (typeof v === 'string' && /^#[0-9a-f]{6}$/i.test(v) ? v.slice(1).toLowerCase() : null);
  const tl = hex(c?.topLeft), tr = hex(c?.topRight), br = hex(c?.bottomRight), bl = hex(c?.bottomLeft);
  if (!tl || !tr || !br || !bl) return null;
  return withBase(`/api/plex/ultrablur/image?topLeft=${tl}&topRight=${tr}&bottomRight=${br}&bottomLeft=${bl}`);
}

/** A Home card's own Plex colours (the server's for the title it opens), as the answer the popup would fetch. */
export function primeModalColors(kind: ColorKind, ratingKey: number | undefined, tmdbId: number | undefined, c: UltraBlurColors | null | undefined): void {
  const url = sourceUrl(kind, ratingKey, tmdbId);
  if (!url || !has(c) || answered.get(url)) return;
  answered.set(url, c);
  missAt.delete(url);
  cache.set(url, Promise.resolve(c));
}

/** Warm the palette from a card (hover, focus, tap) before the popup opens. */
export function prefetchModalColors(kind: ColorKind, ratingKey?: number, tmdbId?: number): void {
  void modalColors(kind, ratingKey, tmdbId);
}

export function _resetModalColors(): void {
  cache.clear();
  missAt.clear();
  answered.clear();
}
