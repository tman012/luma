import { cleanup, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { _resetModalPrefetch, openWhenReady } from '@/services/modalPrefetch';

const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });
const LIB = { movies: [{ rating_key: 1, title: 'Dune', year: 2021, tmdb_id: 438631 }], tv_shows: [], people: [] };
const sheet = () => { const m = document.createElement('div'); m.setAttribute('data-modal', 'MovieDetailModal'); m.setAttribute('data-test-sheet', ''); document.body.appendChild(m); };

beforeEach(() => {
  _resetModalPrefetch();
  vi.stubGlobal('fetch', vi.fn(async (u: string) => json(String(u).includes('/api/library/search') ? LIB : { movies: [], tv_shows: [], people: [] })));
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as never;
});
afterEach(() => { document.querySelectorAll('[data-test-sheet]').forEach(n => n.remove()); cleanup(); vi.unstubAllGlobals(); });

describe('v325 one open per tap', () => {
  it('openWhenReady: a second tap while the sheet is up is ignored; once it closes a new tap opens', async () => {
    const open = vi.fn(); const closed = vi.fn();
    await openWhenReady('movie', undefined, 1, null, () => { open(); sheet(); }, closed);
    await openWhenReady('movie', undefined, 1, null, open, closed);
    expect(open).toHaveBeenCalledTimes(1);
    await new Promise((r) => setTimeout(r, 20));
    expect(closed).not.toHaveBeenCalled();
    document.querySelectorAll('[data-test-sheet]').forEach(n => n.remove());
    await waitFor(() => expect(closed).toHaveBeenCalledTimes(1));
    await openWhenReady('movie', undefined, 1, null, open);
    expect(open).toHaveBeenCalledTimes(2);
  });
});
