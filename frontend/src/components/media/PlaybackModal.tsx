/**
 * PlaybackModal — multi-step playback flow.
 *
 * Steps:
 * 1. Library Selection (if movie exists in multiple Plex libraries)
 * 2. Room Selection (pick which device to play on)
 * 3. Device Selection (if room has 2+ devices)
 * 4. Resume Prompt (if a resume point exists)
 * 5. Playing Status (with polling for confirmation)
 *
 * Centered bounce dialog — not a bottom sheet.
 */

import { createPortal } from 'react-dom';
import { assetUrl } from '@/urlHelpers';
import { PlatformIcon, RoomIcon, canPlay, roomHasAvailableDevice, usePlaybackFlow, type PlaybackProps } from './usePlaybackFlow';

/** Format platform name for display */
function platformLabel(platform: string): string {
  switch (platform) {
    case 'android_tv': return 'Android TV';
    case 'chromecast_gtv': return 'Chromecast';
    case 'network': return 'Network';
    default: return platform;
  }
}

interface PlaybackModalProps extends PlaybackProps {
  /** Clearlogo URL for branding display */
  clearLogoUrl?: string | null;
}

const checkingResume = (
  <div style={{
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '12px',
    marginTop: '24px',
    color: 'rgba(255,255,255,0.6)',
    fontSize: '16px',
  }}>
    <div style={{
      width: '20px',
      height: '20px',
      borderRadius: '50%',
      border: '2px solid rgba(255,255,255,0.15)',
      borderTopColor: 'rgba(255,255,255,0.6)',
      animation: 'playbackSpin 0.8s linear infinite',
    }} />
    Checking resume point...
  </div>
);

export function PlaybackModal({
  ratingKey,
  title,
  clearLogoUrl,
  libraries,
  libraryKeys,
  shuffle,
  shuffleLabel,
  onClose,
}: PlaybackModalProps) {
  const {
    step, rooms, defaultPlaybackTarget, roomsLoading, resumeLoading,
    handleLibrarySelect, handleRoomSelect, handleDeviceSelect, handleServiceSelect, handleResume, handleStartOver,
    tryAgain, roomUi,
  } = usePlaybackFlow({ ratingKey, title, libraries, libraryKeys, shuffle, onClose });

  /** Clearlogo or title, above a step. */
  const titleOrLogo = (oneLine: boolean) => (
    <div style={{
      display: 'flex',
      justifyContent: 'center',
      margin: '0 0 28px',
    }}>
      {clearLogoUrl ? (
        <img
          src={clearLogoUrl}
          alt={title}
          style={{
            maxHeight: '60px',
            maxWidth: '70%',
            objectFit: 'contain',
          }}
        />
      ) : (
        <p style={{
          fontSize: '22px',
          fontWeight: 600,
          color: '#fff',
          margin: 0,
          textAlign: 'center',
          ...(oneLine ? { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } : {}),
        }}>
          {title}
        </p>
      )}
    </div>
  );

  // --- Render step content ---
  function renderContent() {
    switch (step.type) {
      case 'library':
        return (
          <div style={{
            padding: '24px 32px 36px',
            position: 'relative',
            zIndex: 1,
          }}>
            {titleOrLogo(false)}
            {/* 2-column grid */}
            <div style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(2, 1fr)',
              gap: '20px',
              maxWidth: '500px',
              margin: '0 auto',
              position: 'relative',
              zIndex: 1,
            }}>
              {libraries!.map((lib) => (
                <button
                  key={lib}
                  type="button"
                  onClick={() => handleLibrarySelect(lib)}
                  style={{
                    padding: '35px 20px',
                    borderRadius: '20px',
                    border: '2px solid rgba(255,255,255,0.25)',
                    background: 'rgba(0,0,0,0.4)',
                    color: '#fff',
                    fontSize: '18px',
                    fontWeight: 600,
                    cursor: 'pointer',
                    textAlign: 'center',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: '10px',
                    transition: 'all 0.3s ease',
                  }}
                >
                  <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="#3b82f6" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                    <rect x="2" y="2" width="20" height="20" rx="2.18" ry="2.18" />
                    <line x1="7" y1="2" x2="7" y2="22" /><line x1="17" y1="2" x2="17" y2="22" />
                    <line x1="2" y1="12" x2="22" y2="12" /><line x1="2" y1="7" x2="7" y2="7" />
                    <line x1="2" y1="17" x2="7" y2="17" /><line x1="17" y1="7" x2="22" y2="7" />
                    <line x1="17" y1="17" x2="22" y2="17" />
                  </svg>
                  {lib}
                </button>
              ))}
            </div>

            {/* Subtext below libraries */}
            {libraries!.length > 0 && (
              <p style={{
                textAlign: 'center',
                fontSize: '16px',
                fontWeight: 400,
                letterSpacing: '0.5px',
                color: 'rgba(255,255,255,0.5)',
                margin: '20px 0 0',
              }}>
                Select library
              </p>
            )}
          </div>
        );

      case 'room':
        return (
          <div style={{ padding: '24px 40px 36px' }}>
            {titleOrLogo(true)}

            {roomsLoading ? (
              <div style={{ display: 'flex', justifyContent: 'center', padding: '40px 0' }}>
                <div style={{
                  width: '40px',
                  height: '40px',
                  borderRadius: '50%',
                  border: '3px solid rgba(255,255,255,0.15)',
                  borderTopColor: 'rgba(255,255,255,0.7)',
                  animation: 'playbackSpin 0.8s linear infinite',
                }} />
              </div>
            ) : rooms.length === 0 ? (
              <p style={{
                textAlign: 'center',
                color: 'rgba(255,255,255,0.5)',
                fontSize: '18px',
                padding: '32px 0',
              }}>
                No rooms configured. Add rooms in Settings.
              </p>
            ) : (
              <div style={{
                display: 'grid',
                gridTemplateColumns: rooms.length === 1 ? '1fr' : 'repeat(2, 1fr)',
                gap: '20px',
                maxWidth: '500px',
                margin: '0 auto',
              }}>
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
                        padding: '25px 20px',
                        borderRadius: '20px',
                        border: `2px solid ${available ? 'rgba(255,255,255,0.25)' : 'rgba(255,255,255,0.1)'}`,
                        background: available ? 'rgba(0,0,0,0.4)' : 'rgba(0,0,0,0.2)',
                        color: available ? '#3b82f6' : 'rgba(255,255,255,0.3)',
                        cursor: available && !resumeLoading ? 'pointer' : 'default',
                        textAlign: 'center',
                        display: 'flex',
                        flexDirection: 'column',
                        alignItems: 'center',
                        gap: '12px',
                        transition: 'all 0.3s ease',
                        opacity: resumeLoading ? 0.5 : 1,
                      }}
                    >
                      <RoomIcon name={room.name} size={42} />
                      <span style={{ fontSize: '18px', fontWeight: 600, color: '#fff' }}>
                        {room.name}
                      </span>
                      <span style={{
                        fontSize: '13px',
                        color: available ? '#10b981' : 'rgba(255,255,255,0.3)',
                        fontWeight: 500,
                      }}>
                        {available ? 'Available' : 'Not Configured'}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}

            {/* Subtext below rooms */}
            {rooms.length > 0 && !roomsLoading && !resumeLoading && (
              <p style={{
                textAlign: 'center',
                fontSize: '16px',
                fontWeight: 400,
                letterSpacing: '0.5px',
                color: 'rgba(255,255,255,0.5)',
                margin: '20px 0 0',
              }}>
                Select a room for playback
              </p>
            )}

            {resumeLoading && checkingResume}
          </div>
        );

      case 'device':
        return (
          <div style={{ padding: '24px 40px 36px' }}>
            {titleOrLogo(true)}

            {/* 2-column grid */}
            <div style={{
              display: 'grid',
              gridTemplateColumns: step.room.devices.length === 1 ? '1fr' : 'repeat(2, 1fr)',
              gap: '20px',
              maxWidth: '500px',
              margin: '0 auto',
            }}>
              {step.room.devices.map((device) => {
                const available = canPlay(device);
                return (
                  <button
                    key={device.id}
                    type="button"
                    onClick={() => available && handleDeviceSelect(step.room, device)}
                    disabled={!available || resumeLoading}
                    style={{
                      padding: '25px 20px',
                      borderRadius: '20px',
                      border: `2px solid ${available ? 'rgba(255,255,255,0.25)' : 'rgba(255,255,255,0.1)'}`,
                      background: available ? 'rgba(0,0,0,0.4)' : 'rgba(0,0,0,0.2)',
                      color: available ? '#3b82f6' : 'rgba(255,255,255,0.3)',
                      cursor: available && !resumeLoading ? 'pointer' : 'default',
                      textAlign: 'center',
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      gap: '12px',
                      transition: 'all 0.3s ease',
                      opacity: resumeLoading ? 0.5 : 1,
                    }}
                  >
                    <PlatformIcon platform={device.platform} size={42} />
                    <span style={{ fontSize: '18px', fontWeight: 600, color: '#fff' }}>
                      {device.name}
                    </span>
                    <span style={{
                      fontSize: '12px',
                      padding: '3px 10px',
                      borderRadius: '20px',
                      background: 'rgba(255,255,255,0.08)',
                      color: 'rgba(255,255,255,0.5)',
                      fontWeight: 500,
                    }}>
                      {platformLabel(device.platform)}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Subtext below devices */}
            <p style={{
              textAlign: 'center',
              fontSize: '16px',
              fontWeight: 400,
              letterSpacing: '0.5px',
              color: 'rgba(255,255,255,0.5)',
              margin: '20px 0 0',
            }}>
              Select a device in {step.room.name}
            </p>

            {resumeLoading && checkingResume}
          </div>
        );

      case 'service':
        return (
          <div style={{ padding: '24px 40px 36px' }}>
            {titleOrLogo(true)}

            <div style={{
              display: 'grid',
              gridTemplateColumns: step.device.services.length === 1 ? '1fr' : 'repeat(2, 1fr)',
              gap: '20px',
              maxWidth: '500px',
              margin: '0 auto',
            }}>
              {step.device.services.map((svc) => (
                <button
                  key={svc.id}
                  type="button"
                  onClick={() => handleServiceSelect(step.room, step.device, svc)}
                  disabled={resumeLoading}
                  style={{
                    padding: '30px 20px',
                    borderRadius: '20px',
                    border: '2px solid rgba(255,255,255,0.25)',
                    background: 'rgba(0,0,0,0.4)',
                    cursor: resumeLoading ? 'default' : 'pointer',
                    textAlign: 'center',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    transition: 'all 0.3s ease',
                    opacity: resumeLoading ? 0.5 : 1,
                  }}
                >
                  <img
                    src={svc.type === 'plex' ? assetUrl('/static/images/plex_white.png') : assetUrl('/static/images/kodi_white.png')}
                    alt={svc.type === 'plex' ? 'Plex' : 'Kodi'}
                    style={{ height: svc.type === 'kodi' ? '100px' : '48px', objectFit: 'contain' }}
                  />
                </button>
              ))}
            </div>

            <p style={{
              textAlign: 'center',
              fontSize: '16px',
              fontWeight: 400,
              letterSpacing: '0.5px',
              color: 'rgba(255,255,255,0.5)',
              margin: '20px 0 0',
            }}>
              Select a playback service
            </p>

            {resumeLoading && checkingResume}
          </div>
        );

      case 'resume':
        return (
          <div style={{ padding: '24px 40px 36px', textAlign: 'center' }}>
            {titleOrLogo(false)}

            <p style={{
              fontSize: '20px',
              fontWeight: 500,
              color: '#fff',
              margin: '0 0 24px',
            }}>
              Would you like to resume playback?
            </p>

            <div style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '20px',
              maxWidth: '420px',
              margin: '0 auto',
            }}>
              <button
                type="button"
                onClick={() => handleResume(step.info)}
                style={{
                  padding: '22px 30px',
                  borderRadius: '20px',
                  border: '2px solid #10b981',
                  background: 'rgba(0,0,0,0.4)',
                  color: '#fff',
                  fontSize: '18px',
                  fontWeight: 600,
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '15px',
                  transition: 'all 0.3s ease',
                }}
              >
                <svg width="24" height="24" viewBox="0 0 24 24" fill="#10b981">
                  <polygon points="6,3 20,12 6,21" />
                </svg>
                Resume from {step.info.time_string}
              </button>

              <button
                type="button"
                onClick={handleStartOver}
                style={{
                  padding: '22px 30px',
                  borderRadius: '20px',
                  border: '2px solid rgba(255,255,255,0.25)',
                  background: 'rgba(0,0,0,0.4)',
                  color: '#fff',
                  fontSize: '18px',
                  fontWeight: 600,
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '15px',
                  transition: 'all 0.3s ease',
                }}
              >
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="1 4 1 10 7 10" />
                  <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10" />
                </svg>
                Play from beginning
              </button>
            </div>
          </div>
        );

      case 'playing':
        return (
          <div style={{
            padding: '48px 32px',
            textAlign: 'center',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: '20px',
          }}>
            <div style={{
              width: '56px',
              height: '56px',
              borderRadius: '50%',
              border: '3px solid rgba(255,255,255,0.15)',
              borderTopColor: 'rgba(255,255,255,0.7)',
              animation: 'playbackSpin 0.8s linear infinite',
            }} />
            <p style={{
              fontSize: '20px',
              fontWeight: 600,
              color: '#fff',
              margin: 0,
            }}>
              {shuffle ? (shuffleLabel ?? 'Shuffling...') : 'Starting playback...'}
            </p>
            <p style={{
              fontSize: '17px',
              color: 'rgba(255,255,255,0.5)',
              margin: 0,
            }}>
              {step.roomName}
            </p>
          </div>
        );

      case 'success':
        return (
          <div style={{
            padding: '48px 32px',
            textAlign: 'center',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: '20px',
          }}>
            <div style={{
              width: '64px',
              height: '64px',
              borderRadius: '50%',
              background: 'rgba(74,222,128,0.15)',
              border: '2px solid rgba(74,222,128,0.4)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}>
              <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#4ade80" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="20 6 9 17 4 12" />
              </svg>
            </div>
            <p style={{
              fontSize: '20px',
              fontWeight: 600,
              color: '#4ade80',
              margin: 0,
            }}>
              Playing in {step.roomName}
            </p>
          </div>
        );

      case 'error':
        return (
          <div style={{
            padding: '48px 32px',
            textAlign: 'center',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: '20px',
          }}>
            <div style={{
              width: '64px',
              height: '64px',
              borderRadius: '50%',
              background: 'rgba(239,68,68,0.15)',
              border: '2px solid rgba(239,68,68,0.4)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}>
              <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#f87171" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </div>
            <p style={{
              fontSize: '20px',
              fontWeight: 600,
              color: '#f87171',
              margin: 0,
            }}>
              {step.message}
            </p>
            <button
              type="button"
              onClick={tryAgain}
              style={{
                marginTop: '4px',
                padding: '16px 36px',
                borderRadius: '16px',
                border: '2px solid rgba(255,255,255,0.25)',
                background: 'rgba(0,0,0,0.4)',
                color: '#fff',
                fontSize: '17px',
                fontWeight: 600,
                cursor: 'pointer',
                transition: 'all 0.3s ease',
              }}
            >
              Try Again
            </button>
          </div>
        );
    }
  }

  return createPortal(
    <div className="luma-fullscreen luma-bleed"
      data-modal="PlaybackModal"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 10002,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}
    >
      {/* Backdrop */}
      <div
        onClick={onClose}
        style={{
          position: 'absolute',
          inset: 0,
          background: 'rgba(0,0,0,0.6)',
          backdropFilter: 'blur(8px)',
          WebkitBackdropFilter: 'blur(8px)',
          animation: 'playbackFadeIn 0.3s ease both',
        }}
      />

      {/* Centered dialog */}
      <div
        style={{
          position: 'relative',
          width: '92%',
          maxWidth: '560px',
          maxHeight: '85vh',
          borderRadius: '24px',
          background: '#2a2a2a',
          border: '1px solid rgba(255,255,255,0.12)',
          overflow: 'hidden',
          boxShadow: '0 32px 80px rgba(0,0,0,0.6)',
          animation: 'playbackBounceIn 0.5s cubic-bezier(0.34, 1.56, 0.64, 1) both',
        }}
      >
        {/* Step content */}
        {renderContent()}
      </div>

      {/* Keyframes */}
      <style>{`
        @keyframes playbackBounceIn {
          0%   { transform: scale(0.85); opacity: 0; }
          50%  { opacity: 1; }
          70%  { transform: scale(1.03); }
          85%  { transform: scale(0.98); }
          100% { transform: scale(1); }
        }
        @keyframes playbackFadeIn {
          from { opacity: 0; }
          to   { opacity: 1; }
        }
        @keyframes playbackSpin {
          to { transform: rotate(360deg); }
        }
      `}</style>
      {roomUi}
    </div>,
    document.body,
  );
}
