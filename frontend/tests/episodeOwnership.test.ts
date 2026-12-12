/** Plex not answering is "unknown": no episode or season is shown as missing. */
import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { computeSeasonOwnership, episodeDot, seasonDot } from '@/components/media/TvDetailModal/episodeOwnership';
import { useTvDetail } from '@/hooks/useTvDetail';
import { _resetModalPrefetch } from '@/services/modalPrefetch';

const GREEN = '#4ade80', AMBER = '#fbbf24', RED = '#ef4444', GREY = '#9ca3af';
const season = (n: number, eps: number[], count = eps.length) =>
  ({ season_number: n, episode_count: count, episodes: eps.map((episode_number) => ({ episode_number })) });
const own = { s1e1: { owned: true }, s1e2: { owned: true }, s2e1: { owned: true } } as never;

describe('season and episode dots', () => {
  it('full, partial and none', () => {
    const r = computeSeasonOwnership([season(1, [1, 2]), season(2, [1, 2]), season(3, [1])], own);
    expect(r).toEqual({ 1: { owned: 2, total: 2 }, 2: { owned: 1, total: 2 }, 3: { owned: 0, total: 1 } });
    expect([1, 2, 3].map((n) => seasonDot(r[n]))).toEqual([GREEN, AMBER, RED]);
    expect(episodeDot(own, 1, 1)).toBe(GREEN);
    expect(episodeDot(own, 1, 9)).toBe(RED);
  });
  it('a light season (no episode rows yet) counts against the TMDb total', () => {
    expect(computeSeasonOwnership([season(1, [], 4)], own)).toEqual({ 1: { owned: 2, total: 4 } });
  });
  it('unknown: grey, and no counts to show', () => {
    const r = computeSeasonOwnership([season(1, [1, 2])], null);
    expect(r).toEqual({});
    expect(seasonDot(r[1])).toBe(GREY);
    expect(episodeDot(null, 1, 1)).toBe(GREY);
  });
});

describe('the show popup when Plex does not answer', () => {
  let tvdb = 81000;
  let ownership: () => Response;
  const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });
  beforeEach(() => {
    _resetModalPrefetch();
    tvdb += 1;                                   // the client caches good answers per show
    vi.stubGlobal('fetch', vi.fn(async (u: string) => {
      const url = String(u);
      if (url.includes('/api/tv/ownership/')) return ownership();
      if (/\/api\/tv\/\d+/.test(url)) return json({ id: 5, name: 'Show', first_air_date: '2020-01-01', external_ids: { tvdb_id: tvdb }, tvdb_id: tvdb });
      if (url.includes('/api/tv/seasons')) return json({ success: true, tvdb_id: tvdb, seasons: [] });
      return json({});
    }));
  });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('a failed lookup leaves ownership unknown', async () => {
    ownership = () => json({ success: false, error: "Plex isn't answering" }, 502);
    const { result } = renderHook(() => useTvDetail(undefined, tvdb));
    await waitFor(() => expect(result.current.ownership).toBeNull());
    expect(result.current.showOwned).toBe(false);
  });
  it('an answer of "none" is still none, and a good answer is used as is', async () => {
    ownership = () => json({ success: true, tvdb_id: tvdb, episodes: {}, total_owned: 0, is_owned: false });
    const none = renderHook(() => useTvDetail(undefined, tvdb));
    await waitFor(() => expect(none.result.current.tvdbId).toBe(tvdb));
    await new Promise((r) => setTimeout(r, 20));
    expect(none.result.current.ownership).toEqual({});
    none.unmount();
    tvdb += 1;
    ownership = () => json({ success: true, tvdb_id: tvdb, episodes: { s1e1: { owned: true } }, total_owned: 1, is_owned: true });
    const some = renderHook(() => useTvDetail(undefined, tvdb));
    await waitFor(() => expect(some.result.current.ownership).toEqual({ s1e1: { owned: true } }));
    expect(some.result.current.showOwned).toBe(true);
  });
});
