/** Playing a title on a TV: the steps (library, room, device, service, resume, then playing / success / error), what
 *  moves between them, and the room and player icons. MobilePlaybackSheet only draws the steps. */
import { useState, useEffect, useCallback, useRef } from 'react';
import {
  fetchRooms,
  getResumeInfo,
  startPlayback,
  createPlayQueue,
  roomIcon,
  type Room,
  type Device,
  type Service,
  type PlaybackTarget,
  type ResumeInfo,
} from '@/services/playbackApi';

type Step =
  | { type: 'library' }
  | { type: 'room' }
  | { type: 'device'; room: Room }
  | { type: 'service'; room: Room; device: Device }
  | { type: 'resume'; info: ResumeInfo }
  | { type: 'playing'; roomName: string }
  | { type: 'success'; roomName: string }
  | { type: 'error'; message: string };

/** v231e: a non-admin's room list has no hosts, only available (the server resolves the host from the room id). */
export const canPlay = (d: { host?: string; available?: boolean }) => !!(d.host || d.available);

export function roomHasAvailableDevice(room: Room): boolean {
  return room.devices.some(canPlay);
}

/** A room's icon from its name. */
export function RoomIcon({ name, size }: { name: string; size: number }) {
  const iconType = roomIcon(name);

  switch (iconType) {
    case 'bed':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <path d="M2 4v16" /><path d="M2 8h18a2 2 0 012 2v10" /><path d="M2 17h20" /><path d="M6 8v9" />
        </svg>
      );
    case 'film':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <rect x="2" y="2" width="20" height="20" rx="2.18" ry="2.18" />
          <line x1="7" y1="2" x2="7" y2="22" /><line x1="17" y1="2" x2="17" y2="22" />
          <line x1="2" y1="12" x2="22" y2="12" /><line x1="2" y1="7" x2="7" y2="7" />
          <line x1="2" y1="17" x2="7" y2="17" /><line x1="17" y1="7" x2="22" y2="7" />
          <line x1="17" y1="17" x2="22" y2="17" />
        </svg>
      );
    case 'laptop':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <rect x="2" y="3" width="20" height="14" rx="2" ry="2" />
          <line x1="2" y1="20" x2="22" y2="20" />
        </svg>
      );
    default: // tv
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <rect x="2" y="7" width="20" height="15" rx="2" ry="2" />
          <polyline points="17 2 12 7 7 2" />
        </svg>
      );
  }
}

/** A player's icon from its platform. */
export function PlatformIcon({ platform, size }: { platform: string; size: number }) {
  if (platform === 'chromecast_gtv') {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="M2 16.1A5 5 0 0 1 5.9 20M2 12.05A9 9 0 0 1 9.95 20M2 8V6a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-6" />
        <line x1="2" y1="20" x2="2.01" y2="20" />
      </svg>
    );
  }
  if (platform === 'network') {
    // Network device icon (e.g. Kodi box, generic streamer)
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <rect x="2" y="2" width="20" height="8" rx="2" ry="2" />
        <rect x="2" y="14" width="20" height="8" rx="2" ry="2" />
        <line x1="6" y1="6" x2="6.01" y2="6" />
        <line x1="6" y1="18" x2="6.01" y2="18" />
      </svg>
    );
  }
  if (platform === 'roku') {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <rect x="2" y="5" width="20" height="14" rx="2.5" ry="2.5" />
        <line x1="8" y1="21" x2="16" y2="21" />
      </svg>
    );
  }
  // Default: Android TV / Shield icon
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="7" width="20" height="15" rx="2" ry="2" />
      <polyline points="17 2 12 7 7 2" />
    </svg>
  );
}

export interface PlaybackProps {
  /** Plex rating key for the media item */
  ratingKey: number;
  /** Display title */
  title: string;
  /** Library names this item exists in (e.g. ["Movies", "4K", "Full Rips"]) */
  libraries?: string[];
  /** Mapping from library name to its specific rating key */
  libraryKeys?: Record<string, number>;
  /** Shuffle mode — skip resume, create play queue before playback */
  shuffle?: boolean;
  /** Label shown during shuffle playback (e.g. "Shuffling Season 2...") */
  shuffleLabel?: string;
  onClose: () => void;
}

export function usePlaybackFlow({
  ratingKey: initialRatingKey, title, libraries, libraryKeys, shuffle, onClose,
}: Omit<PlaybackProps, 'shuffleLabel'>) {
  const [step, setStep] = useState<Step>(() => {
    // If multiple libraries, start with library selection
    if (libraries && libraries.length > 1) {
      return { type: 'library' };
    }
    return { type: 'room' };
  });

  // The active rating key (may change after library selection)
  const [activeRatingKey, setActiveRatingKey] = useState(initialRatingKey);
  const [rooms, setRooms] = useState<Room[]>([]);
  const [defaultPlaybackTarget, setDefaultPlaybackTarget] = useState<PlaybackTarget>({ roomId: '', deviceId: '', serviceId: '' });
  const [roomsLoading, setRoomsLoading] = useState(true);
  const [selectedRoom, setSelectedRoom] = useState<Room | null>(null);
  const [selectedDevice, setSelectedDevice] = useState<Device | null>(null);
  const [selectedService, setSelectedService] = useState<Service | null>(null);
  const [resumeLoading, setResumeLoading] = useState(false);

  // Refs to avoid stale closures in resume/start-over handlers
  const selectedRoomRef = useRef<Room | null>(null);
  const selectedDeviceRef = useRef<Device | null>(null);
  const selectedServiceRef = useRef<Service | null>(null);
  const closeTimerRef = useRef<number | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useEffect(() => { selectedRoomRef.current = selectedRoom; }, [selectedRoom]);
  useEffect(() => { selectedDeviceRef.current = selectedDevice; }, [selectedDevice]);
  useEffect(() => { selectedServiceRef.current = selectedService; }, [selectedService]);
  useEffect(() => () => {
    if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
  }, []);

  // Fetch rooms on mount
  useEffect(() => {
    let cancelled = false;
    fetchRooms().then((data) => {
      if (!cancelled) {
        setRooms(data.rooms);
        setDefaultPlaybackTarget(data.defaultPlaybackTarget);
        setRoomsLoading(false);

        // Auto-select only when there is a single usable room; multiple rooms stay in the bottom shelf.
        if (step.type === 'room') {
          const usable = data.rooms.filter(roomHasAvailableDevice);
          if (usable.length === 1) {
            void roomSelectRef.current(usable[0]!);
          }
        }
      }
    }).catch(() => {
      if (cancelled) return;
      setRoomsLoading(false);
      setStep({ type: 'error', message: "Couldn't load rooms" });
    });
    return () => { cancelled = true; };
  }, []);

  // --- Library selection ---
  const handleLibrarySelect = useCallback((libraryName: string) => {
    const key = libraryKeys?.[libraryName] ?? initialRatingKey;
    setActiveRatingKey(key);
    setStep({ type: 'room' });
  }, [libraryKeys, initialRatingKey]);

  // --- Room selection ---
  const handleRoomSelect = useCallback(async (room: Room) => {
    if (!roomHasAvailableDevice(room)) return;
    setSelectedRoom(room);

    // Find available devices in this room
    const availableDevices = room.devices.filter(canPlay);

    const singleDevice = availableDevices.length === 1 ? availableDevices[0] : undefined;
    if (singleDevice) {
      // Single device — auto-select it, skip device step
      setSelectedDevice(singleDevice);
      await proceedAfterDeviceSelect(room, singleDevice);
    } else if (availableDevices.length > 1) {
      // Multiple devices — show device selection
      setStep({ type: 'device', room });
    }
  }, [activeRatingKey, shuffle]);
  const roomSelectRef = useRef(handleRoomSelect);
  roomSelectRef.current = handleRoomSelect;

  // --- Device selection ---
  const handleDeviceSelect = useCallback(async (room: Room, device: Device) => {
    if (!canPlay(device)) return;
    setSelectedDevice(device);
    await proceedAfterDeviceSelect(room, device);
  }, [activeRatingKey, shuffle]);

  // --- After device is selected (shared by auto-select and manual select) ---
  const proceedAfterDeviceSelect = useCallback(async (room: Room, device: Device) => {
    // If device has multiple services, show service selection
    const services = (device.services ?? []).filter((s) => !!s.id);
    if (services.length > 1) {
      setStep({ type: 'service', room, device });
      return;
    }
    // Single or no service — auto-select and continue
    const svc = services[0] ?? null;
    setSelectedService(svc);
    await proceedAfterServiceSelect(room, device, svc);
  }, [activeRatingKey, shuffle]);

  // --- Service selection ---
  const handleServiceSelect = useCallback(async (room: Room, device: Device, service: Service) => {
    setSelectedService(service);
    await proceedAfterServiceSelect(room, device, service);
  }, [activeRatingKey, shuffle]);

  // --- After service is selected ---
  const proceedAfterServiceSelect = useCallback(async (room: Room, device: Device, service: Service | null) => {
    // Shuffle mode: skip resume check, create play queue, start immediately
    if (shuffle) {
      setStep({ type: 'playing', roomName: room.name });
      try {
        const pq = await createPlayQueue(activeRatingKey, true);
        if (!pq.success || !pq.play_queue_id) {
          setStep({ type: 'error', message: pq.error ?? 'Failed to create play queue' });
          return;
        }
        await initiatePlayback(room, device, 0, pq.play_queue_id, service);
      } catch {
        setStep({ type: 'error', message: 'Network error creating play queue' });
      }
      return;
    }

    setResumeLoading(true);
    try {
      const info = await getResumeInfo(activeRatingKey);
      if (info.has_resume_point) {
        setStep({ type: 'resume', info });
      } else {
        // No resume point — start immediately
        await initiatePlayback(room, device, 0, undefined, service);
      }
    } catch {
      await initiatePlayback(room, device, 0, undefined, service);
    } finally {
      setResumeLoading(false);
    }
  }, [activeRatingKey, shuffle]);

  // --- Start playback ---
  const initiatePlayback = useCallback(async (room: Room, device: Device, offset: number, playQueueId?: number, service?: Service | null) => {
    const roomName = room.name;
    setStep({ type: 'playing', roomName });

    const serviceId = service?.id ?? device.services?.[0]?.id;

    try {
      const result = await startPlayback(
        activeRatingKey,
        device.host ?? '',
        room.id,
        offset,
        playQueueId,
        device.id,
        serviceId,
      );
      if (!result.success) {
        setStep({ type: 'error', message: result.message ?? 'Playback failed' });
        return;
      }

      // Optimistic success — backend confirmed command was sent
      window.dispatchEvent(new CustomEvent('playback-started', {
        detail: { roomId: room.id, ratingKey: String(activeRatingKey), title },
      }));
      setStep({ type: 'success', roomName });
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = window.setTimeout(() => onCloseRef.current(), 2000);
    } catch {
      setStep({ type: 'error', message: 'Network error' });
    }
  }, [activeRatingKey, onClose]);

  // --- Resume handlers ---
  const handleResume = useCallback((info: ResumeInfo) => {
    const room = selectedRoomRef.current;
    const device = selectedDeviceRef.current;
    const service = selectedServiceRef.current;
    if (!room || !device) return;
    initiatePlayback(room, device, info.offset_ms, undefined, service);
  }, [initiatePlayback]);

  const handleStartOver = useCallback(() => {
    const room = selectedRoomRef.current;
    const device = selectedDeviceRef.current;
    const service = selectedServiceRef.current;
    if (!room || !device) return;
    initiatePlayback(room, device, 0, undefined, service);
  }, [initiatePlayback]);

  return {
    step, rooms, defaultPlaybackTarget, roomsLoading, resumeLoading,
    handleLibrarySelect, handleRoomSelect, handleDeviceSelect, handleServiceSelect, handleResume, handleStartOver,
    tryAgain: () => setStep({ type: 'room' }),
  };
}
