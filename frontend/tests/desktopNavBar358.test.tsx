/** v358 desktop top nav, Direction B "Violet Glass Bar": one glass bar, five labeled segments that go straight
 * to their page (no menu), a search modal, hidden on every Settings route, desktop only, no logo/avatar overlap. */
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  BAR, DENSITY, DESKTOP_DESTINATIONS, DesktopDock, HEADER, barAvailable, barBox, barDensity, barWidth,
  desktopDestActive, desktopDestinations, dockCss, dockVisible, headerEdges,
} from '@/components/home/DesktopDock';
import { CLOSE_SYMBOL, DOCK_SYMBOLS, symbolPath } from '@/assets/desktop-nav/symbols';
import { MINIMAL_ROUTES, minimalRouteExists } from '@/minimalRoutes';

const src = (f: string) => readFileSync(resolve(__dirname, '../src/' + f), 'utf8');
const symbolsDir = resolve(__dirname, '../src/assets/desktop-nav/symbols');
const names = () => [...screen.getByTestId('desktop-dock').querySelectorAll('button, a')].map(el => el.textContent);

afterEach(() => {
  cleanup();
  delete window.__LUMA_MINIMAL__;
  window.history.pushState({}, '', '/');
});

describe('icons: Material Symbols Rounded 500, bundled locally with the license', () => {
  it('every bundled file matches SHA256SUMS and the Apache-2.0 license file is kept', () => {
    const sums = readFileSync(resolve(symbolsDir, 'SHA256SUMS'), 'utf8').trim().split('\n').map(l => l.split(/\s+/) as [string, string]);
    expect(sums.map(([, f]) => f).sort()).toEqual(readdirSync(symbolsDir).filter(f => f !== 'SHA256SUMS').sort());
    for (const [hex, f] of sums) expect(createHash('sha256').update(readFileSync(resolve(symbolsDir, f))).digest('hex')).toBe(hex);
    const license = readFileSync(resolve(symbolsDir, 'LICENSE'), 'utf8');
    expect(license).toContain('Apache License');
    expect(license).toContain('Version 2.0, January 2004');
  });

  it('search, video_library, explore, calendar_month and bookmark: the outlined path, and the FILL 1 path of the same symbol', () => {
    const file = (n: string) => symbolPath(readFileSync(resolve(symbolsDir, `${n}.svg`), 'utf8'));
    expect(Object.entries(DOCK_SYMBOLS).map(([id, s]) => [id, s.name])).toEqual([
      ['search', 'search'], ['libraries', 'video_library'], ['explore', 'explore'], ['calendar', 'calendar_month'], ['watchlist', 'bookmark'],
    ]);
    for (const s of Object.values(DOCK_SYMBOLS)) {
      expect(s.outline).toBe(file(s.name));
      expect(s.fill).toBe(s.name === 'search' ? file('search') : file(`${s.name}-fill`));
      if (s.name !== 'search') expect(s.fill).not.toBe(s.outline);
    }
    expect(CLOSE_SYMBOL).toBe(file('close'));
  });

  it('nothing is fetched from a CDN or a font host at runtime, and the raster tiles are gone', () => {
    const all = [dockCss, src('components/home/DesktopDock.tsx'), src('assets/desktop-nav/symbols.ts'), readFileSync(resolve(__dirname, '../index.html'), 'utf8')].join('\n');
    expect(all).not.toMatch(/fonts\.googleapis|fonts\.gstatic|cdn\.jsdelivr|unpkg\.com|@import|url\(/);
    expect(readdirSync(resolve(__dirname, '../src/assets/desktop-nav')).sort()).toEqual(['SOURCES.md', 'symbols', 'symbols.ts']);
    expect(src('components/home/DesktopDock.tsx')).not.toMatch(/\.png|<img|DOCK_ICONS/);
  });
});

describe('Direction B tokens', () => {
  it('56px bar, radius 28, centered on y=52; 46px segments; 22px icons; 600-weight 15px labels in the app font', () => {
    expect(BAR).toMatchObject({ h: 56, r: 28, cy: 52, top: 24, pad: 5, seg: 46, segR: 23, icon: 22, labelSize: 15, labelWeight: 600 });
    expect(BAR.top + BAR.h / 2).toBe(BAR.cy);
    expect(BAR.pad * 2 + BAR.seg).toBe(BAR.h);
    expect(dockCss).toContain('.vgb{position:fixed;z-index:56;top:24px;left:50%;transform:translateX(-50%);height:56px;');
    expect(dockCss).toContain('border-radius:28px');
    expect(dockCss).toContain('font-size:15px;font-weight:600');
    expect(dockCss).toContain('letter-spacing:.1px');
    expect(dockCss).toContain('color:rgba(255,255,255,.92)');
    expect(dockCss).toContain('padding:0 var(--vgb-pad-r) 0 var(--vgb-pad-l)');
    expect(DENSITY.full).toEqual({ padL: 14, padR: 18, gap: 2, iconGap: 8 });
    expect(dockCss).toContain('font-family:-apple-system, BlinkMacSystemFont, "SF Pro Text"');
    expect(dockCss).not.toMatch(/Inter|Material Symbols/);
    expect(dockCss).toContain('.vgb-ico{position:relative;flex:none;width:22px;height:22px;');
  });

  it('glass: blur 24 saturate 1.6 over navy .56 with a violet sheen and a 1px lavender edge; nothing baked in', () => {
    expect(dockCss).toContain('backdrop-filter:blur(24px) saturate(1.6)');
    expect(dockCss).toContain('-webkit-backdrop-filter:blur(24px) saturate(1.6)');
    expect(BAR.fill).toBe('rgba(21,16,42,.56)');
    expect(dockCss).toContain(`background:${BAR.sheen},rgba(21,16,42,.56)`);
    expect(BAR.sheen).toBe('linear-gradient(180deg,rgba(150,132,255,.16),rgba(150,132,255,0) 70%)');
    expect(BAR.edge).toBe('rgba(196,186,255,.30)');
    expect(dockCss).toContain('box-shadow:0 8px 24px rgba(8,4,24,.36),inset 0 1px 0 rgba(255,255,255,.26),inset 0 0 0 1px rgba(196,186,255,.30);');
    expect(dockCss).not.toContain('url(');
  });

  it('current pill violet .80 to blue .76; hover white .10 over navy .26; pressed a darker inset', () => {
    expect(dockCss).toContain('background:linear-gradient(180deg,rgba(255,255,255,.14),rgba(255,255,255,0) 70%),linear-gradient(135deg,rgba(104,64,232,.80),rgba(37,99,235,.76));');
    expect(dockCss).toContain('box-shadow:0 4px 12px rgba(60,40,190,.40),inset 0 1px 0 rgba(255,255,255,.45),inset 0 0 0 1px rgba(214,206,255,.55);');
    expect(dockCss).toContain('background:linear-gradient(rgba(255,255,255,.10),rgba(255,255,255,.10)),rgba(21,16,42,.26)');
    expect(dockCss).toContain('.vgb-item:hover::before{opacity:1}');
    expect(dockCss).toContain('box-shadow:inset 0 0 0 1px rgba(255,255,255,.24);');
    expect(dockCss).toMatch(/\.vgb-item:active::before[^{]*\{opacity:1;background:rgba\(10,6,28,\.34\);\s*box-shadow:inset 0 2px 5px rgba\(0,0,0,\.30\)\}/);
  });

  it('the pill slides (transform and width); reduced motion turns every transition off', () => {
    expect(dockCss).toMatch(/\.vgb-pill\{[^}]*transition:transform var\(--m-dur-standard, 240ms\)[^}]*width var\(--m-dur-standard, 240ms\)/);
    expect(dockCss).toContain('@media (prefers-reduced-motion: reduce){.vgb-pill,.vgb-pill[data-instant="true"],.vgb-item,.vgb-item::before{transition:none}}');
    expect(dockCss).not.toMatch(/animation:|bounce|scale\(/);
  });

  it('a visible keyboard focus ring in the bar\'s violet/blue, outside the segment and not clipped', () => {
    expect(dockCss).toContain('.vgb-item:focus-visible{outline:2px solid #ede9fe;outline-offset:2px;box-shadow:0 0 0 4px rgba(21,16,42,.72),0 0 0 7px rgba(99,102,241,.78)}');
    expect(dockCss).toContain('overflow:visible');
    expect(dockCss).not.toMatch(/\.vgb-item:focus\{/);
  });
});

describe('narrow desktop: measured fit, never over the logo or the avatar', () => {
  // Label widths (px) at 15px/600: Chrome on Linux as measured, and two wider sets for other system fonts.
  const MEASURED = [51, 66, 56, 68, 71];
  const WIDE = MEASURED.map(w => Math.ceil(w * 1.12));
  const HUGE = MEASURED.map(w => Math.ceil(w * 1.6));

  it('bar width is the sum of what the CSS draws at each density', () => {
    expect(barWidth('full', MEASURED)).toBe(2 * 5 + 4 * 2 + 5 * (14 + 18 + 22 + 8) + 312);
    expect(barWidth('tight', MEASURED)).toBe(2 * 5 + 4 * 2 + 5 * (2 * 8 + 22 + 6) + 312);
    expect(barWidth('icons', MEASURED)).toBe(2 * 5 + 4 * 4 + 5 * 46);
    expect(barWidth('full', MEASURED)).toBeGreaterThan(630);
    expect(barWidth('full', MEASURED)).toBeLessThan(650);          // about 640px
    expect(barWidth('icons', [51, 66, 68])).toBe(2 * 5 + 2 * 4 + 3 * 46);
    for (const d of ['full', 'tight', 'icons'] as const) {
      expect(dockCss).toContain(`--vgb-pad-l:${DENSITY[d].padL}px;--vgb-pad-r:${DENSITY[d].padR}px;--vgb-gap:${DENSITY[d].gap}px;--vgb-icon-gap:${DENSITY[d].iconGap}px`);
    }
    expect(DENSITY.icons.padL + DENSITY.icons.padR + BAR.icon).toBe(BAR.seg);
  });

  it('the space between the logo and the avatar, less the clearance on both sides of the center', () => {
    const logoRight = HEADER.padLeft + HEADER.logoW;               // 44 + 916 * 64 / 416
    expect(logoRight).toBeCloseTo(184.92, 1);
    expect(barAvailable(1440, logoRight, 1440 - 108)).toBeCloseTo(1440 - 2 * (logoRight + BAR.clearance), 5);
    expect(barAvailable(1440, 100, 1140)).toBe(2 * (1140 - 720 - BAR.clearance));   // the nearer side decides
    expect(barAvailable(300, 185, 192)).toBe(0);
  });

  it('labels when they fit, then tighter spacing, then icons only', () => {
    expect(barDensity(barWidth('full', MEASURED), MEASURED)).toBe('full');
    expect(barDensity(barWidth('full', MEASURED) - 1, MEASURED)).toBe('tight');
    expect(barDensity(barWidth('tight', MEASURED) - 1, MEASURED)).toBe('icons');
    expect(barDensity(0, MEASURED)).toBe('icons');
  });

  it.each([1024, 1180, 1280, 1440, 1920])('at %ipx the centered bar clears the logo and the avatar for every font width', (vw) => {
    for (const labels of [MEASURED, WIDE, HUGE]) {
      const { logoRight, avatarLeft } = headerEdges(vw);
      const density = barDensity(barAvailable(vw, logoRight, avatarLeft), labels);
      const box = barBox(vw, barWidth(density, labels));
      expect(box.left - logoRight).toBeGreaterThanOrEqual(BAR.clearance);
      expect(avatarLeft - box.right).toBeGreaterThanOrEqual(BAR.clearance);
      expect((box.left + box.right) / 2).toBe(vw / 2);
      expect([box.top, box.bottom, box.cy]).toEqual([24, 80, 52]);
      expect(box.bottom).toBeLessThanOrEqual(20 + 64);             // inside the logo row
    }
  });

  it('1440 and wider keep the labels at full spacing; a wider logo or avatar on screen narrows the bar', () => {
    for (const vw of [1280, 1440, 1920]) {
      const e = headerEdges(vw);
      expect(barDensity(barAvailable(vw, e.logoRight, e.avatarLeft), MEASURED)).toBe('full');
    }
    const rect = (left: number, right: number) => ({ left, right, width: right - left });
    expect(headerEdges(1440, [])).toEqual({ logoRight: HEADER.padLeft + HEADER.logoW, avatarLeft: 1332 });
    expect(headerEdges(1440, [rect(44, 400), rect(1200, 1380)])).toEqual({ logoRight: 400, avatarLeft: 1200 });
    expect(headerEdges(1440, [rect(44, 44)])).toEqual(headerEdges(1440));       // an image that has not loaded yet
    const wideLogo = headerEdges(1024, [rect(44, 330)]);
    expect(barDensity(barAvailable(1024, wideLogo.logoRight, wideLogo.avatarLeft), MEASURED)).toBe('icons');
  });

});

describe('controls', () => {



  it('Search dispatches open-search unless a caller handles it', () => {
    const seen: Event[] = [];
    const on = (e: Event) => { seen.push(e); };
    window.addEventListener('open-search', on);
    const { unmount } = render(<DesktopDock pathname="/" />);
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    expect(seen).toHaveLength(1);
    unmount();
    const custom = vi.fn();
    render(<DesktopDock pathname="/" onSearch={custom} />);
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    expect(custom).toHaveBeenCalledTimes(1);
    expect(seen).toHaveLength(1);
    window.removeEventListener('open-search', on);
  });

});

describe('current page', () => {
  const current = () => [...screen.getByTestId('desktop-dock').querySelectorAll('[aria-current]')].map(el => el.textContent);
  it('Home selects nothing and the pill is hidden', () => {
    render(<DesktopDock pathname="/" />);
    expect(current()).toEqual([]);
    expect(screen.getByTestId('desktop-dock').querySelector('[data-current]')).toBeNull();
    expect(screen.getByTestId('dock-pill').dataset.visible).toBe('false');
    expect(screen.getByTestId('dock-pill').getAttribute('aria-hidden')).toBe('true');
    expect(screen.getByRole('button', { name: 'Search' }).hasAttribute('aria-current')).toBe(false);
  });



});

describe('not on Settings', () => {
  const SETTINGS = ['/settings', '/settings/', '/settings/home-screen', '/settings/rooms', '/settings/connectors', '/settings/notifications',
    '/settings/trackers', '/settings/library-paths', '/settings/movies', '/settings/tv', '/settings/tv/', '/settings/tv/settings',
    '/settings/automation', '/settings/libraries', '/settings/plex'];
  const SHOWN = ['/', '', '/browse', '/explore', '/watchlist', '/settingsx', '/my-settings'];

  it('dockVisible: false for every Settings route, /settings/tv (Calendar) included; true everywhere else', () => {
    for (const p of SETTINGS) expect([p, dockVisible(p)]).toEqual([p, false]);
    for (const p of SHOWN) expect([p, dockVisible(p)]).toEqual([p, true]);
  });

  it.each(SETTINGS)('renders nothing on %s', (path) => {
    const { container } = render(<DesktopDock pathname={path} />);
    expect(screen.queryByTestId('desktop-dock')).toBeNull();
    expect(container.querySelector('nav, .vgb, .vgb-ruler, style')).toBeNull();
  });

  it.each(SHOWN)('renders on %s', (path) => {
    render(<DesktopDock pathname={path} />);
    expect(screen.getByTestId('desktop-dock')).toBeTruthy();
  });

  it('Calendar still goes to /settings/tv; the bar is gone once there and back again on Home', () => {
    render(<DesktopDock />);
    const calendar = screen.getByRole('link', { name: 'Calendar' });
    expect(calendar.getAttribute('href')).toBe('/settings/tv');
    fireEvent.click(calendar);
    expect(window.location.pathname).toBe('/settings/tv');
    expect(screen.queryByTestId('desktop-dock')).toBeNull();
    act(() => { window.history.pushState({}, '', '/'); window.dispatchEvent(new PopStateEvent('popstate')); });
    expect(screen.getByTestId('desktop-dock')).toBeTruthy();
  });

  it('the Settings page does not mount the bar at all (desktop or phone)', () => {
    const settings = src('pages/LibrariesPage.tsx');
    expect(settings).not.toMatch(/DesktopDock|HomeSearchR3|data-desktop-dock/);
  });
});

describe('desktop only: phone navigation is untouched', () => {
  it('the bar is mounted only by the >= 1024px Home, and its CSS turns it off below 1024px', () => {
    const home = src('pages/MinimalHomePage.tsx');
    const kiosk = home.slice(home.indexOf('if (kiosk) {'), home.indexOf('// Startup and a full document refresh'));
    expect(kiosk).toContain('<HomeSearchR3 />');
    const phone = home.slice(home.indexOf('// Startup and a full document refresh'));
    expect(phone).toContain('data-testid="phone-header"');
    expect(phone).toContain('data-testid="search-button"');
    expect(phone).not.toMatch(/DesktopDock|HomeSearchR3/);
    expect(src('components/search/HomeSearchR3.tsx')).toMatch(/<DesktopDock /);
    expect(dockCss).toContain('@media (max-width: 1023.98px){.vgb,.vgb-ruler{display:none}}');
    for (const f of ['components/home/HomePills.tsx', 'components/search/SearchShelf.tsx', 'components/search/MinimalSearchHost.tsx', 'components/mobile/MobilePushBanner.tsx']) {
      expect(src(f)).not.toMatch(/DesktopDock|vgb-/);
    }
  });
});

describe('LUMA_MINIMAL: only destinations with a real page, never a dead button', () => {

  it('desktopDestinations: every one in the full app; on minimal Libraries (the TV Series library) and Calendar', () => {
    expect(desktopDestinations(false).map(d => [d.name, d.href])).toEqual([
      ['Libraries', '/browse'], ['Explore', '/explore'], ['Calendar', '/settings/tv'], ['Watchlist', '/watchlist']]);
    expect(desktopDestinations(true).map(d => [d.name, d.href])).toEqual([
      ['Libraries', '/settings/tv?view=series'], ['Calendar', '/settings/tv']]);
    for (const d of desktopDestinations(true)) expect(minimalRouteExists(d.href)).toBe(true);
    window.__LUMA_MINIMAL__ = true;
    expect(desktopDestinations().map(d => d.id)).toEqual(['libraries', 'calendar']);
  });

  it('the bar draws Search, Libraries and Calendar; Explore and Watchlist are not drawn (no page), not disabled', () => {
    window.__LUMA_MINIMAL__ = true;
    render(<DesktopDock />);
    expect(names()).toEqual(['Search', 'Libraries', 'Calendar']);
    expect(screen.queryByRole('link', { name: 'Explore' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Watchlist' })).toBeNull();
    expect(screen.getByTestId('desktop-dock').querySelector('[disabled], [aria-disabled]')).toBeNull();
    expect([...document.querySelectorAll('.vgb-ruler span')].map(s => s.textContent)).toEqual(['Search', 'Libraries', 'Calendar']);
  });

  it.each([['Libraries', '/settings/tv', '?view=series'], ['Calendar', '/settings/tv', '']])('%s navigates (no silent no-op) to %s%s', (name, path, search) => {
    window.__LUMA_MINIMAL__ = true;
    const before = vi.fn();
    render(<DesktopDock onBeforeNavigate={before} />);
    fireEvent.click(screen.getByRole('link', { name }));
    expect([window.location.pathname, window.location.search]).toEqual([path, search]);
    expect(before).toHaveBeenCalledTimes(1);
  });

  it('no navigation is swallowed any more: the old minimal no-op guard is gone', () => {
    expect(src('components/home/DesktopDock.tsx')).not.toMatch(/desktopDestNavigates|startsWith\('\/settings'\)\) return/);
  });
});
