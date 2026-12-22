/** v224 Settings > Rooms (Option A): /api/rooms (reads signed in; writes the signed-in owner).
 * v272: create is empty-room only; Pair (POST .../connect) persists the player on success.
 * v299: wake homeassistant + ha_power_entity; wizard uses Connectors HA API when needed. */
import { requestJson, jsonInit } from '@/services/requestJson';

export type Wake = 'adb' | 'roku' | 'wol' | 'harmony' | 'homeassistant' | 'none';
export const isRokuPlayer = (p?: { platform?: string; product?: string } | null): boolean =>
  (p?.platform || '').toLowerCase() === 'roku';
export const isKodiPlayer = (p?: { service?: string } | null): boolean =>
  p?.service === 'kodi';
export type RoomPlayer = {
  id: string; name: string; product: string; platform: string; machine_id: string; host: string;
  port: number | null; mac: string; harmony_activity: string; harmony_nav_device?: string;
  ha_power_entity?: string; paired: boolean; online: boolean; wake: Wake;
  service?: 'plex' | 'kodi'; kodi_username?: string; kodi_password_set?: boolean;
};
/** v231 (Reviewer): a signed-in non-owner gets only id, name, default and online (no harmony_hub or player). */
export type Room = { id: string; name: string; icon?: string; default: boolean; online?: boolean; harmony_hub?: string; harmony_volume_device?: string; player?: RoomPlayer | null; players?: RoomPlayer[] };
export const roomOnline = (r: Pick<Room, 'online' | 'player'>) => !!(r.online ?? r.player?.online);
export type RoomsView = { rooms: Room[]; default_room_id: string };
export type FoundPlayer = { machine_id: string; name: string; product: string; platform: string; host: string; online: boolean };
export type R<T> = { ok: true; data: T } | { ok: false; status: number; errors: Record<string, string> };

export const ROOMS_URL = '/api/rooms';
export const HA_CONNECTOR_URL = '/api/settings/connectors/homeassistant';
export const SAVE_FAILED = "Couldn't save";
const okView = (d: unknown): d is RoomsView => !!d && Array.isArray((d as RoomsView).rooms);

async function call<T>(url: string, init: RequestInit | undefined, valid: (d: unknown) => boolean): Promise<R<T>> {
  const { ok, status, data } = await requestJson<{ errors?: Record<string, string> }>(url, init);
  if (ok && valid(data)) return { ok: true, data: data as T };
  return { ok: false, status, errors: data.errors || { _: SAVE_FAILED } };
}

export const loadRooms = () => call<RoomsView>(ROOMS_URL, undefined, okView);
export const loadPlayers = () => call<{ players: FoundPlayer[] }>(`${ROOMS_URL}/players`, undefined, d => !!d && Array.isArray((d as { players: unknown }).players));
/** v272: empty room — name only. */
export const createRoom = (name: string) => call<RoomsView>(ROOMS_URL, jsonInit('POST', { name }), okView);
export type RoomPatch = Partial<{ name: string; player_name: string; wake: Wake; host: string; port: number | string; mac: string;
  harmony_hub: string; harmony_activity: string; harmony_volume_device: string; harmony_nav_device: string;
  ha_power_entity: string; default: boolean; icon: string }>;
export const updateRoom = (id: string, patch: RoomPatch) => call<RoomsView>(`${ROOMS_URL}/${encodeURIComponent(id)}`, jsonInit('PUT', patch), okView);

/** v265/v272 Pair: prod's ADB flow. Optional player = Add device (persists only on success). */
export type PairResult = { ok: boolean; state: 'connected' | 'unauthorized' | 'failed'; hint?: string; detail?: string; stage?: 'pair' | 'connect';
  /** v373: after a connect on a Wireless debugging port the TV is moved to 5555. */
  switchedTo5555?: boolean; connectPort?: number; switchReason?: string; portLost?: boolean; deviceName?: string };
/** UI strings for connect hints (Taylor saw only "Pairing failed" — surface the real cause). */
export const PAIR_FAIL: Record<string, string> = {
  wrong_port: "Couldn't reach ADB on that port",
  unreachable: "Couldn't reach that player",
  unauthorized: 'Accept the prompt on the TV and try again',
  timeout: 'Pairing timed out',
  adb_disabled: 'ADB is disabled on this install',
  adb_missing: 'ADB is not available',
  pair_failed: 'Pairing failed',
  connect_failed: "Couldn't connect",
  needs_pairing: 'Accept the prompt on the TV and try again',
  refused: 'Accept the prompt on the TV and try again',
  roku_unreachable: "Couldn't reach the Roku TV",
  roku_disabled: 'Turn on Control by mobile apps on the Roku TV',
  not_roku: "That device didn't respond as a Roku TV",
  kodi_unreachable: "Couldn't reach Kodi",
  kodi_auth: 'Check the Kodi username and password',
  not_kodi: "That device didn't respond as Kodi",
  unknown: 'Pairing failed',
};
/** v373: while a connect on another port runs, the TV is moved to 5555 after the connect itself (a few seconds in). */
export const SWITCH_AFTER_MS = 2500;
export const SWITCHING_LABEL = 'Switching to port 5555…';
export const portLabel = (port?: number | null) => (port ? `Port ${port}` : '');
export const SWITCH_FAILED_LABEL = 'Port 5555 failed';
export const NOT_CONNECTED_LABEL = 'Not connected';
/** '' (no switch tried or it worked), 'failed' (still on the old port), 'lost' (no session left). */
export type SwitchOutcome = '' | 'failed' | 'lost';
export const switchOutcome = (x: PairResult): SwitchOutcome =>
  (x.switchedTo5555 === false && x.switchReason ? (x.portLost ? 'lost' : 'failed') : '');

export function pairFailLabel(hint?: string): string {
  if (hint && Object.prototype.hasOwnProperty.call(PAIR_FAIL, hint)) {
    return PAIR_FAIL[hint] as string;
  }
  return 'Pairing failed';
}

export async function pairRoom(id: string, player?: Partial<FoundPlayer>, port?: number | string,
  pairing?: { pair_port: number; pair_code: string }, extra?: Record<string, unknown>): Promise<PairResult> {
  const body: Record<string, unknown> = { ...(extra || {}) };
  if (player) body.player = player;
  if (port != null && port !== '') body.port = port;
  if (pairing) { body.pair_port = pairing.pair_port; body.pair_code = pairing.pair_code; }
  const { ok, status, data: d } = await requestJson<Partial<PairResult>>(`${ROOMS_URL}/${encodeURIComponent(id)}/connect`, jsonInit('POST', body));
  if (status === 0) return { ok: false, state: 'failed', hint: 'unknown' };
  const state = d.state === 'connected' || d.state === 'unauthorized' ? d.state : 'failed';
  const stage = d.stage === 'pair' || d.stage === 'connect' ? d.stage : undefined;
  const out: PairResult = { ok: ok && !!d.ok, state, hint: d.hint, detail: d.detail, stage };
  if (typeof d.switchedTo5555 === 'boolean') out.switchedTo5555 = d.switchedTo5555;
  if (typeof d.connectPort === 'number') out.connectPort = d.connectPort;
  if (typeof d.switchReason === 'string') out.switchReason = d.switchReason;
  if (typeof d.portLost === 'boolean') out.portLost = d.portLost;
  if (typeof d.deviceName === 'string') out.deviceName = d.deviceName;
  return out;
}

export type KodiPlayerInput = {
  name: string; host: string; port?: number | string;
  kodi_username?: string; kodi_password?: string; clear_kodi_password?: boolean;
  harmony_activity?: string; mac?: string;
};

export async function addKodiPlayer(
  roomId: string, body: KodiPlayerInput,
): Promise<{ ok: true; data: RoomsView } | { ok: false; hint?: string; error?: string }> {
  const { ok, status, data } = await requestJson<Partial<RoomsView> & { ok?: boolean; hint?: string; errors?: Record<string, string> }>(
    `${ROOMS_URL}/${encodeURIComponent(roomId)}/players`,
    jsonInit('POST', body),
  );
  if (ok && data.ok !== false && okView(data)) {
    return { ok: true, data: { rooms: data.rooms, default_room_id: data.default_room_id } };
  }
  const err = data.errors ? Object.values(data.errors)[0] : undefined;
  return { ok: false, hint: status === 0 ? 'unknown' : data.hint, error: err };
}

export const updateRoomPlayer = (roomId: string, playerId: string, patch: Partial<KodiPlayerInput>) =>
  call<RoomsView>(`${ROOMS_URL}/${encodeURIComponent(roomId)}/players/${encodeURIComponent(playerId)}`, jsonInit('PUT', patch), okView);

export const removeRoomPlayer = (roomId: string, playerId: string) =>
  call<RoomsView>(`${ROOMS_URL}/${encodeURIComponent(roomId)}/players/${encodeURIComponent(playerId)}`, jsonInit('DELETE'), okView);

export async function testRoomPlayer(roomId: string, playerId: string): Promise<PairResult> {
  const { ok, status, data: d } = await requestJson<Partial<PairResult>>(
    `${ROOMS_URL}/${encodeURIComponent(roomId)}/players/${encodeURIComponent(playerId)}/connect`,
    jsonInit('POST', {}),
  );
  if (status === 0) return { ok: false, state: 'failed', hint: 'unknown' };
  const state = d.state === 'connected' || d.state === 'unauthorized' ? d.state : 'failed';
  return { ok: ok && !!d.ok, state, hint: d.hint, detail: d.detail };
}
export const removeRoom = (id: string) => call<RoomsView>(`${ROOMS_URL}/${encodeURIComponent(id)}`, jsonInit('DELETE'), okView);

export type HaConnectorView = { url: string; access_token: { set: boolean; last4: string } };
export async function loadHaConnector(): Promise<R<HaConnectorView>> {
  return call<HaConnectorView>(HA_CONNECTOR_URL, undefined, d => !!d && typeof (d as HaConnectorView).url === 'string');
}
export async function saveHaConnector(url: string, accessToken?: string): Promise<R<HaConnectorView>> {
  const body: Record<string, string> = { url };
  if (accessToken != null && accessToken !== '') body.access_token = accessToken;
  return call<HaConnectorView>(HA_CONNECTOR_URL, jsonInit('PUT', body), d => !!d && typeof (d as HaConnectorView).url === 'string');
}

/** A player's two- or three-letter badge, as the A mocks: ATV for Android TV, tv for Apple TV, else the initial. */
export function badge(p: { product?: string; platform?: string; name?: string } | null | undefined): string {
  if (!p) return '?';
  const s = (p?.product || `${p?.platform || ''} ${p?.name || ''}`).toLowerCase();   // the Plex product wins
  if (s.includes('android') || s.includes('shield')) return 'ATV';
  if (s.includes('roku')) return 'RK';
  if (s.includes('apple') || s.includes('tvos')) return 'tv';
  return ((p?.name || '?').trim()[0] || '?').toUpperCase();
}
export const WAKE_LABEL: Record<Wake, string> = {
  adb: 'Wake with ADB', roku: 'Wake with Roku', wol: 'Wake-on-LAN', harmony: 'Harmony', homeassistant: 'Home Assistant', none: '',
};

/** Premium pass pickers (owner only): HA TV-power entities, a Harmony hub's activities/devices, ARP MAC. */
export type HaEntity = { id: string; name: string };
export async function loadHaEntities(): Promise<HaEntity[]> {
  const r = await call<{ entities: HaEntity[] }>(`${ROOMS_URL}/options/ha`, undefined, d => !!d && Array.isArray((d as { entities: unknown }).entities));
  return r.ok ? r.data.entities : [];
}
export type HarmonyOptions = { ok: boolean; activities: string[]; devices: string[] };
export async function loadHarmonyOptions(hub: string): Promise<HarmonyOptions> {
  const r = await call<HarmonyOptions>(`${ROOMS_URL}/options/harmony?hub=${encodeURIComponent(hub)}`, undefined,
    d => !!d && Array.isArray((d as HarmonyOptions).activities));
  return r.ok ? r.data : { ok: false, activities: [], devices: [] };
}
export async function detectMac(id: string): Promise<string> {
  const r = await call<{ mac: string }>(`${ROOMS_URL}/${encodeURIComponent(id)}/mac`, undefined, d => !!d && typeof (d as { mac: unknown }).mac === 'string');
  return r.ok ? r.data.mac : '';
}
