/**
 * MobilePlaybackSheet — the bottom sheet playback flow.
 *
 * A slide-up sheet (steps: usePlaybackFlow) with grab handle, swipe-to-dismiss, and large tap targets.
 *
 * Steps:
 * 1. Library Selection (if movie exists in multiple Plex libraries)
 * 2. Room Selection
 * 3. Device Selection (if room has 2+ devices)
 * 4. Resume Prompt
 * 5. Playing / Success / Error status
 */

import { useState, useEffect, useCallback, useRef } from 'react';
import { useSheetDrag } from '@/hooks/useSheetDrag';
import { assetUrl } from '@/urlHelpers';
import { PlatformIcon, RoomIcon, canPlay, roomHasAvailableDevice, usePlaybackFlow, type PlaybackProps } from '../usePlaybackFlow';

export function MobilePlaybackSheet({
  ratingKey,
  title,
  libraries,
  libraryKeys,
  shuffle,
  shuffleLabel,
  onClose,
}: PlaybackProps) {
  const {
    step, rooms, defaultPlaybackTarget, roomsLoading, resumeLoading,
    handleLibrarySelect, handleRoomSelect, handleDeviceSelect, handleServiceSelect, handleResume, handleStartOver,
    tryAgain,
  } = usePlaybackFlow({ ratingKey, title, libraries, libraryKeys, shuffle, onClose });

  // Sheet animation
  const [dismissing, setDismissing] = useState(false);
  const [entered, setEntered] = useState(false);

  // Smooth content height transitions between steps
  const contentRef = useRef<HTMLDivElement>(null);
  const [contentHeight, setContentHeight] = useState<number | undefined>(undefined);

  useEffect(() => {
    if (!contentRef.current) return;
    const h = contentRef.current.scrollHeight;
    setContentHeight(h);
  }, [step, rooms, resumeLoading]);

  useEffect(() => {
    requestAnimationFrame(() => setEntered(true));
  }, []);

  const dismissTimerRef = useRef<number | null>(null);
  useEffect(() => () => {
    if (dismissTimerRef.current !== null) window.clearTimeout(dismissTimerRef.current);
  }, []);

  const handleDismiss = useCallback(() => {
    setDismissing(true);
    if (dismissTimerRef.current !== null) window.clearTimeout(dismissTimerRef.current);
    dismissTimerRef.current = window.setTimeout(onClose, 250);
  }, [onClose]);

  // ESC to close
  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation();
        handleDismiss();
      }
    }
    window.addEventListener('keydown', handleKey, true);
    return () => window.removeEventListener('keydown', handleKey, true);
  }, [handleDismiss]);

  const { dragOffset, dragHandlers } = useSheetDrag({ onDismiss: handleDismiss });

  const sheetTranslate = dismissing ? '100%' : entered ? `${dragOffset}px` : '100%';

  return (
    <div className="luma-fullscreen luma-bleed"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 10002,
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
      {/* Bottom sheet */}
      <div className="luma-bleed-panel"
        {...dragHandlers}
        style={{
          maxHeight: 'calc(100% - 60px)',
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
            padding: '12px 0 20px',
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

        {/* Content wrapper — animates height between steps */}
        <div style={{
          overflow: 'hidden',
          transition: contentHeight !== undefined ? 'height var(--m-dur-standard) var(--m-ease-standard)' : 'none',
          height: contentHeight !== undefined ? `${contentHeight}px` : 'auto',
        }}>
          <div ref={contentRef}>

        {/* === Library step === */}
        {step.type === 'library' && (
          <div style={{ padding: '8px 20px 60px' }}>
            <p style={{ fontSize: '15px', fontWeight: 500, color: 'rgba(255,255,255,0.4)', textAlign: 'center', margin: '0 0 16px' }}>
              Select Library
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              {libraries!.map((lib) => (
                <button
                  key={lib}
                  type="button"
                  onClick={() => handleLibrarySelect(lib)}
                  style={{
                    width: '100%',
                    height: '64px',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '16px',
                    padding: '0 24px',
                    borderRadius: '16px',
                    fontSize: '18px',
                    fontWeight: 700,
                    cursor: 'pointer',
                    border: '1px solid rgba(255,255,255,0.12)',
                    background: 'rgba(255,255,255,0.06)',
                    color: '#fff',
                    transition: 'background var(--m-dur-hover) var(--m-ease-standard)',
                  }}
                >
                  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5l2 3h9a2 2 0 012 2z" />
                  </svg>
                  <span style={{ flex: 1, textAlign: 'left' }}>{lib}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* === Room step === */}
        {step.type === 'room' && (
          <div style={{ padding: '8px 20px 60px' }}>
            <p style={{ fontSize: '15px', fontWeight: 500, color: 'rgba(255,255,255,0.4)', textAlign: 'center', margin: '0 0 16px' }}>
              Select Room
            </p>

            {roomsLoading ? (
              <div style={{ display: 'flex', justifyContent: 'center', padding: '40px 0' }}>
                <div style={{
                  width: '40px', height: '40px', borderRadius: '50%',
                  border: '3px solid rgba(255,255,255,0.15)', borderTopColor: 'rgba(255,255,255,0.7)',
                  animation: 'pbSpin 0.8s linear infinite',
                }} />
              </div>
            ) : rooms.length === 0 ? (
              <p style={{ textAlign: 'center', color: 'rgba(255,255,255,0.5)', fontSize: '15px', padding: '32px 0' }}>
                No rooms configured
              </p>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                {[...rooms].sort((a, b) => {
                  if (a.id === defaultPlaybackTarget.roomId) return -1;
                  if (b.id === defaultPlaybackTarget.roomId) return 1;
                  return 0;
                }).map((room) => {
                  const available = roomHasAvailableDevice(room);
                  return (
                    <button
                      key={room.id}
                      type="button"
                      onClick={() => available && handleRoomSelect(room)}
                      disabled={!available || resumeLoading}
                      style={{
                        width: '100%',
                        height: '64px',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '16px',
                        padding: '0 24px',
                        borderRadius: '16px',
                        fontSize: '18px',
                        fontWeight: 700,
                        cursor: available && !resumeLoading ? 'pointer' : 'default',
                        border: '1px solid rgba(255,255,255,0.12)',
                        background: available ? 'rgba(255,255,255,0.06)' : 'rgba(255,255,255,0.02)',
                        color: available ? '#fff' : 'rgba(255,255,255,0.3)',
                        transition: 'background var(--m-dur-hover) var(--m-ease-standard)',
                        opacity: resumeLoading ? 0.5 : 1,
                      }}
                    >
                      <RoomIcon name={room.name} size={32} />
                      <span style={{ flex: 1, textAlign: 'left' }}>{room.name}</span>
                      {!available && (
                        <span style={{ fontSize: '13px', color: 'rgba(255,255,255,0.3)', fontWeight: 500 }}>
                          Offline
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}

            {resumeLoading && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '12px', marginTop: '24px', color: 'rgba(255,255,255,0.6)', fontSize: '14px' }}>
                <div style={{
                  width: '20px', height: '20px', borderRadius: '50%',
                  border: '2px solid rgba(255,255,255,0.15)', borderTopColor: 'rgba(255,255,255,0.6)',
                  animation: 'pbSpin 0.8s linear infinite',
                }} />
                Checking resume point...
              </div>
            )}
          </div>
        )}

        {/* === Device step === */}
        {step.type === 'device' && (
          <div style={{ padding: '8px 20px 60px' }}>
            <p style={{ fontSize: '15px', fontWeight: 500, color: 'rgba(255,255,255,0.4)', textAlign: 'center', margin: '0 0 16px' }}>
              Select Device
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              {step.room.devices.filter(canPlay).map((device) => {
                const svcTypes = (device.services ?? []).map((s) => s.type);
                const svcBadge = svcTypes.length === 1 && svcTypes[0] === 'kodi' ? 'Kodi' : null;
                return (
                  <button
                    key={device.id}
                    type="button"
                    onClick={() => handleDeviceSelect(step.room, device)}
                    disabled={resumeLoading}
                    style={{
                      width: '100%',
                      height: '64px',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '12px',
                      padding: '0 24px',
                      borderRadius: '16px',
                      fontSize: '17px',
                      fontWeight: 600,
                      cursor: resumeLoading ? 'default' : 'pointer',
                      border: '1px solid rgba(255,255,255,0.12)',
                      background: 'rgba(255,255,255,0.06)',
                      color: '#fff',
                      transition: 'background var(--m-dur-hover) var(--m-ease-standard)',
                      opacity: resumeLoading ? 0.5 : 1,
                    }}
                  >
                    <PlatformIcon platform={device.platform} size={28} />
                    <span>{device.name}</span>
                    {svcBadge && (
                      <span style={{
                        fontSize: '12px',
                        fontWeight: 600,
                        padding: '3px 9px',
                        borderRadius: '999px',
                        background: 'rgba(56,189,248,0.16)',
                        color: '#7dd3fc',
                      }}>{svcBadge}</span>
                    )}
                  </button>
                );
              })}
            </div>

            {resumeLoading && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '12px', marginTop: '24px', color: 'rgba(255,255,255,0.6)', fontSize: '14px' }}>
                <div style={{
                  width: '20px', height: '20px', borderRadius: '50%',
                  border: '2px solid rgba(255,255,255,0.15)', borderTopColor: 'rgba(255,255,255,0.6)',
                  animation: 'pbSpin 0.8s linear infinite',
                }} />
                Checking resume point...
              </div>
            )}
          </div>
        )}

        {/* === Service step === */}
        {step.type === 'service' && (
          <div style={{ padding: '8px 20px 60px' }}>
            <p style={{ fontSize: '15px', fontWeight: 500, color: 'rgba(255,255,255,0.4)', textAlign: 'center', margin: '0 0 16px' }}>
              Select Service
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
              {step.device.services.map((svc) => (
                <button
                  key={svc.id}
                  type="button"
                  onClick={() => handleServiceSelect(step.room, step.device, svc)}
                  disabled={resumeLoading}
                  style={{
                    width: '100%',
                    height: '64px',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: '14px',
                    padding: '0 24px',
                    borderRadius: '16px',
                    border: '1px solid rgba(255,255,255,0.12)',
                    background: 'rgba(255,255,255,0.06)',
                    color: '#fff',
                    cursor: resumeLoading ? 'default' : 'pointer',
                    transition: 'background var(--m-dur-hover) var(--m-ease-standard)',
                    opacity: resumeLoading ? 0.5 : 1,
                  }}
                >
                  <img
                    src={svc.type === 'plex' ? assetUrl('/static/images/plex_white.png') : assetUrl('/static/images/kodi_white.png')}
                    alt={svc.type === 'plex' ? 'Plex' : 'Kodi'}
                    style={{ height: svc.type === 'kodi' ? '80px' : '32px', objectFit: 'contain' }}
                  />
                </button>
              ))}
            </div>

            {resumeLoading && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '12px', marginTop: '24px', color: 'rgba(255,255,255,0.6)', fontSize: '14px' }}>
                <div style={{
                  width: '20px', height: '20px', borderRadius: '50%',
                  border: '2px solid rgba(255,255,255,0.15)', borderTopColor: 'rgba(255,255,255,0.6)',
                  animation: 'pbSpin 0.8s linear infinite',
                }} />
                Checking resume point...
              </div>
            )}
          </div>
        )}

        {/* === Resume step === */}
        {step.type === 'resume' && (
          <div style={{ padding: '8px 20px 60px' }}>
            <p style={{ fontSize: '15px', fontWeight: 500, color: 'rgba(255,255,255,0.4)', textAlign: 'center', margin: '0 0 16px' }}>
              Resume Playback?
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              <button
                type="button"
                onClick={() => handleResume(step.info)}
                style={{
                  width: '100%',
                  height: '64px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '16px',
                  padding: '0 24px',
                  borderRadius: '16px',
                  fontSize: '18px',
                  fontWeight: 700,
                  cursor: 'pointer',
                  border: '1px solid rgba(16,185,129,0.3)',
                  background: 'rgba(16,185,129,0.08)',
                  color: '#fff',
                  transition: 'background var(--m-dur-hover) var(--m-ease-standard)',
                }}
              >
                <svg width="24" height="24" viewBox="0 0 24 24" fill="#10b981"><polygon points="6,3 20,12 6,21" /></svg>
                <span>Resume from {step.info.time_string}</span>
              </button>
              <button
                type="button"
                onClick={handleStartOver}
                style={{
                  width: '100%',
                  height: '64px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '16px',
                  padding: '0 24px',
                  borderRadius: '16px',
                  fontSize: '18px',
                  fontWeight: 700,
                  cursor: 'pointer',
                  border: '1px solid rgba(255,255,255,0.12)',
                  background: 'rgba(255,255,255,0.06)',
                  color: '#fff',
                  transition: 'background var(--m-dur-hover) var(--m-ease-standard)',
                }}
              >
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="1 4 1 10 7 10" />
                  <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10" />
                </svg>
                <span>Play from beginning</span>
              </button>
            </div>
          </div>
        )}

        {/* === Playing step === */}
        {step.type === 'playing' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '20px', padding: '40px 20px 48px' }}>
            <div style={{
              width: '56px', height: '56px', borderRadius: '50%',
              border: '3px solid rgba(255,255,255,0.15)', borderTopColor: 'rgba(255,255,255,0.7)',
              animation: 'pbSpin 0.8s linear infinite',
            }} />
            <p style={{ fontSize: '18px', fontWeight: 600, color: '#fff', margin: 0 }}>
              {shuffle ? (shuffleLabel ?? 'Shuffling...') : 'Starting playback...'}
            </p>
            <p style={{ fontSize: '15px', color: 'rgba(255,255,255,0.5)', margin: 0 }}>{step.roomName}</p>
          </div>
        )}

        {/* === Success step === */}
        {step.type === 'success' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '20px', padding: '40px 20px 48px' }}>
            <div style={{
              width: '64px', height: '64px', borderRadius: '50%',
              background: 'rgba(74,222,128,0.15)', border: '2px solid rgba(74,222,128,0.4)',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
            }}>
              <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#4ade80" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="20 6 9 17 4 12" />
              </svg>
            </div>
            <p style={{ fontSize: '18px', fontWeight: 600, color: '#4ade80', margin: 0 }}>
              Playing in {step.roomName}
            </p>
          </div>
        )}

        {/* === Error step === */}
        {step.type === 'error' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '20px', padding: '40px 20px 48px' }}>
            <div style={{
              width: '64px', height: '64px', borderRadius: '50%',
              background: 'rgba(239,68,68,0.15)', border: '2px solid rgba(239,68,68,0.4)',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
            }}>
              <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#f87171" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </div>
            <p style={{ fontSize: '18px', fontWeight: 600, color: '#f87171', margin: 0 }}>{step.message}</p>
            <button
              type="button"
              onClick={tryAgain}
              style={{
                width: '100%',
                maxWidth: '300px',
                height: '56px',
                borderRadius: '16px',
                border: '1px solid rgba(255,255,255,0.12)',
                background: 'rgba(255,255,255,0.06)',
                color: '#fff',
                fontSize: '16px',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              Try Again
            </button>
          </div>
        )}

          </div>{/* end contentRef */}
        </div>{/* end height wrapper */}

        <style>{`
          @keyframes pbSpin { to { transform: rotate(360deg); } }
        `}</style>
      </div>
    </div>
  );
}
