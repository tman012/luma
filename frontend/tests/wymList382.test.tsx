import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WymListSettings } from '@/components/automation/WymListSettings';
import { normalizeListView } from '@/components/automation/whatsMissingApi';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const VIEW = (settings: Record<string, unknown> = {}, status: Record<string, unknown> = {}) => ({
  settings: { min_rating: 6.5, min_votes: 25000, year_from: 1970, documentaries: false, anime: false, languages: ['en', 'fr'], ...settings },
  languages: [{ id: 'en', label: 'English' }, { id: 'fr', label: 'French' }, { id: 'hi', label: 'Hindi' }],
  limits: { rating_min: 1, rating_max: 9.5, votes_min: 1000, votes_max: 2000000, year_min: 1900 },
  status: { building: false, error: null, built_at_iso: '2026-12-11T07:06:00-05:00', pending: false, size: 1564, ...status },
});

function stub() {
  const calls: { url: string; init?: RequestInit }[] = [];
  let cur = VIEW();
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (init?.method === 'PUT') { cur = VIEW({ ...cur.settings, ...JSON.parse(String(init.body)) }, { pending: true }); return json(cur); }
    if (url.endsWith('/refresh')) { cur = VIEW(cur.settings, { building: true }); return json({ ok: true }, 202); }
    return json(cur);
  }));
  return calls;
}

describe('v382 Missing movies list settings', () => {
  it('shows the size and saves IMDb rating, votes and languages', async () => {
    const calls = stub();
    render(<WymListSettings />);
    await waitFor(() => expect(screen.getByTestId('wyml-sub').textContent).toContain('1,564 movies'));
    fireEvent.click(screen.getByRole('button', { name: /Missing movies list/ }));
    const votes = screen.getByLabelText('Minimum IMDb votes') as HTMLInputElement;
    expect(votes.value).toBe('25,000');
    fireEvent.change(votes, { target: { value: '10000' } });
    fireEvent.blur(votes);
    await waitFor(() => expect(calls.some(c => c.init?.method === 'PUT' && JSON.parse(String(c.init.body)).min_votes === 10000)).toBe(true));
    const rating = screen.getByLabelText('Minimum IMDb rating') as HTMLInputElement;
    expect(rating.value).toBe('6.5');
    fireEvent.change(rating, { target: { value: '7.04' } });
    fireEvent.blur(rating);
    await waitFor(() => expect(calls.some(c => c.init?.method === 'PUT' && JSON.parse(String(c.init.body)).min_rating === 7)).toBe(true));
    fireEvent.click(screen.getByRole('button', { name: 'Hindi' }));
    await waitFor(() => expect(calls.some(c => c.init?.method === 'PUT' && JSON.stringify(JSON.parse(String(c.init.body)).languages) === '["en","fr","hi"]')).toBe(true));
    expect(screen.getByText(/apply after the next rebuild/)).toBeTruthy();
    fireEvent.click(document.getElementById('wyml-anime')!);
    await waitFor(() => expect(calls.some(c => c.init?.method === 'PUT' && JSON.parse(String(c.init.body)).anime === true)).toBe(true));
  });

  it('Refresh now starts a rebuild', async () => {
    const calls = stub();
    render(<WymListSettings />);
    await waitFor(() => screen.getByTestId('wyml-refresh'));
    fireEvent.click(screen.getByTestId('wyml-refresh'));
    await waitFor(() => expect(screen.getByTestId('wyml-refresh').textContent).toBe('Rebuilding'));
    expect(calls.some(c => c.url.endsWith('/list/refresh') && c.init?.method === 'POST')).toBe(true);
  });

  it('normalizes a thin answer', () => {
    expect(normalizeListView({})).toBeNull();
    const v = normalizeListView({ settings: {} });
    expect(v?.settings.min_votes).toBe(25000);
    expect(v?.status.size).toBeNull();
  });
});
