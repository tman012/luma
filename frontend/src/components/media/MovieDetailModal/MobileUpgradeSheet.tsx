import { useState, useEffect, useCallback, useRef } from 'react';
import { useSheetDrag } from '@/hooks/useSheetDrag';
import { apiFetch } from '../../../apiClient';
import { addToNativeWatchlist } from '@/services/watchlistApi';
import { MOTION } from '@/theme/motion';


interface QualityProfile {
  id: number;
  name: string;
}

interface MobileUpgradeSheetProps {
  isOwned: boolean;
  tmdbId: number;
  title: string;
  year: number | null;
  onClose: () => void;
  onAdded: () => void;
}

export function MobileUpgradeSheet({
  isOwned,
  tmdbId,
  title,
  year,
  onClose,
  onAdded,
}: MobileUpgradeSheetProps) {
  const sheetRef = useRef<HTMLDivElement>(null);
  const [dismissing, setDismissing] = useState(false);
  const [entered, setEntered] = useState(false);

  const [adding, setAdding] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<QualityProfile[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    requestAnimationFrame(() => setEntered(true));
  }, []);

  useEffect(() => {
    let cancelled = false;
    // v204: Luma's own movie profiles (movies.db, Settings > Movies)
    apiFetch('/api/movies/watchlist/profiles')
      .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then((data: QualityProfile[]) => { if (!cancelled) setProfiles(data); })
      .catch(() => { if (!cancelled) { setProfiles([]); setFailed(true); } });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation();
        handleDismiss();
      }
    }
    window.addEventListener('keydown', handleKey, true);
    return () => window.removeEventListener('keydown', handleKey, true);
  }, [onClose]);

  const handleDismiss = useCallback(() => {
    setDismissing(true);
    setTimeout(onClose, 250);
  }, [onClose]);

  const { dragOffset, dragHandlers } = useSheetDrag({ onDismiss: handleDismiss });

  const handleSelect = useCallback(async (qualityProfile: string) => {
    if (adding) return;
    setAdding(qualityProfile);
    setError(null);
    setErrorMsg(null);
    // v204: the native watchlist, with the picked profile's id
    const opt = (profiles ?? []).find(p => p.name === qualityProfile);
    const r = await addToNativeWatchlist({ tmdbId, title, year, profileId: opt?.id ?? null });
    if (r.ok) { handleDismiss(); setTimeout(() => onAdded(), 280); return; }
    setAdding(null); setError(qualityProfile); setErrorMsg(r.error ?? 'Failed');
    setTimeout(() => { setError(null); setErrorMsg(null); }, 4000);
  }, [adding, profiles, tmdbId, title, year, handleDismiss, onAdded]);

  const sheetTranslate = dismissing ? '100%' : entered ? `${dragOffset}px` : '100%';

  return (
    <div className="luma-fullscreen luma-bleed"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: MOTION.z.sheetNested,
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'flex-end',
        background: entered && !dismissing ? 'rgba(0,0,0,0.4)' : 'transparent',
        transition: 'background var(--m-dur-standard) var(--m-ease-standard)',
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) handleDismiss();
      }}
    >
      <div className="luma-bleed-panel"
        ref={sheetRef}
        {...dragHandlers}
        style={{
          display: 'flex',
          flexDirection: 'column',
          background: '#111318',
          borderRadius: '20px 20px 0 0',
          overflow: 'hidden',
          transform: `translateY(${sheetTranslate})`,
          transition: dragOffset > 0 ? 'none' : 'transform var(--m-dur-modal-enter) var(--m-ease-modal-enter)',
          willChange: 'transform',
        }}
      >
        {/* Grab handle */}
        <div
          data-sheet-handle
          style={{
            flexShrink: 0,
            display: 'flex',
            justifyContent: 'center',
            padding: '12px 0 8px',
            cursor: 'grab',
          }}
        >
          <div style={{
            width: '40px',
            height: '5px',
            borderRadius: '3px',
            background: 'rgba(255,255,255,0.3)',
          }} />
        </div>

        {/* Title */}
        <p style={{
          fontSize: '15px',
          fontWeight: 500,
          color: 'rgba(255,255,255,0.4)',
          textAlign: 'center',
          margin: '0 0 16px',
        }}>
          {isOwned ? 'Upgrade Quality' : 'Select Quality'}
        </p>

        {/* Quality options */}
        <div style={{ padding: '0 20px 60px', display: 'flex', flexDirection: 'column', gap: '10px' }}>
          {profiles === null ? (
            <div style={{ textAlign: 'center', color: 'rgba(255,255,255,0.3)', padding: '16px', fontSize: '14px' }}>
              Loading profiles...
            </div>
          ) : profiles.length === 0 ? (
            <div style={{ textAlign: 'center', color: 'rgba(255,255,255,0.3)', padding: '16px', fontSize: '14px' }}>
              {failed ? "Couldn't load profiles" : 'No profiles available'}
            </div>
          ) : profiles.map((opt) => {
            const isAdding = adding === opt.name;
            const isError = error === opt.name;
            return (
              <button
                key={opt.id}
                type="button"
                disabled={!!adding}
                onClick={() => handleSelect(opt.name)}
                style={{
                  width: '100%',
                  height: '64px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  padding: '0 24px',
                  borderRadius: '16px',
                  fontSize: '18px',
                  fontWeight: 700,
                  cursor: adding ? 'default' : 'pointer',
                  border: isError
                    ? '2px solid rgba(244, 67, 54, 0.6)'
                    : '1px solid rgba(255,255,255,0.12)',
                  background: isError
                    ? 'rgba(244, 67, 54, 0.2)'
                    : 'rgba(255,255,255,0.06)',
                  color: isError ? '#ef4444' : '#fff',
                  transition: 'all var(--m-dur-hover) var(--m-ease-standard)',
                }}
              >
                <span>{isAdding ? 'Adding...' : isError ? 'Failed' : opt.name}</span>
                {isError && errorMsg && (
                  <span style={{ fontSize: '12px', color: '#f87171', marginLeft: '8px' }}>
                    {errorMsg}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
