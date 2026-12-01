/** v373 Rooms: a TV paired on a Wireless debugging port shows its port and a Connect button; Connect shows a spinner,
 * then "Switching to port 5555…", and ends on Port 5555. All network mocked. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ implicit: false, authenticated: true }) }));
import { RoomsSettings } from '@/components/rooms/RoomsSettings';
import type { Room } from '@/components/rooms/roomsApi';

const P = { id: 'd', name: '192.168.1.108', product: '', platform: 'android_tv', machine_id: '', host: '192.168.1.108',
  port: 37225, mac: '', harmony_activity: '', paired: true, online: true, wake: 'adb' as const };
const B: Room = { id: 'bs', name: 'Basement', default: false, harmony_hub: '', player: P };
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

function stub(answer: Record<string, unknown>) {
  let port = 37225;
  let release: () => void = () => {};
  const gate = new Promise<void>(r => { release = r; });
  const posts: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const u = String(url);
    if (u.endsWith('/connect')) {
      posts.push(u);
      await gate;
      if (typeof answer.connectPort === 'number') port = answer.connectPort;
      return json(answer);
    }
    if (u.includes('/api/rooms')) return json({ rooms: [{ ...B, player: { ...P, port } }], default_room_id: '' });
    void init;
    return json({});
  }));
  return { posts, release: () => release() };
}

describe('v373 Connect switches a Wireless debugging TV to 5555', () => {
  it('shows the port and a Connect button, a spinner while it runs, then Port 5555', async () => {
    const s = stub({ ok: true, state: 'connected', hint: 'connected', switchedTo5555: true, connectPort: 5555 });
    render(<RoomsSettings wide={false} />);
    fireEvent.click(await screen.findByTestId('room-row'));
    expect(screen.getByTestId('room-port').textContent).toBe('Port 37225');
    expect(screen.queryByTestId('room-pair')).toBeNull();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fireEvent.click(screen.getByTestId('room-connect-5555'));
    expect(screen.getByTestId('room-paired').textContent).toBe('Connecting…');
    expect(screen.getByTestId('room-spinner')).toBeTruthy();
    await act(async () => { vi.advanceTimersByTime(2600); });
    expect(screen.getByTestId('room-paired').textContent).toBe('Switching to port 5555…');
    s.release();
    await waitFor(() => expect(screen.getByTestId('room-port').textContent).toBe('Port 5555'));
    expect(screen.getByTestId('room-paired').textContent).toBe('Paired');
    expect(screen.queryByTestId('room-connect-5555')).toBeNull();
    expect(screen.queryByTestId('room-spinner')).toBeNull();
    expect(s.posts).toEqual(['/api/rooms/bs/connect']);
  });

  it('keeps the old port when the switch did not take', async () => {
    const s = stub({ ok: true, state: 'connected', hint: 'connected', switchedTo5555: false, connectPort: 37225, switchReason: 'tcpip_failed' });
    render(<RoomsSettings wide={false} />);
    fireEvent.click(await screen.findByTestId('room-row'));
    fireEvent.click(screen.getByTestId('room-connect-5555'));
    s.release();
    await waitFor(() => expect(screen.getByTestId('room-paired').textContent).toBe('Paired'));
    expect(screen.getByTestId('room-port').textContent).toBe('Port 37225');
    expect(screen.getByTestId('room-switch').textContent).toBe('Port 5555 failed');
    expect(screen.getByTestId('room-connect-5555')).toBeTruthy();
  });

  it('says Not connected when the switch failed and the old port is gone', async () => {
    const s = stub({ ok: true, state: 'connected', hint: 'connected', switchedTo5555: false, connectPort: 37225, switchReason: 'tcpip_failed', portLost: true });
    render(<RoomsSettings wide={false} />);
    fireEvent.click(await screen.findByTestId('room-row'));
    fireEvent.click(screen.getByTestId('room-connect-5555'));
    s.release();
    await waitFor(() => expect(screen.getByTestId('room-paired').textContent).toBe('Not connected'));
    expect(screen.getByTestId('room-switch').textContent).toBe('Port 5555 failed');
    expect(screen.getByTestId('room-connect-5555')).toBeTruthy();
  });

  it('a TV on 5555 has no Connect button', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => (String(url).includes('/api/rooms')
      ? json({ rooms: [{ ...B, player: { ...P, port: 5555 } }], default_room_id: '' }) : json({}))));
    render(<RoomsSettings wide={false} />);
    fireEvent.click(await screen.findByTestId('room-row'));
    expect(screen.getByTestId('room-port').textContent).toBe('Port 5555');
    expect(screen.queryByTestId('room-connect-5555')).toBeNull();
  });
});
