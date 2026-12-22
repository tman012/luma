/** Kodi players & multi-player rooms:
 * - Add labeled Kodi player ("Ugoos" at 192.168.1.165) to an existing room (Basement) in Settings > Rooms
 * - Edit / test / remove additional Kodi player, rename primary player label
 * - Add Room wizard Kodi flow
 * - Watch playback sheet: selecting Basement with 2 players shows Select Device ("Basement TV" and "Ugoos" Kodi),
 *   and picking "Ugoos" sends POST /api/player/play with device_id and service_id. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { RoomsSettings } from '@/components/rooms/RoomsSettings';
import { MobilePlaybackSheet } from '@/components/media/MovieDetailModal/MobilePlaybackSheet';
import { pairFailLabel, type Room, type RoomPlayer } from '@/components/rooms/roomsApi';

type Call = { url: string; method: string; body: unknown };

const TV: RoomPlayer = {
  id: 'tv1', name: 'Basement TV', product: '', platform: 'android_tv', machine_id: '',
  host: '192.168.1.108', port: 5555, mac: '', harmony_activity: '', paired: true, online: true, wake: 'adb', service: 'plex',
};
const BASEMENT: Room = { id: 'bs', name: 'Basement', default: true, harmony_hub: '', player: TV, players: [TV] };

function stubRooms(rooms: Room[], calls: Call[], opts?: { failFirstAdd?: boolean }) {
  let view = { rooms: [...rooms], default_room_id: rooms.find(r => r.default)?.id || '' };
  let failAdd = opts?.failFirstAdd === true;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const u = String(url);
    calls.push({ url: u, method, body });

    if (method === 'POST' && /\/api\/rooms\/[^/]+\/players\/[^/]+\/connect$/.test(u)) {
      return new Response(JSON.stringify({ ok: true, state: 'connected', hint: 'connected' }));
    }
    if (method === 'POST' && /\/api\/rooms\/[^/]+\/players$/.test(u)) {
      if (failAdd) {
        failAdd = false;
        return new Response(JSON.stringify({ ok: false, state: 'failed', hint: 'kodi_unreachable' }));
      }
      const rid = u.split('/').slice(-2)[0];
      const added: RoomPlayer = {
        id: 'ugoos', name: body.name, product: '', platform: 'network', machine_id: '',
        host: body.host, port: Number(body.port || 8080), mac: '', harmony_activity: body.harmony_activity || '',
        paired: true, online: true, wake: 'none', service: 'kodi',
        kodi_username: body.kodi_username || '', kodi_password_set: !!body.kodi_password,
      };
      view = {
        ...view,
        rooms: view.rooms.map(r => r.id !== rid ? r : { ...r, players: [...(r.players || (r.player ? [r.player] : [])), added] }),
      };
      return new Response(JSON.stringify({ ok: true, state: 'connected', hint: 'connected', player_id: 'ugoos', ...view }), { status: 201 });
    }
    if (method === 'PUT' && /\/api\/rooms\/[^/]+\/players\/[^/]+$/.test(u)) {
      const parts = u.split('/');
      const pid = parts[parts.length - 1];
      const rid = parts[parts.length - 3];
      view = {
        ...view,
        rooms: view.rooms.map(r => r.id !== rid ? r : {
          ...r,
          players: (r.players || []).map(pl => pl.id !== pid ? pl : { ...pl, ...body }),
        }),
      };
      return new Response(JSON.stringify(view));
    }
    if (method === 'DELETE' && /\/api\/rooms\/[^/]+\/players\/[^/]+$/.test(u)) {
      const parts = u.split('/');
      const pid = parts[parts.length - 1];
      const rid = parts[parts.length - 3];
      view = {
        ...view,
        rooms: view.rooms.map(r => r.id !== rid ? r : {
          ...r,
          players: (r.players || []).filter(pl => pl.id !== pid),
        }),
      };
      return new Response(JSON.stringify(view));
    }
    if (method === 'POST' && u.endsWith('/api/rooms')) {
      const r: Room = { id: 'new', name: body.name, default: !view.rooms.length, harmony_hub: '', player: null, players: [] };
      view = { rooms: [...view.rooms, r], default_room_id: view.default_room_id || 'new' };
      return new Response(JSON.stringify(view), { status: 201 });
    }
    if (method === 'POST' && u.endsWith('/connect')) {
      const rid = u.split('/').slice(-2)[0];
      const pl: RoomPlayer = {
        id: 'k1', name: body.player?.name || body.player?.host || 'Kodi', product: '', platform: 'network', machine_id: '',
        host: body.player?.host || '', port: Number(body.port || 8080), mac: '', harmony_activity: '',
        paired: true, online: true, wake: 'none', service: 'kodi',
      };
      view = { ...view, rooms: view.rooms.map(r => r.id !== rid ? r : { ...r, player: pl, players: [pl] }) };
      return new Response(JSON.stringify({ ok: true, state: 'connected', hint: 'connected', connectPort: pl.port, deviceName: pl.name }));
    }
    if (method === 'PUT' && /\/api\/rooms\/[^/]+$/.test(u)) {
      const rid = u.split('/').pop()!;
      view = {
        ...view,
        rooms: view.rooms.map(r => r.id !== rid ? r : {
          ...r,
          player: r.player ? { ...r.player, ...(body.player_name ? { name: body.player_name } : {}), ...(body.wake ? { wake: body.wake } : {}) } : r.player,
        }),
      };
      return new Response(JSON.stringify(view));
    }
    return new Response(JSON.stringify(view));
  }));
}

const writes = (calls: Call[]) => calls.filter(c => c.method !== 'GET');
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Kodi players in Settings > Rooms', () => {
  it('adds a labeled Kodi player (Ugoos at 192.168.1.165) to Basement, edits/tests, and removes it', async () => {
    const calls: Call[] = [];
    stubRooms([BASEMENT], calls, { failFirstAdd: true });
    render(<RoomsSettings wide />);
    await waitFor(() => expect(screen.getByTestId('room-open')).toBeTruthy());
    fireEvent.click(screen.getByTestId('room-open'));

    // Open Add Kodi player modal — all fields start empty with no prefilled IP or placeholder
    fireEvent.click(screen.getByTestId('room-add-kodi'));
    expect(screen.getByTestId('kodi-player-modal')).toBeTruthy();
    for (const id of ['kodi-name', 'kodi-host', 'kodi-port', 'kodi-username', 'kodi-password']) {
      const inp = screen.getByTestId(id) as HTMLInputElement;
      expect(inp.value).toBe('');
      expect(inp.placeholder).toBe('');
    }
    fireEvent.change(screen.getByTestId('kodi-name'), { target: { value: 'Ugoos' } });
    fireEvent.change(screen.getByTestId('kodi-host'), { target: { value: '192.168.1.165' } });

    // First attempt fails -> clear error shown
    fireEvent.click(screen.getByTestId('kodi-submit'));
    await waitFor(() => expect(screen.getByTestId('kodi-error').textContent).toBe(pairFailLabel('kodi_unreachable')));

    // Retry succeeds -> modal closes and Ugoos is listed in Additional players
    fireEvent.click(screen.getByTestId('kodi-submit'));
    await waitFor(() => expect(screen.queryByTestId('kodi-player-modal')).toBeNull());
    const extra = screen.getByTestId('room-extra-player');
    expect(extra.textContent).toContain('Ugoos');
    expect(extra.textContent).toContain('192.168.1.165:8080');

    // Edit & test Ugoos
    fireEvent.click(screen.getByTestId('room-player-edit'));
    fireEvent.click(screen.getByTestId('kodi-test'));
    await waitFor(() => expect(screen.getByTestId('kodi-test-ok').textContent).toBe('Connected'));
    fireEvent.change(screen.getByTestId('kodi-name'), { target: { value: 'Ugoos AM6B+' } });
    fireEvent.click(screen.getByTestId('kodi-submit'));
    await waitFor(() => expect(screen.getByTestId('room-extra-player').textContent).toContain('Ugoos AM6B+'));

    // Remove Ugoos
    fireEvent.click(screen.getByTestId('room-player-remove'));
    await waitFor(() => expect(screen.queryByTestId('room-extra-player')).toBeNull());
  });

  it('renames the primary player label via Advanced -> Player label', async () => {
    const calls: Call[] = [];
    stubRooms([BASEMENT], calls);
    render(<RoomsSettings wide={false} />);
    await waitFor(() => expect(screen.getByTestId('room-row')).toBeTruthy());
    fireEvent.click(screen.getByTestId('room-row'));
    fireEvent.click(screen.getByTestId('room-advanced-toggle'));
    fireEvent.change(screen.getByTestId('room-player-name'), { target: { value: 'Shield Pro' } });
    fireEvent.click(screen.getByTestId('room-save'));
    await waitFor(() => expect(writes(calls)).toEqual([
      { url: '/api/rooms/bs', method: 'PUT', body: { player_name: 'Shield Pro' } },
    ]));
  });

  it('Add Room wizard supports Kodi as the room player', async () => {
    const calls: Call[] = [];
    stubRooms([], calls);
    render(<RoomsSettings wide={false} />);
    await waitFor(() => expect(screen.getByTestId('rooms-empty')).toBeTruthy());
    fireEvent.click(screen.getByTestId('rooms-empty-add'));
    fireEvent.change(screen.getByTestId('room-name'), { target: { value: 'Theater' } });
    fireEvent.click(screen.getByTestId('room-next'));

    await waitFor(() => expect(screen.getByTestId('wiz-type-step')).toBeTruthy());
    fireEvent.click(screen.getByTestId('wiz-type-kodi'));
    fireEvent.click(screen.getByTestId('wiz-type-continue'));

    await waitFor(() => expect(screen.getByTestId('wiz-kodi-howto')).toBeTruthy());
    fireEvent.click(screen.getByTestId('wiz-kodi-continue'));

    await waitFor(() => expect(screen.getByTestId('wiz-kodi-connect-step')).toBeTruthy());
    fireEvent.change(screen.getByTestId('room-kodi-name'), { target: { value: 'Ugoos' } });
    fireEvent.change(screen.getByTestId('room-kodi-ip'), { target: { value: '192.168.1.165' } });
    fireEvent.click(screen.getByTestId('room-kodi-connect'));

    await waitFor(() => expect(screen.getByTestId('wiz-kodi-ok').textContent).toBe('Connected'));
    expect(screen.getByRole('heading', { name: 'Ugoos' })).toBeTruthy();
    fireEvent.click(screen.getByTestId('wiz-kodi-done'));

    await waitFor(() => expect(screen.getByTestId('wiz-smarthome')).toBeTruthy());
    fireEvent.click(screen.getByTestId('wiz-smarthome-no'));
    fireEvent.click(screen.getByTestId('wiz-smarthome-continue'));
    await waitFor(() => expect(writes(calls).some(c => c.method === 'PUT' && (c.body as { wake?: string }).wake === 'none')).toBe(true));
  });
});

describe('Watch flow with multi-player room (Basement -> Basement TV or Ugoos Kodi)', () => {
  it('clicking Basement shows Select Device with Basement TV and Ugoos, and choosing Ugoos plays on Kodi', async () => {
    let playBody: Record<string, unknown> | null = null;
    const rooms = [
      {
        id: 'lr', name: 'Living Room',
        devices: [{ id: 'lr-tv', name: 'Living Room TV', platform: 'android_tv', host: '192.168.1.40', connectPort: 5555, services: [{ id: 'lr-p', type: 'plex' }] }],
      },
      {
        id: 'bs', name: 'Basement',
        devices: [
          { id: 'bs-tv', name: 'Basement TV', platform: 'android_tv', host: '192.168.1.108', connectPort: 5555, services: [{ id: 'bs-p', type: 'plex' }] },
          { id: 'ugoos', name: 'Ugoos', platform: 'network', host: '192.168.1.165', connectPort: 8080, services: [{ id: 'ugoos-k', type: 'kodi', kodi_port: 8080 }] },
        ],
      },
    ];
    vi.stubGlobal('fetch', vi.fn(async (u: RequestInfo | URL, init?: RequestInit) => {
      const url = String(u);
      if (url.includes('/api/settings/rooms')) {
        return new Response(JSON.stringify({ rooms, defaultPlaybackTarget: { roomId: 'lr', deviceId: 'lr-tv', serviceId: 'lr-p' } }));
      }
      if (url.includes('/api/player/play')) {
        playBody = JSON.parse(String(init!.body));
        return new Response(JSON.stringify({ success: true }));
      }
      return new Response(JSON.stringify({ has_resume_point: false, offset_ms: 0 }));
    }));

    render(<MobilePlaybackSheet ratingKey={777} title="Dune" onClose={() => {}} />);

    // Step 1: pick Basement
    fireEvent.click(await screen.findByRole('button', { name: 'Basement' }));

    // Step 2: Basement has 2 players -> Select Device shows both Basement TV and Ugoos (with Kodi badge)
    expect(await screen.findByText('Select Device')).toBeTruthy();
    expect(screen.getByText('Basement TV')).toBeTruthy();
    const ugoosBtn = screen.getByRole('button', { name: /Ugoos/ });
    expect(ugoosBtn.textContent).toContain('Kodi');

    // Step 3: pick Ugoos -> plays directly on Ugoos Kodi device
    fireEvent.click(ugoosBtn);
    await waitFor(() => expect(screen.getByText('Playing in Basement')).toBeTruthy());
    expect(playBody).toMatchObject({
      rating_key: 777,
      room_id: 'bs',
      device_id: 'ugoos',
      service_id: 'ugoos-k',
      client_ip: '192.168.1.165',
    });
  });
});
