/** The TV calendar on a computer: a week of seven columns, the week's counts, paging, a card opens the show's page
 * (and its back link returns to the calendar), and a bookmark stops monitoring an episode. */
process.env.TZ = 'America/New_York';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TvLibrarySettings } from '@/components/library/TvLibrarySettings';
import { _clearCalendarCache } from '@/components/library/TvCalendar';

const res = (body: unknown, status = 200) => ({ ok: status < 300, status, json: async () => body }) as Response;
const TV = { id: 'p_1', name: 'TV', path: '/media/TV', status: 'ok' };
const cal = (id: number, show: string, air_date: string, o = {}) => ({
  episode_id: id, series_id: 1, tmdb_id: 95396, show, season: 2, episode: id, title: `Ep ${id}`, air_date,
  airstamp: null, downloaded: false, monitored: true, ...o,
});
const WEEK = [
  cal(1, 'Severance', '2025-01-12', { downloaded: true }), cal(2, 'Severance', '2025-01-14'),
  cal(3, 'The Bear', '2025-01-14', { series_id: 2 }), cal(4, 'Hidden', '2025-01-15', { monitored: false }),
];
const DETAIL = {
  id: 1, title: 'Severance', year: 2022, tmdb_id: 95396, monitored: true, monitor: 'all', monitor_new_seasons: 'all', monitor_specials: false,
  season_folder: true, series_type: 'standard', profile_id: 1, path_id: TV.id, folder: 'Severance', path: '/media/TV/Severance',
  network: 'Apple TV+', status: 'Returning Series', overview: null, poster_path: null, backdrop_path: null, banner_url: null, profile_name: 'HD-1080p',
  size: 0, have: 0, total: 1, seasons: [{ season: 2, monitored: true, episodes: 1, have: 0, total: 1, size: 0 }],
  episodes: [{ id: 2, season: 2, episode: 2, monitored: true, title: 'Ep 2', air_date: '2025-01-14', airstamp: null, runtime: 50, has_file: false, state: 'missing', quality: null, size: null }],
};
let calls: { url: string; method: string; body: unknown }[] = [];

beforeEach(() => {
  calls = []; _clearCalendarCache();
  window.scrollTo = vi.fn() as never;
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
    const url = String(u); const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const path = url.replace('/api/settings/tv', '');
    if (path === '') return res({ paths: [TV], upgrades: { mode: 'keep_both' }, rescan_interval_h: 6 });
    if (path === '/library') return res({ shows: [], unmatched: [], scan: { running: false, error: null, last_scan: null } });
    if (path === '/profiles') return res({ profiles: [{ id: 1, name: 'HD-1080p', items: [] }], qualities: [] });
    if (path.startsWith('/calendar?start=2025-01-12')) return res({ start: '2025-01-12', days: 7, episodes: WEEK, libraries: 1, refreshed_at: null });
    if (path.startsWith('/calendar?')) return res({ start: 'x', days: 7, episodes: [], libraries: 1, refreshed_at: null });
    if (path === '/shows/1/detail') return res(DETAIL);
    if (/^\/episodes\/\d+\/monitored$/.test(path)) return res({ ...DETAIL, updated: 1 });
    return res({ error: 'Not found' }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function Where() { const l = useLocation(); return <output data-testid="where">{l.pathname + l.search}</output>; }
const open = () => render(<MemoryRouter initialEntries={['/settings/tv?view=calendar&week=2025-01-12']}>
  <TvLibrarySettings wide /><Where /></MemoryRouter>);
const day = (d: string) => screen.getAllByTestId('tv-grid-day').find(s => s.dataset.day === d)!;

describe('TV calendar on a computer', () => {
  it('shows the week in seven columns with its counts, without unmonitored episodes or the shows table', async () => {
    open();
    await screen.findAllByTestId('tv-agenda-row');
    expect(screen.getAllByTestId('tv-grid-day')).toHaveLength(7);
    expect(screen.getByTestId('tv-cal-label').textContent).toBe('Jan 12 – 18');
    expect(within(day('2025-01-14')).getAllByTestId('tv-card-show').map(e => e.textContent)).toEqual(['The Bear', 'Severance']);   // by air time, then name without 'The'
    expect(screen.queryByText('Hidden')).toBeNull();
    expect(within(day('2025-01-12')).getByTestId('tv-agenda-row').dataset.state).toBe('downloaded');
    expect(within(day('2025-01-14')).getAllByTestId('tv-agenda-row')[0]!.dataset.state).toBe('missing');
    const counts = screen.getAllByTestId('tv-cal-count').map(c => c.textContent);
    expect(counts).toEqual(['In Library 1', 'Missing 2', 'Unaired 0']);
    expect(screen.getByTestId('shows').closest('[hidden]')).toBeTruthy();   // the table is kept, hidden
    expect(document.querySelector('[data-testid=tv-calendar-desk] img')).toBeNull();
  });

  it('pages to the next week and back to this one', async () => {
    open();
    await screen.findAllByTestId('tv-agenda-row');
    fireEvent.click(screen.getByTestId('tv-cal-next'));
    await waitFor(() => expect(screen.getByTestId('where').textContent).toContain('week=2025-01-19'));
    await screen.findByTestId('tv-cal-empty');
    fireEvent.click(screen.getByTestId('tv-cal-today'));
    await waitFor(() => expect(screen.getByTestId('where').textContent).not.toContain('week='));
  });

  it('a card opens the show, and its back link returns to the calendar', async () => {
    open();
    fireEvent.click((await screen.findAllByTestId('tv-agenda-row'))[2]!);   // Severance S02E02
    const back = await screen.findByTestId('show-back');
    expect(back.textContent).toBe('‹ Calendar');
    expect(screen.queryByTestId('tv-calendar-desk')).toBeNull();
    fireEvent.click(back);
    await screen.findByTestId('tv-calendar-desk');
    expect(screen.getByTestId('where').textContent).toBe('/settings/tv?view=calendar&week=2025-01-12');
  });

  it('the List | Calendar switch moves between the shows table and the calendar', async () => {
    open();
    await screen.findAllByTestId('tv-agenda-row');
    const desk = screen.getByTestId('tv-calendar-desk');
    expect(within(desk).getByTestId('shows-view-calendar').getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(within(desk).getByTestId('shows-view-list'));
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/settings/tv'));
    expect(screen.queryByTestId('tv-calendar-desk')).toBeNull();
    expect(screen.getByTestId('shows').closest('[hidden]')).toBeNull();
    const toCal = within(screen.getByTestId('shows')).getByTestId('shows-view-calendar');
    expect(toCal.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(toCal);
    await screen.findByTestId('tv-calendar-desk');
    expect(screen.getByTestId('where').textContent).toBe('/settings/tv?view=calendar');
  });

  it('a bookmark stops monitoring that episode only, and the card leaves the week', async () => {
    open();
    await screen.findAllByTestId('tv-agenda-row');
    const card = within(day('2025-01-14')).getAllByTestId('tv-agenda-row')[1]!;
    fireEvent.click(within(card).getByTestId('tv-card-bookmark'));
    await waitFor(() => expect(within(day('2025-01-14')).getAllByTestId('tv-agenda-row')).toHaveLength(1));
    expect(calls.filter(c => c.method === 'PUT').map(c => [c.url, c.body])).toEqual([['/api/settings/tv/episodes/2/monitored', { monitored: false }]]);
    expect(screen.queryByTestId('show-back')).toBeNull();
  });
});
