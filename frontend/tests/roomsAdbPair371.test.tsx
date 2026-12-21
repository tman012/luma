/** v371 Add Room Pair (Android 11+ Wireless debugging): field parsing/validation, the submit flow
 * (IP address, pairing port, pairing code, connect port → one POST .../connect), failure states, and
 * the name step recovering from a repeated server error. fetch is stubbed; nothing leaves the test. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { RoomsSettings } from '@/components/rooms/RoomsSettings';
import { parseCode, parseHost, parsePairForm, parsePort, splitHostPort, withPastedHost } from '@/components/rooms/adbPairForm';
import { pairFailLabel, type Room } from '@/components/rooms/roomsApi';

describe('adbPairForm parsing', () => {
  it('splits ip:port as the TV shows it, ignoring whitespace', () => {
    expect(splitHostPort(' 192.168.1.20:37099 ')).toEqual({ host: '192.168.1.20', port: '37099' });
    expect(splitHostPort('192.168.1.20')).toEqual({ host: '192.168.1.20', port: '' });
    expect(splitHostPort('41555')).toEqual({ host: '', port: '41555' });
  });

  it('ports are 1-65535, digits only, and may be pasted as ip:port', () => {
    expect(parsePort('5555')).toBe(5555);
    expect(parsePort(' 41555 ')).toBe(41555);
    expect(parsePort('192.168.1.20:37099')).toBe(37099);
    for (const bad of ['', '0', '65536', '12a', '-1', '5555.0', '1234567']) expect(parsePort(bad)).toBeNull();
  });

  it('IP addresses are IPv4 with octets 0-255', () => {
    expect(parseHost('192.168.1.20')).toBe('192.168.1.20');
    expect(parseHost(' 10.0.0.5 ')).toBe('10.0.0.5');
    expect(parseHost('10.0.0.5:37099')).toBe('10.0.0.5');
    for (const bad of ['', '192.168.1', '192.168.1.256', '999.1.1.1', 'tv.local', '1.2.3.4.5']) expect(parseHost(bad)).toBeNull();
  });

  it('the pairing code is six digits; grouping spaces and dashes are dropped', () => {
    expect(parseCode('482913')).toBe('482913');
    expect(parseCode(' 482 913 ')).toBe('482913');
    expect(parseCode('482-913')).toBe('482913');
    for (const bad of ['', '48291', '4829134', '48291a']) expect(parseCode(bad)).toBeNull();
  });

  it('parsePairForm returns every bad field, or the typed values as numbers', () => {
    expect(parsePairForm({ ip: '192.168.1.20', pairPort: '37123', code: '482 913', connectPort: '41555' }))
      .toEqual({ ok: true, value: { host: '192.168.1.20', pairPort: 37123, code: '482913', connectPort: 41555 } });
    expect(parsePairForm({ ip: '192.168.1', pairPort: '0', code: '12', connectPort: 'x' }))
      .toEqual({ ok: false, errors: { ip: true, pairPort: true, code: true, connectPort: true } });
  });

  it('blank pairing port and code is connect-only, defaulting the connect port to 5555', () => {
    expect(parsePairForm({ ip: '192.168.1.20', pairPort: '', code: '', connectPort: '' }))
      .toEqual({ ok: true, value: { host: '192.168.1.20', connectPort: 5555 } });
    expect(parsePairForm({ ip: '192.168.1.20:5555', pairPort: '', code: '', connectPort: '' }))
      .toEqual({ ok: true, value: { host: '192.168.1.20', connectPort: 5555 } });
    expect(parsePairForm({ ip: '192.168.1.20', pairPort: '', code: '', connectPort: '5555' }))
      .toEqual({ ok: true, value: { host: '192.168.1.20', connectPort: 5555 } });
  });

  it('a half-filled pairing form is still invalid', () => {
    expect(parsePairForm({ ip: '192.168.1.20', pairPort: '37123', code: '', connectPort: '5555' }))
      .toEqual({ ok: false, errors: { code: true } });
    expect(parsePairForm({ ip: '192.168.1.20', pairPort: '', code: '482913', connectPort: '5555' }))
      .toEqual({ ok: false, errors: { pairPort: true } });
  });

  it('a port after the IP fills an empty pairing port; a typed pairing port wins', () => {
    const r = parsePairForm({ ip: '192.168.1.20:37123', pairPort: '', code: '482913', connectPort: '41555' });
    expect(r.ok && r.value.pairPort).toBe(37123);
    const r2 = parsePairForm({ ip: '192.168.1.20:9', pairPort: '37000', code: '482913', connectPort: '41555' });
    expect(r2.ok && r2.value.pairPort).toBe(37000);
  });

  it('pasting ip:port into a port field fills an empty IP field only', () => {
    const empty = { ip: '', pairPort: '', code: '', connectPort: '' };
    expect(withPastedHost(empty, 'connectPort', '192.168.1.20:41555')).toEqual({ ...empty, ip: '192.168.1.20', connectPort: '192.168.1.20:41555' });
    expect(withPastedHost({ ...empty, ip: '10.0.0.2' }, 'pairPort', '192.168.1.20:37123').ip).toBe('10.0.0.2');
  });

  it('failure labels name the stage', () => {
    expect(pairFailLabel('pair_failed')).toBe('Pairing failed');
    expect(pairFailLabel('connect_failed')).toBe("Couldn't connect");
    expect(pairFailLabel('unauthorized')).toBe('Accept the prompt on the TV and try again');
    expect(pairFailLabel('refused')).toBe('Accept the prompt on the TV and try again');
  });
});

type Call = { url: string; method: string; body: unknown };
type ConnectReply = { ok: boolean; state: string; hint: string; stage?: string };

function stub(calls: Call[], connect: ConnectReply[], createErrors: Record<string, string>[] = []) {
  let view = { rooms: [] as Room[], default_room_id: '' };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    const u = String(url);
    calls.push({ url: u, method, body });
    if (method === 'POST' && u.endsWith('/api/rooms')) {
      const err = createErrors.shift();
      if (err) return new Response(JSON.stringify({ errors: err }), { status: 400 });
      const name = String(body.name).split(/\s+/).join(' ');
      view = { rooms: [{ id: 'new', name, default: true, harmony_hub: '', player: null }], default_room_id: 'new' };
      return new Response(JSON.stringify(view), { status: 201 });
    }
    if (method === 'POST' && u.endsWith('/connect')) {
      const reply = connect.shift() || { ok: true, state: 'connected', hint: 'connected' };
      if (reply.ok) {
        view = { ...view, rooms: view.rooms.map(r => ({ ...r, player: {
          id: 'd', name: 'Living Room TV', product: '', platform: 'android_tv', machine_id: '', host: body.player.host,
          port: body.port, mac: '', harmony_activity: '', paired: true, online: true, wake: 'adb' as const } })) };
      }
      return new Response(JSON.stringify(reply), { status: 200 });
    }
    if (method === 'PUT') return new Response(JSON.stringify(view));
    if (method === 'DELETE') { view = { rooms: [], default_room_id: '' }; return new Response(JSON.stringify(view)); }
    return new Response(JSON.stringify(view));
  }));
}

const connects = (calls: Call[]) => calls.filter(c => c.method === 'POST' && c.url.endsWith('/connect'));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function toPairStep(name = 'Family Room') {
  render(<RoomsSettings wide={false} />);
  await waitFor(() => expect(screen.getByTestId('rooms-empty')).toBeTruthy());
  fireEvent.click(screen.getByTestId('rooms-empty-add'));
  fireEvent.change(screen.getByTestId('room-name'), { target: { value: name } });
  fireEvent.click(screen.getByTestId('room-next'));
  await waitFor(() => expect(screen.getByTestId('wiz-type-step')).toBeTruthy());
  fireEvent.click(screen.getByTestId('wiz-type-adb'));
  fireEvent.click(screen.getByTestId('wiz-type-continue'));
  await waitFor(() => expect(screen.getByTestId('wiz-adb-howto')).toBeTruthy());
  fireEvent.click(screen.getByTestId('wiz-adb-continue'));
  await waitFor(() => expect(screen.getByTestId('wiz-player-step')).toBeTruthy());
}
const type = (testid: string, value: string) => fireEvent.change(screen.getByTestId(testid), { target: { value } });
const pairBtn = () => screen.getByTestId('room-pair') as HTMLButtonElement;

describe('v371 Add Room Pair submit flow', () => {
  it('end to end: create, pair+connect with both ports and the code, the room lists its TV', async () => {
    const calls: Call[] = []; stub(calls, []);
    await toPairStep('Family  Room');
    expect(pairBtn().disabled).toBe(true);
    type('room-ip', ' 192.168.1.20 ');
    type('room-pair-port', '37123');
    type('room-pair-code', '482 913');
    expect(pairBtn().disabled).toBe(true);                         // connect port still empty
    type('room-connect-port', '41555');
    expect(pairBtn().disabled).toBe(false);
    fireEvent.click(pairBtn());
    await waitFor(() => expect(screen.getByTestId('wiz-pair-ok')).toBeTruthy());
    expect(connects(calls)).toHaveLength(1);
    expect(connects(calls)[0].body).toEqual({ player: { host: '192.168.1.20' }, port: 41555, pair_port: 37123, pair_code: '482913' });
    expect(connects(calls)[0].url).toBe('/api/rooms/new/connect');
    // the list was reloaded before Continue: the heading names the paired TV
    expect(screen.getByRole('heading', { name: 'Living Room TV' })).toBeTruthy();
    fireEvent.click(screen.getByTestId('wiz-player-continue'));
    fireEvent.click(screen.getByTestId('wiz-smarthome-no'));
    fireEvent.click(screen.getByTestId('wiz-smarthome-continue'));
    await waitFor(() => expect(screen.getByTestId('rooms-list')).toBeTruthy());
    expect(screen.getByTestId('room-row').textContent).toContain('Family Room');
    expect(screen.getByTestId('room-row').textContent).toContain('Living Room TV');
  });

  it('IP only (no pairing code or port) connects on port 5555 and does not send pair fields', async () => {
    const calls: Call[] = []; stub(calls, []);
    await toPairStep();
    expect(pairBtn().textContent).toBe('Connect');
    expect(pairBtn().disabled).toBe(true);
    type('room-ip', '192.168.1.20');
    expect(pairBtn().disabled).toBe(false);
    fireEvent.click(pairBtn());
    await waitFor(() => expect(connects(calls)).toHaveLength(1));
    expect(connects(calls)[0].body).toEqual({ player: { host: '192.168.1.20' }, port: 5555 });
  });

  it('ip:port pasted into the IP field supplies the pairing port', async () => {
    const calls: Call[] = []; stub(calls, []);
    await toPairStep();
    type('room-ip', '192.168.1.20:37123');
    type('room-pair-code', '482913');
    type('room-connect-port', '41555');
    expect(pairBtn().disabled).toBe(false);
    fireEvent.click(pairBtn());
    await waitFor(() => expect(connects(calls)).toHaveLength(1));
    expect(connects(calls)[0].body).toMatchObject({ player: { host: '192.168.1.20' }, pair_port: 37123, port: 41555 });
  });

  it('invalid fields are marked and nothing is sent', async () => {
    const calls: Call[] = []; stub(calls, []);
    await toPairStep();
    type('room-ip', '192.168.1.300');
    type('room-pair-port', '37123');
    type('room-pair-code', '48291');
    type('room-connect-port', '41555');
    fireEvent.click(pairBtn());
    expect(screen.getByTestId('wiz-pair-invalid').textContent).toBe('Enter an IP address');
    expect(screen.getByTestId('room-ip').getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByTestId('room-pair-code').getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByTestId('room-pair-port').getAttribute('aria-invalid')).toBeNull();
    expect(connects(calls)).toHaveLength(0);
    type('room-ip', '192.168.1.30');
    expect(screen.getByTestId('wiz-pair-invalid').textContent).toBe('Enter the 6-digit pairing code');
  });

  it.each([
    [{ ok: false, state: 'failed', hint: 'pair_failed', stage: 'pair' }, 'Pairing failed'],
    [{ ok: false, state: 'failed', hint: 'connect_failed', stage: 'connect' }, "Couldn't connect"],
    [{ ok: false, state: 'unauthorized', hint: 'unauthorized', stage: 'connect' }, 'Accept the prompt on the TV and try again'],
  ])('failure %j shows %s, keeps the fields and adds no TV; a retry can succeed', async (reply, label) => {
    const calls: Call[] = []; stub(calls, [reply]);
    await toPairStep();
    type('room-ip', '192.168.1.20'); type('room-pair-port', '37123'); type('room-pair-code', '482913'); type('room-connect-port', '41555');
    fireEvent.click(pairBtn());
    await waitFor(() => expect(screen.getByTestId('wiz-pair-fail').textContent).toBe(label));
    expect(screen.queryByTestId('wiz-pair-ok')).toBeNull();
    expect((screen.getByTestId('room-pair-code') as HTMLInputElement).value).toBe('482913');
    expect(pairBtn().disabled).toBe(false);
    fireEvent.click(pairBtn());
    await waitFor(() => expect(screen.getByTestId('wiz-pair-ok')).toBeTruthy());
    expect(connects(calls)).toHaveLength(2);
  });

  it('the name step recovers after the same server error twice', async () => {
    const calls: Call[] = [];
    stub(calls, [], [{ name: 'A room has this name' }, { name: 'A room has this name' }]);
    render(<RoomsSettings wide={false} />);
    await waitFor(() => expect(screen.getByTestId('rooms-empty')).toBeTruthy());
    fireEvent.click(screen.getByTestId('rooms-empty-add'));
    type('room-name', 'Den');
    const next = () => screen.getByTestId('room-next') as HTMLButtonElement;
    fireEvent.click(next());
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe('A room has this name'));
    await waitFor(() => expect(next().disabled).toBe(false));
    fireEvent.click(next());
    await waitFor(() => expect(calls.filter(c => c.method === 'POST').length).toBe(2));
    await waitFor(() => expect(next().disabled).toBe(false));     // was stuck disabled when the error text repeated
    fireEvent.click(next());
    await waitFor(() => expect(screen.getByTestId('wiz-type-step')).toBeTruthy());
  });
});
