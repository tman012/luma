/** v165 (Designer polish): the Downloads section. */
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ authenticated: true, loading: false, implicit: false, logout: vi.fn(), user: { id: 1, name: 'taylor', is_admin: true } }) }));
import { LibraryPathsSettings } from '@/components/library/LibraryPathsSettings';

describe('Downloads section (v320)', () => {
  beforeEach(() => {
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: false, media: q,
      addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {}, onchange: null, dispatchEvent: () => false }));
    const res = (b: unknown) => ({ ok: true, status: 200, json: async () => b }) as Response;
    vi.stubGlobal('fetch', vi.fn(async (u: string) => {
      const url = String(u);
      if (url.endsWith('/api/settings/library-paths')) return res({ paths: [], rules: [], fallback_path_id: null, path_map: [], transfer: 'copy',
        downloads: { path: '/downloads', status: 'ok' },
        failed: [{ hash: 'f'.repeat(40), title: 'Heat (1995)', since: 1, reason: 'no_space' }],
        not_found: [{ title: 'Ronin', since: 1 }] });
      if (url.endsWith('/api/settings/tv/downloads')) return res({ failed: [
        { hash: '1'.repeat(40), name: 'Severance', state: 'failed', error: 'insufficient space', at: 1, retry: true }] });
      return res({});
    }));
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('shows only the Downloads folder control — no history rows', async () => {
    render(<LibraryPathsSettings />);
    const box = await screen.findByTestId('lp-downloads');
    expect((within(box).getByTestId('lp-downloads-path') as HTMLInputElement).value).toBe('/downloads');
    expect(within(box).queryByTestId('lp-tv-job')).toBeNull();
    expect(within(box).queryByTestId('lp-failed')).toBeNull();
    expect(within(box).queryByTestId('lp-not-found')).toBeNull();
  });
});
