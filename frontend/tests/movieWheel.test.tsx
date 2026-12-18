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

  it('MovieWheelSheet opens on Library picker, walks through Choose Movies, and opens the wheel', async () => {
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
      if (u.includes('/api/movie-wheel/deal')) {
        return json({
          ok: true,
          section_id: '2',
          library: 'Movies',
          total: 18,
          movies: [
            { rk: '101', title: 'Heat', year: 1995, poster: '/api/img/plex?url=%2Flibrary%2Fmetadata%2F101%2Fthumb%2F1&w=300', cr: 'R', genres: ['Action'] },
            { rk: '102', title: 'Inception', year: 2010, poster: '/api/img/plex?url=%2Flibrary%2Fmetadata%2F102%2Fthumb%2F1&w=300', cr: 'PG-13', genres: ['Action'] },
          ],
        });
      }
      return json({});
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<MemoryRouter><MovieWheelSheet open onClose={vi.fn()} /></MemoryRouter>);

    // Step 1: starts on library picker (never defaults to Christmas)
    expect(await screen.findByTestId('wheel-step-library')).toBeTruthy();
    fireEvent.click(await screen.findByTestId('wheel-lib-2'));

    // Step 2: Choose Movies options
    expect(await screen.findByTestId('wheel-step-choose')).toBeTruthy();
    await waitFor(() => expect(screen.getByTestId('wheel-go-spin').hasAttribute('disabled')).toBe(false));

    // Drill into Genre and pick Action
    fireEvent.click(screen.getByTestId('wheel-filter-genre'));
    expect(screen.getByTestId('wheel-drill-genre')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Action/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(c => String(c[0]).includes('genre=Action'))).toBe(true));

    // Toggle unwatched
    fireEvent.click(screen.getByTestId('wheel-filter-unwatched'));
    await waitFor(() => expect(fetchMock.mock.calls.some(c => String(c[0]).includes('unwatched=1'))).toBe(true));

    // Advance to Step 3: Cinema Wheel
    fireEvent.click(screen.getByTestId('wheel-go-spin'));
    expect(screen.getByTestId('wheel-step-wheel')).toBeTruthy();
    expect(screen.getByTestId('wheel-spin-hub')).toBeTruthy();
  });
});
