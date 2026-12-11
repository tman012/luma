import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { _resetModalPrefetch, detailFetch, startWarmLoad, titleRatingsPath, warmDetail, RATINGS_WARMS_PER_LOAD, WARM_HEADER } from '@/services/modalPrefetch';

const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });
const src = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');
type Call = { url: string; warm: string | null };
let calls: Call[] = [];
const settle = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  _resetModalPrefetch(); calls = [];
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
    const h = new Headers(init?.headers);
    calls.push({ url: String(u), warm: h.get(WARM_HEADER) });
    const m = /\/api\/movie\/(\d+)/.exec(String(u));
    if (m) return json({ title: `Movie ${m[1]}`, release_date: '2020-01-01' });
    if (String(u).includes('/api/plex/movie/')) return json({ title: 'Plex Name', year: 2019, tmdb_id: 77 });
    return json({});
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });
const ratingCalls = () => calls.filter((c) => c.url.includes('/api/ratings/'));

describe('ratings warm-ups per Home load', () => {
  it('without `ratings` a background warm-up fetches no ratings', async () => {
    await warmDetail('movie', undefined, 9, { images: false });
    await settle();
    expect(ratingCalls().length).toBe(0);
  });
});

describe('where ratings warm', () => {
  it('Home: first rail and on-screen cards only; each Home load starts a new count', () => {
    const r = src('components/home/Rails.tsx');
    expect(r).toMatch(/warmCard\(card, warmsRatings\(el\)\)/);
    expect(r).toMatch(/useEffect\(\(\) => \{ startWarmLoad\(\); \}, \[\]\)/);
  });
  it('Kiosk results and phone credit rows pass the tapped element', () => {
    const k = src('components/search/KioskSearch.tsx');
    expect(k).not.toMatch(/handleResultClick\((item|entry\.item)\)/);
    expect((k.match(/\}, el\)/g) ?? []).length).toBe(3);
  });
});

describe('search ratings warm-ups', () => {
  it('the search warm-up asks for ratings only through the capped, flagged path', () => {
    const s = src('services/searchApi.ts');
    expect(s).toMatch(/startSearchWarms\(\);/);
    expect(s).toMatch(/warmResult\(item, \{ images: full, ratings: full, search: true \}\)/);
  });
});
