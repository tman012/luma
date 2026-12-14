import { afterEach, describe, expect, it, vi } from 'vitest';

import { removeFromWatchlist } from '@/services/watchlistApi';

afterEach(() => vi.unstubAllGlobals());

function stub() {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify({ success: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}

describe('v202 the native movie watchlist', () => {
  it('removes through the native watchlist, never Radarr', async () => {
    const calls = stub();
    expect((await removeFromWatchlist(438631)).ok).toBe(true);
    expect(calls.map(c => c.url).join(' ')).not.toMatch(/radarr|\/api\/watchlist\//);
    expect(calls[0]!.url).toContain('/api/movies/watchlist/438631');
    expect(calls[0]!.init?.method).toBe('DELETE');
  });
});
