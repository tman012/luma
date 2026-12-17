/** The movie and TV popups' opening reveal. Dec 16: the sheet slides up on Plex's blur alone (SheetFrame marks it
 *  data-sheet-hold, index.css holds the content). Dec 17 (the owner: "a gentle, coordinated, progressive reveal where
 *  individual elements appear at slightly different times, overlapping naturally"): once the content is ready, also
 *  while the sheet still rises, its groups (title, art, meta, actions, rest) start together with small offsets of their
 *  own, as Web Animations (sheetReveal.ts), which nothing rendered later can restart and WebKit cannot replay. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useLayoutEffect, useRef } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { SheetFrame, SheetCard, SHEET_HOLD_ATTR } from '@/components/layout/SheetFrame';
import { fadeInAfterReveal, playSheetReveal, revealGroups } from '@/components/layout/sheetReveal';
import { SHEET_MOTION, SHEET_REVEAL, SHEET_REVEAL_GROUPS, SHEET_REVEAL_START_MS } from '@/theme/motion';

const src = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

type Call = { el: Element; keyframes: Keyframe[]; opts: KeyframeAnimationOptions };
/** WAAPI stand-in: records each call; `finish()` resolves every animation's `finished` (the slide's included). */
function stubAnimate() {
  const calls: Call[] = [];
  const done: (() => void)[] = [];
  (Element.prototype as unknown as { animate: unknown }).animate = function (this: Element, keyframes: Keyframe[], opts: KeyframeAnimationOptions) {
    calls.push({ el: this, keyframes, opts });
    let resolveIt: () => void = () => {};
    const finished = new Promise<void>((r) => { resolveIt = r; });
    done.push(() => resolveIt());
    return { finished, cancel() {}, onfinish: null } as unknown as Animation;
  };
  return { calls, finish: () => done.forEach((f) => f()) };
}

const root = () => document.querySelector('[data-modal="MovieDetailModal"]') as HTMLElement;
const frame = () => new Promise<void>((r) => requestAnimationFrame(() => r()));
const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

function Content() {
  return (<>
    <div data-backdrop-loaded="true"><img alt="" /></div>
    <div data-reveal-gate="shown">
      <div data-hero-keep="" data-title-box=""><h1>Arrival</h1></div>
      <div>
        <div data-box="meta" data-reveal-group="meta">2016 · 1h 56m</div>
        <div data-ratings-slot="" data-reveal-group="actions" style={{ opacity: 0.9 }} />
        <div data-reveal-group="actions"><button type="button">Play</button></div>
        <div data-reveal-group="rest"><p data-box="overview">A linguist…</p></div>
      </div>
    </div>
  </>);
}
const ui = (revealed: boolean, extra?: string) => (
  <SheetFrame name="MovieDetailModal" phase="visible" composed go revealed={revealed} onScrimClick={() => {}}>
    <SheetCard background="#111318"><Content />{extra && <p>{extra}</p>}</SheetCard>
  </SheetFrame>);
const groupCalls = (calls: Call[]) => calls.filter((c) => c.el.closest('[data-modal]') && !c.el.matches('[data-sheet-card]')
  && !c.el.matches('[data-sheet-scrim]'));

describe('the popups slide up on the blur, and their content comes in as overlapping groups as soon as it is ready', () => {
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

  it('ready at the tap: the sheet and its blur rise alone for SHEET_REVEAL_START_MS, then every group starts while it is still sliding', async () => {
    const { calls } = stubAnimate();          // the slide never finishes in this test
    render(ui(true));
    await act(async () => { await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(true);
    expect(groupCalls(calls)).toEqual([]);
    await act(async () => { await wait(SHEET_REVEAL_START_MS + 10); await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
    const byEl = new Map(groupCalls(calls).map((c) => [c.el, c]));
    const of = (sel: string) => byEl.get(document.querySelector(sel)!)!;
    expect(of('[data-title-box]').opts).toMatchObject({ delay: SHEET_REVEAL_GROUPS.title.delayMs, duration: SHEET_REVEAL_GROUPS.title.ms, fill: 'both' });
    expect(of('[data-backdrop-loaded]').opts).toMatchObject({ delay: SHEET_REVEAL_GROUPS.art.delayMs, duration: SHEET_REVEAL_GROUPS.art.ms });
    expect(of('[data-backdrop-loaded]').keyframes).toEqual([{ opacity: 0 }, { opacity: 1 }]);          // the art only fades
    expect(of('[data-box="meta"]').opts.delay).toBe(SHEET_REVEAL_GROUPS.meta.delayMs);
    expect(of('[data-ratings-slot]').opts.delay).toBe(SHEET_REVEAL_GROUPS.actions.delayMs);
    expect(of('[data-ratings-slot]').keyframes.at(-1)).toMatchObject({ opacity: 0.9 });
    expect(of('[data-reveal-group="rest"]').opts.delay).toBe(SHEET_REVEAL_GROUPS.rest.delayMs);
    expect(of('[data-box="meta"]').keyframes).toEqual([{ opacity: 0, transform: `translate3d(0, ${SHEET_REVEAL_GROUPS.meta.risePx}px, 0)` }, { opacity: 1, transform: 'none' }]);
    // The end is explicit, the box's resting value (the ratings row rests at 0.9): WebKit got an implicit end wrong on
    // the last frame (the title box at 0.29 for one frame, Dec 17 recording).
    for (const c of groupCalls(calls)) expect(c.opts.easing).toBe(SHEET_REVEAL.ease);
    // Held at both ends while it runs: WebKit, live, gave fill 'backwards' animations their no-animation value on the
    // last frame (a one-frame flash, Dec 17); gone once finished, so the element's own style is in charge again.
    for (const c of groupCalls(calls)) expect(c.opts.fill).toBe('both');
  });

  it('ready mid-slide: played at the next frame, without waiting for the landing (it used to wait when under 200 ms were left)', async () => {
    const { calls } = stubAnimate();
    const r = render(ui(false));
    await act(async () => { await wait(SHEET_REVEAL_START_MS + 30); });
    r.rerender(ui(true));
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(true);        // the ready content commits hidden first
    await act(async () => { await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
    expect(groupCalls(calls).length).toBeGreaterThanOrEqual(6);
  });

  it('content that is ready only after the slide stays held until it is ready', async () => {
    const { finish } = stubAnimate();
    const r = render(ui(false));
    await act(async () => { finish(); await Promise.resolve(); });
    await act(async () => { await wait(SHEET_REVEAL_START_MS + 10); await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(true);
    r.rerender(ui(true));
    await act(async () => { await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
  });

  it('once played, nothing restarts it: later renders (a ratings answer, a late image) animate no group again', async () => {
    const { calls } = stubAnimate();
    const r = render(ui(true));
    await act(async () => { await wait(SHEET_REVEAL_START_MS + 10); await frame(); await frame(); });
    const n = groupCalls(calls).length;
    r.rerender(ui(true, 'ratings landed'));
    r.rerender(ui(true, 'an image loaded'));
    await act(async () => { await frame(); await frame(); });
    expect(groupCalls(calls).length).toBe(n);
    expect(root().hasAttribute(SHEET_HOLD_ATTR)).toBe(false);
  });
});

describe('the choreography', () => {
  it('overlaps: artwork leads, each group starts before the previous ends by 30-70 ms, on smooth flat-start fades', () => {
    const order = ['art', 'title', 'meta', 'actions', 'rest'] as const;
    const g = SHEET_REVEAL_GROUPS;
    expect(Object.keys(g).sort()).toEqual([...order].sort());
    for (let i = 1; i < order.length; i++) {
      const prev = g[order[i - 1]!], cur = g[order[i]!];
      expect(cur.delayMs).toBeGreaterThanOrEqual(prev.delayMs);
      expect(cur.delayMs).toBeLessThan(prev.delayMs + prev.ms);
      const step = cur.delayMs - prev.delayMs;
      expect(step).toBeGreaterThanOrEqual(30); expect(step).toBeLessThanOrEqual(70);
    }
    for (const k of order) { expect(g[k].ms).toBeGreaterThanOrEqual(200); expect(g[k].ms).toBeLessThanOrEqual(380); }
    expect(Math.max(...order.map((k) => g[k].delayMs + g[k].ms))).toBeLessThanOrEqual(480);
    expect(g.art.delayMs).toBe(0);                                   // artwork blooms first, setting the scene
    expect(g.art.ms).toBeGreaterThan(g.title.ms);                    // the art at its own, slower pace
    expect(g.art.risePx).toBe(0);
    expect(SHEET_MOTION.enterMs).toBeGreaterThanOrEqual(340); expect(SHEET_MOTION.enterMs).toBeLessThanOrEqual(420);
    const [, y1] = SHEET_REVEAL.ease.match(/cubic-bezier\(([^)]+)\)/)![1]!.split(',').map(Number);
    expect(y1).toBe(0);                                              // no abrupt first frame, no overshoot
  });

  it('takes each element once, the outermost; never the seed\'s placeholders, top scroll scrim, or top-chrome buttons (✕ / ⓘ); no settle for a box with a transform of its own', () => {
    stubAnimate();
    document.body.innerHTML = `<div id="r">
      <button data-file-info-button="" id="info"></button>
      <div data-top-scrim=""><div data-backdrop-loaded="true" id="scrim-art"></div></div>
      <div data-seed-layer=""><div data-reveal-group="actions" id="seedrow"></div></div>
      <div data-reveal-group="actions" id="outer"><div data-reveal-group="actions" id="inner"></div></div>
      <div data-reveal-group="meta" id="moved" style="transform: translateY(4px)"></div></div>`;
    const r = document.getElementById('r')!;
    const ids = revealGroups(r).map(([g, el]) => `${g}:${el.id || el.getAttribute('data-seed-layer') !== null && 'seed'}`);
    expect(ids).toEqual(['art:seed', 'meta:moved', 'actions:outer']);
    const anims = playSheetReveal(r);
    expect(anims).toHaveLength(3);
    document.body.innerHTML = '';
  });

  it('every fade is cancelled once it has finished (a finished reveal never holds a later change)', async () => {
    const cancels: string[] = [];
    let end: () => void = () => {};
    const finished = new Promise<void>((r) => { end = r; });
    (Element.prototype as unknown as { animate: unknown }).animate = function (this: Element) {
      const id = this.id; return { finished, cancel: () => cancels.push(id) } as unknown as Animation;
    };
    document.body.innerHTML = '<div id="r"><div data-title-box="" id="t"></div><div data-reveal-group="rest" id="x"></div></div>';
    playSheetReveal(document.getElementById('r')!);
    expect(cancels).toEqual([]);
    end(); await finished; await Promise.resolve();
    expect(cancels.sort()).toEqual(['t', 'x']);
    document.body.innerHTML = '';
  });

  it('reduced motion: no animations, the content is simply there', () => {
    const { calls } = stubAnimate();
    vi.stubGlobal('matchMedia', () => ({ matches: true } as MediaQueryList));
    document.body.innerHTML = '<div id="r"><div data-title-box=""></div></div>';
    expect(playSheetReveal(document.getElementById('r')!)).toEqual([]);
    expect(calls).toEqual([]);
    document.body.innerHTML = '';
    vi.unstubAllGlobals();
  });

  it('a late arrival (ratings, a blur painted late) fades itself in once, but not while the sheet is held: its group brings it in', () => {
    const { calls } = stubAnimate();
    document.body.innerHTML = `<div ${SHEET_HOLD_ATTR}=""><p id="held"></p></div><p id="free"></p>`;
    expect(fadeInAfterReveal(document.getElementById('held'), 240, SHEET_REVEAL.ease)).toBeNull();
    expect(fadeInAfterReveal(document.getElementById('free'), 240, SHEET_REVEAL.ease)).not.toBeNull();
    expect(calls).toHaveLength(1);
    expect(calls[0]!.keyframes).toEqual([{ opacity: 0 }, { opacity: 1 }]);
    // Ratings that answer during their group's reveal: that run (towards 0, their value then) ends, theirs plays.
    const free = document.getElementById('free')!;
    const cancel = vi.fn();
    (free as unknown as { getAnimations: () => unknown[] }).getAnimations = () => [{ cancel }];
    free.style.opacity = '0.9';
    expect(fadeInAfterReveal(free, 240, SHEET_REVEAL.ease)).not.toBeNull();
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(calls[1]!.keyframes).toEqual([{ opacity: 0 }, { opacity: 0.9 }]);
    document.body.innerHTML = '';
  });
});

describe('the pieces in the popups', () => {
  it('index.css only holds (opacity 0 under the mark); top chrome (✕ / ⓘ) rides with the sheet unheld and none of these boxes has a CSS transition left for WebKit to replay', () => {
    const css = src('index.css');
    const scope = ':is([data-modal="MovieDetailModal"],[data-modal="TvDetailModal"])';
    expect(css).toContain(`${scope}[data-sheet-hold] :is([data-backdrop-loaded],[data-seed-layer],[data-title-box],[data-reveal-gate] > :not([data-hero-keep])){opacity:0}`);
    expect(css).not.toContain('data-file-info-button');
    expect(css).toContain(`${scope}[data-sheet-hold] [data-blur-late]{opacity:0 !important}`);
    expect(css).not.toMatch(/data-reveal-gate[^{]*\{transition/);
    expect(css).not.toMatch(/\[data-(title-box|backdrop-loaded|file-info-button)\][^{]*\{transition/);
    expect(css).not.toMatch(/data-reveal-settled|data-reveal-in-slide/);
    expect(src('components/media/RatingsSettle.tsx')).not.toMatch(/transition:/);
    expect(src('components/media/PlexBlur.tsx')).not.toMatch(/transition:/);
  });

  it('both popups mark their groups, share the top scroll scrim and frosted close chrome, and keep Plex\'s blur outside every held box', () => {
    for (const k of ['MovieDetailModal', 'TvDetailModal']) {
      const c = src(`components/media/${k}/CompactLayout.tsx`);
      expect(c).toMatch(/<SheetCard background=\{APP_BG\} hold=\{reveal\.revealed\}>\s*<PlexBlur colors=\{ultraBlurColors\} hold=\{!reveal\.revealed\} \/>/);
      expect(c).toContain('data-box="meta" data-reveal-group="meta"');
      expect(c).toContain('<div data-reveal-group="rest">');
      expect(c).toContain('data-top-scrim');
      expect(c.match(/data-reveal-group="actions"/g)!.length).toBeGreaterThanOrEqual(2);
    }
    expect(src('components/media/RatingsSettle.tsx')).toContain('data-reveal-group="actions"');
    const ep = src('components/media/TvDetailModal/EpisodeHeader.tsx');
    expect(ep).toContain('data-reveal-group="meta"');
    expect(ep).toContain('data-reveal-group="actions"');
    expect(ep).toContain('data-reveal-group="rest"');
  });
});
