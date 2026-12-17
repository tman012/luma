/** IMDb (+ Rotten Tomatoes / Metacritic) for TV detail.
 * Never TMDb. `inline`: the ratings the detail reply carried (the server asks every source within its budget). */
import { useMemo } from 'react';
import type { Ratings } from '@/utils/modalParsers';

export interface ImdbRatingsState {
  ratings: Ratings | null; loading: boolean;
  /** The title the last answer was for (`settled` = answered for the current title). */
  doneFor?: string | null;
}

function nonEmpty(r: Ratings | null | undefined): Ratings | null {
  return r && [r.imdb, r.rotten_tomatoes_critic, r.rotten_tomatoes_audience, r.metacritic].some((x) => x?.score != null)
    ? { ...r, tmdb: null } : null;
}

/** `loading`: the inline ratings are being completed (useCompletedRatings). */
export function useImdbRatingsState(title: string | null | undefined, inline?: Ratings | null, loading = false): ImdbRatingsState {
  return useMemo(() => ({ ratings: nonEmpty(inline), loading, doneFor: title || null }), [title, inline, loading]);
}

/** Whether the ratings answer is in for this title (a failure counts). */
export function ratingsDone(s: ImdbRatingsState, title: string | null | undefined): boolean {
  return !!title && !s.loading && s.doneFor === title;
}
