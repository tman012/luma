/** v326 (Taylor): desktop TV Calendar: Home's chevron (the shared component, not a copy), no search, no thumbnails. */
import { describe, expect, it, afterEach } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { HomeLogo } from '@/components/home/HomeLogo';

const src = (f: string) => readFileSync(resolve(__dirname, '../src/' + f), 'utf8');
afterEach(cleanup);

describe('v326 desktop TV Calendar clean', () => {
  it('v319: TV views have no chevron and render the shared HomeLogo; Home uses the nav bar (v358: no Settings route does)', () => {
    expect(src('components/search/HomeSearchR3.tsx')).toMatch(/<DesktopDock /);
    expect(src('components/search/HomeSearchR3.tsx')).not.toMatch(/<HomeChevron/);
    const lib = src('pages/LibrariesPage.tsx');
    expect(lib).not.toMatch(/HomeChevron|a1-chev|M7\.4 15\.4/);
    expect(lib).not.toMatch(/DesktopDock/);
    expect(lib).toMatch(/<Link to="\/" aria-label="Home" data-testid="tv-home-link"[^>]*>\s*<HomeLogo data-testid="tv-logo" \/>/);
    expect(lib).toContain("'TV Calendar'");
    const home = src('pages/MinimalHomePage.tsx');
    expect(home).toContain('<HomeLogo />');
    expect(home).not.toContain('data-testid="kiosk-logo"');
  });

  it('HomeLogo is the pure move of Home\'s img: same src, alt, 64px, kiosk-logo test id', () => {
    const { container } = render(<HomeLogo />);
    const img = container.querySelector('img')!;
    expect(img.getAttribute('data-testid')).toBe('kiosk-logo');
    expect(img.getAttribute('alt')).toBe('Luma');
    expect(img.getAttribute('src')).toContain('luma_wordmark.webp');
    expect(img.getAttribute('style')).toBe('height: 64px; width: auto; aspect-ratio: 916 / 416;');   // v360: reserves its box before the art loads (no layout shift under the splash)
    expect(img.getAttribute('draggable')).toBe('false');
  });

  it('week cards have no thumbnail', () => {
    const cal = src('components/library/TvCalendar.tsx');
    const card = cal.slice(cal.indexOf('function GridCard'), cal.indexOf("/** The week-grid card's bottom line"));
    expect(card).not.toMatch(/Poster|poster_path|tv-poster-initial/);
  });
});
