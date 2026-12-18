/** Full-screen 4-layer / 4-phase Framer Motion media detail modal workflow tests:
 *  - Portal into document.body (fixed inset-0, 100dvh, scroll lock, overscroll-behavior: contain, no scrim, no layoutId)
 *  - 4 decoupled z-index layers (z-0 ambient gradient, z-10 hero artwork + scrim, z-20 scroller, z-30 top controls)
 *  - Phase 1: Instant pre-hydrated metadata row + reserved ClearLogo slot + top controls at t=0ms
 *  - Phase 2: ClearLogo async fade-in, cached `complete` check, and typographic fallback on missing/error
 *  - Phase 3: Lower detail stack unmounted until isSheetSettled && detailData, then mounted as one motion.div
 *  - Phase 4: Hero artwork independent crossfade + cached `complete` check (never stalls at opacity 0)
 *  - Dismissal, state preservation on exit, Escape key, focus restoration, and reduced-motion support */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ClearLogoSlot, DetailSheet, DetailStackReveal, SHEET_CARD_TOP } from '@/components/layout/DetailSheet';
import { useSwipeToDismiss } from '@/hooks/useSwipeToDismiss';
import { MovieDetailModal } from '@/components/media/MovieDetailModal';
import { MobileUpgradeSheet } from '@/components/media/MovieDetailModal/MobileUpgradeSheet';
import { TrailerModal } from '@/components/media/TrailerModal';
import { TvDetailModal } from '@/components/media/TvDetailModal';
import { ambientGradientStyle } from '@/utils/ambientGradient';
import { PosterCard } from '@/components/home/Rails';
import { SHEET_MOTION, DETAIL_MOTION, MOTION } from '@/theme/motion';
import { _resetImageLoader } from '@/loading/imageLoader';
import { _resetModalPrefetch, openWhenReady } from '@/services/modalPrefetch';
import { _resetModalColors } from '@/services/modalColors';
import type { MediaSeed } from '@/contexts/ModalHostContext';

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    implicit: false,
    authenticated: true,
    loading: false,
    user: { id: 1, username: 'taylor', isAdmin: true, is_admin: true },
    isAdmin: true,
  }),
}));

vi.mock('@/contexts/ModalHostContext', async (orig) => ({
  ...(await orig<typeof import('@/contexts/ModalHostContext')>()),
  useModalHost: () => ({
    openMovie: vi.fn(),
    openTv: vi.fn(),
    openPerson: vi.fn(),
    close: vi.fn(),
    registerBackHandler: vi.fn(),
  }),
}));

const json = (b: unknown) =>
  new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });

const SAMPLE_SEED: MediaSeed = {
  id: 603,
  title: 'The Matrix',
  year: 1999,
  durationMs: 136 * 60_000,
  genres: ['Action', 'Sci-Fi'],
  contentRating: 'R',
  paletteColors: {
    topLeft: '#1a3a2a',
    topRight: '#0f2419',
    bottomRight: '#0a1810',
    bottomLeft: '#122b1e',
  },
  clearLogoUrl: 'https://image.tmdb.org/t/p/w500/matrix-logo.png',
  heroArtworkUrl: 'https://image.tmdb.org/t/p/w1280/matrix-hero.jpg',
};

beforeEach(() => {
  _resetImageLoader();
  _resetModalPrefetch();
  _resetModalColors();
  document.body.style.overflow = '';
  delete document.documentElement.dataset.lumaSheet;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  document.body.style.overflow = '';
  delete document.documentElement.dataset.lumaSheet;
});

describe('ambientGradientStyle (Layer 0)', () => {
  it('derives a multi-stop dark radial mesh gradient from paletteColors (never solid black)', () => {
    const s = ambientGradientStyle(SAMPLE_SEED.paletteColors);
    expect(String(s.backgroundImage)).toContain('radial-gradient(');
    expect(String(s.backgroundColor)).not.toBe('#000');
    expect(String(s.backgroundColor)).not.toBe('#000000');
  });

  it('provides a dark ambient mesh fallback when paletteColors is null', () => {
    const s = ambientGradientStyle(null);
    expect(String(s.backgroundImage)).toContain('radial-gradient(');
    expect(String(s.backgroundColor)).toBe('#12131c');
  });
});

describe('DetailSheet 4-layer architecture, portal, scroll lock & focus', () => {
  it('portals into document.body with 4 z-index layers, no scrim, no layoutId, and locks body scroll', () => {
    const trigger = document.createElement('button');
    trigger.textContent = 'Trigger';
    document.body.appendChild(trigger);
    trigger.focus();

    const scrollRef = { current: null };
    const onClose = vi.fn();
    const { unmount } = render(
      <DetailSheet
        name="MovieDetailModal"
        open
        phase="entering"
        composed={false}
        paletteColors={SAMPLE_SEED.paletteColors!}
        heroArtworkUrl={SAMPLE_SEED.heroArtworkUrl!}
        onClose={onClose}
        scrollRef={scrollRef}
      >
        {() => <div data-testid="inner">Content</div>}
      </DetailSheet>,
    );

    const dialog = document.body.querySelector<HTMLElement>('[data-modal="MovieDetailModal"]');
    expect(dialog).not.toBeNull();
    expect(dialog!.parentElement).toBe(document.body);
    expect(dialog!.style.position).toBe('fixed');
    expect(dialog!.style.height).toBe('100dvh');
    const card = dialog!.querySelector<HTMLElement>('[data-sheet-card]');
    expect(card).not.toBeNull();
    expect(SHEET_CARD_TOP).toBe('max(env(safe-area-inset-top, 0px), 6px)');
    expect(card!.style.position).toBe('absolute');
    expect(card!.style.bottom).toBe('0px');
    expect(card!.style.overflow).toBe('hidden');
    expect(card!.style.willChange).toContain('transform');

    // No backdrop dimming scrim
    expect(document.body.querySelector('[data-sheet-scrim]')).toBeNull();
    // Scroll lock active
    expect(document.body.style.overflow).toBe('hidden');

    // 4 distinct z-index layers: z-0 ambient, z-10 hero, z-20 content, z-30 controls
    const ambient = dialog!.querySelector<HTMLElement>('[data-sheet-layer="ambient"]');
    const hero = dialog!.querySelector<HTMLElement>('[data-sheet-layer="hero"]');
    const content = dialog!.querySelector<HTMLElement>('[data-sheet-layer="content"]');
    const controls = dialog!.querySelector<HTMLElement>('[data-sheet-layer="controls"]');
    expect(ambient?.style.zIndex).toBe('0');
    expect(hero?.style.zIndex).toBe('10');
    expect(content?.style.zIndex).toBe('20');
    expect(controls?.style.zIndex).toBe('30');
    expect(content?.style.overscrollBehavior).toBe('contain');
    expect(hero?.style.height).toBe('48dvh');
    expect(hero?.querySelector('[data-hero-scrim]')).not.toBeNull();

    // Focus moved into modal on mount, restored on unmount
    expect(document.activeElement).toBe(dialog);
    unmount();
    expect(document.body.style.overflow).toBe('');
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });

  it('uses no layoutId anywhere in DetailSheet or DetailModals', () => {
    for (const p of [
      '../src/components/layout/DetailSheet.tsx',
      '../src/components/media/MovieDetailModal/CompactLayout.tsx',
      '../src/components/media/TvDetailModal/CompactLayout.tsx',
    ]) {
      const code = readFileSync(resolve(__dirname, p), 'utf8');
      expect(code).not.toMatch(/\blayoutId\s*=/);
    }
  });
});

describe('Phase 2 ClearLogo & Phase 4 Hero Artwork cached-image handling', () => {
  it('ClearLogoSlot detects already-complete cached images on mount and falls back to title on error', () => {
    const desc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'complete');
    const nwDesc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'naturalWidth');
    Object.defineProperty(HTMLImageElement.prototype, 'complete', { configurable: true, get: () => true });
    Object.defineProperty(HTMLImageElement.prototype, 'naturalWidth', { configurable: true, get: () => 400 });

    try {
      const { rerender } = render(
        <ClearLogoSlot logoUrl="https://cdn.example/cached-logo.png" title="Heat" logoSettled />,
      );
      const box = document.querySelector<HTMLElement>('[data-title-box]');
      expect(box?.getAttribute('data-hero-title')).toBe('logo');
      expect(box?.style.height).toBe('140px');

      // Error switches cleanly to typographic fallback title
      const img = document.querySelector<HTMLImageElement>('[data-hero-logo]')!;
      fireEvent.error(img);
      expect(box?.getAttribute('data-hero-title')).toBe('text');
      expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Heat');

      // Missing logo renders typographic title immediately when settled
      rerender(<ClearLogoSlot logoUrl={null} title="Jaws" logoSettled />);
      expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Jaws');
    } finally {
      if (desc) Object.defineProperty(HTMLImageElement.prototype, 'complete', desc);
      else delete (HTMLImageElement.prototype as unknown as { complete?: unknown }).complete;
      if (nwDesc) Object.defineProperty(HTMLImageElement.prototype, 'naturalWidth', nwDesc);
      else delete (HTMLImageElement.prototype as unknown as { naturalWidth?: unknown }).naturalWidth;
    }
  });

  it('HeroArtworkLayer marks cached complete hero images as loaded on repeat opens', () => {
    const desc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'complete');
    const nwDesc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'naturalWidth');
    Object.defineProperty(HTMLImageElement.prototype, 'complete', { configurable: true, get: () => true });
    Object.defineProperty(HTMLImageElement.prototype, 'naturalWidth', { configurable: true, get: () => 1280 });

    try {
      render(
        <DetailSheet
          name="MovieDetailModal"
          open
          phase="entering"
          composed={false}
          paletteColors={SAMPLE_SEED.paletteColors!}
          heroArtworkUrl="https://cdn.example/cached-hero.jpg"
          onClose={vi.fn()}
          scrollRef={{ current: null }}
        >
          {() => null}
        </DetailSheet>,
      );
      const hero = document.querySelector<HTMLElement>('[data-sheet-layer="hero"]');
      expect(hero?.getAttribute('data-backdrop-loaded')).toBe('true');
    } finally {
      if (desc) Object.defineProperty(HTMLImageElement.prototype, 'complete', desc);
      else delete (HTMLImageElement.prototype as unknown as { complete?: unknown }).complete;
      if (nwDesc) Object.defineProperty(HTMLImageElement.prototype, 'naturalWidth', nwDesc);
      else delete (HTMLImageElement.prototype as unknown as { naturalWidth?: unknown }).naturalWidth;
    }
  });
});

describe('Phase 1 -> Phase 3 staged hydration & exit state preservation', () => {
  it('Phase 1 renders metadata immediately at t=0ms while Phase 3 stays unmounted until sheet settle + detailData', async () => {
    vi.useFakeTimers();
    let resolveMovie!: (r: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        if (String(u).includes('/api/movie/603')) {
          return new Promise<Response>((res) => {
            resolveMovie = res;
          });
        }
        if (String(u).includes('/api/clearlogo/')) return Promise.resolve(json({ clearlogo_url: SAMPLE_SEED.clearLogoUrl }));
        if (String(u).includes('/api/plex/lookup')) return Promise.resolve(json({ owned: false }));
        return Promise.resolve(json({}));
      }),
    );

    const onClose = vi.fn();
    render(<MovieDetailModal tmdbId={603} seed={SAMPLE_SEED} onClose={onClose} />);

    // t = 0ms: Phase 1 metadata row is immediately visible (Year, Runtime, Genres, bordered Content Rating pill)
    const meta = document.querySelector<HTMLElement>('[data-box="meta"]');
    expect(meta?.textContent).toContain('1999');
    expect(meta?.textContent).toContain('2h 16m');
    expect(meta?.textContent).toContain('Action, Sci-Fi');
    expect(document.querySelector('[data-content-rating-pill]')?.textContent).toBe('R');

    // Phase 3 lower stack is UNMOUNTED during slide-up (even before or right after detail arrives)
    expect(document.querySelector('[data-detail-stack]')).toBeNull();

    // Resolve API BEFORE sheet finishes settling -> Phase 3 MUST still wait for isSheetSettled!
    await act(async () => {
      resolveMovie(
        json({
          id: 603,
          title: 'The Matrix',
          release_date: '1999-03-31',
          runtime: 136,
          overview: 'A computer hacker learns about the true nature of reality.',
          genres: [{ name: 'Action' }, { name: 'Sci-Fi' }],
          credits: {
            cast: [{ id: 1, name: 'Keanu Reeves', character: 'Neo' }],
            crew: [{ id: 2, name: 'Lana Wachowski', job: 'Director' }],
          },
          videos: { results: [] },
        }),
      );
      await Promise.resolve();
      await Promise.resolve();
    });

    // Still unmounted before sheet settles
    expect(document.querySelector('[data-detail-stack]')).toBeNull();

    // Advance past enter delay + enter + settle fallback -> Phase 3 mounts together as a single [data-detail-stack]
    await act(async () => {
      await vi.advanceTimersByTimeAsync(
        Math.round(DETAIL_MOTION.enterDelaySec * 1000) + SHEET_MOTION.enterMs + MOTION.dur.settleSlack + 20,
      );
    });

    const stack = document.querySelector('[data-detail-stack]');
    expect(stack).not.toBeNull();
    expect(stack!.textContent).toContain('A computer hacker learns about the true nature of reality.');
    expect(document.querySelector('[data-directed-by]')?.textContent).toContain('Directed by Lana Wachowski');

    // Dismissal via Escape keeps loaded content visible during exit before onClose unmounts it
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(document.querySelector('[data-modal="MovieDetailModal"]')?.getAttribute('data-phase')).toBe('exiting');
    expect(document.querySelector('[data-detail-stack]')).not.toBeNull();
    expect(onClose).not.toHaveBeenCalled();

    // After exit finishes, onClose is called
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SHEET_MOTION.exitMs + 60);
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('TvDetailModal renders Phase 1 TV metadata immediately and Phase 3 with Created by after settle', async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        if (String(u).includes('/api/tv/1396')) {
          return Promise.resolve(
            json({
              id: 1396,
              name: 'Breaking Bad',
              first_air_date: '2008-01-20',
              overview: 'A chemistry teacher turns to cooking meth.',
              number_of_seasons: 5,
              networks: [{ name: 'AMC' }],
              created_by: [{ id: 66633, name: 'Vince Gilligan' }],
              credits: { cast: [{ id: 17419, name: 'Bryan Cranston', character: 'Walter White' }] },
            }),
          );
        }
        if (String(u).includes('/api/tv/seasons/')) return Promise.resolve(json({ success: true, seasons: [] }));
        if (String(u).includes('/api/clearlogo/')) return Promise.resolve(json({ clearlogo_url: null }));
        return Promise.resolve(json({}));
      }),
    );

    const tvSeed: MediaSeed = {
      id: 1396,
      title: 'Breaking Bad',
      year: 2008,
      seasonsCount: 5,
      network: 'AMC',
      contentRating: 'TV-MA',
      hasLogo: false,
      paletteColors: SAMPLE_SEED.paletteColors,
    };

    render(<TvDetailModal tmdbId={1396} seed={tvSeed} onClose={vi.fn()} />);

    const meta = document.querySelector<HTMLElement>('[data-box="meta"]');
    expect(meta?.textContent).toContain('2008');
    expect(meta?.textContent).toContain('5 Seasons');
    expect(meta?.textContent).toContain('AMC');
    expect(document.querySelector('[data-content-rating-pill]')?.textContent).toBe('TV-MA');
    expect(document.querySelector('[data-detail-stack]')).toBeNull();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(
        Math.round(DETAIL_MOTION.enterDelaySec * 1000) + SHEET_MOTION.enterMs + MOTION.dur.settleSlack + 20,
      );
    });

    const stack = document.querySelector('[data-detail-stack]');
    expect(stack).not.toBeNull();
    expect(stack!.textContent).toContain('A chemistry teacher turns to cooking meth.');
    expect(document.querySelector('[data-created-by]')?.textContent).toContain('Created by Vince Gilligan');
  });

  it('DetailStackReveal stays unmounted when ready=false and mounts once ready=true with gentle pacing', () => {
    const { rerender } = render(
      <DetailStackReveal ready={false}>
        <span>Lower stack</span>
      </DetailStackReveal>,
    );
    expect(screen.queryByText('Lower stack')).toBeNull();
    rerender(
      <DetailStackReveal ready>
        <span>Lower stack</span>
      </DetailStackReveal>,
    );
    expect(screen.getByText('Lower stack')).toBeTruthy();
    expect(DETAIL_MOTION.detailRevealSec).toBe(0.82);
    expect(DETAIL_MOTION.detailRevealDelaySec).toBe(0.06);
    expect(DETAIL_MOTION.logoFadeSec).toBe(0.48);
    expect(DETAIL_MOTION.heroFadeSec).toBe(0.6);
  });
});

describe('PWA & Framer Motion hardening', () => {
  it('triggers tactile card tap bounce on openWhenReady and clears it after bounce finishes', async () => {
    vi.useFakeTimers();
    const card = document.createElement('button');
    card.className = 'luma-pressable';
    document.body.appendChild(card);

    const open = vi.fn();
    void openWhenReady('movie', undefined, 603, card, open);
    expect(card.getAttribute('data-tap-bounce')).toBe('true');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(320);
    });
    expect(card.hasAttribute('data-tap-bounce')).toBe(false);
    card.remove();
  });

  it('uses iOS-safe fixed body scroll lock, overscroll-behavior-y: contain, async decoding, and persistent rounded top corners below safe area', async () => {
    vi.useFakeTimers();
    const scrollToSpy = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    Object.defineProperty(window, 'scrollY', { configurable: true, value: 240 });

    const { unmount } = render(
      <DetailSheet
        name="MovieDetailModal"
        open
        phase="entering"
        composed={false}
        paletteColors={SAMPLE_SEED.paletteColors!}
        heroArtworkUrl={SAMPLE_SEED.heroArtworkUrl!}
        onClose={vi.fn()}
        scrollRef={{ current: null }}
      >
        {() => (
          <ClearLogoSlot logoUrl={SAMPLE_SEED.clearLogoUrl} title="The Matrix" logoSettled />
        )}
      </DetailSheet>,
    );

    const dialog = document.querySelector<HTMLElement>('[data-modal="MovieDetailModal"]')!;
    const card = dialog.querySelector<HTMLElement>('[data-sheet-card]')!;
    const scroller = dialog.querySelector<HTMLElement>('[data-sheet-layer="content"]')!;
    const heroImg = dialog.querySelector<HTMLImageElement>('[data-sheet-layer="hero"] img')!;
    const logoImg = dialog.querySelector<HTMLImageElement>('[data-hero-logo]')!;

    // iOS-safe body scroll lock preserves scrollY
    expect(document.documentElement.style.overflow).toBe('hidden');
    expect(document.body.style.overflow).toBe('hidden');
    expect(document.body.style.position).toBe('fixed');
    expect(document.body.style.top).toBe('-240px');
    expect(scroller.style.overscrollBehaviorY).toBe('contain');

    // Non-blocking async decoding on both Hero Artwork and ClearLogo
    expect(heroImg.getAttribute('decoding')).toBe('async');
    expect(logoImg.getAttribute('decoding')).toBe('async');

    // Sheet sits below top safe area and preserves rounded top corners even after settling
    expect(card.className).toContain('luma-bleed-down');
    expect(card.style.position).toBe('absolute');
    expect(card.style.borderTopLeftRadius).toBe(`${SHEET_MOTION.radiusPx}px`);
    expect(card.style.borderTopRightRadius).toBe(`${SHEET_MOTION.radiusPx}px`);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(
        Math.round(DETAIL_MOTION.enterDelaySec * 1000) + SHEET_MOTION.enterMs + MOTION.dur.settleSlack + 20,
      );
    });
    expect(card.style.borderTopLeftRadius).toBe(`${SHEET_MOTION.radiusPx}px`);
    expect(card.style.borderTopRightRadius).toBe(`${SHEET_MOTION.radiusPx}px`);

    unmount();
    expect(document.body.style.position).toBe('');
    expect(document.body.style.overflow).toBe('');
    expect(scrollToSpy).toHaveBeenCalledWith(0, 240);
    Object.defineProperty(window, 'scrollY', { configurable: true, value: 0 });
    scrollToSpy.mockRestore();
  });

  it('Home PosterCard prefetches on pointerDown and sets native touch properties', () => {
    const fetchMock = vi.fn(() => Promise.resolve(json({})));
    vi.stubGlobal('fetch', fetchMock);
    const onOpen = vi.fn();
    render(
      <PosterCard
        card={{
          key: 'tmdb-movie-603',
          type: 'movie',
          title: 'The Matrix',
          subtitle: '1999',
          tmdb_id: 603,
          poster: '/poster.jpg',
          backdrop_path: '/matrix-bg.jpg',
          clearlogo_url: '/matrix-logo.png',
        }}
        onOpen={onOpen}
      />,
    );
    const btn = screen.getByTestId('card-tmdb-movie-603');
    expect(btn.style.touchAction).toBe('manipulation');
    fireEvent.pointerDown(btn);
    expect(fetchMock).toHaveBeenCalled();
    expect(onOpen).not.toHaveBeenCalled();
  });

  it('Phase 3 offline/failed fetch keeps Phase 1 visible and recovers via inline Retry', async () => {
    vi.useFakeTimers();
    let fail = true;
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        if (String(u).includes('/api/movie/603')) {
          if (fail) return Promise.reject(new TypeError('Failed to fetch'));
          return Promise.resolve(
            json({
              id: 603,
              title: 'The Matrix',
              release_date: '1999-03-31',
              runtime: 136,
              overview: 'Recovered overview text.',
              genres: [{ name: 'Action' }],
              credits: { cast: [], crew: [] },
              videos: { results: [] },
            }),
          );
        }
        if (String(u).includes('/api/clearlogo/')) return Promise.resolve(json({ clearlogo_url: null }));
        if (String(u).includes('/api/plex/lookup')) return Promise.resolve(json({ owned: false }));
        return Promise.resolve(json({}));
      }),
    );

    render(<MovieDetailModal tmdbId={603} seed={SAMPLE_SEED} onClose={vi.fn()} />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(
        Math.round(DETAIL_MOTION.enterDelaySec * 1000) + SHEET_MOTION.enterMs + MOTION.dur.settleSlack + 20,
      );
    });

    // Phase 1 metadata remains visible alongside compact inline error + Retry
    expect(document.querySelector('[data-box="meta"]')?.textContent).toContain('1999');
    expect(document.querySelector('[data-detail-error]')).not.toBeNull();
    const retryBtn = screen.getByRole('button', { name: 'Retry' });

    fail = false;
    fireEvent.click(retryBtn);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await vi.advanceTimersByTimeAsync(50);
    });

    expect(document.querySelector('[data-detail-error]')).toBeNull();
    expect(document.querySelector('[data-detail-stack]')?.textContent).toContain('Recovered overview text.');
  });

  it('swipe-to-dismiss transforms decoupled [data-swipe-wrapper] and never snaps back when phase flips to exiting', () => {
    vi.useFakeTimers();
    const onDismiss = vi.fn();

    function SwipeableSheet({ phase }: { phase: 'visible' | 'exiting' }) {
      const scrollRef = useRef<HTMLDivElement>(null);
      const { handlers } = useSwipeToDismiss({
        scrollRef,
        onDismiss,
        enabled: phase === 'visible',
      });
      return (
        <DetailSheet
          name="MovieDetailModal"
          open={phase !== 'exiting'}
          phase={phase}
          composed
          paletteColors={SAMPLE_SEED.paletteColors!}
          heroArtworkUrl={SAMPLE_SEED.heroArtworkUrl!}
          onClose={onDismiss}
          scrollRef={scrollRef}
          swipeHandlers={handlers}
        >
          {() => <div style={{ height: 1200 }}>Body</div>}
        </DetailSheet>
      );
    }

    const { rerender } = render(<SwipeableSheet phase="visible" />);
    const dialog = document.querySelector<HTMLElement>('[data-modal="MovieDetailModal"]')!;
    const wrapper = dialog.querySelector<HTMLElement>('[data-swipe-wrapper]')!;
    const scroller = dialog.querySelector<HTMLElement>('[data-sheet-layer="content"]')!;

    // Drag down smoothly past threshold -> transforms [data-swipe-wrapper]
    fireEvent.touchStart(scroller, { touches: [{ clientX: 150, clientY: 100 }] });
    vi.advanceTimersByTime(30);
    fireEvent.touchMove(scroller, { touches: [{ clientX: 150, clientY: 320 }] });
    expect(wrapper.style.transform).toContain('translate3d(0,');

    // Flick release -> continues off-screen and marks data-swipe-dismissed="true"
    fireEvent.touchEnd(scroller);
    expect(dialog.getAttribute('data-swipe-dismissed')).toBe('true');
    const dismissedTransform = wrapper.style.transform;
    expect(dismissedTransform).toContain('translate3d(0,');

    // Advance past outMs -> onDismiss fires, parent flips phase to 'exiting' (enabled -> false)
    act(() => {
      vi.advanceTimersByTime(SHEET_MOTION.exitMs + 50);
    });
    expect(onDismiss).toHaveBeenCalledTimes(1);

    // Re-rendering with phase="exiting" must NOT snap wrapper back to translate3d(0, 0, 0)
    rerender(<SwipeableSheet phase="exiting" />);
    expect(wrapper.style.transform).toBe(dismissedTransform);
  });

  it('portaled detail overlays (Add to Watchlist sheet, Trailer, Sources, Similar) stack strictly above DetailSheet', () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(json({ profiles: [{ id: 1, name: 'HD-1080p', is_default: true }] }))));

    const { container } = render(
      <MobileUpgradeSheet
        title="Digger"
        year={2026}
        tmdbId={1248832}
        inRadarr={false}
        onClose={() => {}}
        onAdded={() => {}}
        useNativeWatchlist
      />,
    );
    const upgradeFixed = container.querySelector<HTMLElement>('.luma-fullscreen.luma-bleed');
    expect(upgradeFixed).not.toBeNull();
    expect(Number(upgradeFixed!.style.zIndex)).toBeGreaterThan(MOTION.z.sheet);

    const { unmount: unmountTrailer } = render(<TrailerModal title="Digger" youtubeKey="abc123" onClose={() => {}} />);
    const trailerFixed = Array.from(document.body.querySelectorAll<HTMLElement>('.luma-fullscreen.luma-bleed'))
      .find((el) => el !== upgradeFixed);
    expect(trailerFixed).toBeDefined();
    expect(Number(trailerFixed!.style.zIndex)).toBeGreaterThan(MOTION.z.sheet);
    unmountTrailer();

    // SourcesPanel and SimilarPanel also portal above MOTION.z.sheet
    for (const rel of ['MovieDetailModal/SourcesPanel.tsx', 'MovieDetailModal/SimilarPanel.tsx']) {
      const src = readFileSync(resolve(process.cwd(), 'src/components/media', rel), 'utf8');
      expect(src).toContain('MOTION.z.sheetNested');
      expect(src).not.toMatch(/zIndex[=:\s{]+200\b/);
    }
  });
});
