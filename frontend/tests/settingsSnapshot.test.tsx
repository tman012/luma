/** The Settings list and a section page, as drawn on a phone. */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

const auth = { authenticated: true, loading: false, implicit: false, logout: vi.fn(),
  user: { id: 1, name: 'taylor', is_admin: true } };
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => auth }));
// Layout only: the panels are stubs (their own tests cover them).
vi.mock('@/components/library/LibraryPathsSettings', () => ({ LibraryPathsSettings: () => <div data-testid="lp-stub" /> }));
// v327: Settings > TV takes the shell's title (as Movies); the TV views draw their own tab row, no title.
vi.mock('@/components/library/TvLibrarySettings', () => ({ TvLibrarySettings: () => <div data-testid="tv-stub" /> }));
vi.mock('@/components/settings/SectionTrackersList', () => ({ SectionTrackersList: () => <div data-testid="st-stub" /> }));

import { SettingsPage } from '@/pages/LibrariesPage';

const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body }) as Response;
function setup() {
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: false, media: q,
    addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {},
    onchange: null, dispatchEvent: () => false,
  }));
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (String(url).includes('/api/settings/plex')) return json({ connected: false, server: '' });
    return json({ libraries: [], paths: [], rules: [], fallback_path_id: null, id: '1' });
  }));
}
const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><Routes>
  <Route path="/settings" element={<SettingsPage />} />
  <Route path="/settings/:section" element={<SettingsPage />} />
  <Route path="/settings/:section/*" element={<SettingsPage />} />
</Routes></MemoryRouter>);

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Settings layout', () => {
  it('is unchanged', async () => {
    setup();
    const v = at('/settings');
    await screen.findByTestId('settings-sheet');
    expect(v.container.innerHTML).toMatchSnapshot('phone list');
    v.unmount();
    const w = at('/settings/library-paths');
    await screen.findByRole('heading', { name: 'Library paths' });
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    await new Promise(r => setTimeout(r, 50));
    expect(w.container.innerHTML).toMatchSnapshot('phone library paths');
  });
});
