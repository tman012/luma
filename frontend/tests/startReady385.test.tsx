import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

let status: Record<string, unknown> = {};
const calls: Array<[string, RequestInit | undefined]> = [];
vi.mock('@/apiClient', () => ({
  apiFetch: vi.fn(async (url: string, init?: RequestInit) => {
    calls.push([url, init]);
    if (url === '/api/start/status') return { ok: true, status: 200, json: async () => status };
    if (url === '/api/start/skip' || url === '/api/start/account' || url === '/api/start/finish')
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    return { ok: false, status: 404, json: async () => ({}) };
  }),
}));
const refreshUser = vi.fn(async () => {});
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ refreshUser, authenticated: false, startInProgress: false, loading: false }),
}));
import { StartPage } from '@/pages/StartPage';

const page = () => render(<MemoryRouter><StartPage /></MemoryRouter>);

describe('v385 Get Started: welcome, password and the hand-off to Home', () => {
  afterEach(() => { cleanup(); calls.length = 0; });

  it('Welcome says what Luma is and what it needs', async () => {
    status = { needs_start: true, in_progress: false, step: 'welcome', skip: false };
    page();
    await screen.findByRole('button', { name: /Continue with Plex/ });
    expect(screen.getByTestId('start-intro').textContent).toMatch(/Plex library/);
    expect(screen.getByTestId('start-needs').textContent).toMatch(/Plex Media Server/);
  });

  it('Show reveals the password and Hide masks it again; the hint gives the minimum', async () => {
    status = { needs_start: true, in_progress: false, step: 'welcome', skip: true };
    page();
    fireEvent.click(await screen.findByRole('button', { name: 'Skip' }));
    const pw = screen.getByLabelText('Password') as HTMLInputElement;
    expect(pw.type).toBe('password');
    fireEvent.click(screen.getByRole('button', { name: 'Show password' }));
    expect(pw.type).toBe('text');
    fireEvent.click(screen.getByRole('button', { name: 'Hide password' }));
    expect(pw.type).toBe('password');
    expect(document.getElementById(pw.getAttribute('aria-describedby')!)!.textContent).toMatch(/At least 8 characters/);
  });

  it('after the account: Luma is ready, names the checklist, and Open Home finishes', async () => {
    status = { needs_start: true, in_progress: false, step: 'welcome', skip: true };
    page();
    fireEvent.click(await screen.findByRole('button', { name: 'Skip' }));
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'taylor' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'correct horse' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Create account' })); });
    expect(await screen.findByText('Luma is ready')).toBeTruthy();
    expect(screen.getByTestId('start-ready-next').textContent).toMatch(/checklist/);
    expect(calls.some(c => c[0] === '/api/start/finish')).toBe(false);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Open Home' })); });
    await waitFor(() => expect(calls.some(c => c[0] === '/api/start/finish')).toBe(true));
  });

  it('coming back mid-setup with the password already set lands on Luma is ready', async () => {
    status = { needs_start: true, in_progress: true, password_set: true, server: 'Basement' };
    page();
    expect(await screen.findByText('Luma is ready')).toBeTruthy();
    expect(screen.getByTestId('start-ready-next').textContent).not.toMatch(/Plex,/);
  });
});
