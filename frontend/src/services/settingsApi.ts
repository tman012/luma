import { apiFetch } from '../apiClient';

export interface RoomData {
  id: string;
  name: string;
  useHarmonyHub: boolean;
  harmonyHubIp: string;
  harmonyVolumeDevice: string;
  devices: DeviceData[];
}

export interface DeviceData {
  id: string;
  name: string;
  platform: 'android_tv' | 'chromecast_gtv' | 'network';
  host: string;
  connectPort: number;
  pairPort?: number | null;
  paired: boolean;
  harmonyActivity?: string;
  harmonyNavigationDevice?: string;
  macAddress?: string;
  powerMethod?: 'adb' | 'homeassistant';
  haPowerEntity?: string;
  services: ServiceData[];
}

export interface ServiceData {
  id: string;
  type: 'kodi' | 'plex';
  kodi_host?: string;
  kodi_port?: number;
  kodi_username?: string;
  kodi_password?: string;
}

interface RoomsResponse {
  rooms: RoomData[];
  defaultPlaybackTarget: { roomId: string; deviceId: string; serviceId: string };
}

export async function fetchRooms(): Promise<RoomsResponse> {
  const resp = await apiFetch('/api/settings/rooms');
  if (!resp.ok) throw new Error(`Failed to load rooms (${resp.status})`);
  return resp.json();
}
