/** Dec 16 (the owner: the movie and TV popups' content should "gently fade into the colorblur instead of strikingly
 *  loading"). Measured before in a browser: title, details and buttons faded together over ~0.27 s while the sheet was
 *  still sliding, so they arrived with it. Now the sheet slides up on Plex's blur alone (SheetFrame marks it
 *  data-sheet-hold, index.css holds the content), and once it has settled and the content is ready the art, the title and the details
 *  fade in together on SHEET_REVEAL, the text settling up a few px. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useLayoutEffect, useRef } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { SheetFrame, SheetCard, SHEET_HOLD_ATTR, REVEAL_IN_SLIDE_ATTR, SHEET_SETTLED_ATTR } from '@/components/layout/SheetFrame';
import { MOTION, SHEET_REVEAL, SHEET_REVEAL_IN_SLIDE_MIN_MS, SHEET_REVEAL_TRANSITION } from '@/theme/motion';

const src = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');
afterEach(cleanup);

/** WAAPI stand-in: each animation's `finished` resolves when the test says so. */
function stubAnimate() {
  const done: (() => void)[] = [];
  (Element.prototype as unknown as { animate: unknown }).animate = function () {
    let resolveIt: () => void = () => {};
    const finished = new Promise<void>((r) => { resolveIt = r; });
    done.push(() => resolveIt());
    return { finished, cancel() {}, onfinish: null } as unknown as Animation;
  };
  return () => done.forEach((f) => f());
}

const root = () => document.querySelector('[data-modal="MovieDetailModal"]') as HTMLElement;
const frame = () => new Promise<void>((r) => requestAnimationFrame(() => r()));

describe('the popups slide up on the blur, and their content fades in once, as soon as it is ready', () => {
  it('the mark is on the root before any child\'s layout effect runs (Dec 16: PlexBlur measured the card first, so the art computed visible and faded out while the sheet slid)', () => {
    stubAnimate();
    const seen: boolean[] = [];
    function Probe() {
      const ref = useRef<HTMLParagraphElement>(null);
      useLayoutEffect(() => { seen.push(!!ref.current?.closest(`[${SHEET_HOLD_ATTR}]`)); }, []);
      return <p ref={ref}>art</p>;
    }
    render(<SheetFrame name="MovieDetailModal" phase="visible" composed go onScrimClick={() => {}}>
      <SheetCard background="#111318"><Probe /></SheetCard>
    </SheetFrame>);
    expect(seen).toEqual([true]);
  });

  it('ready mid-slide: the fade takes the slide\'s remaining time, and the moment the slide ends its transitions are off (Dec 17: WebKit replayed it on the landing frame, a dip to ~40%)', async () => {
    const finish = stubAnimate();
    let now = 1000;
    const clock = vi.spyOn(performance, 'now').mockImplementation(() => now);
    try {
      const ui = (revealed: boolean) => <SheetFrame name="MovieDetailModal" phase="visible" composed go revealed={revealed} onScrimClick={() => {}}>
        <SheetCard background="#111318"><p>details</p></SheetCard>
      </SheetFrame>;
      const r = render(ui(false));
      now += 100;                                                   // ready 100 ms into the slide
      r.rerender(ui(true));
      await act(async () => { await frame(); await frame(); });
      expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
      expect(root().hasAttribute(REVEAL_IN_SLIDE_ATTR)).toBe(true);
      expect(root().style.getPropertyValue('--m-dur-sheet-reveal')).toBe(`${MOTION.dur.sheetEnter - 100}ms`);
      await act(async () => { finish(); await Promise.resolve(); });
      expect(root().hasAttribute(SHEET_SETTLED_ATTR)).toBe(true);
      expect(root().style.getPropertyValue('--m-dur-sheet-reveal')).toBe('');
    } finally { clock.mockRestore(); }
  });

  it('ready with less than SHEET_REVEAL_IN_SLIDE_MIN_MS of the slide left: held until it lands, then the usual fade', async () => {
    const finish = stubAnimate();
    let now = 1000;
    const clock = vi.spyOn(performance, 'now').mockImplementation(() => now);
    try {
      const ui = (revealed: boolean) => <SheetFrame name="MovieDetailModal" phase="visible" composed go revealed={revealed} onScrimClick={() => {}}>
        <SheetCard background="#111318"><p>details</p></SheetCard>
      </SheetFrame>;
      const r = render(ui(false));
      now += MOTION.dur.sheetEnter - SHEET_REVEAL_IN_SLIDE_MIN_MS + 20;
      r.rerender(ui(true));
      await act(async () => { await frame(); await frame(); });
      expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(true);
      await act(async () => { finish(); await Promise.resolve(); });
      await act(async () => { await frame(); await frame(); });
      expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
      expect(root().hasAttribute(REVEAL_IN_SLIDE_ATTR)).toBe(false);
      expect(root().hasAttribute(SHEET_SETTLED_ATTR)).toBe(false);   // its fade keeps its transition
    } finally { clock.mockRestore(); }
  });

  it('index.css turns the in-slide fade\'s transitions off once the sheet has landed', () => {
    const css = readFileSync(resolve(__dirname, '../src/index.css'), 'utf8');
    expect(css).toContain(':is([data-modal="MovieDetailModal"],[data-modal="TvDetailModal"])[data-reveal-settled] :is([data-backdrop-loaded],[data-seed-layer],[data-title-box],[data-file-info-button],[data-reveal-gate] > :not([data-hero-keep])){transition:none}');
    expect(SHEET_REVEAL_IN_SLIDE_MIN_MS).toBeGreaterThanOrEqual(200);    // the owner's ~200-300 ms reveal
  });

  it('content that is ready only after the slide stays held until it is ready, and comes off a painted frame later (the art popped in at ~85%)', async () => {
    const finish = stubAnimate();
    const ui = (revealed: boolean) => <SheetFrame name="MovieDetailModal" phase="visible" composed go revealed={revealed} onScrimClick={() => {}}>
      <SheetCard background="#111318"><p>details</p></SheetCard>
    </SheetFrame>;
    const r = render(ui(false));
    await act(async () => { finish(); await Promise.resolve(); });
    await act(async () => { await frame(); await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(true);        // slid in, content not ready: still held
    r.rerender(ui(true));
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(true);        // the ready content commits hidden first
    await act(async () => { await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
  });

  it('content ready at the tap is marked on its first frame and comes off a painted frame later, while the sheet still slides (Dec 17: it waited for the 560 ms slide, so even a repeat open took ~0.93 s)', async () => {
    stubAnimate();   // the slide never finishes in this test
    render(<SheetFrame name="MovieDetailModal" phase="visible" composed go onScrimClick={() => {}}>
      <SheetCard background="#111318"><p>details</p></SheetCard>
    </SheetFrame>);
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(true);     // the ready content commits hidden first
    await act(async () => { await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
  });

  it('index.css holds the art, title, ⓘ, details and a late blur of the two popups while marked; one fade, no steps', () => {
    const css = src('index.css');
    const scope = ':is([data-modal="MovieDetailModal"],[data-modal="TvDetailModal"])';
    expect(css).toContain(`${scope}[data-sheet-hold] :is([data-backdrop-loaded],[data-seed-layer],[data-title-box],[data-file-info-button],[data-reveal-gate] > :not([data-hero-keep])){opacity:0}`);
    expect(css).toContain(`${scope}[data-sheet-hold] [data-blur-late]{opacity:0 !important}`);
    const both = 'transition:opacity var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal),transform var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal)';
    expect(css).toContain(`${scope} :is([data-backdrop-loaded],[data-seed-layer],[data-file-info-button]){transition:opacity var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal)}`);
    expect(css).toContain(`${scope} [data-title-box]{${both}}`);
    expect(css).toContain(`[data-reveal-gate] > :not([data-hero-keep]){${both}}`);
    // The title and details settle up as they fade; the art never moves (only the text boxes take the rise).
    expect(css).toContain(`${scope}[data-sheet-hold] :is([data-title-box],[data-reveal-gate] > :not([data-hero-keep])){transform:translate3d(0,var(--m-sheet-reveal-rise),0)}`);
    expect(css).toContain('[data-reveal-gate="hold"] > :not([data-hero-keep]){opacity:0;transform:translate3d(0,var(--m-sheet-reveal-rise),0)}');
    expect(css).not.toMatch(/sheet-reveal-step/);   // Dec 16: "no staggered loading"
    // Plex's blur is outside every held box: it is on the sheet from the first frame.
    for (const k of ['MovieDetailModal', 'TvDetailModal']) {
      const c = src(`components/media/${k}/CompactLayout.tsx`);
      expect(c).toMatch(/<SheetCard background=\{APP_BG\} hold=\{reveal\.revealed\}>\s*<PlexBlur colors=\{ultraBlurColors\} hold=\{!reveal\.revealed\} \/>/);
    }
  });

  it('one gentle fade for everything (Dec 16: "no flashing, no staggered loading"; then ~200-300 ms, 4-6 px)', () => {
    expect(SHEET_REVEAL.ms).toBeGreaterThanOrEqual(200);
    expect(SHEET_REVEAL.ms).toBeLessThanOrEqual(320);
    expect(Object.keys(SHEET_REVEAL)).toEqual(['ms', 'ease', 'risePx', 'sectionRisePx']);
    for (const px of [SHEET_REVEAL.risePx, SHEET_REVEAL.sectionRisePx]) { expect(px).toBeGreaterThanOrEqual(4); expect(px).toBeLessThanOrEqual(6); }
    // No abrupt first frames: the curve leaves zero with a flat tangent (first control point's y is 0), unlike `ease`.
    const [, y1] = SHEET_REVEAL.ease.match(/cubic-bezier\(([^)]+)\)/)![1]!.split(',').map(Number);
    expect(y1).toBe(0);
    expect(SHEET_REVEAL_TRANSITION).toBe('opacity var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal)');
  });
});
