/** A request that fails says so: never a blank page, an endless spinner, an empty list or a switch that claims it saved. */
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const layout = vi.hoisted(() => ({ mode: 'expanded' }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ implicit: false, authenticated: true, user: { id: 1, is_admin: true } }) }));
vi.mock('@/contexts/ModalHostContext', () => ({ useModalHost: () => ({ openMovie: vi.fn(), openTv: vi.fn(), openPerson: vi.fn(), close: vi.fn() }) }));
vi.mock('@/hooks/useLayoutMode', () => ({ useLayoutMode: () => ({ mode: layout.mode, isTablet: false, isKiosk: false }) }));

import { ActivityFeed } from '@/components/activity/ActivityFeed';
import { ConnectorsSettings } from '@/components/home/ConnectorsSettings';
import { HaConnector } from '@/components/home/HaConnector';
import { HeroSettingsRows } from '@/components/home/HeroSettings';
import { QbitConnector } from '@/components/home/QbitConnector';
import { WebPushConnector } from '@/components/home/WebPushConnector';
import { LumaMonitorContext, MonitorNotice, SeriesMark, useLumaSeries } from '@/components/library/tvMonitor';
import { PersonDetailModal } from '@/components/media/PersonDetailModal';
import { PlaybackModal } from '@/components/media/PlaybackModal';
import { MovieNamingSettings } from '@/components/movies/MoviesSettings';
import { usePushSubscription } from '@/hooks/usePushSubscription';

const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });
let answer: (url: string, method: string) => Response;
beforeEach(() => {
  layout.mode = 'expanded';
  answer = () => json({ error: 'down' }, 502);
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => answer(String(u), init?.method || 'GET')));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); });

describe('settings sections that could not load', () => {
  it.each([
    ['Connectors', () => <ConnectorsSettings />],
    ['Home Assistant', () => <HaConnector onSaved={() => {}} />],
    ['qBittorrent', () => <QbitConnector onSaved={() => {}} />],
    ['Home hero', () => <HeroSettingsRows />],
    ['Notifications', () => <WebPushConnector onSaved={() => {}} />],
    ['Movie naming', () => <MovieNamingSettings />],
  ])('%s', async (_name, el) => {
    render(<MemoryRouter>{el()}</MemoryRouter>);
    expect((await screen.findByRole('alert')).textContent).toMatch(/^Couldn't load/);
  });
});

describe('the player', () => {
  it('shows an error instead of "no rooms" when the rooms could not be read', async () => {
    render(<PlaybackModal ratingKey={1} title="Heat" onClose={() => {}} />);
    await waitFor(() => expect(document.body.textContent).toContain("Couldn't load rooms"));
  });
});

describe('actor pages', () => {
  const credit = (id: number, media_type: string, extra = {}) => ({ id, tmdb_id: id, media_type, title: `${media_type} ${id}`, year: 2020, rating: 5,
    poster_url: '/p.jpg', credit_type: 'cast', department: 'Acting', role: '', ...extra });
  const open = () => render(<PersonDetailModal personId={9} personName="Pat" onClose={() => {}} />);
  const person = { person: { id: 9, name: 'Pat' } };

  it('says the credits could not be loaded', async () => {
    open();
    await waitFor(() => expect(document.body.textContent).toContain("Couldn't load credits"));
  });

  it('someone only on TV opens on their shows', async () => {
    answer = u => (u.includes('person_by_id') ? json({ ...person, credits: [credit(1, 'tv')] }) : json({}));
    open();
    await waitFor(() => expect(document.body.textContent).toContain('tv 1'));
  });

  it('a film they acted in and directed is under both Movies and Director', async () => {
    answer = u => (u.includes('person_by_id') ? json({ ...person, credits: [credit(1, 'movie', { directed: true }), credit(2, 'movie')] }) : json({}));
    open();
    await waitFor(() => expect(document.body.textContent).toContain('movie 2'));
    fireEvent.click(screen.getByText(/^Direct/));
    await waitFor(() => expect(document.body.textContent).not.toContain('movie 2'));
    expect(document.body.textContent).toContain('movie 1');
  });
});

describe('Activity', () => {
  const dl = { title: 'Heat', name: 'Heat.1995', hash: 'AA', progress: 0.4, media_type: 'movie' };
  it('keeps the downloads shown when qBittorrent stops answering', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let polls = 0;
      answer = u => {
        if (!u.includes('/queue')) return json({ history: [] });
        return ++polls === 1 ? json({ downloads: [dl] }) : json({ downloads: [], unavailable: true });
      };
      render(<MemoryRouter><ActivityFeed /></MemoryRouter>);
      await waitFor(() => expect(document.body.textContent).toContain('Heat'));
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      expect(polls).toBeGreaterThan(1);
      expect(document.body.textContent).toContain('Heat');
    } finally { vi.useRealTimers(); }
  });
});

describe('TV monitoring', () => {
  const VIEW = { id: 7, title: 'Severance', monitored: true, seasons: [], episodes: [] };
  function Show() {
    const m = useLumaSeries(700);
    return <LumaMonitorContext.Provider value={m}><SeriesMark /><MonitorNotice /></LumaMonitorContext.Provider>;
  }
  it('a toggle that was not saved goes back and says so', async () => {
    answer = (_u, method) => (method === 'GET' ? json(VIEW) : json({ error: 'no' }, 500));
    render(<Show />);
    const mark = await screen.findByTestId('tv-mon-series');
    fireEvent.click(mark);
    expect((await screen.findByTestId('notice-toast')).textContent).toContain("Couldn't save");
    expect(mark.getAttribute('aria-pressed')).toBe('true');
  });
});

describe('notifications', () => {
  it('are on only once Luma has saved them', async () => {
    const unsubscribe = vi.fn(async () => true);
    const sub = { toJSON: () => ({}), unsubscribe };
    const pushManager = { getSubscription: async () => null, subscribe: async () => sub };
    vi.stubGlobal('isSecureContext', true);
    vi.stubGlobal('PushManager', class {});
    vi.stubGlobal('Notification', { permission: 'granted' });
    Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: { ready: Promise.resolve({ pushManager }) } });
    vi.spyOn(console, 'error').mockImplementation(() => {});
    let saves = false;
    answer = u => (u.includes('vapid-key') ? json({ publicKey: 'QUJD' }) : saves ? json({ ok: true }) : json({}, 500));
    try {
      const { result } = renderHook(() => usePushSubscription({ anyLayout: true }));
      await waitFor(() => expect(result.current.state).toBe('prompt'));
      await act(async () => { await result.current.subscribe(); });
      expect(result.current.state).toBe('prompt');
      expect(unsubscribe).toHaveBeenCalledTimes(1);
      saves = true;
      await act(async () => { await result.current.subscribe(); });
      expect(result.current.state).toBe('subscribed');
    } finally { delete (navigator as unknown as Record<string, unknown>).serviceWorker; vi.restoreAllMocks(); }
  });
});
