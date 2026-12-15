/** TV shows on a computer: the table (search, filter, sort, pick, edit many), and a show's seasons and episodes. */
process.env.TZ = 'America/New_York';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TvLibrarySettings } from '@/components/library/TvLibrarySettings';
import type { Show } from '@/components/library/tvLibraryApi';

const res = (body: unknown, status = 200) => ({ ok: status < 300, status, json: async () => body }) as Response;
const TV = { id: 'p_1', name: 'TV', path: '/media/TV', status: 'ok' };
const show = (id: number, title: string, extra: Partial<Show> = {}): Show => ({
  id, tmdb_id: 1000 + id, title, year: 2020, path_id: TV.id, path_name: 'TV', folder: title, poster_path: '/p.jpg', monitored: true,
  files: 1, episodes: 10, linked: 1, mismatch: 0, unrecognized: 0, aired: 10, have: 10, continuing: true, status: 'Returning Series',
  profile_id: 1, series_type: 'standard', ...extra,
});
const SHOWS = [show(1, 'Severance', { have: 4 }), show(2, 'The Bear', { monitored: false, profile_id: 2 }),
  show(3, 'Dark', { series_type: 'anime', continuing: false, status: 'Ended', have: 1 }), show(4, 'Slow Horses')];
const ep = (id: number, season: number, episode: number, o = {}) => ({
  id, season, episode, monitored: true, title: `Ep ${id}`, air_date: '2025-01-17', airstamp: null, runtime: 50, has_file: false, state: 'missing', quality: null, size: null, ...o });
const DETAIL = {
  id: 1, title: 'Severance', year: 2022, tmdb_id: 95396, monitored: true, monitor: 'all', monitor_new_seasons: 'all', monitor_specials: false,
  season_folder: true, series_type: 'standard', profile_id: 1, path_id: TV.id, folder: 'Severance', path: '/media/TV/Severance',
  network: 'Apple TV+', status: 'Returning Series', overview: null, poster_path: '/p.jpg', backdrop_path: '/b.jpg', banner_url: 'x', profile_name: 'HD-1080p',
  size: 5 * 1024 ** 3, have: 1, total: 5,
  seasons: [{ season: 2, monitored: true, episodes: 3, have: 0, total: 3, size: 0 }, { season: 1, monitored: true, episodes: 2, have: 1, total: 2, size: 5 * 1024 ** 3 }],
  episodes: [ep(11, 1, 1, { state: 'downloaded', quality: '1080p WEB', size: 5 * 1024 ** 3 }), ep(12, 1, 2), ep(21, 2, 1), ep(22, 2, 2), ep(23, 2, 3)],
};
const RELEASE = { title: 'Severance.S02E01.1080p', tracker: 'T', size: 1, seeders: 9, leechers: 0, quality: '1080p', published: null, freeleech: false,
  download_url: 'tok', season: 2, episodes: [], pack: false, rejections: [], grabbable: true };
let calls: { url: string; method: string; body: unknown }[] = [];
let failBulk = false;
const sent = () => calls.filter(c => c.method !== 'GET').map(c => [c.method, c.url.replace('/api/settings/tv', ''), c.body]);

beforeEach(() => {
  calls = []; failBulk = false;
  window.scrollTo = vi.fn() as never;
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
    const url = String(u); const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const path = url.replace('/api/settings/tv', '');
    if (path === '') return res({ paths: [TV], upgrades: { mode: 'keep_both' }, rescan_interval_h: 6 });
    if (path === '/library') return res({ shows: SHOWS, unmatched: [], scan: { running: false, error: null, last_scan: null } });
    if (path === '/profiles') return res({ profiles: [{ id: 1, name: 'HD-1080p', items: [] }, { id: 2, name: 'Ultra-HD', items: [] }], qualities: [] });
    if (path === '/shows/bulk') return failBulk ? res({ error: 'Invalid' }, 400) : res({ ok: true, updated: body.ids.length, not_found: [] });
    if (path === '/shows/1/detail') return res(DETAIL);
    if (path === '/shows/1/interactive') return res({ ok: true, searched: 1, releases: [RELEASE], grabs_allowed: true, error: null });
    if (path === '/shows/1/interactive/grab') return res({ ok: true });
    if (path === '/shows/1/search') return res({ ok: true, wanted: 1, searched: 1, results: 0, picks: [], grabs_allowed: true, error: null });
    if (/monitored$/.test(path)) return res({ ...DETAIL, monitored: body.monitored, updated: 1 });
    return res({ error: 'Not found' }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const open = async (at = '/settings/tv') => {
  const v = render(<MemoryRouter initialEntries={[at]}><TvLibrarySettings wide /></MemoryRouter>);
  await screen.findAllByTestId(at.includes('show=') ? 'show-episode' : 'shows-row');
  return v;
};
const titles = () => screen.queryAllByTestId('shows-open').map(t => t.textContent);
const row = (id: number) => screen.getAllByTestId('shows-row').find(r => r.dataset.showId === String(id))!;
const check = (id: number, init = {}) => fireEvent.click(within(row(id)).getByTestId('shows-check'), init);
const choose = (id: string, label: string) => {
  fireEvent.click(screen.getByTestId(`${id}-select`));
  fireEvent.click(within(screen.getByTestId(`${id}-menu`)).getByRole('option', { name: label }));
};

describe('the table', () => {
  it('lists every show without pictures, and can be searched, filtered and sorted', async () => {
    const { container } = await open();
    expect(titles()).toEqual(['The Bear (2020)', 'Dark (2020)', 'Severance (2020)', 'Slow Horses (2020)']);
    expect(container.querySelector('img')).toBeNull();
    await waitFor(() => expect(row(2).textContent).toContain('Ultra-HD'));
    expect(row(1).textContent).toContain('4 of 10');
    fireEvent.click(screen.getByTestId('shows-sort-title'));
    expect(titles()[0]).toBe('Slow Horses (2020)');
    fireEvent.click(screen.getByTestId('shows-sort-missing'));                       // the most missing first
    expect(titles().slice(0, 2)).toEqual(['Dark (2020)', 'Severance (2020)']);
    choose('shows-filter', 'Missing episodes');
    expect(titles()).toEqual(['Dark (2020)', 'Severance (2020)']);
    choose('shows-filter', 'Unmonitored');
    expect(titles()).toEqual(['The Bear (2020)']);
    choose('shows-filter', 'All shows');
    fireEvent.change(screen.getByTestId('shows-search'), { target: { value: 'hor' } });
    expect(titles()).toEqual(['Slow Horses (2020)']);
    expect(screen.getByTestId('shows-count').textContent).toBe('1 show');
  });

  it('edits several shows at once, sending only what was changed', async () => {
    await open();
    await waitFor(() => expect(row(2).textContent).toContain('Ultra-HD'));         // the quality profiles are in
    expect(screen.queryByTestId('shows-picked-bar')).toBeNull();
    check(2);
    check(1, { shiftKey: true });                                                    // the range The Bear to Severance
    expect(screen.getByTestId('shows-picked-count').textContent).toBe('3 selected');
    check(3);
    fireEvent.click(screen.getByTestId('shows-bulk-edit'));
    const save = screen.getByTestId('shows-bulk-save') as HTMLButtonElement;
    expect([save.disabled, save.textContent]).toEqual([true, 'Save 2 shows']);
    choose('bulk-monitor', 'Missing episodes');
    choose('bulk-profile', 'Ultra-HD');
    choose('bulk-folder', 'No');
    failBulk = true;
    fireEvent.click(save);
    expect((await screen.findByText("Couldn't save")).getAttribute('role')).toBe('alert');   // still open, nothing lost
    failBulk = false;
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByTestId('shows-bulk')).toBeNull());
    const want = ['PUT', '/shows/bulk', { ids: [2, 1], changes: { monitor: 'missing', profile_id: 2, season_folder: false } }];
    expect(sent()).toEqual([want, want]);
    expect(screen.queryByTestId('shows-picked-bar')).toBeNull();
  });

  it('never edits a picked show that the filter hides', async () => {
    await open();
    fireEvent.click(screen.getByTestId('shows-check-all'));
    choose('shows-filter', 'Unmonitored');
    expect(screen.getByTestId('shows-picked-count').textContent).toBe('1 selected');
  });

  it('a bookmark saves that show', async () => {
    await open();
    fireEvent.click(within(row(4)).getByTestId('shows-monitored'));
    await waitFor(() => expect(sent()).toEqual([['PUT', '/shows/4/monitored', { monitored: false }]]));
  });
});

describe('a show', () => {
  it('opens from the table, and the table is as it was on the way back', async () => {
    const { container } = await open();
    fireEvent.change(screen.getByTestId('shows-search'), { target: { value: 'sev' } });
    fireEvent.click(screen.getByTestId('shows-open'));
    await screen.findAllByTestId('show-episode');
    expect(screen.getByTestId('show-title').textContent).toBe('Severance (2022)');
    expect(screen.getByTestId('show-facts').textContent).toContain('/media/TV/Severance');
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getAllByTestId('show-season').map(s => s.dataset.season)).toEqual(['2', '1']);
    expect(screen.getAllByTestId('show-episode').map(e => e.dataset.episodeId)).toEqual(['23', '22', '21']);   // the newest season is open
    fireEvent.click(screen.getByTestId('show-back'));
    expect(screen.queryByTestId('show-page')).toBeNull();
    expect(titles()).toEqual(['Severance (2020)']);
  });

  it('monitors a range of episodes or a season, and only saves', async () => {
    await open('/settings/tv?show=1');
    const checks = screen.getAllByTestId('show-episode-check');
    fireEvent.click(checks[0]!);
    fireEvent.click(checks[2]!, { shiftKey: true });
    fireEvent.click(screen.getByTestId('show-unmonitor-picked'));
    await waitFor(() => expect(screen.queryByTestId('shows-picked-bar')).toBeNull());
    fireEvent.click(screen.getAllByTestId('show-season-check')[1]!);                // a closed season counts whole
    expect(screen.getByTestId('shows-picked-count').textContent).toBe('2 selected');
    fireEvent.click(screen.getByTestId('show-monitor-picked'));
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()).toEqual([
      ['PUT', '/shows/1/episodes/monitored', { episode_ids: [23, 22, 21], monitored: false }],
      ['PUT', '/shows/1/episodes/monitored', { episode_ids: [12, 11], monitored: true }],
    ]);
  });

  it('searches an episode, and grabs a release picked by hand', async () => {
    await open('/settings/tv?show=1');
    const first = screen.getAllByTestId('show-episode')[2]!;
    fireEvent.click(within(first).getByTestId('show-search'));
    expect(await screen.findByText('S02E01: No releases found')).toBeTruthy();
    fireEvent.click(within(first).getByTestId('show-releases'));
    fireEvent.click(await screen.findByTestId('show-grab'));
    await waitFor(() => expect(screen.getByTestId('show-grab').textContent).toBe('Grabbed'));
    expect(sent().map(c => c[1])).toEqual(['/shows/1/search', '/shows/1/interactive', '/shows/1/interactive/grab']);
    expect(sent()[0]![2]).toEqual({ episode_id: 21 });
  });
});
