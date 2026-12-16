import { describe, it, expect } from 'vitest';
import { renderHook } from '@testing-library/react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { useOneReveal } from '@/hooks/useOneReveal';

const src = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');
type P = { k: string; d: boolean; h: boolean; r: boolean; dl: boolean; t: boolean };
const mount = (p: P) => renderHook(({ k, d, h, r, dl, t }: P) => useOneReveal(k, d, h, r, dl, t), { initialProps: p });

describe('v341: one reveal for the whole sheet', () => {
  it('opens on the same render once the details and the latched hero are in; a deadline does not release a held hero', () => {
    const h = mount({ k: 'a', d: true, h: false, r: true, dl: true, t: false });
    expect(h.result.current.revealed).toBe(false);          // details in, hero not latched, deadline already passed
    h.rerender({ k: 'a', d: true, h: true, r: false, dl: false, t: false });
    expect(h.result.current.revealed).toBe(true);           // hero latched: ratings are not required
    h.rerender({ k: 'a', d: true, h: true, r: true, dl: true, t: false });
    expect(h.result.current.revealed).toBe(true);           // latched for the open
    h.rerender({ k: 'b', d: false, h: false, r: false, dl: false, t: false });
    expect(h.result.current.revealed).toBe(false);          // a new open starts over
  });

  it('the trailer button is decided at the reveal: a late trailer is left out, so the action row x positions never change', () => {
    const h = mount({ k: 'a', d: true, h: true, r: true, dl: false, t: false });
    expect(h.result.current).toMatchObject({ revealed: true, trailer: false });
    h.rerender({ k: 'a', d: true, h: true, r: true, dl: false, t: true });
    expect(h.result.current.trailer).toBe(false);
    const g = mount({ k: 'a', d: true, h: false, r: true, dl: false, t: true });
    g.rerender({ k: 'a', d: true, h: true, r: true, dl: false, t: true });
    expect(g.result.current).toMatchObject({ revealed: true, trailer: true });
    const m = src('components/media/MovieDetailModal/CompactLayout.tsx');
    expect(m).toMatch(/\(trailerKey && reveal\.trailer \? 1 : 0\)/);
    expect(m).toMatch(/\{trailerKey && reveal\.trailer && \(/);
  });

  it('every header and body element sits behind the one gate and shares the one fade', () => {
    for (const k of ['MovieDetailModal', 'TvDetailModal']) {
      const c = src(`components/media/${k}/CompactLayout.tsx`);
      expect(c).toMatch(/useOneReveal\(props\.openKey, !loading && !error && !!(liveDetail|liveShow), sheetHero\.state !== 'hold'( && artInFrame)?, ratingsSettle\.shown,\s*sheetHero\.deadline/);
      // title/logo
      // Dec 16: it only switches; the title box owns the one fade (the sheet's hold)
      expect(c).toMatch(/opacity: sheetHero\.state === 'hold' \|\| !reveal\.revealed \? 0 : 1 \}\}>/);
      // backdrop
      expect(c).not.toMatch(/hold=\{heroHold\} instant\n/);
      expect(c).toMatch(/hold=\{!reveal\.revealed\} instant/);
      // meta, ratings, buttons, overview: the details container
      expect(c).toMatch(/data-reveal-gate=\{reveal\.revealed \? 'shown' : 'hold'\}/);
      expect(c).not.toMatch(/data-details-fade=/);
    }
    const css = src('index.css');
    // Dec 16: the details fade a step after the title, on the popups' gentler reveal (SHEET_REVEAL)
    expect(css).toMatch(/\[data-reveal-gate\] > :not\(\[data-hero-keep\]\)\{transition:opacity var\(--m-dur-sheet-reveal\) var\(--m-ease-sheet-reveal\),transform var\(--m-dur-sheet-reveal\) var\(--m-ease-sheet-reveal\)\}/);
    expect(css).toMatch(/\[data-reveal-gate="hold"\] > :not\(\[data-hero-keep\]\)\{opacity:0;transform:translate3d\(0,var\(--m-sheet-reveal-rise\),0\)\}/);
    expect(src('hooks/useSheetBackdrop.ts')).not.toMatch(/HERO_FADE/);
  });
});
