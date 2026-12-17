/** Dec 17, 2026: a detail reply carries only the ratings its sources had answered (the server no longer waits up to
 *  0.6 s for a scrape); the sheet asks /api/ratings/inline for the rest and its row settles once. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { useCompletedRatings, mergeRatings, ratingsInlinePath } from '@/hooks/useCompletedRatings';
import { _resetModalPrefetch } from '@/services/modalPrefetch';
import type { Ratings } from '@/utils/modalParsers';

const IMDB: Ratings = { imdb: { score: 7.9 }, rotten_tomatoes_critic: null, rotten_tomatoes_audience: null, metacritic: null, tmdb: null };
const FULL: Ratings = { imdb: { score: 7.9 }, rotten_tomatoes_critic: { score: 94, fresh: true }, rotten_tomatoes_audience: { score: 82 }, metacritic: null, tmdb: null };
const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => { _resetModalPrefetch(); });
afterEach(() => { vi.unstubAllGlobals(); });

describe('useCompletedRatings', () => {
  it('a complete reply settles at once and asks nothing', () => {
    const f = vi.fn(); vi.stubGlobal('fetch', f);
    const { result } = renderHook(() => useCompletedRatings('movie', 'Arrival', 2016, 5, IMDB, false));
    expect(result.current).toEqual({ ratings: IMDB, settled: true });
    expect(f).not.toHaveBeenCalled();
  });
  it('a partial reply shows what it has, asks for the rest once, then settles with both', async () => {
    const f = vi.fn(async () => json({ ratings: { ...FULL, imdb: null } })); vi.stubGlobal('fetch', f);
    const { result, rerender } = renderHook(() => useCompletedRatings('movie', 'Arrival', 2016, 5, IMDB, true));
    expect(result.current).toEqual({ ratings: IMDB, settled: false });
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.ratings).toEqual(FULL);
    const first = result.current; rerender();
    expect(result.current).toBe(first);                                   // stable: no effect loops downstream
    expect(f).toHaveBeenCalledTimes(1);
    expect(String((f.mock.calls[0] as unknown[])[0])).toContain(ratingsInlinePath('movie', 'Arrival', 2016, 5));
  });
  it('a failed ask settles with what the reply carried', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline'); }));
    const { result } = renderHook(() => useCompletedRatings('tv', 'Severance', 2022, undefined, IMDB, true));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.ratings).toEqual(IMDB);
  });
  it('no inline ratings: undefined, so the caller asks the ratings endpoints itself', () => {
    const { result } = renderHook(() => useCompletedRatings('movie', 'Arrival', 2016, 5, undefined, undefined));
    expect(result.current).toEqual({ ratings: undefined, settled: false });
  });
  it('merge keeps an inline score the later answer lacks, and never TMDb', () => {
    expect(mergeRatings(IMDB, { ...FULL, imdb: null, tmdb: { score: 8 } } as Ratings)).toEqual(FULL);
    expect(mergeRatings(null, FULL)).toEqual(FULL);
  });
});
