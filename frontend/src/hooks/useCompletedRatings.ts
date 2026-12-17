/** A detail reply's inline ratings, completed when the server answered before every source had (`ratings_partial`).
 *
 * Dec 17, 2026: the server used to hold every movie and TV detail reply up to 0.6 s for Plex, OMDb and Rotten Tomatoes,
 * so an open waited on a ratings scrape before it could show anything. It now answers at once with the ratings it
 * already has; the sources keep running and fill their caches, and this asks /api/ratings/inline for the rest. The row
 * still settles once (useRatingsSettle), into the slot it reserved. */
import { useEffect, useMemo, useState } from 'react';
import { detailFetch } from '@/services/modalPrefetch';
import type { Ratings } from '@/utils/modalParsers';

export function ratingsInlinePath(kind: 'movie' | 'tv', title: string, year?: number | string | null, ratingKey?: number): string {
  const p = new URLSearchParams({ kind, title });
  if (year) p.set('year', String(year));
  if (ratingKey) p.set('rating_key', String(ratingKey));
  return `/api/ratings/inline?${p}`;
}

const FIELDS = ['imdb', 'rotten_tomatoes_critic', 'rotten_tomatoes_audience', 'metacritic'] as const;
/** Each source's later answer where it has one, the inline one where it does not. Never TMDb's vote average. */
export function mergeRatings(inline: Ratings | null, late: Ratings | null): Ratings | null {
  if (!late) return inline;
  if (!inline) return { ...late, tmdb: null };
  const out: Ratings = { ...inline, tmdb: null };
  for (const k of FIELDS) if (late[k]?.score != null) out[k] = late[k] as never;
  return out;
}

export interface CompletedRatings {
  /** undefined: the reply carried no inline ratings (the caller asks the ratings endpoints itself). */
  ratings: Ratings | null | undefined;
  settled: boolean;
}

export function useCompletedRatings(kind: 'movie' | 'tv', title: string | null | undefined, year: number | string | null | undefined,
  ratingKey: number | undefined, inline: Ratings | null | undefined, partial: boolean | undefined): CompletedRatings {
  const path = partial && inline !== undefined && title ? ratingsInlinePath(kind, title, year, ratingKey) : '';
  const [late, setLate] = useState<{ path: string; r: Ratings | null } | null>(null);
  useEffect(() => {
    if (!path) return;
    const ac = new AbortController();
    detailFetch(path, { signal: ac.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { ratings?: Ratings | null } | null) => setLate({ path, r: d?.ratings ?? null }))
      // A failed ask settles with what the reply carried; an aborted one (closed, another title) changes nothing.
      .catch(() => { if (!ac.signal.aborted) setLate({ path, r: null }); });
    return () => ac.abort();
  }, [path]);
  const lateR = late && late.path === path ? late.r : undefined;
  return useMemo(() => {
    if (inline === undefined) return { ratings: undefined, settled: false };
    if (!path) return { ratings: inline, settled: true };
    if (lateR === undefined) return { ratings: inline, settled: false };
    return { ratings: mergeRatings(inline, lateR), settled: true };
  }, [inline, path, lateR]);
}
