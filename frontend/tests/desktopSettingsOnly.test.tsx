/** On a computer Luma is only the place to set it up: "/" and anything unknown open Settings, and no Home, search or
 * title popup is mounted. A phone, and a tablet at any width, gets the phone app. */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/contexts/AuthContext', () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => children,
  useAuth: () => ({ authenticated: true, loading: false, implicit: false, user: { id: 1, name: 'a', is_admin: true } }),
}));
vi.mock('@/pages/MinimalHomePage', () => ({ MinimalHomePage: () => <p data-testid="home" /> }));
vi.mock('@/pages/settingsChunk', () => ({ MinimalSettingsPage: () => <p data-testid="settings" />, LibrariesRedirect: () => null, fetchSettingsEarly: () => undefined }));
vi.mock('@/contexts/AppModalHost', () => ({ AppModalHost: ({ children }: { children: React.ReactNode }) => <div data-testid="popups">{children}</div> }));
vi.mock('@/components/search/MinimalSearchHost', () => ({ MinimalSearchHost: () => <p data-testid="search" /> }));
vi.mock('@/components/start/SetupToast', () => ({ SetupToast: () => null }));

import App from '@/App';
import { DESKTOP_QUERY } from '@/hooks/useDesktop';

/** A browser's answer to each part of the query. */
const device = (width: number, mouse: boolean) => vi.stubGlobal('matchMedia', (q: string) => ({
  matches: q.split(' and ').every(part => {
    const min = /min-width: (\d+)px/.exec(part);
    if (min) return width >= Number(min[1]);
    if (/hover: hover|pointer: fine/.test(part)) return mouse;
    return false;
  }),
  addEventListener() {}, removeEventListener() {},
}));
const open = (path: string) => { window.history.replaceState(null, '', path); render(<App />); };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('which Luma a device gets', () => {
  it.each(['/', '/movies', '/?movie=603'])('a computer at %s opens Settings, with no Home, search or popups', async path => {
    device(1440, true);
    open(path);
    await screen.findByTestId('settings');
    await waitFor(() => expect(window.location.pathname).toBe('/settings'));
    for (const id of ['home', 'popups', 'search']) expect(screen.queryByTestId(id)).toBeNull();
  });

  it.each([['a phone', 390, false], ['a tablet, portrait', 834, false], ['a tablet, landscape', 1366, false], ['a narrow window', 800, true]] as const)(
    '%s gets the phone app', async (_name, width, mouse) => {
      device(width, mouse);
      open('/');
      await screen.findByTestId('home');
      expect(screen.getByTestId('popups')).toBeTruthy();
      expect(screen.getByTestId('search')).toBeTruthy();
      expect(window.location.pathname).toBe('/');
    });

  it('index.html fetches the first page\'s logo by the same rule', async () => {
    const { readFileSync } = await import('node:fs');
    const html = readFileSync('index.html', 'utf8');
    expect(html).toContain(`luma_wordmark.webp" media="${DESKTOP_QUERY}"`);
    expect(html).toContain(`luma_text.webp" media="not all and ${DESKTOP_QUERY}"`);
  });
});
