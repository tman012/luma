import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const auth = { implicit: false, authenticated: true, user: { id: 1, name: 'taylor', is_admin: true } };
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => auth }));
const modals = { openMovie: vi.fn(), openTv: vi.fn() };
vi.mock('@/contexts/ModalHostContext', () => ({ useModalHost: () => modals }));

import { HomePills } from '@/components/home/HomePills';
import { setCachedHomePills } from '@/components/home/homeApi';
import { HomeButtonsEditor } from '@/pages/LibrariesPage';
import { MovieWheelSheet } from '@/components/wheel/MovieWheelSheet';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => {
  modals.openMovie.mockReset();
  modals.openTv.mockReset();
  setCachedHomePills(null);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setCachedHomePills(null);
});

describe('Editable Home pills & Popcorn Movie Wheel', () => {
  it('HomePills respects saved order, visibility, and custom labels', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ available: false })));
    setCachedHomePills([
      { id: 'popcorn', title: 'Movie Night', default_title: 'Popcorn', custom_title: 'Movie Night', enabled: true },
      { id: 'rooms', title: 'Rooms', default_title: 'Rooms', enabled: true },
      { id: 'storage', title: 'Storage', default_title: 'Storage', enabled: false },
      { id: 'libraries', title: 'Libraries', default_title: 'Libraries', enabled: false },
      { id: 'activity', title: 'Activity', default_title: 'Activity', enabled: false },
      { id: 'tv-calendar', title: 'TV Calendar', default_title: 'TV Calendar', enabled: false },
    ]);
    render(<MemoryRouter><HomePills /></MemoryRouter>);
    const row = screen.getByTestId('home-pills');
    expect(within(row).getAllByRole('button').map(b => b.textContent)).toEqual(['Movie Night', 'Rooms']);
  });

  it('HomeButtonsEditor reorders, renames, and toggles pills via PUT /api/home/pills', async () => {
    const base = [
      { id: 'storage', title: 'Storage', default_title: 'Storage', enabled: true },
      { id: 'popcorn', title: 'Popcorn', default_title: 'Popcorn', enabled: true },
      { id: 'libraries', title: 'Libraries', default_title: 'Libraries', enabled: true },
    ];
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') {
        const body = JSON.parse(String(init.body));
        return json({
          pills: body.pills.map((p: { id: string; enabled: boolean; custom_title?: string }) => {
            const orig = base.find(x => x.id === p.id)!;
            return {
              ...orig,
              enabled: p.enabled,
              title: p.custom_title || orig.default_title,
              ...(p.custom_title ? { custom_title: p.custom_title } : {}),
            };
          }),
        });
      }
      return json({ pills: base });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<MemoryRouter><HomeButtonsEditor /></MemoryRouter>);
    await waitFor(() => screen.getByTestId('home-buttons-list'));

    // Rename Popcorn -> Spin
    fireEvent.click(screen.getByTestId('rename-pill-popcorn'));
    fireEvent.change(screen.getByTestId('rename-pill-input-popcorn'), { target: { value: 'Spin' } });
    fireEvent.click(screen.getByTestId('rename-pill-save-popcorn'));
    await waitFor(() => expect(screen.getByText('Spin')).toBeTruthy());
    expect(screen.getByText('Default: Popcorn')).toBeTruthy();

    // Toggle Storage off
    fireEvent.click(screen.getByTestId('toggle-pill-storage'));
    await waitFor(() => expect(screen.getByTestId('toggle-pill-storage').getAttribute('aria-checked')).toBe('false'));
    const lastPut = fetchMock.mock.calls.filter(c => c[1]?.method === 'PUT').pop()!;
    expect(JSON.parse(String(lastPut[1]!.body))).toEqual({
      pills: [
        { id: 'storage', enabled: false },
        { id: 'popcorn', enabled: true, custom_title: 'Spin' },
        { id: 'libraries', enabled: true },
      ],
    });
  });

  it('MovieWheelSheet opens as a sheet with Library dropdown, IMDb rating, single-row actor search, and clean wheel with Back arrow', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      const u = String(url);
      if (u.includes('/api/movie-wheel/libraries')) {
        return json({ libraries: [{ id: '2', title: 'Movies' }, { id: '4', title: '4K Movies' }] });
      }
      if (u.includes('/api/movie-wheel/options')) {
        return json({
          ok: true,
          libraries: [{ id: '2', title: 'Movies' }, { id: '4', title: '4K Movies' }],
          section_id: '2',
          library: 'Movies',
          total: 42,
          genres: [{ name: 'Action', n: 18 }, { name: 'Comedy', n: 12 }],
          decades: [{ decade: 2020, n: 15 }, { decade: 1990, n: 9 }],
        });
      }
      if (u.includes('/api/movie-wheel/actors')) {
        return json({ ok: true, actors: [{ key: '55', name: 'Tom Hanks', photo: '' }] });
      }
      if (u.includes('/api/movie-wheel/deal')) {
        return json({
          ok: true,
          section_id: '2',
          library: 'Movies',
          total: 18,
          movies: [
            { rk: '101', title: 'Heat', year: 1995, poster: '/api/img/plex?url=%2Flibrary%2Fmetadata%2F101%2Fthumb%2F1&w=300', cr: 'R', rating: 8.3, genres: ['Action'] },
            { rk: '102', title: 'Inception', year: 2010, poster: '/api/img/plex?url=%2Flibrary%2Fmetadata%2F102%2Fthumb%2F1&w=300', cr: 'PG-13', rating: 8.8, genres: ['Action'] },
          ],
        });
      }
      return json({});
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<MemoryRouter><MovieWheelSheet open onClose={vi.fn()} /></MemoryRouter>);

    // Rendered as a sheet, no mute/music icon, starts with library dropdown unselected
    expect(document.body.querySelector('[data-sheet="MovieWheelSheet"]')).toBeTruthy();
    expect(screen.queryByTestId('wheel-mute')).toBeNull();
    const drop = await screen.findByTestId('wheel-library-dropdown');
    await waitFor(() => expect(drop.hasAttribute('disabled')).toBe(false));
    expect(drop.textContent).toContain('Select a library');

    // Open dropdown and select Movies
    fireEvent.click(drop);
    fireEvent.click(await screen.findByTestId('wheel-lib-2'));

    // Choose Movies rows appear, no shuffle button and no movie count text
    await waitFor(() => expect(screen.getByTestId('wheel-go-spin').hasAttribute('disabled')).toBe(false));
    expect(screen.queryByText(/Shuffle/i)).toBeNull();
    expect(screen.queryByText(/of 18 movies/i)).toBeNull();

    // IMDb Rating filter sends min_rating
    fireEvent.click(screen.getByTestId('wheel-filter-rating'));
    fireEvent.click(screen.getByTestId('wheel-rating-7.5'));
    await waitFor(() => expect(fetchMock.mock.calls.some(c => String(c[0]).includes('min_rating=7.5'))).toBe(true));

    // Actor search: no Anyone button, blurs keyboard on outside pointerDown
    fireEvent.click(screen.getByTestId('wheel-filter-actor'));
    expect(screen.queryByText('Anyone')).toBeNull();
    const input = screen.getByTestId('wheel-actor-input') as HTMLInputElement;
    input.focus();
    expect(document.activeElement).toBe(input);
    fireEvent.pointerDown(screen.getByTestId('wheel-actor-list'));
    expect(document.activeElement).not.toBe(input);
    fireEvent.click(screen.getByTestId('wheel-back'));

    // Advance to Wheel: back arrow present, no Shuffle, no Choose movies, no count text
    fireEvent.click(screen.getByTestId('wheel-go-spin'));
    expect(screen.getByTestId('wheel-step-wheel')).toBeTruthy();
    expect(screen.getByTestId('wheel-spin-hub')).toBeTruthy();
    expect(screen.getByTestId('wheel-back')).toBeTruthy();
    expect(screen.queryByText(/Shuffle/i)).toBeNull();
    expect(screen.queryByText(/Choose movies/i)).toBeNull();
    expect(screen.queryByText(/of 18 movies/i)).toBeNull();

    // Back arrow returns to Choose Movies
    fireEvent.click(screen.getByTestId('wheel-back'));
    expect(screen.getByTestId('wheel-step-choose')).toBeTruthy();
  });
});
