/** v158b: what a manual search answers, and the Edit and profile modal surface. */
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { describe, expect, it } from 'vitest';
import { searchOutcome } from '@/components/library/tvCalendarApi';
import { MODAL_SURFACE } from '@/components/library/TvEdit';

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
