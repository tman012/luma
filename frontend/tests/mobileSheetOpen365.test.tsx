/** v365: the phone movie/TV sheet opens by sliding at once, its blur is the sheet's own backdrop (inside the sliding
 *  card), draws on one palette, and costs no filter raster on the slide's frames. Close, drag-to-dismiss and the
 *  edge-swipe back keep their bytes. Dec 15, 2026: the palette is Plex's (the tapped card's own colours when it
 *  carries them, never the poster's pixels) and the blur is Plex's own render of it (PlexBlur). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, renderHook, act } from '@testing-library/react';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

vi.mock('@/apiClient', () => ({
  apiFetch: () => new Promise((res) => setTimeout(() => res({ ok: true, json: () => Promise.resolve({ topLeft: '#112233', topRight: '#223344' }) }), 50)),
}));
const decoded = new Set<string>();
vi.mock('@/loading/imageLoader', () => ({
  decodedImage: (u: string) => (decoded.has(u) ? Object.assign(new Image(), { width: 48, height: 104 }) : null),
  loadImage: (u: string) => new Promise<void>((res) => setTimeout(() => { decoded.add(u); res(); }, 30)),
}));

import { SHEET_REVEAL } from '@/theme/motion';
import { GRAIN_STD, PlexBlur, grainNoise, _resetPlexBlur } from '@/components/media/PlexBlur';
import { modalColors, peekModalColors, plexBlurUrl, primeModalColors, _resetModalColors } from '@/services/modalColors';
import { useModalColors } from '@/hooks/useModalColors';

const SRC = path.resolve(__dirname, '../src');
const read = (f: string) => fs.readFileSync(path.join(SRC, f), 'utf8');

const FINAL = { topLeft: '#3d7a1f', topRight: '#8cc22b', bottomRight: '#1f5a7a', bottomLeft: '#6b1f7a' };
const CARD = { topLeft: '#0a3245', topRight: '#1360a2', bottomRight: '#071932', bottomLeft: '#0d3044' };

// jsdom has no 2D canvas: a stand-in that records what was painted.
const drawImage = vi.fn();
const ops: string[] = [];
beforeEach(() => {
  drawImage.mockClear(); ops.length = 0;
  HTMLCanvasElement.prototype.getContext = vi.fn(function () {
    const ctx = { drawImage, putImageData: vi.fn(), createPattern: vi.fn(() => ({})), imageSmoothingEnabled: true, imageSmoothingQuality: 'low',
      globalCompositeOperation: 'source-over', fillStyle: null as unknown,
      fillRect: vi.fn(() => { ops.push(ctx.globalCompositeOperation); }),
      createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }) };
    return ctx;
  }) as unknown as typeof HTMLCanvasElement.prototype.getContext;
});

describe('v365: the phone sheet draws one palette', () => {
  // Fades are Web Animations since Dec 17 (sheetReveal.ts): recorded here.
  const fades: { el: Element; keyframes: Keyframe[]; opts: KeyframeAnimationOptions }[] = [];
  beforeEach(() => {
    vi.useFakeTimers(); _resetModalColors(); _resetPlexBlur(); decoded.clear(); fades.length = 0;
    (HTMLElement.prototype as unknown as { animate: unknown }).animate = function (this: Element, keyframes: Keyframe[], opts: KeyframeAnimationOptions) {
      fades.push({ el: this, keyframes, opts });
      return { finished: Promise.resolve(), cancel() {} } as unknown as Animation;
    };
  });
  afterEach(() => { vi.useRealTimers(); delete (HTMLElement.prototype as unknown as { animate?: unknown }).animate; });

  it('the phone sheet gets Plex\'s palette: the tapped card\'s colours at once, else the fetched one', async () => {
    primeModalColors('movie', 9, 5, CARD);
    expect(renderHook(() => useModalColors('movie', 9, 5)).result.current.fetched).toEqual(CARD);
    const other = renderHook(() => useModalColors('movie', 10, 6));
    expect(other.result.current.fetched).toBeNull();
    await act(async () => { vi.advanceTimersByTime(100); for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(other.result.current.fetched).toEqual({ topLeft: '#112233', topRight: '#223344' });
  });

  it('a palette that answered during the warm-up is there at the first render', async () => {
    const p = modalColors('movie', 9, 5);
    await act(async () => { vi.advanceTimersByTime(100); await p; });
    expect(peekModalColors('movie', 9, 5)).toEqual({ topLeft: '#112233', topRight: '#223344' });
    const { result } = renderHook(() => useModalColors('movie', 9, 5));
    expect(result.current.fetched).toEqual({ topLeft: '#112233', topRight: '#223344' });
  });

  it('Dec 16: a blur that lands late while the sheet holds its reveal waits, then fades in with the content', async () => {
    const late = render(<div data-sheet-card=""><PlexBlur colors={CARD} hold /></div>);
    const el = late.container.querySelector<HTMLCanvasElement>('canvas')!;
    expect(el.hasAttribute('data-blur-late')).toBe(true);
    await act(async () => { vi.advanceTimersByTime(40); for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(el.dataset.plexBlur).toBe('shown');
    expect(el.style.opacity).toBe('0');                       // painted, but held for the one reveal
    late.rerender(<div data-sheet-card=""><PlexBlur colors={CARD} hold={false} /></div>);
    expect(el.style.opacity).toBe('1');
    expect(el.style.transition).toBe('');                     // no CSS transition (WebKit replayed them under the slide)
    // Outside a held sheet it fades itself in once; inside one, the reveal's art group brings it in (sheetRevealIntoBlur).
    expect(fades.filter((f) => f.el === el).map((f) => [f.keyframes, f.opts.duration])).toEqual([[[{ opacity: 0 }, { opacity: 1 }], SHEET_REVEAL.ms]]);
    // A blur already decoded at the tap is the sheet's own background: hold never hides it.
    decoded.add(plexBlurUrl(FINAL)!);
    const early = render(<div data-sheet-card=""><PlexBlur colors={FINAL} hold /></div>);
    const now = early.container.querySelector<HTMLCanvasElement>('canvas')!;
    expect(now.style.opacity).toBe('1');
    expect(now.hasAttribute('data-blur-late')).toBe(false);
  });

  it('a render decoded at the first frame shows at once; one that lands later fades in once', async () => {
    decoded.add(plexBlurUrl(FINAL)!);
    const early = render(<div data-sheet-card=""><PlexBlur colors={FINAL} /></div>);
    const now = early.container.querySelector<HTMLCanvasElement>('canvas')!;
    expect(now.dataset.plexBlur).toBe('shown');
    expect(now.style.opacity).toBe('1');
    expect(fades.filter((f) => f.el === now)).toEqual([]);   // shown at once, no fade
    expect(drawImage).toHaveBeenCalledTimes(1);

    const late = render(<div data-sheet-card=""><PlexBlur colors={CARD} /></div>);
    const el = late.container.querySelector<HTMLCanvasElement>('canvas')!;
    expect(el.dataset.plexBlur).toBe('loading');
    expect(el.style.opacity).toBe('0');
    await act(async () => { vi.advanceTimersByTime(40); for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(el.dataset.plexBlur).toBe('shown');
    expect(el.style.opacity).toBe('1');
    expect(fades.filter((f) => f.el === el)).toHaveLength(1);   // one fade

    expect(render(<PlexBlur colors={null} />).container.innerHTML).toBe('');

    // Colours arriving after PlexBlur mounted with null still fade in smoothly even if the 4 KB render already decoded.
    decoded.add(plexBlurUrl(FINAL)!);
    const lateColors = render(<div data-sheet-card=""><PlexBlur colors={null} /></div>);
    lateColors.rerender(<div data-sheet-card=""><PlexBlur colors={FINAL} /></div>);
    const lateEl = lateColors.container.querySelector<HTMLCanvasElement>('canvas')!;
    expect(lateEl.hasAttribute('data-blur-late')).toBe(true);
    expect(fades.filter((f) => f.el === lateEl)).toHaveLength(1);
  });

  it('both phone sheets open on APP_BG with Plex\'s blur in the card from the first render, not after the reveal', () => {
    for (const f of ['components/media/MovieDetailModal/CompactLayout.tsx', 'components/media/TvDetailModal/CompactLayout.tsx']) {
      const s = read(f);
      expect(s, f).toContain('<SheetCard background={APP_BG} hold={reveal.revealed}>\n        <PlexBlur colors={ultraBlurColors} hold={!reveal.revealed} />');
      expect(s, f).toContain('const ultraBlurColors = hero.colors;');
      expect(s, f).not.toContain('reveal.revealed ? hero.colors');
      expect(s, f).toMatch(/useSeededHero\(composed, (paletteColors|detailColors)\)/);
    }
  });
});

describe('v365: the phone blur costs no filter raster', () => {
  it('the phone blur is one canvas painted once, with no blur filter and no mask', () => {
    decoded.add(plexBlurUrl(FINAL)!);
    const { container } = render(<div data-sheet-card=""><PlexBlur colors={FINAL} /></div>);
    const el = container.querySelector<HTMLElement>('[data-plex-blur]')!;
    expect(el.tagName).toBe('CANVAS');
    expect(el.outerHTML).not.toMatch(/blur\(|mask/);
    expect(read('components/media/PlexBlur.tsx')).not.toMatch(/filter:|blur\(/);
    expect(drawImage).toHaveBeenCalledTimes(1);
  });

  it('the grain is Plex\'s: 0.74 levels per channel, no shift in colour, added on the GPU once its tiles exist', () => {
    const g = grainNoise(300_000);
    let sum = 0, sq = 0;
    for (const v of g) { sum += v; sq += v * v; }
    const mean = sum / g.length;
    expect(Math.abs(mean)).toBeLessThan(0.01);
    expect(Math.abs(Math.sqrt(sq / g.length - mean * mean) - GRAIN_STD)).toBeLessThan(0.02);

    vi.useFakeTimers();
    try {
      _resetPlexBlur();
      decoded.add(plexBlurUrl(FINAL)!);
      render(<div data-sheet-card=""><PlexBlur colors={FINAL} /></div>);
      expect(ops).toEqual([]);                                  // first open: the render alone, at once
      vi.advanceTimersByTime(1100);
      expect(ops).toEqual(['difference', 'lighter']);           // then the grain, when idle
      ops.length = 0;
      decoded.add(plexBlurUrl(CARD)!);
      render(<div data-sheet-card=""><PlexBlur colors={CARD} /></div>);
      expect(ops).toEqual(['difference', 'lighter']);           // every later open: grain on its first frame
    } finally { vi.useRealTimers(); }
  });
});

describe('v365: close, drag-to-dismiss and the edge-swipe back are untouched', () => {
  it('SheetFrame keeps its enter, exit, drag-follow and edge-back code (the frame, scrim and card) as of SW 364 (re-pinned Dec 15: only the open hold left SheetFrame; Dec 16: only the data-sheet-entering mark was added; Dec 16 evening: only that mark changed, now data-sheet-hold, rendered from the first commit and held until the content is ready; Dec 17: only the release of the hold changed, it no longer waits for the slide to end; later the same day it plays the reveal groups (sheetReveal.ts) instead of a timed fade, and cancels reveal animations on unmount)', () => {
    const s = read('components/layout/SheetFrame.tsx');
    const frame = s.slice(s.indexOf('export function SheetFrame('), s.indexOf('/** The sheet card'));
    const body = frame.replace('export { SHEET_NEUTRAL };\n\n', '');
    expect(crypto.createHash('sha256').update(body).digest('hex')).toBe('8971c28bec6531097de224fdd9bd150b33d60708efe0c075e7d497dc595b635c');
  });
});
