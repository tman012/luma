/** v366: the phone movie/TV sheet rises carrying the tapped card's poster and title, from the slide's first frame, on
 *  every open path (Home rails in the full app, the Libraries grid, search), so the list is never followed by an empty
 *  blur. Nothing but the frame, the opacity-only scrim and the sliding card is ever full-viewport. Close, drag-to-dismiss
 *  and the edge-swipe back keep their SW 365 bytes (re-pinned Dec 15: only the open hold left SheetFrame). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render } from '@testing-library/react';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

import { SeedLayer, SEED_HERO_FADE_OUT, SEED_FADE_OUT } from '@/components/layout/SheetFrame';
import { SHEET_MOUNT_WAIT_MS, tapShell } from '@/services/modalPrefetch';

const SRC = path.resolve(__dirname, '../src');
const read = (f: string) => fs.readFileSync(path.join(SRC, f), 'utf8');
const LAYOUTS = ['components/media/MovieDetailModal/CompactLayout.tsx', 'components/media/TvDetailModal/CompactLayout.tsx'];

describe('v366: the seed is the tapped poster and title, carried by the sliding card', () => {
  it('a poster seed fades out when the details are ready; an own-hero seed still leaves at once', () => {
    const hero = (fade: boolean) => ({ art: <i data-art />, wash: null, title: <b data-title />, fade });
    const ready = render(<SeedLayer show ready overlap={100} hero={hero(true)} />);
    const layer = ready.container.querySelector<HTMLElement>('[data-seed-layer]')!;
    expect(layer.getAttribute('data-seed-layer')).toBe('fading');
    expect(layer.style.animation).toBe(SEED_HERO_FADE_OUT);
    expect(SEED_HERO_FADE_OUT).toBe('m-crossfade var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal) reverse both');   // the art's own reveal (SHEET_REVEAL)
    expect(SEED_FADE_OUT).toBe('m-crossfade var(--m-dur-crossfade) var(--m-ease-standard) reverse both');
    const own = render(<SeedLayer show ready overlap={100} hero={hero(false)} />);
    expect(own.container.querySelector('[data-seed-layer]')).toBeNull();
    const waiting = render(<SeedLayer show ready={false} overlap={100} hero={hero(true)} />);
    const on = waiting.container.querySelector<HTMLElement>('[data-seed-layer]')!;
    expect(on.getAttribute('data-seed-layer')).toBe('on');
    expect(on.querySelector('[data-art]')).not.toBeNull();
    expect(on.querySelector('[data-title]')).not.toBeNull();
  });

  it('movie and TV phone sheets never seed the tapped poster as a backdrop', () => {
    for (const f of LAYOUTS) {
      const s = read(f);
      expect(s, f).not.toContain('SeedArt');
      expect(s, f).not.toContain('<SeedArt src={hero.art} effects={backdropEffects} />');
      expect(s, f).toContain('posterUrl={null}');
      expect(s, f).toContain('fade: false');
      expect(s, f).toContain('title: titleEl');
      expect(s, f).toContain('ready={hero.seeded ? seedDone : composed}');
      expect(s, f).toContain('const seedDone = detailsIn && reveal.revealed || (!loading && !!error);');
      expect(s, f).not.toContain('data-seed-title=""');
    }
  });
});

describe('v366: a card that opens its sheet without openWhenReady still hands over its poster and title', () => {
  beforeEach(() => { vi.useFakeTimers(); document.body.innerHTML = ''; });
  afterEach(() => { vi.useRealTimers(); document.body.innerHTML = ''; });

  it('a click on a poster card is noted for the sheet that mounts next, and expires', () => {
    document.body.innerHTML = '<button id="c"><img src="/poster.jpg" alt="Super Size Me"></button><button id="n">No art</button>';
    document.getElementById('n')!.click();
    expect(tapShell()).toBeNull();
    document.getElementById('c')!.click();
    const s = tapShell();
    expect(s?.title).toBe('Super Size Me');
    expect(s?.poster).toContain('/poster.jpg');
    expect(s?.generic).toBe(true);
    vi.advanceTimersByTime(SHEET_MOUNT_WAIT_MS + 1);
    expect(tapShell()).toBeNull();
  });

  it('the click listener only notes; every open path (Home rail, Libraries grid, search) is unchanged otherwise', () => {
    const s = read('services/modalPrefetch.ts');
    expect(s).toContain("document.addEventListener('click', noteCardTap, { capture: true, passive: true });");
    expect(s).not.toMatch(/function noteCardTap[\s\S]{0,900}preventDefault|function noteCardTap[\s\S]{0,900}stopPropagation/);
  });
});

describe('v366: nothing full-viewport shows before or apart from the sliding sheet', () => {
  const frame = () => {
    const s = read('components/layout/SheetFrame.tsx');
    return s.slice(s.indexOf('export function SheetFrame('), s.indexOf('/** The sheet card'));
  };

  it('the frame holds one transparent wrapper, an opacity-only scrim and the card: no filter, no backdrop-filter', () => {
    const f = frame();
    expect(f).not.toMatch(/backdropFilter|backdrop-filter|filter:|blur\(/);
    expect((f.match(/data-sheet-scrim/g) || []).length).toBeGreaterThan(0);
    const all = read('components/layout/SheetFrame.tsx');
    expect(all).not.toMatch(/backdropFilter|backdrop-filter/);
    expect(all).not.toMatch(/filter: ?['"`]?blur/);
  });

  it('the phone blur stays one element inside the card (no filter raster, from SW 365; Plex\'s render since Dec 15)', () => {
    expect(read('components/media/PlexBlur.tsx')).toContain('<canvas');
    for (const f of LAYOUTS) expect(read(f), f).toContain('<SheetCard background={APP_BG}');
  });
});

describe('v366: close, drag-to-dismiss and the edge-swipe back keep their SW 365 bytes (re-pinned Dec 15: only the open hold left SheetFrame; Dec 16: only the data-sheet-entering mark was added; Dec 16 evening: only that mark changed, now data-sheet-hold; Dec 17: only the release of the hold changed, it no longer waits for the slide to end; later the same day it plays the reveal groups (sheetReveal.ts) instead of a timed fade, and cancels reveal animations on unmount)', () => {
  it('SheetFrame keeps its enter, exit, drag-follow and edge-back code (frame, scrim, card)', () => {
    const s = read('components/layout/SheetFrame.tsx');
    const body = s.slice(s.indexOf('export function SheetFrame('), s.indexOf('/** The sheet card')).replace('export { SHEET_NEUTRAL };\n\n', '');
    expect(crypto.createHash('sha256').update(body).digest('hex')).toBe('8971c28bec6531097de224fdd9bd150b33d60708efe0c075e7d497dc595b635c');
  });
});

describe('v366: service worker and update path', () => {
  it('a resumed installed app asks the worker for an update on every watch check', () => {
    const m = read('main.tsx');
    expect(m).toContain('swRegistration = reg;');
    expect(m).toContain('onCheck: () => { swRegistration?.update().catch(() => {}); }');
  });
});
