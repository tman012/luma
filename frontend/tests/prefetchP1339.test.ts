import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { _resetModalPrefetch, detailFetch, startWarmLoad, warmDetail, WARM_HEADER } from '@/services/modalPrefetch';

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
  it('a background warm-up never asks for ratings on their own; its details carry the load\'s warm id', async () => {
    startWarmLoad();
    await warmDetail('movie', undefined, 9, { images: false });
    await settle();
    expect(ratingCalls().length).toBe(0);
    expect(calls.find((c) => c.url.includes('/api/movie/9'))?.warm).toBeTruthy();
  });
});

describe('where ratings warm', () => {
  it('each Home load starts a new warm id', () => {
    const r = src('components/home/Rails.tsx');
    expect(r).toMatch(/useEffect\(\(\) => \{ startWarmLoad\(\); \}, \[\]\)/);
  });
  it('Kiosk results and phone credit rows pass the tapped element', () => {
    const k = src('components/search/KioskSearch.tsx');
    expect(k).not.toMatch(/handleResultClick\((item|entry\.item)\)/);
    expect((k.match(/\}, el\)/g) ?? []).length).toBe(3);
  });
});
