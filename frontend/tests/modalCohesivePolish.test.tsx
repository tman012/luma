/** Cohesive modal polish: cached ratings arrive synchronously inside the opening wave (never frozen into a second
 *  stage), bounded cohesive wait holds briefly for partial ratings / episode data without stalling, swipe-to-dismiss
 *  starts smoothly from 0 px with flick detection, and cast photos dissolve in without hard-swapping. */
import { act, cleanup, fireEvent, render, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useRef } from 'react';
import { useRatingsSettle } from '@/hooks/useRatingsSettle';
import { RatingsSettle } from '@/components/media/RatingsSettle';
import { useOneReveal, COHESIVE_WAIT_MS } from '@/hooks/useOneReveal';
import { useSwipeToDismiss } from '@/hooks/useSwipeToDismiss';
import { CastPhoto } from '@/components/media/CastPhoto';
import { RATING_ICONS } from '@/utils/ratingIcons';
import { _resetImageLoader, markDecoded } from '@/loading/imageLoader';
import type { Ratings } from '@/utils/modalParsers';

const R = (imdb: number): Ratings => ({
  imdb: { score: imdb },
  rotten_tomatoes_critic: null,
  rotten_tomatoes_audience: null,
  metacritic: null,
  tmdb: null,
} as Ratings);

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  _resetImageLoader();
  delete (HTMLElement.prototype as unknown as { animate?: unknown }).animate;
});

describe('cached ratings join the opening reveal synchronously', () => {
  it('useRatingsSettle returns shown: true on the same render it settles (zero extra effect tick)', () => {
    markDecoded(RATING_ICONS.imdb, new Image());
    const r = R(8.4);
    const { result } = renderHook(() => useRatingsSettle(r, true, 'open-1', true));
    expect(result.current).toEqual({ shown: true, ratings: r });
  });

  it('RatingsSettle renders visible on the first commit when icons are already decoded (ready for playSheetReveal)', () => {
    markDecoded(RATING_ICONS.imdb, new Image());
    const { container } = render(
      <div data-sheet-hold="">
        <RatingsSettle settle={{ shown: true, ratings: R(8.4) }} reserve={32} />
      </div>,
    );
    const slot = container.querySelector('[data-ratings-slot]') as HTMLElement;
    expect(slot.dataset.ratings).toBe('shown');
    expect(slot.style.opacity).toBe('0.9');
    expect(slot.querySelector('img')?.getAttribute('decoding')).toBe('sync');
  });
});

describe('useOneReveal bounded cohesive wait', () => {
  beforeEach(() => { vi.useFakeTimers(); });

  it('holds briefly while partial ratings or episode data finish, releases immediately when ready, and caps cleanly', () => {
    type P = { k: string; cw: boolean; cap?: number };
    const h = renderHook(({ k, cw, cap }: P) =>
      useOneReveal(k, true, true, false, false, false, false, true, false, cw, cap),
    { initialProps: { k: 'a', cw: true } });

    expect(h.result.current.revealed).toBe(false);
    // Data finishes before the cap -> reveals immediately on that render.
    h.rerender({ k: 'a', cw: false });
    expect(h.result.current.revealed).toBe(true);

    // Slow source -> caps at COHESIVE_WAIT_MS and reveals cleanly.
    h.rerender({ k: 'b', cw: true });
    expect(h.result.current.revealed).toBe(false);
    act(() => { vi.advanceTimersByTime(COHESIVE_WAIT_MS - 1); });
    expect(h.result.current.revealed).toBe(false);
    act(() => { vi.advanceTimersByTime(1); });
    expect(h.result.current.revealed).toBe(true);
  });
});

describe('useSwipeToDismiss smooth activation and flick detection', () => {
  function Sheet({ onDismiss }: { onDismiss: () => void }) {
    const scrollRef = useRef<HTMLDivElement>(null);
    const { handlers } = useSwipeToDismiss({ scrollRef, onDismiss, enabled: true });
    return (
      <div data-modal="MovieDetailModal">
        <div data-sheet-scrim="" />
        <div data-sheet-card="" style={{ height: '800px' }}>
          <div ref={scrollRef} data-testid="scroller" {...handlers} />
        </div>
      </div>
    );
  }

  it('starts from 0 px at activation with no snap and dismisses on a pause-then-flick gesture', () => {
    vi.useFakeTimers();
    const onDismiss = vi.fn();
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { cb(0); return 1; });
    vi.stubGlobal('cancelAnimationFrame', () => {});
    const { getByTestId } = render(<Sheet onDismiss={onDismiss} />);
    const scroller = getByTestId('scroller');
    const card = scroller.parentElement as HTMLElement;

    // Begin touch, pause 400 ms, move just past ACTIVATE_PX (14 px) -> ~0.68 px, never jumping to ~9 px.
    fireEvent.touchStart(scroller, { touches: [{ clientX: 100, clientY: 100 }] });
    vi.advanceTimersByTime(400);
    fireEvent.touchMove(scroller, { touches: [{ clientX: 100, clientY: 115 }] });
    const match = /translate3d\(0(?:px)?,\s*([0-9.]+)px/.exec(card.style.transform);
    expect(match).not.toBeNull();
    expect(Number(match![1])).toBeLessThan(2);

    // Quick downward flick (80 px in 30 ms -> ~2.6 px/ms) dismisses despite the earlier 400 ms pause.
    vi.advanceTimersByTime(30);
    fireEvent.touchMove(scroller, { touches: [{ clientX: 100, clientY: 195 }] });
    fireEvent.touchEnd(scroller);
    vi.advanceTimersByTime(400);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});

describe('CastPhoto soft dissolve and session reuse', () => {
  it('fades in gently once decoded and renders immediately on repeat opens', async () => {
    const calls: Keyframe[][] = [];
    (HTMLElement.prototype as unknown as { animate: unknown }).animate = function (frames: Keyframe[]) {
      calls.push(frames);
      return { finished: Promise.resolve(), cancel() {} } as unknown as Animation;
    };
    const loads: (() => void)[] = [];
    vi.stubGlobal('Image', class {
      onload: (() => void) | null = null;
      decoding = '';
      set src(_v: string) { loads.push(() => this.onload?.()); }
      decode() { return Promise.resolve(); }
    });

    const first = render(<CastPhoto src="/cast/repeat-1.jpg" alt="Actor" ready fallback="/f.svg" style={{ width: '90px', height: '90px' }} />);
    await act(async () => { loads[0]!(); await Promise.resolve(); });
    expect(first.container.querySelector('img')).toBeTruthy();
    expect(calls).toEqual([[{ opacity: 0 }, { opacity: 1 }]]);
    first.unmount();

    // Repeat open: already decoded in session memory -> no placeholder flash, no second fetch.
    const countBefore = loads.length;
    const second = render(<CastPhoto src="/cast/repeat-1.jpg" alt="Actor" ready fallback="/f.svg" style={{ width: '90px', height: '90px' }} />);
    expect(second.container.querySelector('img')).toBeTruthy();
    expect(loads.length).toBe(countBefore);
  });
});
