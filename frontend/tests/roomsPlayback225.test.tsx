/** MobilePlaybackSheet bottom-shelf playback flow:
 * - Multiple rooms use the bottom shelf ("Select Room", default room sorted first) with NO centered Play-in popup on top.
 * - Single usable room auto-selects and starts playback inside the shelf.
 * - Non-admin slim rooms (available: true, no host) play by room_id.
 * - Shuffle, multiple libraries, multiple devices, and error retry stay inside the shelf.
 * Every request is mocked; play/playqueue calls are recorded, never sent anywhere. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MobilePlaybackSheet } from '@/components/media/MovieDetailModal/MobilePlaybackSheet';

const dev = (id: string, host = '192.168.1.40') => ({
  id, name: id, platform: 'android_tv', host, connectPort: 5555, services: [{ id: `${id}-p`, type: 'plex' }],
});
const LR = { id: 'lr', name: 'Living Room', devices: [dev('shield')] };
const BR = { id: 'br', name: 'Bedroom', devices: [dev('atv', '192.168.1.41')] };
const EMPTY = { id: 'of', name: 'Office', devices: [dev('x', '')] };

function stub(rooms: unknown[], defaultRoom = '') {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (u: RequestInfo | URL, init?: RequestInit) => {
    const url = String(u);
    calls.push(`${init?.method || 'GET'} ${url}`);
    if (url.includes('/api/settings/rooms')) {
      return new Response(JSON.stringify({ rooms, defaultPlaybackTarget: { roomId: defaultRoom, deviceId: '', serviceId: '' } }));
    }
    if (url.includes('/api/plex/playqueue')) return new Response(JSON.stringify({ success: true, play_queue_id: 99 }));
    if (url.includes('/api/player/play')) return new Response(JSON.stringify({ success: true }));
    return new Response(JSON.stringify({}), { status: 200 });
  }));
  return calls;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const plays = (calls: string[]) => calls.filter(c => c.includes('/api/player/play'));

describe('MobilePlaybackSheet bottom shelf room selection', () => {
  it('multiple rooms: uses the Select Room shelf (default room first) and never renders the centered Play-in popup', async () => {
    let body: Record<string, unknown> | null = null;
    const calls = stub([LR, BR], 'br');
    const f = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation(async (u: RequestInfo | URL, init?: RequestInit) => {
      if (String(u).includes('/api/player/play')) body = JSON.parse(String(init!.body));
      return inner(u, init);
    });

    render(<MobilePlaybackSheet ratingKey={11} title="Dune" onClose={() => {}} />);

    expect(await screen.findByText('Select Room')).toBeTruthy();
    const lrBtn = await screen.findByRole('button', { name: 'Living Room' });
    const brBtn = screen.getByRole('button', { name: 'Bedroom' });
    expect(screen.queryByTestId('play-in')).toBeNull();
    expect(screen.queryByTestId('playing-toast')).toBeNull();
    // Default room (Bedroom) is sorted first in the shelf
    const buttons = screen.getAllByRole('button').map(b => b.textContent);
    expect(buttons).toEqual(['Bedroom', 'Living Room']);
    expect(plays(calls)).toEqual([]);

    fireEvent.click(lrBtn);
    await waitFor(() => expect(screen.getByText('Playing in Living Room')).toBeTruthy());
    expect(body).toMatchObject({ room_id: 'lr' });
    expect(brBtn).toBeTruthy();
    expect(screen.queryByTestId('play-in')).toBeNull();
  });

  it('one usable room auto-selects and plays inside the shelf without showing the popup', async () => {
    const calls = stub([LR, EMPTY]);
    render(<MobilePlaybackSheet ratingKey={11} title="Dune: Part Two" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByText('Playing in Living Room')).toBeTruthy());
    expect(screen.queryByTestId('play-in')).toBeNull();
    expect(screen.queryByTestId('playing-toast')).toBeNull();
    expect(plays(calls)).toEqual(['POST /api/player/play']);
  });

  it('no usable room stays on Select Room with Offline disabled and never plays', async () => {
    const calls = stub([EMPTY]);
    render(<MobilePlaybackSheet ratingKey={11} title="Dune" onClose={() => {}} />);
    const btn = (await screen.findByRole('button', { name: /Office/ })) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.textContent).toContain('Offline');
    expect(screen.queryByTestId('play-in')).toBeNull();
    await act(async () => { await new Promise(r => setTimeout(r, 40)); });
    expect(plays(calls)).toEqual([]);
  });

  it('non-admin room with two available players advances to Select Device in the shelf', async () => {
    const open = (id: string) => ({ id, name: id, platform: 'android_tv', available: true, services: [{ id: `${id}-p`, type: 'plex' }] });
    stub([{ id: 'lr', name: 'Living Room', devices: [open('shield'), open('chromecast')] }]);
    render(<MobilePlaybackSheet ratingKey={11} title="Dune" onClose={() => {}} />);
    expect(await screen.findByText('Select Device')).toBeTruthy();
    expect(screen.getByText('shield')).toBeTruthy();
    expect(screen.getByText('chromecast')).toBeTruthy();
    expect(screen.queryByTestId('play-in')).toBeNull();
  });

  it('TV Shuffle uses the Select Room shelf (no Play-in popup) and starts shuffle playback', async () => {
    const calls = stub([LR, BR], 'lr');
    render(<MobilePlaybackSheet ratingKey={5} title="Severance" shuffle shuffleLabel="Shuffling Severance..." onClose={() => {}} />);
    expect(await screen.findByText('Select Room')).toBeTruthy();
    expect(screen.queryByTestId('play-in')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Living Room' }));
    await waitFor(() => expect(screen.getByText('Playing in Living Room')).toBeTruthy());
    expect(calls.some(c => c.includes('/api/plex/playqueue'))).toBe(true);
    expect(calls.some(c => c.includes('/api/player/play'))).toBe(true);
  });

  it('a failed play shows the error and Try Again returns to Select Room in the shelf', async () => {
    stub([LR, BR], 'lr');
    const f = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation(async (u: RequestInfo | URL, init?: RequestInit) =>
      String(u).includes('/api/player/play')
        ? new Response(JSON.stringify({ success: false, message: 'Bedroom is offline' }))
        : inner(u, init));
    render(<MobilePlaybackSheet ratingKey={11} title="Dune" onClose={() => {}} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Bedroom' }));
    expect(await screen.findByText('Bedroom is offline')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Try Again' }));
    expect(await screen.findByText('Select Room')).toBeTruthy();
    expect(screen.queryByTestId('play-in')).toBeNull();
  });

  it('non-admin single slim room (no host, available: true) plays by room_id inside the shelf', async () => {
    let body: Record<string, unknown> | null = null;
    const slim = {
      id: 'br', name: 'Bedroom', default: false,
      devices: [{ id: 'br-d', name: 'Bedroom', platform: 'android_tv', available: true, services: [{ id: 'br-p', type: 'plex' }] }],
    };
    stub([slim]);
    const f = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation(async (u: RequestInfo | URL, init?: RequestInit) => {
      if (String(u).includes('/api/player/play')) body = JSON.parse(String(init!.body));
      return inner(u, init);
    });
    render(<MobilePlaybackSheet ratingKey={11} title="Dune" onClose={() => {}} />);
    await waitFor(() => expect(screen.getByText('Playing in Bedroom')).toBeTruthy());
    expect(body).toMatchObject({ room_id: 'br', device_id: 'br-d', service_id: 'br-p', client_ip: '' });
  });
});
