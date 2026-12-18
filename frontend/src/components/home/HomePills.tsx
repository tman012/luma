/**
 * v260/v265/v267: phone Home button row, customizable in Settings > iOS/Android
 * (order, visibility, and custom labels via /api/home/pills and /api/home).
 */
import React, { lazy, Suspense, useState, useSyncExternalStore } from 'react';
import { StoragePill } from '@/components/storage/StoragePill';
import { TvCalendarSheet } from '@/components/calendar/TvCalendarSheet';
import { RoomsSheet } from '@/components/rooms/RoomsSheet';
import { RoomsSessionsProvider } from '@/contexts/RoomsSessionsContext';
import { ActivitySheet } from '@/components/activity/ActivitySheet';
import { getCachedHomePills, subscribeHomePills, type HomePill } from '@/components/home/homeApi';

const LibraryBrowseSheet = lazy(() =>
  import('@/components/library/LibraryBrowseSheet').then((m) => ({ default: m.LibraryBrowseSheet })),
);
const MovieWheelSheet = lazy(() =>
  import('@/components/wheel/MovieWheelSheet').then((m) => ({ default: m.MovieWheelSheet })),
);

interface PillDef {
  label: string;
  id: string;
  icon: React.ReactNode;
}

/** Standard Home nav pills (excluding Storage, which renders StoragePill). */
export const HOME_PILLS: PillDef[] = [
  { label: 'Popcorn', id: 'popcorn', icon: (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M5 9h14l-1.5 11.5a1.5 1.5 0 0 1-1.5 1.5H8a1.5 1.5 0 0 1-1.5-1.5L5 9Z" />
      <path d="M9.5 9 10.5 22M14.5 9 13.5 22" />
      <path d="M6.5 9a2.8 2.8 0 0 1 2.2-4.4 3 3 0 0 1 6.6 0A2.8 2.8 0 0 1 17.5 9" />
    </svg>
  )},
  { label: 'Libraries', id: 'libraries', icon: (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="3" width="7" height="7" rx="1.2" /><rect x="14" y="3" width="7" height="7" rx="1.2" />
      <rect x="3" y="14" width="7" height="7" rx="1.2" /><rect x="14" y="14" width="7" height="7" rx="1.2" />
    </svg>
  )},
  { label: 'Activity', id: 'activity', icon: (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M22 12h-4l-3 9L9 3l-3 9H2" />
    </svg>
  )},
  { label: 'TV Calendar', id: 'tv-calendar', icon: (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="4" width="18" height="18" rx="2" ry="2" /><line x1="16" y1="2" x2="16" y2="6" /><line x1="8" y1="2" x2="8" y2="6" /><line x1="3" y1="10" x2="21" y2="10" />
    </svg>
  )},
  { label: 'Rooms', id: 'rooms', icon: (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="7" width="20" height="15" rx="2" ry="2" /><polyline points="17 2 12 7 7 2" />
    </svg>
  )},
];

const PILLS_BY_ID = new Map(HOME_PILLS.map(p => [p.id, p]));
const DEFAULT_PILL_ORDER: HomePill[] = [
  { id: 'storage', title: 'Storage', default_title: 'Storage', enabled: true },
  ...HOME_PILLS.map(p => ({ id: p.id, title: p.label, default_title: p.label, enabled: true })),
];

/** after: under a rail. Prod's rails end in a 28 px margin and the row keeps 20 px under it; Luma's rails
 * open with 28 px instead, so the row adds 28 above and gives 8 back below. */
export function HomePills({ after = false }: { after?: boolean }) {
  const savedPills = useSyncExternalStore(subscribeHomePills, getCachedHomePills, getCachedHomePills);
  const [wheelOpen, setWheelOpen] = useState(false);
  const [librariesOpen, setLibrariesOpen] = useState(false);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [roomsOpen, setRoomsOpen] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);

  const open = (id: string) => {
    if (id === 'popcorn') setWheelOpen(true);
    else if (id === 'libraries') setLibrariesOpen(true);
    else if (id === 'activity') setActivityOpen(true);
    else if (id === 'tv-calendar') setCalendarOpen(true);
    else if (id === 'rooms') setRoomsOpen(true);
  };

  const visible = (savedPills ?? DEFAULT_PILL_ORDER).filter(p => p.enabled);

  return (
    <>
      {visible.length > 0 && (
        <div style={after ? { ...row, marginTop: 28, marginBottom: -8 } : row} data-testid="home-pills">
          {visible.map(cfg => {
            if (cfg.id === 'storage') {
              return <StoragePill key="storage" customLabel={cfg.custom_title} />;
            }
            const def = PILLS_BY_ID.get(cfg.id);
            if (!def) return null;
            return (
              <button
                key={def.id}
                type="button"
                data-testid={`pill-${def.id}`}
                onClick={() => open(def.id)}
                className="m-interactive"
                style={pillStyle}
              >
                {def.icon}
                {cfg.title || def.label}
              </button>
            );
          })}
        </div>
      )}
      {wheelOpen && (
        <Suspense fallback={null}>
          <MovieWheelSheet open={wheelOpen} onClose={() => setWheelOpen(false)} />
        </Suspense>
      )}
      {librariesOpen && (
        <Suspense fallback={null}>
          <LibraryBrowseSheet open={librariesOpen} onClose={() => setLibrariesOpen(false)} />
        </Suspense>
      )}
      <ActivitySheet open={activityOpen} onClose={() => setActivityOpen(false)} />
      <TvCalendarSheet open={calendarOpen} onClose={() => setCalendarOpen(false)} />
      <RoomsSessionsProvider active={roomsOpen}><RoomsSheet open={roomsOpen} onClose={() => setRoomsOpen(false)} /></RoomsSessionsProvider>
    </>
  );
}

const row: React.CSSProperties = {
  display: 'flex', gap: 10, paddingLeft: 12, paddingRight: 12, overflowX: 'auto', paddingBottom: 8, marginBottom: 20,
  scrollbarWidth: 'none', msOverflowStyle: 'none',
};
const pillStyle: React.CSSProperties = {
  display: 'flex', alignItems: 'center', gap: 8,
  padding: '10px 18px', borderRadius: 999,
  background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.1)',
  color: 'rgba(255,255,255,0.85)', fontSize: 14, fontWeight: 500,
  cursor: 'pointer', flexShrink: 0, fontFamily: 'inherit',
  touchAction: 'manipulation',
};
