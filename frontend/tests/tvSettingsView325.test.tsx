/** v325 (Taylor): /settings/tv draws the TV views without a desktop logo link or nav bar. */
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

const auth = { authenticated: true, loading: false, implicit: false, logout: vi.fn(),
  user: { id: 1, name: 'taylor', is_admin: true } };
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('@/components/library/TvLibrarySettings', () => ({ TvLibrarySettings: () => <div data-testid="tv-stub" /> }));
vi.mock('@/components/settings/SectionTrackersList', () => ({ SectionTrackersList: () => <div /> }));

import { SettingsPage } from '@/pages/LibrariesPage';

const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body }) as Response;
function setup() {
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: false, media: q,
    addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {},
    onchange: null, dispatchEvent: () => false,
  }));
  vi.stubGlobal('fetch', vi.fn(async (url: string) => String(url).includes('/api/settings/plex')
    ? json({ connected: true, server: 'x', owner: true }) : json({ libraries: [], paths: [], owner: true })));
}
const routes = <Routes>
  <Route path="/" element={<div data-testid="home" />} />
  <Route path="/settings/:section" element={<SettingsPage />} />
  <Route path="/settings/:section/*" element={<SettingsPage />} />
</Routes>;
const at = (path: string) => render(<MemoryRouter initialEntries={['/elsewhere', path]} initialIndex={1}>{routes}</MemoryRouter>);

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('the TV views in Settings', () => {
  it('no desktop logo link and no dock', async () => {
    setup();
    at('/settings/tv');
    await screen.findByTestId('tv-stub');
    expect(screen.queryByTestId('tv-home-link')).toBeNull();
    expect(screen.queryByTestId('desktop-dock')).toBeNull();
  });
});
