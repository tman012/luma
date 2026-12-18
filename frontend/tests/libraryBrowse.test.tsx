/** Mobile Home Libraries button + LibraryBrowseSheet (dropdown picker & A–Z slider) tests. */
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
import { endSheetPriority } from '@/loading/sheetPriority';
import { _resetModalPrefetch } from '@/services/modalPrefetch';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => {
  openMovie.mockReset();
  openTv.mockReset();
  endSheetPriority();
  _resetModalPrefetch();
  sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('Home Libraries button & LibraryBrowseSheet', () => {
  it('uses a dropdown library picker, supports A–Z slider jumping & scrubbing, filtering, pagination, and modal open', async () => {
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
        if (u.includes('/api/library/filters/')) {
          return json({
            genres: [
              { id: '49', title: 'Action' },
              { id: '94', title: 'Comedy' },
            ],
            years: [2026, 2010, 1995],
          });
        }
        if (u.includes('/api/library/browse/2')) {
          if (u.includes('q=heat')) {
            return json({
              section: { id: '2', title: 'Movies', type: 'movie' },
              items: [{ key: '21', type: 'movie', title: 'Heat', subtitle: '1995', poster: '/api/img/plex?url=%2Fthumb%2F21&w=300', tmdb_hint: 949 }],
              total: 1,
              offset: 0,
              limit: 36,
              has_more: false,
            });
          }
          if (u.includes('offset=188')) {
            // Jump to M (offset=200) preloads 12 lead items (offset=188..199) before M so upward scrolling works immediately
            const lead = Array.from({ length: 12 }, (_, idx) => ({
              key: String(188 + idx),
              type: 'movie',
              title: `Lead ${idx}`,
              subtitle: '2010',
              poster: null,
            }));
            return json({
              section: { id: '2', title: 'Movies', type: 'movie' },
              items: [
                ...lead,
                { key: '29', type: 'movie', title: 'Machete', subtitle: '2010', poster: '/api/img/plex?url=%2Fthumb%2F29&w=300', tmdb_hint: 23631 },
              ],
              total: 400,
              offset: 188,
              limit: 48,
              has_more: true,
            });
          }
          if (u.includes('sort=titleSort%3Aasc')) {
            return json({
              section: { id: '2', title: 'Movies', type: 'movie' },
              items: [{ key: '21', type: 'movie', title: 'Alien', subtitle: '1979', poster: '/api/img/plex?url=%2Fthumb%2F21&w=300', tmdb_hint: 348 }],
              total: 400,
              offset: 0,
              limit: 60,
              has_more: true,
              letters: [
                { letter: '#', offset: 0, count: 10 },
                { letter: 'A', offset: 10, count: 190 },
                { letter: 'M', offset: 200, count: 200 },
              ],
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

    // Sheet opens with centered dropdown picker (no title count, no close X button) and NO A–Z slider in Recently Added
    await waitFor(() => expect(screen.getByTestId('library-card-21')).toBeTruthy());
    expect(screen.getByTestId('library-picker-trigger').textContent).toContain('Movies');
    expect(screen.queryByTestId('library-total')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Close libraries' })).toBeNull();
    expect(screen.queryByTestId('library-az-slider')).toBeNull();

    // Load more appends page 2
    fireEvent.click(screen.getByTestId('library-load-more'));
    await waitFor(() => expect(screen.getByTestId('library-card-22')).toBeTruthy());

    // Switch to A–Z sort -> fetches with include_index=1 and shows the vertical A–Z slider
    fireEvent.click(screen.getByTestId('library-sort-titleSort:asc'));
    await waitFor(() => expect(screen.getByTestId('library-az-slider')).toBeTruthy());
    expect(calls.some(u => u.includes('sort=titleSort%3Aasc') && u.includes('include_index=1'))).toBe(true);

    // Tap letter M on the A–Z slider -> fetches with lead buffer (offset=188) so upward scrolling into L works immediately
    fireEvent.click(screen.getByTestId('az-letter-M'));
    await waitFor(() => expect(screen.getByTestId('library-card-29')).toBeTruthy());
    expect(calls.some(u => u.includes('offset=188'))).toBe(true);
    expect(screen.getByTestId('library-card-29').getAttribute('data-browse-index')).toBe('200');
    expect(screen.getByTestId('library-card-188').getAttribute('data-browse-index')).toBe('188');
    expect(screen.queryByText(/Starting at/i)).toBeNull();
    expect(screen.queryByText(/Back to top/i)).toBeNull();

    // Multi-select Genre + Year + Rating + Top Rated combine cleanly
    fireEvent.click(screen.getByTestId('library-filter-genre-trigger'));
    fireEvent.click(await screen.findByTestId('genre-option-49'));
    fireEvent.click(screen.getByTestId('genre-option-94'));
    fireEvent.click(screen.getByTestId('library-filter-year-trigger'));
    fireEvent.click(await screen.findByTestId('year-option-2010'));
    fireEvent.click(screen.getByTestId('library-filter-rating-trigger'));
    fireEvent.click(await screen.findByTestId('rating-option-7'));
    fireEvent.click(screen.getByTestId('library-sort-audienceRating:desc'));
    await waitFor(() =>
      expect(
        calls.some(
          u =>
            u.includes('sort=audienceRating%3Adesc') &&
            u.includes('genre=49%2C94') &&
            u.includes('year=2010') &&
            u.includes('min_rating=7'),
        ),
      ).toBe(true),
    );
    // Clear filters restores A–Z slider when switching back to A–Z
    fireEvent.click(screen.getByTestId('library-filter-clear'));
    fireEvent.click(screen.getByTestId('library-sort-titleSort:asc'));
    await waitFor(() => expect(screen.getByTestId('library-az-slider')).toBeTruthy());

    // Touch-scrubbing the A–Z slider shows the large letter loupe tracking finger Y and updates as finger slides
    const slider = screen.getByTestId('library-az-slider');
    vi.spyOn(slider, 'getBoundingClientRect').mockReturnValue({
      top: 0, left: 0, right: 30, bottom: 270, width: 30, height: 270, x: 0, y: 0, toJSON: () => ({}),
    });
    fireEvent.touchStart(slider, { touches: [{ clientY: 15 }] });
    expect(screen.getByTestId('library-az-loupe').textContent).toBe('A');
    fireEvent.touchMove(slider, { touches: [{ clientY: 135 }] });
    expect(screen.getByTestId('library-az-loupe').textContent).toBe('M');
    fireEvent.touchEnd(slider);
    expect(screen.queryByTestId('library-az-loupe')).toBeNull();

    // Filter input hides A–Z slider and queries q=heat after debounce
    fireEvent.change(screen.getByTestId('library-filter-input'), { target: { value: 'heat' } });
    await waitFor(() => expect(calls.some(u => u.includes('q=heat'))).toBe(true));
    expect(screen.queryByTestId('library-az-slider')).toBeNull();

    // Tap movie card -> opens MovieDetailModal with ratingKey + tmdbId + seed
    fireEvent.click(screen.getByTestId('library-card-21'));
    await waitFor(() => expect(openMovie).toHaveBeenCalledTimes(1));
    expect(openMovie.mock.calls[0]![0]).toMatchObject({
      ratingKey: 21,
      tmdbId: 949,
      seed: expect.objectContaining({ title: 'Heat', year: 1995 }),
    });

    // Open dropdown picker -> switch to TV Shows -> closes picker and loads Severance
    fireEvent.click(screen.getByTestId('library-picker-trigger'));
    expect(screen.getByTestId('library-picker-menu')).toBeTruthy();
    fireEvent.click(screen.getByTestId('library-option-3'));
    expect(screen.queryByTestId('library-picker-menu')).toBeNull();
    expect(screen.getByTestId('library-picker-trigger').textContent).toContain('TV Shows');
    await waitFor(() => expect(screen.getByTestId('library-card-31')).toBeTruthy());
    fireEvent.click(screen.getByTestId('library-card-31'));
    await waitFor(() => expect(openTv).toHaveBeenCalledTimes(1));
  });

  it('retries transiently failed poster images and falls back cleanly instead of showing a broken image icon', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const u = String(url);
        if (u.includes('/api/storage/downloads')) {
          return json({ path: '/downloads', available: true, total_bytes: 1000, used_bytes: 500, free_bytes: 500 });
        }
        if (u.includes('/api/library/sections')) {
          return json({ sections: [{ id: '2', title: 'Movies', type: 'movie', enabled: true }] });
        }
        if (u.includes('/api/library/browse/2')) {
          return json({
            section: { id: '2', title: 'Movies', type: 'movie' },
            items: [{ key: '21', type: 'movie', title: 'Heat', subtitle: '1995', poster: '/api/img/plex?url=%2Fthumb%2F21&w=300' }],
            total: 1,
            offset: 0,
            limit: 36,
            has_more: false,
          });
        }
        return json({});
      }),
    );

    render(<MemoryRouter><HomePills /></MemoryRouter>);
    fireEvent.click(screen.getByTestId('pill-libraries'));
    const card = await screen.findByTestId('library-card-21');
    const imgEl = card.querySelector('img')!;
    expect(imgEl.getAttribute('alt')).toBe('');

    // First transient error -> retries automatically with _r=1
    fireEvent.error(imgEl);
    await waitFor(() => expect(card.querySelector('img')?.getAttribute('src')).toContain('_r=1'), { timeout: 1500 });

    // Load succeeds on retry -> fades in to opacity 1
    fireEvent.load(card.querySelector('img')!);
    expect(card.querySelector('img')!.style.opacity).toBe('1');
  });
});
