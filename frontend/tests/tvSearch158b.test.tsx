/** v158b: manual episode/season search chips, Designer must-fixes (opaque overlays, glass cards and
 * chips, active bookmark #3b82f6, calendar bookmark hidden under 1000px, modal surface, the blue
 * desktop Add to watchlist with a +). */
import { cleanup } from '@testing-library/react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { resetGrabsAllowed, searchOutcome } from '@/components/library/tvCalendarApi';
import { MODAL_SURFACE } from '@/components/library/TvEdit';

const res = (body: unknown, status = 200) => ({ ok: status < 300, status, json: async () => body }) as Response;
const calls: { url: string; method: string; body: unknown }[] = [];
let handler: (url: string, method: string, body: unknown) => Response | null;
let grabs = true;
beforeEach(() => {
  calls.length = 0;
  grabs = true;
  resetGrabsAllowed();
  handler = () => null;
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
    const url = String(u); const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    if (url === '/api/settings/tv/search/status') return res({ grabs_allowed: grabs });
    return handler(url, method, body) ?? res({ error: 'Not found' }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const RESULT = { ok: true, wanted: 1, searched: 1, results: 3, grabs_allowed: false, error: null,
  picks: [{ title: 'Severance.S02E03.1080p.WEB-DL-B', quality: '1080p-web', episodes: [23], grabbed: false, error: 'Grabs are off' }] };
const src = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');

describe('manual search', () => {
  it('outcome lines are sentence case', () => {
    expect(searchOutcome({ ok: true, data: { ...RESULT, wanted: 0, picks: [] } })).toBe('Nothing missing');
    expect(searchOutcome({ ok: true, data: { ...RESULT, picks: [] } })).toBe('No releases found');
    expect(searchOutcome({ ok: true, data: { ...RESULT, error: 'No TV trackers are on', picks: [] } })).toBe('No TV trackers are on');
    expect(searchOutcome({ ok: false, status: 401, error: 'Sign in' })).toBe('Sign in');
  });
});

describe('Designer must-fix', () => {
  it('Edit and profile modals: rgba(21,16,42,.92) with a 40px blur', () => {
    expect(MODAL_SURFACE).toBe('rgba(21,16,42,0.92)');
    const s = src('components/library/TvEdit.tsx');
    expect(s).toContain("background: MODAL_SURFACE, border: '1px solid rgba(255,255,255,0.08)',\n          backdropFilter: 'blur(40px)'");
  });
});
