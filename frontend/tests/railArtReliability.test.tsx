/** Regression tests for the iOS Safari / WebKit missing rail poster art bug:
 *  Live iPhone logs on Recently Released showed cards right at the horizontal lazy-load margin getting
 *  skipped after sheetPriority stripped and restored src/srcset on loading="lazy" <img> elements. */
import { cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  _resetSheetPriority,
  beginSheetPriority,
  endSheetPriority,
} from '@/loading/sheetPriority';
import { PosterCard, ensureCardImage } from '@/components/home/Rails';
import { _resetModalPrefetch } from '@/services/modalPrefetch';

beforeEach(() => {
  _resetSheetPriority();
  _resetModalPrefetch();
});

afterEach(() => {
  cleanup();
  _resetSheetPriority();
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

describe('horizontal rail poster art reliability on WebKit', () => {
  it('sheetPriority restore promotes near-viewport lazy images to loading="eager" before re-attaching src', () => {
    const img = document.createElement('img');
    img.setAttribute('loading', 'lazy');
    img.setAttribute('src', '/api/img/plex?url=%2Flibrary%2Fmetadata%2F94781%2Fthumb%2F1795493671&w=300');
    img.setAttribute(
      'srcset',
      '/api/img/plex?url=%2Flibrary%2Fmetadata%2F94781%2Fthumb%2F1795493671&w=300 300w, /api/img/plex?url=%2Flibrary%2Fmetadata%2F94781%2Fthumb%2F1795493671&w=500 500w',
    );
    Object.defineProperty(img, 'complete', { configurable: true, value: false });
    // Just off the right edge of a 390px viewport (inside WebKit's horizontal lazy margin)
    img.getBoundingClientRect = () =>
      ({ top: 300, bottom: 480, left: 500, right: 620, width: 120, height: 180, x: 500, y: 300, toJSON: () => ({}) });
    document.body.appendChild(img);

    beginSheetPriority();
    expect(img.getAttribute('src')).toBeNull();
    expect(img.hasAttribute('data-sheet-held')).toBe(true);

    endSheetPriority();
    expect(img.hasAttribute('data-sheet-held')).toBe(false);
    expect(img.getAttribute('loading')).toBe('eager');
    expect(img.getAttribute('src')).toContain('94781');
    expect(img.getAttribute('srcset')).toContain('w=500');
  });

  it('PosterCard promotes its lazy poster to eager when entering the IntersectionObserver margin (and after sheet priority ends)', () => {
    let ioCb: IntersectionObserverCallback | null = null;
    class FakeIO {
      constructor(cb: IntersectionObserverCallback) {
        ioCb = cb;
      }
      observe() {}
      disconnect() {}
      unobserve() {}
    }
    vi.stubGlobal('IntersectionObserver', FakeIO);

    render(
      <PosterCard
        card={{
          key: '94781',
          type: 'movie',
          title: 'Street Fighter',
          subtitle: '2026',
          poster: '/api/img/plex?url=%2Flibrary%2Fmetadata%2F94781%2Fthumb%2F1795493671&w=300',
        }}
        onOpen={vi.fn()}
      />,
    );

    const card = document.querySelector<HTMLElement>('[data-testid="card-94781"]')!;
    const img = card.querySelector<HTMLImageElement>('img')!;
    Object.defineProperty(img, 'complete', { configurable: true, value: false });
    expect(img.getAttribute('loading')).toBe('lazy');

    // Simulate scrolling near the card while a sheet open briefly holds page images
    beginSheetPriority();
    ioCb?.([{ isIntersecting: true, target: card } as IntersectionObserverEntry], {} as IntersectionObserver);
    expect(img.hasAttribute('data-sheet-held')).toBe(true);

    endSheetPriority();
    expect(img.hasAttribute('data-sheet-held')).toBe(false);
    expect(img.getAttribute('loading')).toBe('eager');
    expect(img.getAttribute('src')).toContain('94781');
  });

  it('ensureCardImage retries a stalled (complete && naturalWidth === 0) poster image at most once', () => {
    const host = document.createElement('div');
    const img = document.createElement('img');
    img.setAttribute('loading', 'lazy');
    img.setAttribute('src', '/api/img/plex?url=%2Flibrary%2Fmetadata%2F94781%2Fthumb%2F1795493671&w=300');
    Object.defineProperty(img, 'complete', { configurable: true, value: true });
    Object.defineProperty(img, 'naturalWidth', { configurable: true, value: 0 });
    host.appendChild(img);

    const setSpy = vi.spyOn(img, 'setAttribute');
    ensureCardImage(host);
    expect(img.getAttribute('loading')).toBe('eager');
    expect(setSpy).toHaveBeenCalledWith('src', expect.stringContaining('94781'));

    setSpy.mockClear();
    // Second call for the same src must not loop retries
    ensureCardImage(host);
    expect(setSpy).not.toHaveBeenCalledWith('src', expect.anything());
  });
});
