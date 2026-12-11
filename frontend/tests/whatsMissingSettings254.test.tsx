import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WhatsMissingSettings, daysLabel } from '@/components/automation/WhatsMissingSettings';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// v384: the rail deals from the Missing movies list; this card keeps only how it deals.
const S = { movies_shown: 20, no_repeat_days: 3, exclude_genres: [] as string[], require_poster: true };
const GENRES = ['Action', 'Adventure', 'Animation', 'Comedy', 'Crime', 'Drama', 'Family', 'Fantasy', 'History', 'Horror', 'Mystery', 'Romance', 'Science Fiction', 'Thriller'];
const STATUS = { on_home: true, building: false, last_rebuilt: '2026-10-23T06:00:00-04:00', pool_size: 1136, next_rebuild: null, error: null };
const VIEW = (over: Record<string, unknown> = {}) => ({
  settings: S, genres: GENRES, movies_min: 5, movies_max: 40, no_repeat_max: 14, status: STATUS,
  dismissed: [{ tmdb_id: 7, title: 'Cats', year: 2019, poster_path: null, at: 1 }], ...over,
});

function stub(handler?: (url: string, init?: RequestInit) => Response | undefined) {
  const calls: { url: string; init?: RequestInit }[] = [];
  let cur = VIEW();
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const h = handler?.(url, init);
    if (h) return h;
    if (init?.method === 'PUT') { cur = VIEW({ settings: { ...cur.settings, ...JSON.parse(String(init.body)) } }); return json(cur); }
    if (url.endsWith('/status')) return json({ status: cur.status });
    if (url.endsWith('/restore')) return json({ ok: true, dismissed: [] });
    return json(cur);
  }));
  return calls;
}
const puts = (calls: { init?: RequestInit }[]) => calls.filter(c => c.init?.method === 'PUT').map(c => JSON.parse(String(c.init!.body)));

describe("v254 Settings > Automation > What you're missing", () => {
  it('v384: shows only the rail settings and says the films come from the Missing movies list', async () => {
    stub();
    render(<WhatsMissingSettings />);
    await waitFor(() => screen.getByTestId('whats-missing'));
    expect(screen.getByTestId('wym-sub').textContent).toBe('Picks from 1,136 movies in the Missing movies list');
    fireEvent.click(screen.getByTestId('wym-fold'));
    for (const t of ["What you're missing", 'Movies shown', "Don't repeat for", 'Genres to leave out', 'Require poster',
      'Dismissed movies', 'Status', 'Movies to pick from', 'List rebuilt']) {
      expect(screen.getAllByText(t).length, t).toBeGreaterThan(0);
    }
    for (const t of ['Rebuild every', 'Earliest year', 'Latest year', 'Original languages', 'Minimum TMDb votes', 'Minimum IMDb votes',
      'Minimum Trakt watchers', 'Trakt lists', 'TMDb lists', 'Include adult', 'Refresh now', 'Pool size', 'Next rebuild']) {
      expect(screen.queryByText(t), t).toBeNull();
    }
    expect(screen.getByTestId('wym-from-list').textContent).toContain('Missing movies list');
    expect((screen.getByTestId('wym-movies-input') as HTMLInputElement).value).toBe('20');
    expect(screen.getByTestId('wym-repeat-select').textContent).toBe('3 days');
    const chips = [...screen.getByTestId('wym-genres').querySelectorAll('button')];
    expect(chips).toHaveLength(14);
    expect(chips.every(c => c.getAttribute('data-state') === 'on')).toBe(true);
    expect(screen.getByRole('switch', { name: 'Require poster' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getAllByTestId('wym-tile').map(t => t.textContent)).toContain('Movies to pick from1,136');
    expect(screen.getByTestId('wym-dismissed-row').textContent).toContain('Cats (2019)');
    expect(document.body.textContent || '').not.toMatch(/radarr|colour|favourite|What You're Missing/);
  });

  it('saves as it changes: genres gray out with a strikethrough, toggles, numbers', async () => {
    const calls = stub();
    render(<WhatsMissingSettings />);
    await waitFor(() => screen.getByTestId('whats-missing'));
    fireEvent.click(screen.getByTestId('wym-fold'));
    fireEvent.click(screen.getByRole('button', { name: 'Horror, included' }));
    await waitFor(() => expect(puts(calls).at(-1)).toEqual({ exclude_genres: ['Horror'] }));
    const horror = screen.getByRole('button', { name: 'Horror, excluded' });
    expect(horror.style.textDecoration).toBe('line-through');
    expect(horror.dataset.state).toBe('out');
    fireEvent.click(screen.getByRole('switch', { name: 'Require poster' }));
    await waitFor(() => expect(puts(calls).at(-1)).toEqual({ require_poster: false }));
    const movies = screen.getByTestId('wym-movies-input');
    fireEvent.change(movies, { target: { value: '99' } });
    fireEvent.blur(movies);
    await waitFor(() => expect(puts(calls).at(-1)).toEqual({ movies_shown: 40 }));
  });

  it('a rejected change goes back and says so', async () => {
    stub((_u, init) => (init?.method === 'PUT' ? json({ error: 'Invalid', errors: { movies_shown: 'Invalid' } }, 400) : undefined));
    render(<WhatsMissingSettings />);
    await waitFor(() => screen.getByTestId('whats-missing'));
    fireEvent.click(screen.getByTestId('wym-fold'));
    const m = screen.getByTestId('wym-movies-input') as HTMLInputElement;
    fireEvent.change(m, { target: { value: '10' } });
    fireEvent.blur(m);
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe("Couldn't save"));
    await waitFor(() => expect(m.value).toBe('20'));
    expect(m.getAttribute('aria-invalid')).toBe('true');
  });

  it('Restore brings a film back; a list rebuild shows in the status', async () => {
    const calls = stub(url => (url.endsWith('what-youre-missing') ? json(VIEW({ status: { ...STATUS, building: true } })) : undefined));
    render(<WhatsMissingSettings />);
    await waitFor(() => screen.getByTestId('whats-missing'));
    expect(screen.getByTestId('wym-state').textContent).toBe('● List rebuilding');
    fireEvent.click(screen.getByTestId('wym-fold'));
    fireEvent.click(screen.getByRole('button', { name: 'Restore Cats' }));
    await waitFor(() => expect(screen.queryByTestId('wym-dismissed-row')).toBeNull());
    const r = calls.find(c => c.url.endsWith('/restore'))!;
    expect(JSON.parse(String(r.init!.body))).toEqual({ tmdb_id: 7 });
    expect(screen.getByText('None')).toBeTruthy();
  });

  it('says when the rail is hidden (Home screen settings)', async () => {
    stub(url => (url.endsWith('what-youre-missing') ? json(VIEW({ status: { ...STATUS, on_home: false } })) : undefined));
    render(<WhatsMissingSettings />);
    await waitFor(() => screen.getByTestId('whats-missing'));
    expect(screen.getByTestId('wym-state').textContent).toBe('● Hidden');
  });

  it('labels', () => {
    expect([daysLabel(0), daysLabel(1), daysLabel(3)]).toEqual(['Off', '1 day', '3 days']);
  });
});
