import { yieldToMain } from '@/utils/scheduling';
import { act, render, renderHook } from '@testing-library/react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openWhenReady, scheduleWarm, OPEN_CAP_MS, SHEET_MOVING_EVENT, WARM_CONCURRENCY, _resetModalPrefetch } from '@/services/modalPrefetch';
import { peekModalColors, plexBlurUrl, _resetModalColors } from '@/services/modalColors';
import { hasLoad } from '@/loading/imageLoader';
import { useModalColors } from '@/hooks/useModalColors';

const read = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');
const never = () => new Promise<Response>(() => {});

describe('phone popup opens only when composed', () => {
  beforeEach(() => { _resetModalPrefetch(); _resetModalColors(); vi.useFakeTimers(); vi.stubGlobal('fetch', vi.fn(never)); });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it('opens one task hop after the tap (never waits for a timer or the network), pressed from the tap; the press lifts when the sheet moves', async () => {
    const card = document.createElement('button');
    card.appendChild(document.createElement('img'));
    const open = vi.fn();
    void openWhenReady('movie', 21, undefined, card, open);
    // The tap's own task ends here (Phase 2: the press and the warm-up are one task, the sheet's mount the next).
    expect(card.getAttribute('data-pressed')).toBe('true');
    await yieldToMain();
    expect(open).toHaveBeenCalledTimes(1);
    expect(card.getAttribute('data-pressed')).toBe('true');
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    // Held until the sheet's first moving frame (Designer 10:16 PM), not released on open.
    expect(card.getAttribute('data-pressed')).toBe('true');
    window.dispatchEvent(new Event(SHEET_MOVING_EVENT));
    expect(card.hasAttribute('data-pressed')).toBe(false);
  });

  it('a tap while a sheet is up is ignored; a sheet that is closing does not swallow the next tap; the same title is one open', async () => {
    const first = vi.fn();
    void openWhenReady('movie', 1, undefined, null, first);
    void openWhenReady('movie', 1, undefined, null, first);   // a double tap before the sheet mounted
    await yieldToMain();
    expect(first).toHaveBeenCalledTimes(1);
    const sheet = document.createElement('div');
    sheet.setAttribute('data-modal', 'MovieDetailModal');
    document.body.appendChild(sheet);
    const third = vi.fn();
    void openWhenReady('movie', 3, undefined, null, third);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(third).not.toHaveBeenCalled();
    sheet.setAttribute('data-phase', 'exiting');
    void openWhenReady('movie', 3, undefined, null, third);
    await yieldToMain();
    expect(third).toHaveBeenCalledTimes(1);
    sheet.remove();
  });

  it('a tapped Home card\'s own Plex colours are the sheet\'s palette at once, and Plex\'s render of them loads from the tap', async () => {
    const card = document.createElement('button');
    card.appendChild(document.createElement('img'));
    const CARD = { topLeft: '#0a3245', topRight: '#1360a2', bottomRight: '#071932', bottomLeft: '#0d3044' };
    void openWhenReady('tv', 31, undefined, card, () => {}, undefined, undefined, undefined, CARD);
    expect(peekModalColors('tv', 31)).toEqual(CARD);
    expect(hasLoad(plexBlurUrl(CARD))).toBe(true);
    const { result } = renderHook(() => useModalColors('tv', 31, undefined));
    expect(result.current.fetched).toEqual(CARD);
    await act(async () => { await vi.advanceTimersByTimeAsync(OPEN_CAP_MS + 10); });
  });
});

describe('phone card warming', () => {
  beforeEach(() => { _resetModalPrefetch(); });

  it(`runs at most ${WARM_CONCURRENCY} at once and drops cards that scrolled away`, async () => {
    const releases: (() => void)[] = [];
    const runs: string[] = [];
    const job = (k: string) => () => new Promise<void>((res) => { runs.push(k); releases.push(res); });
    const cancels = ['a', 'b', 'c', 'd', 'e', 'f'].map((k) => scheduleWarm(k, job(k)));
    expect(runs).toEqual(['a', 'b', 'c', 'd']);
    cancels[4]!(); // e scrolled away before its turn
    releases[0]!();
    await new Promise((r) => setTimeout(r, 0));
    expect(runs).toEqual(['a', 'b', 'c', 'd', 'f']);
  });
});

describe('phone sheet markup', () => {
  for (const f of ['components/media/MovieDetailModal/CompactLayout.tsx', 'components/media/TvDetailModal/CompactLayout.tsx']) {
    it(`${f}: v325 motion P1: SheetFrame slides an opaque card in, seed shell first, never navy`, () => {
      const s = read(f);
      expect(s).toContain('<SheetFrame');
      expect(s).toContain('composed={composed}');
      expect(s).toContain('<SeedLayer show={shellShown.current} ready={hero.seeded ? seedDone : composed}');
      // No invisible-until-composed sheet; only the title holds for the logo.
      expect(s).not.toContain('cardOpacity');
      expect(s).not.toContain("opacity: titleState === 'hold' ? 0 : 1");
      expect(s).toContain('ready={composed}');
      expect(s).toContain('<SheetCard background={APP_BG} hold={reveal.revealed}>\n        <PlexBlur colors={ultraBlurColors} hold={!reveal.revealed} />');
      expect(s).not.toContain('#15102a');
    });
  }
});

describe('blur crossfade', () => {
  it('keeps the old render under the new one while it fades in, then drops it', async () => {
    const { PlexBlur } = await import('@/components/media/PlexBlur');
    const a = { topLeft: '#010203', topRight: '#010203', bottomLeft: '#010203', bottomRight: '#010203' };
    const b = { topLeft: '#090807', topRight: '#090807', bottomLeft: '#090807', bottomRight: '#090807' };
    const { container, rerender } = render(<div data-sheet-card=""><PlexBlur colors={a} /></div>);
    expect(container.querySelectorAll('canvas').length).toBe(1);
    rerender(<div data-sheet-card=""><PlexBlur colors={b} /></div>);
    expect(container.querySelectorAll('canvas').length).toBe(2);
  });
});

describe('designer NO fixes on 15a4f789', () => {
  const read = (p: string) => require('node:fs').readFileSync(p, 'utf8') as string;
  it('the seed draws only hero + title (no placeholder bars) and fades out over the details', () => {
    const s = read('src/components/layout/SheetFrame.tsx');
    const seed = s.slice(s.indexOf('export function SeedShell'), s.indexOf('export type SeedState'));
    expect(seed).not.toContain('--m-placeholder');
    expect(s).toContain('export function SeedLayer');
  });
});
