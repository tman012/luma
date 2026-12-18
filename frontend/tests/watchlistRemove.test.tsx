/** Regression tests for removing movies from the watchlist:
 *  - Owned movies that are still on the watchlist expose a Watchlist (Remove) action button
 *  - Unowned watchlist movies expose a clearly removable In Watchlist pill
 *  - Home Watchlist rail supports long-press remove and updates immediately on watchlist-changed */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MovieDetailModal } from '@/components/media/MovieDetailModal';
import { WatchlistPosterCard } from '@/components/home/Rails';
import { DETAIL_MOTION, MOTION, SHEET_MOTION } from '@/theme/motion';
import { _resetImageLoader } from '@/loading/imageLoader';
import { _resetModalPrefetch } from '@/services/modalPrefetch';
import { _resetModalColors } from '@/services/modalColors';

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    implicit: false,
    authenticated: true,
    loading: false,
    user: { id: 1, username: 'taylor', isAdmin: true, is_admin: true },
    isAdmin: true,
  }),
}));

vi.mock('@/contexts/ModalHostContext', () => ({
  useModalHost: () => ({
    openMovie: vi.fn(),
    openTv: vi.fn(),
    openPerson: vi.fn(),
    registerBackHandler: vi.fn(),
  }),
}));

const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });

const SETTLE_MS = Math.round(DETAIL_MOTION.enterDelaySec * 1000) + SHEET_MOTION.enterMs + MOTION.dur.settleSlack + 40;

beforeEach(() => {
  _resetImageLoader();
  _resetModalPrefetch();
  _resetModalColors();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.body.style.overflow = '';
  document.body.style.position = '';
  document.body.style.top = '';
  document.body.style.width = '';
});

describe('Watchlist movie removal', () => {
  it('shows a Watchlist (Remove) action button on owned movies that are still on the watchlist and removes via DELETE', async () => {
    vi.useFakeTimers();
    const deleted: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string, init?: RequestInit) => {
        const url = String(u);
        if (init?.method === 'DELETE' && url.includes('/api/movies/watchlist/122081')) {
          deleted.push(url);
          return Promise.resolve(json({ removed: true }));
        }
        if (url.includes('/api/movies/watchlist/tmdb-ids')) {
          return Promise.resolve(json({ tmdb_ids: [122081] }));
        }
        if (url.includes('/api/plex/movie/95431')) {
          return Promise.resolve(
            json({
              rating_key: 95431,
              tmdb_id: 122081,
              title: 'Spring Breakers',
              year: 2013,
              duration: 5640000,
              summary: 'Four college girls rob a restaurant to fund their spring break.',
              genres: ['Crime', 'Drama'],
              is_owned: true,
              libraries: ['Movies'],
              library_keys: { Movies: 95431 },
            }),
          );
        }
        if (url.includes('/api/movie/122081')) {
          return Promise.resolve(
            json({
              id: 122081,
              title: 'Spring Breakers',
              release_date: '2013-03-15',
              runtime: 94,
              overview: 'Four college girls rob a restaurant to fund their spring break.',
              genres: [{ name: 'Crime' }, { name: 'Drama' }],
              credits: { cast: [], crew: [] },
              videos: { results: [] },
            }),
          );
        }
        return Promise.resolve(json({}));
      }),
    );

    render(<MovieDetailModal ratingKey={95431} tmdbId={122081} onClose={() => {}} />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SETTLE_MS);
    });

    const removeAction = screen.getByTestId('movie-remove-watchlist-action');
    expect(removeAction.textContent).toContain('Watchlist');
    expect(removeAction.textContent).toContain('Remove');

    fireEvent.click(removeAction);
    expect(screen.getByText('Remove from Watchlist?')).toBeDefined();
    expect(screen.queryByText(/It comes off your watchlist/i)).toBeNull();
    const confirmBtn = screen.getByRole('button', { name: 'Remove' });
    expect(confirmBtn.style.background).toContain('59, 130, 246');
    await act(async () => {
      fireEvent.click(confirmBtn);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(deleted).toHaveLength(1);
    expect(screen.queryByTestId('movie-remove-watchlist-action')).toBeNull();
  });

  it('allows removing an unowned watchlist movie from its In Watchlist pill', async () => {
    vi.useFakeTimers();
    const deleted: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string, init?: RequestInit) => {
        const url = String(u);
        if (init?.method === 'DELETE' && url.includes('/api/movies/watchlist/1248832')) {
          deleted.push(url);
          return Promise.resolve(json({ removed: true }));
        }
        if (url.includes('/api/movies/watchlist/tmdb-ids')) {
          return Promise.resolve(json({ tmdb_ids: [1248832] }));
        }
        if (url.includes('/api/movie/1248832')) {
          return Promise.resolve(
            json({
              id: 1248832,
              title: 'Digger',
              release_date: '2026-10-02',
              runtime: 120,
              overview: 'A dark comedy.',
              genres: [{ name: 'Comedy' }],
              credits: { cast: [], crew: [] },
              videos: { results: [] },
            }),
          );
        }
        if (url.includes('/api/plex/lookup')) {
          return Promise.resolve(json({ owned: false }));
        }
        return Promise.resolve(json({}));
      }),
    );

    render(<MovieDetailModal tmdbId={1248832} onClose={() => {}} />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(SETTLE_MS);
    });

    const pill = screen.getByTestId('movie-in-watchlist-pill');
    expect(pill.textContent).toContain('In Watchlist');
    expect(pill.querySelector('svg')).toBeNull();

    fireEvent.click(pill);
    const confirmBtn = screen.getByRole('button', { name: 'Remove' });
    await act(async () => {
      fireEvent.click(confirmBtn);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(deleted).toHaveLength(1);
    expect(screen.queryByTestId('movie-in-watchlist-pill')).toBeNull();
    expect(screen.getByText('Add to Watchlist')).toBeDefined();
  });

  it('WatchlistPosterCard supports long-press to trigger watchlist removal', () => {
    vi.useFakeTimers();
    const onOpen = vi.fn();
    const onLongPress = vi.fn();
    const card = {
      key: 'watchlist-122081',
      type: 'movie',
      title: 'Spring Breakers',
      subtitle: '2013',
      tmdb_id: 122081,
    };

    render(<WatchlistPosterCard card={card} onOpen={onOpen} onLongPress={onLongPress} />);
    const btn = screen.getByRole('button');
    fireEvent.touchStart(btn, { touches: [{ clientX: 50, clientY: 50 }] });
    act(() => {
      vi.advanceTimersByTime(600);
    });
    fireEvent.touchEnd(btn);

    expect(onLongPress).toHaveBeenCalledTimes(1);
    expect(onLongPress).toHaveBeenCalledWith(card);
    expect(onOpen).not.toHaveBeenCalled();
  });
});
