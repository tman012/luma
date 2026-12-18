import { useState, useEffect, useRef, useCallback } from 'react';
import {
  ACTION_CIRCLE_SLOT,
  ACTION_LABEL_LINE,
  META_ROW,
  OVERVIEW_CLAMP,
  OVERVIEW_TEXT,
  OVERVIEW_WRAP,
  PILL,
  ratingsExpectedAtTap,
} from '../sheetRows';
import { MOTION, SURFACE_FADE } from '@/theme/motion';
import {
  ClearLogoSlot,
  DetailSheet,
  DetailStackReveal,
  HERO_CONTENT_TOP,
  TopControlButton,
} from '@/components/layout/DetailSheet';
import { PhoneCastRow } from '@/components/media/PhoneCastRow';
import { REVEALED_EVENT, tapShell } from '@/services/modalPrefetch';
import { endSheetPriority, sheetOpens } from '@/loading/sheetPriority';
import { formatRuntime, finalBackdropUrl } from '@/utils/image';
import type { CastMember } from '@/utils/modalParsers';
import { SourcesPanel } from './SourcesPanel';
import { TrailerModal } from '@/components/media/TrailerModal';
import { MobilePlaybackSheet } from './MobilePlaybackSheet';
import { MobileUpgradeSheet } from './MobileUpgradeSheet';
import { SimilarPanel } from './SimilarPanel';
import { useEffectiveRatingsState } from './effectiveRatings';
import { RATINGS_SLOT_SM } from '@/components/media/RatingsBar';
import { useRatingsSettle } from '@/hooks/useRatingsSettle';
import { RatingsSettle } from '@/components/media/RatingsSettle';
import { useSwipeToDismiss } from '@/hooks/useSwipeToDismiss';
import { useModalHost } from '@/contexts/ModalHostContext';
import type { MovieModalViewProps } from './types';
import { removeFromWatchlist } from '@/services/watchlistApi';
import { useAuth } from '@/contexts/AuthContext';
import { FixMatchSheet, type FixMatchResult } from './FixMatchSheet';
import { FileInfoSheet } from './FileInfoSheet';
import { TopReviewsRow, ReviewSheet, useTopReviews, type TopReview } from '@/components/media/TopReviews';

// ---------------------------------------------------------------------------
// ActionButton — circular icon button with label underneath
// ---------------------------------------------------------------------------

function ActionButton({
  icon,
  label,
  sublabel,
  onClick,
  circle = '50px',
  fontSize = '11px',
  highlight,
  testId,
}: {
  icon: React.ReactNode;
  label: string;
  sublabel?: string | null;
  onClick: () => void;
  /** Circle diameter (CSS length) — shrinks when the row holds 6 buttons. */
  circle?: string;
  /** Label font size (CSS length). */
  fontSize?: string;
  highlight?: 'green';
  testId?: string;
}) {
  return (
    <div
      className="m-interactive"
      data-testid={testId}
      onClick={onClick}
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: '6px',
        cursor: 'pointer',
        minWidth: 0,
        WebkitTapHighlightColor: 'transparent',
        touchAction: 'manipulation',
        WebkitTouchCallout: 'none',
        userSelect: 'none',
      }}
    >
      <div style={{ height: ACTION_CIRCLE_SLOT, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <div
          style={{
            width: circle,
            height: circle,
            borderRadius: '50%',
            background: highlight === 'green' ? 'rgba(74, 222, 128, 0.16)' : 'rgba(255, 255, 255, 0.18)',
            border: highlight === 'green' ? '1px solid rgba(74, 222, 128, 0.35)' : undefined,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: highlight === 'green' ? '#4ade80' : 'rgba(255, 255, 255, 0.9)',
          }}
        >
          {icon}
        </div>
      </div>
      <span
        style={{
          fontSize,
          color: 'rgba(255, 255, 255, 0.9)',
          fontWeight: 500,
          letterSpacing: fontSize === '11px' ? '0.02em' : 0,
          textAlign: 'center',
          lineHeight: 1.15,
          height: ACTION_LABEL_LINE,
          whiteSpace: 'nowrap',
        }}
      >
        {label}
        {sublabel ? (
          <span style={{ display: 'block', fontSize: '10px', color: 'rgba(255,255,255,0.55)', fontWeight: 500 }}>
            {sublabel}
          </span>
        ) : null}
      </span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// CompactLayout — 4-layer, 4-phase Framer Motion media detail sheet (phone)
// ---------------------------------------------------------------------------

export function CompactLayout(props: MovieModalViewProps) {
  const {
    detail,
    ratings,
    ratingsLoading,
    trailerKey,
    sheetColors: paletteColors = null,
    loading,
    error,
    phase,
    showSources,
    showTrailer,
    showPlayback,
    showSimilar,
    onClose,
    onExitComplete,
    onRetry,
    setShowSources,
    setShowTrailer,
    setShowPlayback,
    setShowSimilar,
    onPersonSearch,
    inWatchlist,
    grabToast,
    onSourcesGrabbed,
    onUpgradeAdded,
    onWatchlistRemoved,
    seed,
  } = props;

  // Capture any tap-time fallback shell once at mount (for Search / Libraries / Similar opens without explicit seed).
  const tapFallback = useRef(tapShell()).current;

  const detailsIn = !loading && !error && !!detail;
  const effRatings = useEffectiveRatingsState(
    ratings,
    detail?.title,
    detail?.year,
    detail?.ratings !== undefined,
  );
  const ratingsSettle = useRatingsSettle(
    effRatings.ratings,
    !!detail && !ratingsLoading && props.ratingsSettled !== false && effRatings.settled,
    props.openKey,
    !!detail,
  );
  const hasRatings = !!ratingsSettle.ratings;

  const ratingsExpected = useRef(ratingsExpectedAtTap(true)).current;
  const [reserveRatings, setReserveRatings] = useState(ratingsExpected);
  useEffect(() => {
    setReserveRatings(ratingsExpected);
  }, [detail?.title, ratingsExpected]);
  useEffect(() => {
    if (detailsIn && (ratingsLoading || !effRatings.settled || hasRatings)) setReserveRatings(true);
  }, [detailsIn, ratingsLoading, effRatings.settled, hasRatings]);

  // Release sheet-open network priority once details arrive (or error), and on unmount.
  const opensAt = useRef(sheetOpens());
  useEffect(() => {
    if (detailsIn || (!loading && !!error)) endSheetPriority();
  }, [detailsIn, loading, error]);
  useEffect(() => {
    opensAt.current = sheetOpens();
    return () => {
      if (sheetOpens() === opensAt.current) endSheetPriority();
    };
  }, [props.openKey]);

  const scrollRef = useRef<HTMLDivElement>(null);
  const [plotExpanded, setPlotExpanded] = useState(false);

  const [showUpgrade, setShowUpgrade] = useState(false);
  const [showFileInfo, setShowFileInfo] = useState(false);
  const { authenticated, user } = useAuth();
  const [fixMatchKey, setFixMatchKey] = useState<number | null>(null);
  const isOwner = !!user?.is_admin;
  const onMatchedProp = props.onMatched;
  const handleFixMatched = useCallback(
    (r: FixMatchResult) => {
      setFixMatchKey(null);
      setShowFileInfo(false);
      onMatchedProp?.(r);
    },
    [onMatchedProp],
  );

  const topReviews = useTopReviews(detail?.title ?? null, detail?.year ?? null);
  const [openReview, setOpenReview] = useState<TopReview | null>(null);
  const [showRemoveConfirm, setShowRemoveConfirm] = useState(false);
  const [removingWatchlist, setRemovingWatchlist] = useState(false);
  const [removeWatchlistError, setRemoveWatchlistError] = useState<string | null>(null);

  const modalHost = useModalHost();
  const { registerBackHandler } = modalHost;

  useEffect(() => {
    if (showRemoveConfirm) {
      registerBackHandler(() => {
        if (!removingWatchlist) setShowRemoveConfirm(false);
        return true;
      });
      const onKey = (e: KeyboardEvent) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          if (!removingWatchlist) setShowRemoveConfirm(false);
        }
      };
      window.addEventListener('keydown', onKey, true);
      return () => {
        window.removeEventListener('keydown', onKey, true);
        registerBackHandler(null);
      };
    }
    if (fixMatchKey != null) {
      registerBackHandler(() => {
        setFixMatchKey(null);
        return true;
      });
      return () => registerBackHandler(null);
    }
    if (openReview) {
      registerBackHandler(() => {
        setOpenReview(null);
        return true;
      });
      return () => registerBackHandler(null);
    }
    if (showFileInfo) {
      registerBackHandler(() => {
        setShowFileInfo(false);
        return true;
      });
      return () => registerBackHandler(null);
    }
    if (!showSources) {
      registerBackHandler(null);
      return;
    }
    registerBackHandler(() => {
      setShowSources(false);
      return true;
    });
    return () => registerBackHandler(null);
  }, [showRemoveConfirm, removingWatchlist, showSources, showFileInfo, fixMatchKey, openReview, setShowSources, registerBackHandler]);

  const { handlers: swipeHandlers } = useSwipeToDismiss({
    scrollRef,
    onDismiss: onClose,
    enabled:
      phase === 'visible' &&
      props.active !== false &&
      !showRemoveConfirm &&
      !showSources &&
      !showPlayback &&
      !showUpgrade &&
      !showSimilar &&
      !showFileInfo &&
      !openReview,
  });

  const handleUpgradeToggle = useCallback(() => {
    setShowUpgrade(true);
  }, []);

  const handleSourcesToggle = useCallback(() => {
    setShowSources(!showSources);
  }, [setShowSources, showSources]);

  // -------------------------------------------------------------------------
  // Phase 1 / 2 / 4 derived values (seeded immediately at t = 0ms, enriched by detail)
  // -------------------------------------------------------------------------
  const resolvedPalette = paletteColors ?? seed?.paletteColors ?? null;
  const heroArtworkUrl =
    finalBackdropUrl(detail?.backdropUrl) ||
    finalBackdropUrl(detail?.plexArtUrl) ||
    seed?.heroArtworkUrl ||
    null;
  const clearLogoUrl = detail?.clearLogoUrl || seed?.clearLogoUrl || null;
  const logoSettled = !!detail?.logoSettled || (!loading && !!error) || seed?.hasLogo === false;
  const displayTitle = detail?.title || seed?.title || tapFallback?.title || '';

  const yearValue = detail?.year ?? seed?.year ?? tapFallback?.year ?? null;
  const durationMs = detail?.durationMs || seed?.durationMs || 0;
  const runtimeDisplay = durationMs ? formatRuntime(durationMs) : '';
  const genresDisplay = (detail?.genres?.length ? detail.genres : seed?.genres ?? []).slice(0, 2);
  const contentRating = detail?.contentRating ?? seed?.contentRating ?? null;

  const metaParts: string[] = [];
  if (yearValue) metaParts.push(String(yearValue));
  if (runtimeDisplay) metaParts.push(runtimeDisplay);
  if (genresDisplay.length > 0) metaParts.push(genresDisplay.join(', '));

  const directorsForDisplay = detail?.directors ?? [];
  const directorNames = directorsForDisplay.map((d) => d.name).filter(Boolean);
  const rawCast = detail?.cast.slice(0, 20) ?? [];
  const isOwned = detail?.isOwned ?? false;
  const similarTmdbId = detail?.tmdbId ?? props.resolvedTmdbId ?? null;

  // ⓘ File Info — Plex items only, signed-in users only. Known at tap time via props.ratingKey
  // so ⓘ mounts on frame 1 alongside ✕ in Layer 3.
  const fileInfoRatingKey = detail ? (isOwned ? detail.ratingKey : undefined) : props.ratingKey;
  const canShowFileInfo = authenticated && !!fileInfoRatingKey;

  const actionCount =
    (trailerKey ? 1 : 0) +
    (isOwned ? 1 : 0) +
    (isOwned && inWatchlist ? 1 : 0) +
    (isOwner ? 1 : 0) +
    (similarTmdbId ? 1 : 0);
  const denseActions = actionCount >= 6;
  const actionCircle = denseActions ? 'min(46px, 11.8vw)' : actionCount === 5 ? 'min(50px, 12.8vw)' : '50px';
  const actionFont = denseActions ? 'min(11px, 2.72vw)' : '11px';

  const fileInfoCopies = detail?.libraryKeys
    ? Object.entries(detail.libraryKeys)
        .map(([library, rk]) => ({ library, ratingKey: Number(rk) }))
        .filter((c) => Number.isFinite(c.ratingKey) && c.ratingKey > 0)
    : [];

  const allCastForDisplay: CastMember[] = [
    ...directorsForDisplay.map((d) => ({
      name: d.name,
      character: 'Director',
      role: 'Director',
      thumb: d.thumb ?? undefined,
      profilePath: d.profilePath ?? undefined,
      tmdbPersonId: d.tmdbPersonId,
    })),
    ...rawCast,
  ];

  const revealedNotifiedRef = useRef(false);
  useEffect(() => {
    revealedNotifiedRef.current = false;
  }, [props.openKey]);

  if (phase === 'gone') return null;

  const rightControl = canShowFileInfo ? (
    <TopControlButton
      side="right"
      ariaLabel="File info"
      onClick={() => setShowFileInfo(true)}
      dataAttr={{ 'data-file-info-button': '' }}
    >
      <svg
        width="22"
        height="22"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="round"
        aria-hidden="true"
      >
        <line x1="12" y1="10.5" x2="12" y2="18" />
        <circle cx="12" cy="6.4" r="1.35" fill="currentColor" stroke="none" />
      </svg>
    </TopControlButton>
  ) : null;

  const overlays = (
    <>
      {openReview && <ReviewSheet review={openReview} onClose={() => setOpenReview(null)} />}

      {showSimilar && detail && (
        <SimilarPanel
          tmdbId={similarTmdbId}
          ratingKey={detail.ratingKey ?? null}
          title={detail.title}
          onClose={() => setShowSimilar(false)}
        />
      )}

      {showFileInfo && fileInfoRatingKey && (
        <FileInfoSheet
          title={displayTitle}
          ratingKey={fileInfoRatingKey}
          copies={fileInfoCopies}
          onClose={() => setShowFileInfo(false)}
          onFixMatch={isOwner ? (rk) => setFixMatchKey(rk) : undefined}
        />
      )}

      {fixMatchKey != null && detail && (
        <FixMatchSheet
          ratingKey={fixMatchKey}
          title={detail.title}
          year={detail.year}
          onClose={() => setFixMatchKey(null)}
          onMatched={handleFixMatched}
        />
      )}

      {showSources && detail && (
        <SourcesPanel
          tmdbId={detail.tmdbId}
          title={detail.title}
          year={detail.year}
          seedQuery={props.searchQuery}
          onClose={() => setShowSources(false)}
          onGrabbed={() => {
            setShowSources(false);
            onSourcesGrabbed?.();
          }}
          onAddToWatchlist={() => {
            setShowUpgrade(true);
          }}
        />
      )}

      {showUpgrade && detail && (
        <MobileUpgradeSheet
          isOwned={isOwned}
          tmdbId={detail.tmdbId ?? 0}
          title={detail.title}
          year={detail.year}
          onClose={() => setShowUpgrade(false)}
          onAdded={() => onUpgradeAdded?.()}
        />
      )}

      {showPlayback && detail?.ratingKey && (
        <MobilePlaybackSheet
          ratingKey={detail.ratingKey}
          title={detail.title}
          libraries={detail.libraries}
          libraryKeys={detail.libraryKeys}
          onClose={() => setShowPlayback(false)}
        />
      )}

      {showTrailer && trailerKey && detail && (
        <TrailerModal title={detail.title} youtubeKey={trailerKey} onClose={() => setShowTrailer(false)} />
      )}

      {showRemoveConfirm && (
        <div
          className="luma-fullscreen luma-bleed"
          role="dialog"
          aria-modal="true"
          aria-label="Remove from Watchlist"
          style={{
            position: 'fixed',
            inset: 0,
            zIndex: MOTION.z.sheetNested,
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'flex-end',
          }}
        >
          <button
            type="button"
            aria-label="Close"
            disabled={removingWatchlist}
            onClick={() => setShowRemoveConfirm(false)}
            style={{
              position: 'absolute',
              inset: 0,
              border: 'none',
              background: 'rgba(0,0,0,0.45)',
              cursor: removingWatchlist ? 'default' : 'pointer',
            }}
          />
          <div
            style={{
              position: 'relative',
              background: 'rgba(22, 18, 28, 0.98)',
              borderTopLeftRadius: 18,
              borderTopRightRadius: 18,
              border: '1px solid rgba(255,255,255,0.08)',
              borderBottom: 'none',
              padding: '10px 16px calc(16px + env(safe-area-inset-bottom, 0px))',
              boxShadow: '0 -12px 40px rgba(0,0,0,0.45)',
            }}
          >
            <div
              style={{
                width: 36,
                height: 4,
                borderRadius: 2,
                background: 'rgba(255,255,255,0.18)',
                margin: '0 auto 14px',
              }}
            />
            <p style={{ margin: '0 0 4px', fontSize: 13, color: 'rgba(255,255,255,0.45)' }}>Watchlist</p>
            <p
              style={{
                margin: '0 0 8px',
                fontSize: 16,
                fontWeight: 600,
                color: 'rgba(255,255,255,0.92)',
                lineHeight: 1.3,
              }}
            >
              Remove {detail?.title ?? 'this movie'}?
            </p>
            <p style={{ margin: '0 0 16px', fontSize: 14, color: 'rgba(255,255,255,0.45)' }}>
              It comes off your watchlist. It will not be deleted.
            </p>
            {removeWatchlistError && (
              <p style={{ margin: '0 0 12px', fontSize: 14, color: '#f87171' }}>{removeWatchlistError}</p>
            )}
            <button
              type="button"
              disabled={removingWatchlist}
              onClick={async () => {
                const id = detail?.tmdbId ?? props.resolvedTmdbId;
                if (!id) return;
                setRemovingWatchlist(true);
                setRemoveWatchlistError(null);
                const result = await removeFromWatchlist(id);
                setRemovingWatchlist(false);
                if (result.ok) {
                  setShowRemoveConfirm(false);
                  onWatchlistRemoved?.();
                } else {
                  setRemoveWatchlistError(result.error || 'Failed to remove');
                }
              }}
              style={{
                width: '100%',
                border: 'none',
                borderRadius: 12,
                padding: '14px 16px',
                marginBottom: 8,
                background: 'hsla(0, 70%, 42%, 0.95)',
                color: 'white',
                fontSize: 15,
                fontWeight: 600,
                cursor: removingWatchlist ? 'default' : 'pointer',
                opacity: removingWatchlist ? 0.6 : 1,
              }}
            >
              {removingWatchlist ? 'Removing…' : 'Remove from Watchlist'}
            </button>
            <button
              type="button"
              disabled={removingWatchlist}
              onClick={() => setShowRemoveConfirm(false)}
              style={{
                width: '100%',
                border: '1px solid rgba(255,255,255,0.12)',
                borderRadius: 12,
                padding: '14px 16px',
                background: 'rgba(255,255,255,0.06)',
                color: 'rgba(255,255,255,0.82)',
                fontSize: 15,
                fontWeight: 500,
                cursor: removingWatchlist ? 'default' : 'pointer',
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {grabToast && (
        <div
          style={{
            position: 'fixed',
            bottom: '40px',
            left: '50%',
            transform: 'translateX(-50%)',
            padding: '12px 24px',
            borderRadius: '12px',
            background: 'rgba(74,222,128,0.15)',
            border: '1px solid rgba(74,222,128,0.3)',
            color: '#4ade80',
            fontSize: '14px',
            fontWeight: 600,
            zIndex: 10003,
            whiteSpace: 'nowrap',
            animation: 'mobileToastEnter var(--m-dur-standard) var(--m-ease-decel)',
          }}
        >
          Download started!
        </div>
      )}
    </>
  );

  return (
    <DetailSheet
      name="MovieDetailModal"
      open={phase !== 'exiting'}
      active={props.active}
      phase={phase}
      composed={detailsIn}
      paletteColors={resolvedPalette}
      heroArtworkUrl={heroArtworkUrl}
      onClose={onClose}
      onExitComplete={onExitComplete}
      rightControl={rightControl}
      scrollRef={scrollRef}
      swipeHandlers={swipeHandlers}
      onContentClick={() => {
        if (showSources) setShowSources(false);
      }}
      overlays={overlays}
    >
      {({ isSheetSettled }) => {
        const phase3Ready = isSheetSettled && detailsIn;
        if (phase3Ready && !revealedNotifiedRef.current) {
          revealedNotifiedRef.current = true;
          queueMicrotask(() => window.dispatchEvent(new Event(REVEALED_EVENT)));
        }

        return (
          <div
            style={{
              paddingTop: HERO_CONTENT_TOP,
              textAlign: 'center',
              position: 'relative',
            }}
          >
            {/* Phase 2: ClearLogo async fade-in (0.25s easeOut) in a fixed-height 140px slot (0 CLS) */}
            <ClearLogoSlot
              logoUrl={clearLogoUrl}
              title={displayTitle}
              hasLogo={seed?.hasLogo}
              logoSettled={logoSettled}
            />

            {/* Phase 1: Instant Pre-Hydrated Basic Metadata Row (t = 0ms, fixed minHeight for 0 CLS) */}
            <div
              data-box="meta"
              style={{
                ...META_ROW,
                minHeight: '24px',
                padding: '0 16px',
                flexWrap: 'wrap',
                color: 'rgba(255, 255, 255, 0.9)',
              }}
            >
              {metaParts.map((item, i) => (
                <span
                  key={i}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '10px',
                  }}
                >
                  {i > 0 && <span style={{ color: 'rgba(255, 255, 255, 0.35)' }}>•</span>}
                  <span>{item}</span>
                </span>
              ))}
              {contentRating && (
                <span
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '10px',
                  }}
                >
                  {metaParts.length > 0 && <span style={{ color: 'rgba(255, 255, 255, 0.35)' }}>•</span>}
                  <span
                    data-content-rating-pill=""
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      border: '1px solid rgba(255, 255, 255, 0.38)',
                      borderRadius: '4px',
                      padding: '1px 6px',
                      fontSize: '12px',
                      fontWeight: 600,
                      lineHeight: '18px',
                      letterSpacing: '0.02em',
                      color: 'rgba(255, 255, 255, 0.92)',
                    }}
                  >
                    {contentRating}
                  </span>
                </span>
              )}
            </div>

            {/* Phase 3 offline/error fallback — compact inline retry while keeping Phase 1 visible */}
            {!loading && error && (
              <div
                role="alert"
                data-detail-error=""
                style={{
                  margin: '24px 16px 0',
                  padding: '14px 16px',
                  borderRadius: '14px',
                  background: 'rgba(255, 255, 255, 0.08)',
                  border: '1px solid rgba(255, 255, 255, 0.12)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: '12px',
                  textAlign: 'left',
                }}
              >
                <span style={{ fontSize: '14px', color: 'rgba(255,255,255,0.78)' }}>
                  Couldn’t load details
                </span>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 }}>
                  {onRetry && (
                    <button
                      type="button"
                      className="m-interactive"
                      onClick={onRetry}
                      style={{
                        padding: '8px 16px',
                        borderRadius: '999px',
                        border: 'none',
                        background: '#ffffff',
                        color: '#000000',
                        fontSize: '13px',
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      Retry
                    </button>
                  )}
                  <button
                    type="button"
                    className="m-interactive"
                    onClick={onClose}
                    style={{
                      padding: '8px 14px',
                      borderRadius: '999px',
                      border: '1px solid rgba(255,255,255,0.18)',
                      background: 'rgba(255,255,255,0.06)',
                      color: 'rgba(255,255,255,0.88)',
                      fontSize: '13px',
                      fontWeight: 500,
                      cursor: 'pointer',
                    }}
                  >
                    Close
                  </button>
                </div>
              </div>
            )}

            {/* Phase 3: Lower detail stack unmounted until isSheetSettled && detailData,
                then mounted and faded in together as a single motion.div (0.14s easeOut). */}
            <DetailStackReveal ready={phase3Ready}>
              {detail && (
                <div>
                  {/* Shelf overlay zone */}
                  <div
                    style={{
                      opacity: showSources ? 0 : 1,
                      pointerEvents: showSources ? 'none' : 'auto',
                      transition: SURFACE_FADE,
                    }}
                  >
                    {/* Ratings row */}
                    <RatingsSettle
                      settle={ratingsSettle}
                      reserve={
                        reserveRatings || (detailsIn && (ratingsLoading || !effRatings.settled || hasRatings))
                          ? RATINGS_SLOT_SM
                          : 0
                      }
                    />

                    {/* Primary CTA */}
                    {isOwned ? (
                      <button
                        data-box="watchlist"
                        type="button"
                        className="m-interactive"
                        data-owned-watch=""
                        onClick={() => setShowPlayback(true)}
                        style={{
                          ...PILL,
                          width: 'calc(100% - 32px)',
                          margin: '20px 16px 0',
                          padding: '14px 20px',
                          background: '#ffffff',
                          color: '#000000',
                          borderRadius: '50px',
                          border: 'none',
                          fontSize: '16px',
                          fontWeight: 600,
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          gap: '10px',
                        }}
                      >
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                          <polygon points="6,3 20,12 6,21" />
                        </svg>
                        Watch
                      </button>
                    ) : inWatchlist ? (
                      <div
                        data-box="watchlist"
                        style={{
                          display: 'flex',
                          justifyContent: 'center',
                          margin: '20px 16px 0',
                        }}
                      >
                        <button
                          type="button"
                          className="m-interactive"
                          data-testid="movie-in-watchlist-pill"
                          aria-label="In Watchlist — Remove"
                          onClick={() => {
                            setRemoveWatchlistError(null);
                            setShowRemoveConfirm(true);
                          }}
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '8px',
                            padding: '13px 22px 13px 24px',
                            borderRadius: '50px',
                            background: 'rgba(74,222,128,0.12)',
                            border: '1px solid rgba(74,222,128,0.3)',
                            fontSize: '16px',
                            fontWeight: 600,
                            color: '#4ade80',
                            cursor: 'pointer',
                          }}
                        >
                          <span
                            style={{
                              width: '8px',
                              height: '8px',
                              borderRadius: '50%',
                              background: '#4ade80',
                            }}
                          />
                          In Watchlist
                          <svg
                            width="15"
                            height="15"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2.4"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            aria-hidden="true"
                            style={{ opacity: 0.72, marginLeft: '2px' }}
                          >
                            <line x1="18" y1="6" x2="6" y2="18" />
                            <line x1="6" y1="6" x2="18" y2="18" />
                          </svg>
                        </button>
                      </div>
                    ) : (
                      <button
                        data-box="watchlist"
                        type="button"
                        className="m-interactive"
                        onClick={handleUpgradeToggle}
                        style={{
                          ...PILL,
                          background: '#ffffff',
                          color: '#000000',
                          cursor: 'pointer',
                        }}
                      >
                        <svg
                          width="16"
                          height="16"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2.5"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        >
                          <line x1="12" y1="5" x2="12" y2="19" />
                          <line x1="5" y1="12" x2="19" y2="12" />
                        </svg>
                        Add to Watchlist
                      </button>
                    )}
                  </div>

                  {/* Action Bar */}
                  <div
                    data-action-row=""
                    onClick={(e) => e.stopPropagation()}
                    style={{
                      display: 'grid',
                      gridTemplateColumns: `repeat(${Math.max(1, actionCount)}, minmax(0, 1fr))`,
                      columnGap: denseActions ? '2px' : '8px',
                      padding: denseActions ? '20px 10px' : '20px 16px',
                      maxWidth: `${Math.max(1, actionCount) * 76 + 32}px`,
                      margin: '0 auto',
                      boxSizing: 'border-box',
                      overflow: 'hidden',
                    }}
                  >
                    {trailerKey && (
                      <ActionButton
                        circle={actionCircle}
                        fontSize={actionFont}
                        icon={
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <rect x="2" y="2" width="20" height="20" rx="2.18" ry="2.18" />
                            <line x1="7" y1="2" x2="7" y2="22" />
                            <line x1="17" y1="2" x2="17" y2="22" />
                            <line x1="2" y1="12" x2="22" y2="12" />
                            <line x1="2" y1="7" x2="7" y2="7" />
                            <line x1="2" y1="17" x2="7" y2="17" />
                            <line x1="17" y1="17" x2="22" y2="17" />
                            <line x1="17" y1="7" x2="22" y2="7" />
                          </svg>
                        }
                        label="Trailer"
                        onClick={() => setShowTrailer(true)}
                      />
                    )}

                    {isOwned && (
                      <ActionButton
                        circle={actionCircle}
                        fontSize={actionFont}
                        icon={
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <line x1="12" y1="19" x2="12" y2="5" />
                            <polyline points="5 12 12 5 19 12" />
                          </svg>
                        }
                        label="Upgrade"
                        onClick={handleUpgradeToggle}
                      />
                    )}

                    {isOwned && inWatchlist && (
                      <ActionButton
                        circle={actionCircle}
                        fontSize={actionFont}
                        highlight="green"
                        testId="movie-remove-watchlist-action"
                        icon={
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
                            <line x1="9" y1="10" x2="15" y2="10" />
                          </svg>
                        }
                        label="Watchlist"
                        sublabel="Remove"
                        onClick={() => {
                          setRemoveWatchlistError(null);
                          setShowRemoveConfirm(true);
                        }}
                      />
                    )}

                    {isOwner && (
                      <ActionButton
                        circle={actionCircle}
                        fontSize={actionFont}
                        icon={
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4" />
                            <polyline points="7 10 12 15 17 10" />
                            <line x1="12" y1="15" x2="12" y2="3" />
                          </svg>
                        }
                        label="Sources"
                        onClick={handleSourcesToggle}
                      />
                    )}

                    {similarTmdbId && (
                      <ActionButton
                        circle={actionCircle}
                        fontSize={actionFont}
                        icon={
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <polygon points="12 2 2 7 12 12 22 7 12 2" />
                            <polyline points="2 17 12 22 22 17" />
                            <polyline points="2 12 12 17 22 12" />
                          </svg>
                        }
                        label="Similar"
                        onClick={() => setShowSimilar(true)}
                      />
                    )}
                  </div>

                  {/* Synopsis & Credits */}
                  {(detail.summary || directorNames.length > 0) && (
                    <div style={OVERVIEW_WRAP}>
                      {detail.summary && (
                        <>
                          <p
                            data-box="overview"
                            className={!plotExpanded ? 'line-clamp-3' : undefined}
                            onClick={() => setPlotExpanded((v) => !v)}
                            style={{
                              ...OVERVIEW_TEXT,
                              color: 'rgba(255, 255, 255, 0.9)',
                              cursor: 'pointer',
                              ...(!plotExpanded ? OVERVIEW_CLAMP : {}),
                            }}
                          >
                            {detail.summary}
                          </p>
                          {!plotExpanded && detail.summary.length > 150 && (
                            <button
                              type="button"
                              onClick={() => setPlotExpanded(true)}
                              style={{
                                background: 'none',
                                border: 'none',
                                color: '#2196F3',
                                fontSize: '14px',
                                fontWeight: 600,
                                cursor: 'pointer',
                                padding: '8px 0',
                                marginTop: '4px',
                              }}
                            >
                              More
                            </button>
                          )}
                          {plotExpanded && (
                            <button
                              type="button"
                              onClick={() => setPlotExpanded(false)}
                              style={{
                                background: 'none',
                                border: 'none',
                                color: '#2196F3',
                                fontSize: '14px',
                                fontWeight: 600,
                                cursor: 'pointer',
                                padding: '8px 0',
                                marginTop: '4px',
                              }}
                            >
                              Less
                            </button>
                          )}
                        </>
                      )}
                      {directorNames.length > 0 && (
                        <p
                          data-directed-by=""
                          style={{
                            margin: detail.summary ? '10px 0 0' : 0,
                            fontSize: '14px',
                            color: 'rgba(255, 255, 255, 0.65)',
                            lineHeight: 1.4,
                          }}
                        >
                          Directed by{' '}
                          <span style={{ color: 'rgba(255, 255, 255, 0.92)', fontWeight: 500 }}>
                            {directorNames.join(', ')}
                          </span>
                        </p>
                      )}
                    </div>
                  )}

                  {/* Top Reviews */}
                  <TopReviewsRow reviews={topReviews} onOpen={setOpenReview} />

                  {/* Cast & Crew */}
                  <PhoneCastRow
                    cast={allCastForDisplay}
                    ready={phase3Ready}
                    titleShadow="0 1px 4px rgba(0,0,0,0.5)"
                    onPersonSearch={onPersonSearch}
                  />

                  {/* Available In Plex Libraries */}
                  {isOwned && detail.libraries && detail.libraries.length > 0 && (
                    <div style={{ marginBottom: '20px', textAlign: 'left', padding: '0 16px' }}>
                      <h2
                        style={{
                          fontSize: '18px',
                          fontWeight: 600,
                          color: '#fff',
                          textShadow: '0 1px 4px rgba(0,0,0,0.5)',
                          margin: '0 0 10px',
                        }}
                      >
                        Available In
                      </h2>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                        {detail.libraries.map((lib) => (
                          <div
                            key={lib}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: '12px',
                              padding: '12px 16px',
                              borderRadius: '12px',
                              background: 'rgba(255, 255, 255, 0.06)',
                              border: '1px solid rgba(255, 255, 255, 0.08)',
                            }}
                          >
                            <div
                              style={{
                                width: '36px',
                                height: '36px',
                                borderRadius: '10px',
                                background: 'rgba(255, 255, 255, 0.08)',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                flexShrink: 0,
                              }}
                            >
                              <svg
                                width="18"
                                height="18"
                                viewBox="0 0 24 24"
                                fill="none"
                                stroke="rgba(255, 255, 255, 0.5)"
                                strokeWidth="2"
                                strokeLinecap="round"
                                strokeLinejoin="round"
                              >
                                <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
                              </svg>
                            </div>
                            <span style={{ fontSize: '15px', fontWeight: 500, color: 'rgba(255, 255, 255, 0.9)' }}>
                              {lib}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Bottom clearance */}
                  <div style={{ height: 'calc(var(--luma-end-pad) + 40px)' }} />
                </div>
              )}
            </DetailStackReveal>
          </div>
        );
      }}
    </DetailSheet>
  );
}
