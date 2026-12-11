import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

let reply: Record<string, unknown> = {};
const calls: Array<[string, RequestInit | undefined]> = [];
vi.mock('@/apiClient', () => ({
  apiFetch: vi.fn(async (url: string, init?: RequestInit) => {
    calls.push([url, init]);
    if (url === '/api/setup/checklist') return { ok: true, status: 200, json: async () => reply };
    return { ok: false, status: 404, json: async () => ({}) };
  }),
}));
import { normalizeChecklist, SetupChecklist } from '@/components/home/SetupChecklist';

const item = (id: string, done: boolean, essential = false, href = `/settings/${id}`, optional = id === 'rooms') =>
  ({ id, label: `Label ${id}`, detail: `Detail ${id}`, done, href, essential, optional });

function Where() { return <div data-testid="where">{useLocation().pathname + useLocation().hash}</div>; }
const page = (owner = true) => render(
  <MemoryRouter initialEntries={['/']}>
    <Routes>
      <Route path="/" element={<SetupChecklist owner={owner} />} />
      <Route path="*" element={<Where />} />
    </Routes>
  </MemoryRouter>);

describe('v385 Finish setting up checklist', () => {
  afterEach(() => { cleanup(); calls.length = 0; });

  it('lists every item with its state; optional ones say so; essentials missing: no Hide', async () => {
    reply = { show: true, items: [item('plex', true, true), item('tmdb', false, true), item('trackers', false), item('rooms', false)] };
    page();
    expect(await screen.findByText('Finish setting up Luma')).toBeTruthy();
    expect(screen.getByTestId('setup-progress').textContent).toBe('1 of 4 done. Start with Plex and TMDB.');
    expect(screen.getByTestId('setup-plex').getAttribute('data-done')).toBe('true');
    expect(screen.getByTestId('setup-tmdb').getAttribute('data-done')).toBe('false');
    expect(screen.getByTestId('setup-rooms').textContent).toContain('(optional)');
    expect(screen.getByTestId('setup-trackers').textContent).not.toContain('(optional)');   // needed for downloads
    expect(screen.queryByTestId('setup-hide')).toBeNull();
  });

  it('a row opens its Settings page', async () => {
    reply = { show: true, items: [item('tmdb', false, true, '/settings/connectors#tmdb')] };
    page();
    fireEvent.click(await screen.findByTestId('setup-tmdb'));
    expect(screen.getByTestId('where').textContent).toBe('/settings/connectors#tmdb');
  });

  it('Hide (only once Plex and TMDB are in) saves hidden and removes the card', async () => {
    reply = { show: true, items: [item('plex', true, true), item('tmdb', true, true), item('trackers', false)] };
    page();
    const hide = await screen.findByTestId('setup-hide');
    await act(async () => { fireEvent.click(hide); });
    expect(screen.queryByTestId('setup-checklist')).toBeNull();
    const put = calls.find(c => c[0] === '/api/setup/checklist' && c[1]?.method === 'PUT')!;
    expect(JSON.parse(String(put[1]!.body))).toEqual({ hidden: true });
  });

  it('nothing for a non-owner (no request either), or when the server says not to show', async () => {
    reply = { show: true, items: [item('plex', false, true)] };
    page(false);
    await act(async () => {});
    expect(screen.queryByTestId('setup-checklist')).toBeNull();
    expect(calls.length).toBe(0);
    cleanup();
    reply = { show: false, items: [item('plex', true, true)] };
    page();
    await act(async () => {});
    expect(screen.queryByTestId('setup-checklist')).toBeNull();
  });

  it('normalizeChecklist drops malformed rows and refuses junk', () => {
    expect(normalizeChecklist(null)).toBeNull();
    expect(normalizeChecklist({ items: 'x' })).toBeNull();
    const c = normalizeChecklist({ show: true, items: [item('a', true, true), { id: 3 }, item('b', false)] })!;
    expect(c.items.map(i => i.id)).toEqual(['a', 'b']);
    expect([c.done, c.total, c.essentials_done, c.show]).toEqual([1, 2, true, true]);
  });
});
