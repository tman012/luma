/** Mobile Home Libraries button + full LibraryBrowseSheet workflow tests. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const openMovie = vi.fn();
const openTv = vi.fn();
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ implicit: false, authenticated: true }) }));
vi.mock('@/contexts/ModalHostContext', () => ({
  useModalHost: () => ({ openMovie, openTv, openPerson: vi.fn(), registerBackHandler: vi.fn() }),
}));

import { HomePills } from '@/components/home/HomePills';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => {
  openMovie.mockReset();
  openTv.mockReset();
  sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('Home Libraries button & LibraryBrowseSheet', () => {
  it('opens from the Home Libraries pill, switches libraries, sorts, filters, paginates, and opens movie/TV detail sheets', async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const u = String(url);
        calls.push(u);
        if (u.includes('/api/storage/downloads')) {
          return json({ path: '/downloads', available: true, total_bytes: 1000, used_bytes: 500, free_bytes: 500 });
        }
        if (u.includes('/api/library/sections')) {
          return json({
            sections: [
              { id: '2', title: 'Movies', type: 'movie', enabled: true },
              { id: '3', title: 'TV Shows', type: 'show', enabled: true },
            ],
          });
        }
        if (u.includes('/api/library/browse/2')) {
          if (u.includes('q=heat')) {
            return json({
              section: { id: '2', title: 'Movies', type: 'movie' },
              items: [{ key: '21', type: 'movie', title: 'Heat', subtitle: '1995', poster: '/api/img/plex?url=%2Fthumb%2F21&w=300', tmdb_hint: 949 }],
              total: 1,
              offset: 0,
              limit: 60,
              has_more: false,
            });
          }
          if (u.includes('offset=1')) {
            return json({
              section: { id: '2', title: 'Movies', type: 'movie' },
              items: [{ key: '22', type: 'movie', title: 'Dune', subtitle: '2021', poster: '/api/img/plex?url=%2Fthumb%2F22&w=300', tmdb_hint: 438631 }],
              total: 2,
              offset: 1,
              limit: 60,
              has_more: false,
            });
          }
          return json({
            section: { id: '2', title: 'Movies', type: 'movie' },
            items: [{ key: '21', type: 'movie', title: 'Heat', subtitle: '1995', poster: '/api/img/plex?url=%2Fthumb%2F21&w=300', tmdb_hint: 949 }],
            total: 2,
            offset: 0,
            limit: 60,
            has_more: true,
          });
        }
        if (u.includes('/api/library/browse/3')) {
          return json({
            section: { id: '3', title: 'TV Shows', type: 'show' },
            items: [{ key: '31', type: 'show', title: 'Severance', subtitle: '2022', poster: '/api/img/plex?url=%2Fthumb%2F31&w=300', tmdb_hint: 95396 }],
            total: 1,
            offset: 0,
            limit: 60,
            has_more: false,
          });
        }
        return json({});
      }),
    );

    render(<MemoryRouter><HomePills /></MemoryRouter>);
    fireEvent.click(screen.getByTestId('pill-libraries'));

    // Sheet opens and loads first library (Movies)
    await waitFor(() => expect(screen.getByTestId('library-card-21')).toBeTruthy());
    expect(screen.getByTestId('library-total').textContent).toContain('2 titles');

    // Load more appends page 2
    fireEvent.click(screen.getByTestId('library-load-more'));
    await waitFor(() => expect(screen.getByTestId('library-card-22')).toBeTruthy());

    // Sort change passes sort=titleSort:asc
    fireEvent.click(screen.getByTestId('library-sort-titleSort:asc'));
    await waitFor(() => expect(calls.some(u => u.includes('/api/library/browse/2') && u.includes('sort=titleSort%3Aasc'))).toBe(true));

    // Filter input queries q=heat after debounce
    fireEvent.change(screen.getByTestId('library-filter-input'), { target: { value: 'heat' } });
    await waitFor(() => expect(calls.some(u => u.includes('q=heat'))).toBe(true));

    // Tap movie card -> opens MovieDetailModal with ratingKey + tmdbId + seed
    fireEvent.click(screen.getByTestId('library-card-21'));
    await waitFor(() => expect(openMovie).toHaveBeenCalledTimes(1));
    expect(openMovie.mock.calls[0]![0]).toMatchObject({
      ratingKey: 21,
      tmdbId: 949,
      seed: expect.objectContaining({ title: 'Heat', year: 1995 }),
    });

    // Switch to TV Shows tab and tap a show -> opens TvDetailModal
    fireEvent.click(screen.getByTestId('library-tab-3'));
    await waitFor(() => expect(screen.getByTestId('library-card-31')).toBeTruthy());
    fireEvent.click(screen.getByTestId('library-card-31'));
    await waitFor(() => expect(openTv).toHaveBeenCalledTimes(1));
    expect(openTv.mock.calls[0]![0]).toMatchObject({
      ratingKey: 31,
      tmdbId: 95396,
      seed: expect.objectContaining({ title: 'Severance', year: 2022 }),
    });
  });
});
