import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';

const calls: string[] = [];
let responses: Record<string, { delay: number; body: unknown }> = {};
vi.mock('@/apiClient', () => ({
  apiFetch: (url: string) => {
    calls.push(url);
    const r = responses[url];
    return new Promise((res, rej) => {
      if (!r) return rej(new Error('offline'));
      setTimeout(() => res({ ok: true, json: () => Promise.resolve(r.body) }), r.delay);
    });
  },
}));

import { modalColors, plexBlurUrl, prefetchModalColors, primeModalColors, _resetModalColors } from '@/services/modalColors';
import { useModalColors } from '@/hooks/useModalColors';

const TMDB = { topLeft: '#111111', topRight: '#222222' };
const PLEX = { topLeft: '#aaaaaa', topRight: '#bbbbbb' };
const CARD = { topLeft: '#0a3245', topRight: '#1360a2', bottomRight: '#071932', bottomLeft: '#0d3044' };
const flush = async (ms: number) => { await act(async () => { vi.advanceTimersByTime(ms); for (let i = 0; i < 6; i++) await Promise.resolve(); }); };

describe('detail popup color blur (Plex\'s colours, Dec 15)', () => {
  beforeEach(() => { vi.useFakeTimers(); calls.length = 0; responses = {}; _resetModalColors(); });
  afterEach(() => { vi.useRealTimers(); });

  it('a card hover warms the cache, so opening reuses it (one request)', async () => {
    responses = { '/api/tmdb/colors/5': { delay: 100, body: TMDB }, '/api/plex/ultrablur/9': { delay: 10, body: PLEX } };
    prefetchModalColors('movie', 9, 5);
    await flush(200);
    const { result } = renderHook(() => useModalColors('movie', 9, 5));
    expect(result.current).toEqual({ fetched: PLEX });
    expect(calls).toEqual(['/api/plex/ultrablur/9']);
  });

  it('a library title uses Plex\'s own colours, never the TMDb backdrop\'s, however slow Plex is', async () => {
    responses = { '/api/tmdb/colors/5': { delay: 5, body: TMDB }, '/api/plex/ultrablur/9': { delay: 900, body: PLEX } };
    let got: unknown = 'pending';
    void modalColors('movie', 9, 5).then(c => { got = c; });
    await flush(500);
    expect(got).toBe('pending');
    await flush(500);
    expect(got).toEqual(PLEX);
    expect(calls).toEqual(['/api/plex/ultrablur/9']);
  });

  it('a title outside the library uses /api/tmdb/colors (Plex\'s colours for its TMDb backdrop)', async () => {
    responses = { '/api/tmdb/colors/7?type=tv': { delay: 5, body: TMDB } };
    let got: unknown = 'pending';
    void modalColors('tv', undefined, 7).then(c => { got = c; });
    await flush(10);
    expect(got).toEqual(TMDB);
    expect(calls).toEqual(['/api/tmdb/colors/7?type=tv']);
  });

  it('the palette never holds the popup back; one that lands late is shown (the blur fades in)', async () => {
    responses = { '/api/tmdb/colors/7?type=tv': { delay: 1500, body: TMDB } };
    const { result } = renderHook(() => useModalColors('tv', undefined, 7));
    expect(result.current).toEqual({ fetched: null });
    await flush(1510);
    expect(result.current.fetched).toEqual(TMDB);
  });

  it('a Home card\'s own Plex colours are the popup\'s palette from its first render, with no request', async () => {
    primeModalColors('movie', 9, 5, CARD);
    const { result } = renderHook(() => useModalColors('movie', 9, 5));
    expect(result.current.fetched).toEqual(CARD);
    await flush(50);
    expect(calls).toEqual([]);
  });

  it('Plex\'s render is asked for with all four corners, or not at all', () => {
    expect(plexBlurUrl(CARD)).toBe('/api/plex/ultrablur/image?topLeft=0a3245&topRight=1360a2&bottomRight=071932&bottomLeft=0d3044');
    expect(plexBlurUrl({ topLeft: '#0a3245', topRight: '#1360a2' })).toBeNull();
    expect(plexBlurUrl(null)).toBeNull();
  });
  it('a failed palette is not cached, so the next opening retries', async () => {
    let got: unknown = 'pending';
    void modalColors('movie', undefined, 3).then(c => { got = c; });
    await flush(10);
    expect(got).toBeNull();
    responses = { '/api/tmdb/colors/3': { delay: 5, body: TMDB } };
    void modalColors('movie', undefined, 3).then(c => { got = c; });
    await flush(20);
    expect(got).toEqual(TMDB);
  });
});
