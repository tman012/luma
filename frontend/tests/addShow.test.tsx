/** The TV popup's Add to watchlist puts the show in Luma's own TV library (it used to ask the retired Sonarr). */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/apiClient', async (orig) => ({ ...(await orig<typeof import('@/apiClient')>()), apiFetch: vi.fn() }));
import { apiFetch } from '@/apiClient';
import { addToTv } from '@/components/library/tvCalendarApi';
import { AddShowModal } from '@/components/media/TvDetailModal/AddShowModal';
import { lumaTvStatus } from '@/services/tvApi';

const TV = '/api/settings/tv';
const SHOW = { id: 7, title: 'Andor', tmdb_id: 83867, monitored: true, episodes: [],
  seasons: [{ season: 1, monitored: true }, { season: 2, monitored: false }] };
const LIB = (n: number) => ({ id: `p${n}`, name: `TV ${n}`, path: `/media/TV${n}`, status: 'ok' });
let known = false;
let libraries = [LIB(1)];
let replies: Record<string, [number, unknown]> = {};
let sent: [string, unknown][] = [];

beforeEach(() => {
  known = false; libraries = [LIB(1)]; replies = {}; sent = [];
  vi.mocked(apiFetch).mockImplementation((async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url}`;
    if (init?.method) sent.push([key, init.body ? JSON.parse(String(init.body)) : null]);
    const [status, body] = replies[key] ?? (
      url === `${TV}/shows/by-tmdb/83867` ? (known ? [200, SHOW] : [404, { error: 'Not found' }])
      : key === `POST ${TV}/shows` ? [201, { ok: true, series_id: 7 }]
      : url === `${TV}/profiles` ? [200, { profiles: [{ id: 1, name: 'Any' }, { id: 2, name: 'TFlix', default: true }], qualities: [] }]
      : url === TV ? [200, { paths: libraries }]
      : [200, SHOW]);
    return { ok: status < 400, status, json: async () => body };
  }) as unknown as typeof apiFetch);
});
afterEach(cleanup);

describe('addToTv', () => {
  it('the whole show: added with every episode monitored', async () => {
    expect(await addToTv(83867, null, { profile_id: 2 })).toEqual({ ok: true });
    expect(sent).toEqual([[`POST ${TV}/shows`, { tmdb_id: 83867, monitor: 'all', profile_id: 2 }]]);
  });
  it('chosen seasons: added with nothing monitored, then those seasons turned on', async () => {
    expect(await addToTv(83867, [1, 2])).toEqual({ ok: true });
    expect(sent).toEqual([
      [`POST ${TV}/shows`, { tmdb_id: 83867, monitor: 'none' }],
      [`PUT ${TV}/shows/7/seasons/1/monitored`, { monitored: true }],
      [`PUT ${TV}/shows/7/seasons/2/monitored`, { monitored: true }],
    ]);
  });
  it('a show Luma already has is not added again; a big season is searched without a second question', async () => {
    known = true;
    replies[`PUT ${TV}/shows/7/seasons/2/monitored`] = [200, { ...SHOW, search: { confirm: 40 } }];
    replies[`POST ${TV}/shows/7/monitor-search`] = [200, { started: 40 }];
    expect(await addToTv(83867, [2])).toEqual({ ok: true });
    expect(sent.map(([k]) => k)).toEqual([`PUT ${TV}/shows/7/seasons/2/monitored`, `POST ${TV}/shows/7/monitor-search`]);
  });
  it('failures are reported, and several libraries ask for a choice', async () => {
    replies[`POST ${TV}/shows`] = [400, { error: 'Choose a library' }];
    expect(await addToTv(83867, [1])).toEqual({ ok: false, error: 'Choose a library', chooseLibrary: true });
    replies[`POST ${TV}/shows`] = [502, { error: 'TMDB is down' }];
    expect(await addToTv(83867, null)).toEqual({ ok: false, error: 'TMDB is down', chooseLibrary: false });
  });
});

it('the popup reads the watchlist state from Luma’s TV', async () => {
  expect(await lumaTvStatus(83867)).toEqual({ exists: false, enabled: false });
  known = true;
  const s = await lumaTvStatus(83867);
  expect(s.exists).toBe(true);
  expect(s.series?.seasons).toEqual([{ seasonNumber: 1, monitored: true }, { seasonNumber: 2, monitored: false }]);
});

describe('the dialog', () => {
  const seasons = [{ season_number: 1, name: 'Season 1' }, { season_number: 2, name: 'Season 2' }];
  const open = () => render(<AddShowModal tmdbId={83867} seasons={seasons} onClose={() => {}} onAdded={() => {}} />);
  it('one library: adds with the default profile and says so', async () => {
    open();
    await screen.findByText('TFlix');
    expect(screen.queryByText('Select library')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Add to watchlist' }));
    await screen.findByText('Added!');
    expect(sent).toEqual([[`POST ${TV}/shows`, { tmdb_id: 83867, monitor: 'all', profile_id: 2 }]]);
  });
  it('several libraries: one must be picked first', async () => {
    libraries = [LIB(1), LIB(2)];
    open();
    fireEvent.click(await screen.findByText('Select library'));
    expect((screen.getByRole('button', { name: 'Select a library' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText('TV 2'));
    fireEvent.click(screen.getByRole('button', { name: 'Add to watchlist' }));
    await waitFor(() => expect(sent[0]?.[1]).toMatchObject({ path_id: 'p2' }));
  });
  it('the whole show monitors what Monitor says (Dec 16: "add a show to our watchlist as monitored")', async () => {
    open();
    await screen.findByText('TFlix');
    fireEvent.click(screen.getByText('All episodes'));
    fireEvent.click(screen.getByText('Future episodes'));
    fireEvent.click(screen.getByRole('button', { name: 'Add to watchlist' }));
    await screen.findByText('Added!');
    expect(sent).toEqual([[`POST ${TV}/shows`, { tmdb_id: 83867, monitor: 'future', profile_id: 2 }]]);
  });
  it('one season chosen: Monitor says the chosen seasons, and only that season is monitored', async () => {
    open();
    await screen.findByText('TFlix');
    fireEvent.click(screen.getByText('All seasons'));                 // opens the season menu (all chosen)
    fireEvent.click(screen.getByText('Season 1'));                    // leaves only Season 2
    expect(screen.getByTestId('tv-add-monitor-chosen').textContent).toBe('The chosen seasons');
    fireEvent.click(screen.getByRole('button', { name: 'Add to watchlist' }));
    await screen.findByText('Added!');
    expect(sent).toEqual([
      [`POST ${TV}/shows`, { tmdb_id: 83867, monitor: 'none', profile_id: 2 }],
      [`PUT ${TV}/shows/7/seasons/2/monitored`, { monitored: true }],
    ]);
  });
  it('a failed add never says Added', async () => {
    replies[`POST ${TV}/shows`] = [502, { error: 'TMDB is down' }];
    open();
    await screen.findByText('TFlix');
    fireEvent.click(screen.getByRole('button', { name: 'Add to watchlist' }));
    await screen.findByText('Failed - try again');
    expect(screen.queryByText('Added!')).toBeNull();
  });
});
