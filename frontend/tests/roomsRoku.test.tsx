/** Roku TV support in Settings > Rooms: Add Room wizard (TV type -> Roku how-to -> Connect -> Smart home),
 * Edit Room (Connected/Roku chips, no ADB 5555 switch, TV power chip -> wake=roku, Advanced port 8060, WoL),
 * and PickStep Add by IP -> Roku TV. All network is mocked. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { RoomsSettings, playerLine } from '@/components/rooms/RoomsSettings';
import { badge, pairFailLabel, type Room } from '@/components/rooms/roomsApi';

type Call = { url: string; method: string; body: unknown };

function stub(rooms: Room[], calls: Call[], opts?: { connectOk?: boolean; connectHint?: string; deviceName?: string }) {
  let view = { rooms: [...rooms], default_room_id: rooms.find(r => r.default)?.id || '' };
  let connectOk = opts?.connectOk !== false;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const u = String(url);
    calls.push({ url: u, method, body });
    if (u.endsWith('/players')) return new Response(JSON.stringify({ players: [] }), { status: 200 });
    if (u.endsWith('/mac')) return new Response(JSON.stringify({ mac: 'AA:BB:CC:DD:EE:FF' }), { status: 200 });
    if (method === 'POST' && u.endsWith('/api/rooms')) {
      const r: Room = { id: 'new', name: body.name, default: !view.rooms.length, harmony_hub: '', player: null };
      view = { rooms: [...view.rooms, r], default_room_id: view.default_room_id || 'new' };
      return new Response(JSON.stringify(view), { status: 201 });
    }
    if (method === 'POST' && u.endsWith('/connect')) {
      if (!connectOk) {
        connectOk = true; // allow retry to succeed
        return new Response(JSON.stringify({ ok: false, state: 'failed', hint: opts?.connectHint || 'roku_disabled' }), { status: 200 });
      }
      const pid = u.split('/').slice(-2)[0];
      const host = body?.player?.host || '192.168.1.90';
      const name = opts?.deviceName || 'Bedroom Roku TV';
      view = {
        ...view,
        rooms: view.rooms.map(r => r.id === pid ? {
          ...r,
          player: {
            id: 'd-roku', name, product: '', platform: 'roku', machine_id: '',
            host, port: body?.port ?? 8060, mac: '', harmony_activity: '', paired: true, online: true, wake: 'roku' as const,
          },
        } : r),
      };
      return new Response(JSON.stringify({ ok: true, state: 'connected', hint: 'connected', connectPort: body?.port ?? 8060, deviceName: name }));
    }
    if (method === 'PUT') {
      const id = u.split('/').pop()!;
      view = {
        ...view,
        rooms: view.rooms.map(r => r.id !== id ? r : {
          ...r,
          player: r.player ? { ...r.player, ...(body.wake ? { wake: body.wake } : {}), ...(body.port ? { port: Number(body.port) } : {}) } : r.player,
        }),
      };
      return new Response(JSON.stringify(view));
    }
    if (method === 'DELETE') {
      view = { ...view, rooms: view.rooms.filter(r => !u.endsWith('/' + r.id)) };
      return new Response(JSON.stringify(view));
    }
    return new Response(JSON.stringify(view));
  }));
}

const writes = (calls: Call[]) => calls.filter(c => c.method !== 'GET');
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Roku TV in Settings > Rooms', () => {
  it('wizard: Name -> Roku TV -> Control by mobile apps -> Connect (fail + retry) -> Smart home No saves wake=roku', async () => {
    const calls: Call[] = [];
    stub([], calls, { connectOk: false, connectHint: 'roku_disabled', deviceName: 'Bedroom Roku TV' });
    render(<RoomsSettings wide={false} />);
    await waitFor(() => expect(screen.getByTestId('rooms-empty')).toBeTruthy());
    fireEvent.click(screen.getByTestId('rooms-empty-add'));

    // Step 1: Name
    fireEvent.change(screen.getByTestId('room-name'), { target: { value: 'Bedroom' } });
    fireEvent.click(screen.getByTestId('room-next'));

    // Step 2: TV type
    await waitFor(() => expect(screen.getByTestId('wiz-type-step')).toBeTruthy());
    expect((screen.getByTestId('wiz-type-continue') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByTestId('wiz-type-roku'));
    fireEvent.click(screen.getByTestId('wiz-type-continue'));

    // Step 3: Roku setup instructions
    await waitFor(() => expect(screen.getByTestId('wiz-roku-howto')).toBeTruthy());
    expect(screen.getByTestId('wiz-roku-steps').textContent).toContain('Control by mobile apps');
    fireEvent.click(screen.getByTestId('wiz-roku-continue'));

    // Step 4: Connect — invalid IP blocked client-side
    await waitFor(() => expect(screen.getByTestId('wiz-roku-connect-step')).toBeTruthy());
    fireEvent.change(screen.getByTestId('room-roku-ip'), { target: { value: '999.1.1.1' } });
    fireEvent.click(screen.getByTestId('room-roku-connect'));
    expect(screen.getByTestId('wiz-roku-invalid').textContent).toBe('Enter an IP address');
    expect(calls.filter(c => c.url.endsWith('/connect'))).toHaveLength(0);

    // Valid IP -> first attempt fails with roku_disabled -> shows clear label
    fireEvent.change(screen.getByTestId('room-roku-ip'), { target: { value: '192.168.1.90' } });
    fireEvent.click(screen.getByTestId('room-roku-connect'));
    await waitFor(() => expect(screen.getByTestId('wiz-roku-fail').textContent).toBe(pairFailLabel('roku_disabled')));

    // Retry succeeds -> shows discovered name and Connected chip
    fireEvent.click(screen.getByTestId('room-roku-connect'));
    await waitFor(() => expect(screen.getByTestId('wiz-roku-ok').textContent).toBe('Connected'));
    expect(screen.getByRole('heading', { name: 'Bedroom Roku TV' })).toBeTruthy();
    const connectCall = writes(calls).find(c => c.url.endsWith('/connect'))!;
    expect(connectCall.body).toEqual({ player: { host: '192.168.1.90', platform: 'roku' }, port: 8060 });

    // Step 5: Smart home No -> saves wake='roku'
    fireEvent.click(screen.getByTestId('wiz-roku-done'));
    await waitFor(() => expect(screen.getByTestId('wiz-smarthome')).toBeTruthy());
    fireEvent.click(screen.getByTestId('wiz-smarthome-no'));
    fireEvent.click(screen.getByTestId('wiz-smarthome-continue'));
    await waitFor(() => expect(writes(calls).some(c => c.method === 'PUT' && (c.body as { wake?: string }).wake === 'roku')).toBe(true));
  });

  it('Back from TV type deletes empty room shell', async () => {
    const calls: Call[] = [];
    stub([], calls);
    render(<RoomsSettings wide={false} />);
    await waitFor(() => expect(screen.getByTestId('rooms-empty')).toBeTruthy());
    fireEvent.click(screen.getByTestId('rooms-empty-add'));
    fireEvent.change(screen.getByTestId('room-name'), { target: { value: 'Guest Room' } });
    fireEvent.click(screen.getByTestId('room-next'));
    await waitFor(() => expect(screen.getByTestId('wiz-type-step')).toBeTruthy());
    fireEvent.click(screen.getByLabelText('Back'));
    await waitFor(() => expect(writes(calls).some(c => c.method === 'DELETE' && c.url === '/api/rooms/new')).toBe(true));
  });

  it('Edit Room for a Roku TV: Connected + Roku chips, no 5555 switch, port 8060, WoL toggle', async () => {
    const rokuRoom: Room = {
      id: 'br', name: 'Bedroom', default: true, harmony_hub: '',
      player: {
        id: 'd1', name: 'Bedroom Roku TV', product: '', platform: 'roku', machine_id: '',
        host: '192.168.1.90', port: 8060, mac: '', harmony_activity: '', paired: true, online: true, wake: 'roku',
      },
    };
    const calls: Call[] = [];
    stub([rokuRoom], calls);
    render(<RoomsSettings wide={false} />);
    await waitFor(() => expect(screen.getByTestId('room-row')).toBeTruthy());
    fireEvent.click(screen.getByTestId('room-row'));

    expect(screen.getByTestId('room-paired').textContent).toBe('Connected');
    expect(screen.getByTestId('room-platform').textContent).toBe('Roku');
    expect(screen.queryByTestId('room-connect-5555')).toBeNull();
    expect(screen.getByRole('radio', { name: 'TV' }).getAttribute('aria-checked')).toBe('true');

    fireEvent.click(screen.getByTestId('room-advanced-toggle'));
    expect((screen.getByTestId('room-port-input') as HTMLInputElement).value).toBe('8060');

    // Toggle WoL on -> saves wake='wol'
    fireEvent.click(screen.getByRole('switch', { name: 'Wake-on-LAN' }));
    await waitFor(() => expect((screen.getByTestId('room-mac') as HTMLInputElement).value).toBe('AA:BB:CC:DD:EE:FF'));
    fireEvent.click(screen.getByTestId('room-save'));
    await waitFor(() => expect(writes(calls)).toEqual([
      { url: '/api/rooms/br', method: 'PUT', body: { wake: 'wol', mac: 'AA:BB:CC:DD:EE:FF' } },
    ]));
  });

  it('Add/Change TV by IP lets you pick Roku TV', async () => {
    const empty: Room = { id: 'br', name: 'Bedroom', default: true, harmony_hub: '', player: null };
    const calls: Call[] = [];
    stub([empty], calls);
    render(<RoomsSettings wide={false} />);
    await waitFor(() => expect(screen.getByTestId('room-row')).toBeTruthy());
    fireEvent.click(screen.getByTestId('room-row'));
    fireEvent.click(screen.getByTestId('room-add-player'));
    fireEvent.click(screen.getByTestId('room-by-ip'));
    fireEvent.click(screen.getByTestId('room-ip-type-roku'));
    fireEvent.change(screen.getByTestId('room-ip'), { target: { value: '192.168.1.95' } });
    fireEvent.click(screen.getByTestId('room-pick-go'));
    await waitFor(() => expect(writes(calls).some(c => c.url.endsWith('/connect'))).toBe(true));
    expect(writes(calls).find(c => c.url.endsWith('/connect'))!.body).toEqual({
      player: { host: '192.168.1.95', platform: 'roku' },
    });
  });

  it('badge and playerLine format Roku players cleanly', () => {
    const r: Room = {
      id: 'br', name: 'Bedroom', default: true, harmony_hub: '',
      player: {
        id: 'd1', name: 'Bedroom Roku TV', product: 'Plex for Roku', platform: 'roku', machine_id: '',
        host: '192.168.1.90', port: 8060, mac: '', harmony_activity: '', paired: true, online: true, wake: 'roku',
      },
    };
    expect(badge(r.player)).toBe('RK');
    expect(playerLine(r)).toBe('Online · Wake with Roku');
  });
});
