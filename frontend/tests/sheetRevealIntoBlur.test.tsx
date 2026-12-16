/** Dec 16 (the owner: the movie and TV popups' content should "gently fade into the colorblur instead of strikingly
 *  loading"). Measured before in a browser: title, details and buttons faded together over ~0.27 s while the sheet was
 *  still sliding, so they arrived with it. Now the sheet slides up on Plex's blur alone (SheetFrame marks it
 *  data-sheet-entering, index.css holds the content), and once it has settled the art, the title and the details
 *  fade in, a step apart, on SHEET_REVEAL. */
import { afterEach, describe, expect, it } from 'vitest';
import { act, cleanup, render } from '@testing-library/react';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { SheetFrame, SheetCard, SHEET_ENTERING_ATTR } from '@/components/layout/SheetFrame';
import { SHEET_REVEAL, SHEET_REVEAL_TRANSITION } from '@/theme/motion';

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

describe('the popups slide up on the blur alone, then their content fades in', () => {
  it('the sheet is marked from its first frame until the frame after the slide has ended', async () => {
    const finish = stubAnimate();
    render(<SheetFrame name="MovieDetailModal" phase="visible" composed go onScrimClick={() => {}}>
      <SheetCard background="#111318"><p>details</p></SheetCard>
    </SheetFrame>);
    expect(root().hasAttribute(SHEET_ENTERING_ATTR)).toBe(true);
    await act(async () => { finish(); await Promise.resolve(); });
    expect(root().hasAttribute(SHEET_ENTERING_ATTR)).toBe(true);     // the held content commits hidden first
    await act(async () => { await frame(); await frame(); });
    expect(root().hasAttribute(SHEET_ENTERING_ATTR)).toBe(false);
  });

  it('index.css holds the art, title, ⓘ, details and a late blur of the two popups while marked; one fade, no steps', () => {
    const css = src('index.css');
    const scope = ':is([data-modal="MovieDetailModal"],[data-modal="TvDetailModal"])';
    expect(css).toContain(`${scope}[data-sheet-entering] :is([data-backdrop-loaded],[data-seed-layer],[data-title-box],[data-file-info-button],[data-reveal-gate] > :not([data-hero-keep])){opacity:0}`);
    expect(css).toContain(`${scope}[data-sheet-entering] [data-blur-late]{opacity:0 !important}`);
    expect(css).toContain(`${scope} :is([data-backdrop-loaded],[data-seed-layer],[data-title-box]){transition:opacity var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal)}`);
    expect(css).toContain('[data-reveal-gate] > :not([data-hero-keep]){transition:opacity var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal)}');
    expect(css).not.toMatch(/sheet-reveal-step/);   // Dec 16: "no staggered loading"
    // Plex's blur is outside every held box: it is on the sheet from the first frame.
    for (const k of ['MovieDetailModal', 'TvDetailModal']) {
      const c = src(`components/media/${k}/CompactLayout.tsx`);
      expect(c).toMatch(/<SheetCard background=\{APP_BG\} hold=\{reveal\.revealed\}>\s*<PlexBlur colors=\{ultraBlurColors\} hold=\{!reveal\.revealed\} \/>/);
    }
  });

  it('one gentle fade for everything (Dec 16: "no flashing, no staggered loading")', () => {
    expect(SHEET_REVEAL.ms).toBeGreaterThanOrEqual(400);
    expect(SHEET_REVEAL.ms).toBeLessThanOrEqual(500);
    expect(Object.keys(SHEET_REVEAL)).toEqual(['ms', 'ease']);
    expect(SHEET_REVEAL_TRANSITION).toBe('opacity var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal)');
  });
});
