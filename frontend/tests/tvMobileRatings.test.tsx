/** Mobile TV ratings: the phone sheet (TvDetailModal/CompactLayout) fetches through the
 * shared useImdbRatings hook and shows <RatingsBar size="sm"/> in the movie sheet's reserved slot. */
import { renderHook, waitFor } from '@testing-library/react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useImdbRatingsState } from '@/hooks/useImdbRatings';

const read = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');

describe('shared TV ratings hook', () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it('no scores or an error is no ratings', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ imdb: null }), { status: 200 })));
    const { result } = renderHook(() => useImdbRatingsState('Nothing', null));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.ratings).toBeNull();
  });
});

describe('the TV sheet renders the bar', () => {
  it('RatingsBar in the reserved slot, after the meta line and before the actions (as the movie sheet)', () => {
    const s = read('components/media/TvDetailModal/CompactLayout.tsx');
    expect(s).toContain("useCompletedRatings('tv', show?.title, show?.year, show?.ratingKey, show?.ratings, show?.ratingsPartial)");
    expect(s).toContain("useImdbRatingsState(show?.title, tvRatings.ratings, tvRatings.ratings !== undefined && !tvRatings.settled)");
    const slot = s.indexOf('<RatingsSettle settle={ratingsSettle} reserve={reserveRatings || (detailsIn && (ratingsLoading || hasRatings)) ? RATINGS_SLOT_SM : 0} />');
    expect(slot).toBeGreaterThan(0);
    expect(s).toContain('useRatingsSettle(ratingsState.ratings');
    expect(s.lastIndexOf('metaItems.map', slot)).toBeGreaterThan(0);
    expect(s.indexOf('data-owned-watch=""', slot)).toBeGreaterThan(slot);
    expect(s).toContain('if (detailsIn && (ratingsLoading || hasRatings)) setReserveRatings(true);');
  });
});
