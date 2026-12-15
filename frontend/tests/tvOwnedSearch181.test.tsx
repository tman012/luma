/** v181: the TV views' search finds only your own shows. */
process.env.TZ = 'America/New_York';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TvLibrarySettings } from '@/components/library/TvLibrarySettings';
import { ownedMatches } from '@/components/library/TvSearch';
import type { Show } from '@/components/library/tvLibraryApi';

const res = (body: unknown, status = 200) => ({ ok: status < 300, status, json: async () => body }) as Response;
const TV = { id: 'p_0000aaaa', name: 'TV', path: '/media/TV', status: 'ok' };
const show = (id: number, title: string, extra: Partial<Show> = {}): Show => ({
  id, tmdb_id: 1000 + id, title, year: 2020, path_id: TV.id, path_name: 'TV', folder: title, poster_path: null, monitored: true,
  files: 1, episodes: 10, linked: 1, mismatch: 0, unrecognized: 0, aired: 10, have: 4, continuing: true,
  monitor: 'all', monitor_new_seasons: 'all', profile_id: 1, series_type: 'standard', season_folder: true, ...extra,
});
const SHOWS = [show(1, 'Severance'), show(2, 'The Bear', { monitored: false, monitor: 'none', profile_id: 2 }), show(3, 'Dark', { series_type: 'anime' }),
  show(4, 'Slow Horses')];
const calls: { url: string; method: string; body: unknown }[] = [];
beforeEach(() => {
  calls.length = 0;
  localStorage.clear();
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
    const url = String(u); const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    if (url === '/api/settings/tv') return res({ paths: [TV], upgrades: { mode: 'keep_both' }, rescan_interval_h: 6 });
    if (url === '/api/settings/tv/libraries') return res({ selected: [TV.id], libraries: [{ ...TV, selected: true }] });
    if (url === '/api/settings/tv/library') return res({ shows: SHOWS, unmatched: [], scan: { running: false, error: null, last_scan: null } });
    if (url.startsWith('/api/settings/tv/calendar')) return res({ start: '2026-10-18', days: 7, libraries: 1, refreshed_at: null, episodes: [] });
    return res({ error: 'Not found' }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Calendar toolbar search', () => {
  it('finds only your own shows (no TMDB or TVDB lookup); a result opens the show page', async () => {
    render(<MemoryRouter initialEntries={['/settings/tv?view=series']}><TvLibrarySettings /></MemoryRouter>);
    const field = await screen.findByTestId('tv-search') as HTMLInputElement;
    expect(field.placeholder).toBe('Search your shows');
    await waitFor(() => expect(calls.some(c => c.url === '/api/settings/tv/library')).toBe(true));
    fireEvent.change(field, { target: { value: 'se' } });
    const rows = await screen.findAllByTestId('tv-owned-row');
    expect(rows.map(r => r.getAttribute('data-show-id'))).toEqual(['1', '4']);                 // Severance, Slow Horses (hor-SE-s)
    expect(screen.queryByTestId('tv-add')).toBeNull();
    fireEvent.change(field, { target: { value: 'Severance Pay' } });
    expect((await screen.findByTestId('tv-search-empty')).textContent).toBe('No shows');      // unowned: nothing
    fireEvent.change(field, { target: { value: 'bear' } });
    fireEvent.keyDown(field, { key: 'ArrowDown' });
    fireEvent.keyDown(field, { key: 'Enter' });
    // v182: a result opens the show's detail page
    await waitFor(() => expect(calls.some(c => c.url === '/api/settings/tv/shows/2/detail')).toBe(true));
    expect(document.querySelector('[data-testid^="tv-detail"]')).toBeTruthy();
    expect(field.value).toBe('');
    await new Promise(r => setTimeout(r, 300));                                                // past the debounce
    expect(calls.filter(c => /\/find|\/search|tmdb|tvdb/i.test(c.url))).toEqual([]);
  });

  it('ranks exact and prefix matches first, ignores a leading The and punctuation', () => {
    const s = [show(1, 'The Office'), show(2, 'Office Space'), show(3, 'Back Office'), show(4, 'S.W.A.T.')];
    expect(ownedMatches(s, 'office').map(x => x.id)).toEqual([1, 2, 3]);
    expect(ownedMatches(s, 'swat').map(x => x.id)).toEqual([4]);
    expect(ownedMatches(s, 'o')).toEqual([]);
  });
});
