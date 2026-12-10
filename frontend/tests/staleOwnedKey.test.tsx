import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useMovieDetail } from '@/hooks/useMovieDetail';
import { useTvDetail } from '@/hooks/useTvDetail';
import { performSearch } from '@/services/searchApi';
import { _resetModalPrefetch } from '@/services/modalPrefetch';
import { _resetModalColors } from '@/services/modalColors';

const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });
const called = (f: ReturnType<typeof vi.fn>, part: string) => f.mock.calls.some((c) => String(c[0]).includes(part));

// A search row whose Plex item is gone (the file was removed after the search index was built) must still open.
describe('owned search result whose Plex key no longer exists', () => {
  beforeEach(() => { _resetModalPrefetch(); _resetModalColors(); });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('movie: opens from TMDb when Plex answers 404', async () => {
    const f = vi.fn(async (u: string) => {
      const url = String(u);
      if (url.includes('/api/plex/movie/94935')) return json({ error: 'Movie not found' }, 404);
      if (url.includes('/api/movie/555')) return json({ id: 555, title: 'Clayface', release_date: '2026-09-11', overview: 'x', genres: [], videos: { results: [] } });
      return json({});
    });
    vi.stubGlobal('fetch', f);
    const { result } = renderHook(() => useMovieDetail(94935, 555));
    await waitFor(() => expect(result.current.detail?.title).toBe('Clayface'));
    expect(result.current.error).toBe(false);
    expect(result.current.detail?.isOwned).toBeFalsy();
    expect(called(f, '/api/movie/555')).toBe(true);
  });

  it('movie: a Plex failure other than 404 is still an error', async () => {
    vi.stubGlobal('fetch', vi.fn(async (u: string) => (String(u).includes('/api/plex/movie/') ? json({}, 500) : json({}))));
    const { result } = renderHook(() => useMovieDetail(94935, 555));
    await waitFor(() => expect(result.current.error).toBe(true));
  });

  it('show: opens from TMDb when Plex answers 404', async () => {
    const f = vi.fn(async (u: string) => {
      const url = String(u);
      if (url.includes('/api/plex/tv/777')) return json({ error: 'Show not found' }, 404);
      if (url.includes('/api/tv/888')) return json({ id: 888, name: 'Gone Show', first_air_date: '2024-01-01', overview: 'x', genres: [], seasons: [], videos: { results: [] } });
      return json({});
    });
    vi.stubGlobal('fetch', f);
    const { result } = renderHook(() => useTvDetail(777, 888));
    await waitFor(() => expect(result.current.show?.title).toBe('Gone Show'));
    expect(result.current.error).toBe(false);
  });
});

describe('search keeps the TMDb id for an owned row', () => {
  afterEach(() => { vi.unstubAllGlobals(); });
  it('gives an owned row without tmdb_id its TMDb twin\'s id', async () => {
    vi.stubGlobal('fetch', vi.fn(async (u: string) => {
      const url = String(u);
      if (url.includes('/api/library/search')) return json({ movies: [{ title: 'Clayface', year: 2026, rating_key: 94935 }], tv_shows: [], people: [] });
      if (url.startsWith('/search') || url.includes('/search?')) return json({ movies: [{ id: 555, title: 'Clayface', release_date: '2026-09-11', popularity: 50, vote_count: 10 }], tv_shows: [], people: [] });
      return json({});
    }));
    const res = await performSearch('clayface');
    expect(res.owned).toHaveLength(1);
    expect(res.owned[0].tmdb_id).toBe(555);
    expect(res.unowned).toHaveLength(0);
  });
});
