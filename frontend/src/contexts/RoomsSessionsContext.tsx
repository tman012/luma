/** What each room is playing (GET /api/plex/sessions/active), for the Rooms sheet. */

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { apiFetch } from '@/services/api';

export interface SessionData {
  ratingKey: string;
  title: string;
  year: string;
  type: string;           // 'movie' | 'episode'
  state: string;          // 'playing' | 'paused'
  viewOffset: number;     // ms
  duration: number;       // ms
  thumb: string;
  art: string;
  contentRating: string;
  userName?: string;
  grandparentTitle?: string;
  parentIndex?: string;
  index?: string;
  grandparentThumb?: string;
}

export interface ActivityData {
  appName: string;        // 'YouTube', 'Netflix', 'Plex', 'Kodi', etc.
  state: string;          // 'playing' | 'paused'
  title: string | null;   // Media title if available
  year?: string;          // Release year (e.g. '2019')
  duration: number;       // ms
  position: number;       // ms
  progressPercent: number; // 0-100
  thumb?: string | null;  // Poster image URL (e.g. TMDb proxy)
  art?: string | null;    // Backdrop image URL (e.g. Plex or TMDb proxy)
  deviceId?: string;      // Device that is playing (for targeted remote commands)
  mediaType?: string;     // optional 'live' / etc. when backend sends it (v290 Live TV art)
}

export interface Room {
  roomId: string;
  roomName: string;
  deviceCount: number;
  session: SessionData | null;
  activity: ActivityData | null;
}

interface RoomsSessions {
  rooms: Room[];
  roomsLoading: boolean;
  /** Sessions on a device that isn't in any room. */
  unmatchedSessions: SessionData[];
}

const RoomsSessionsContext = createContext<RoomsSessions>({ rooms: [], roomsLoading: false, unmatchedSessions: [] });

export function useRoomsSessions(): RoomsSessions {
  return useContext(RoomsSessionsContext);
}

/** Polls the active sessions every 3 s while *active* (the Rooms sheet is open). */
export function RoomsSessionsProvider({ active, children }: { active: boolean; children: ReactNode }) {
  const [rooms, setRooms] = useState<Room[]>([]);
  const [unmatchedSessions, setUnmatched] = useState<SessionData[]>([]);
  const [roomsLoading, setLoading] = useState(true);
  useEffect(() => {
    if (!active) return;
    let live = true;
    const load = async () => {
      if (typeof document !== 'undefined' && document.hidden) return;
      try {
        const d = await apiFetch<{ rooms?: Room[]; unmatched?: SessionData[] }>(`/api/plex/sessions/active?_t=${Date.now()}`);
        if (live) { setRooms(d.rooms ?? []); setUnmatched(d.unmatched ?? []); }
      } catch { /* keep last known state */ } finally { if (live) setLoading(false); }
    };
    void load();
    const t = setInterval(load, 3_000);
    return () => { live = false; clearInterval(t); };
  }, [active]);
  return (
    <RoomsSessionsContext.Provider value={{ rooms, roomsLoading, unmatchedSessions }}>
      {children}
    </RoomsSessionsContext.Provider>
  );
}
