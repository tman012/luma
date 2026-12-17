import { useSheetDrag } from '@/hooks/useSheetDrag';
import { META_ROW, OVERVIEW_CLAMP, OVERVIEW_TEXT, OVERVIEW_WRAP, PILL, ratingsExpectedAtTap } from '../sheetRows';
import { MODAL_MOTION } from '@/theme/motion';
import {
  ClearLogoSlot,
  DetailSheet,
  DetailStackReveal,
  HERO_CONTENT_TOP,
} from '@/components/layout/DetailSheet';
import { PhoneCastRow } from '@/components/media/PhoneCastRow';
import { REVEALED_EVENT, tapShell } from '@/services/modalPrefetch';
import { endSheetPriority, sheetOpens } from '@/loading/sheetPriority';
import { useState, useEffect, useRef, useCallback } from 'react';
import { createPortal } from 'react-dom';
import type { CastMember } from '@/utils/modalParsers';
import type {
  TvSeason,
  TvEpisode,
  OwnershipMap,
} from '@/services/tvApi';
import { computeSeasonOwnership, episodeDot, seasonDot } from './episodeOwnership';
import { isSeasonMonitored } from './tvSourcesUtils';
import { useSwipeToDismiss } from '@/hooks/useSwipeToDismiss';
import { AddShowModal } from './AddShowModal';
import { addToTv } from '@/components/library/tvCalendarApi';
import { TvSourcesPanel } from './TvSourcesPanel';
import { EpisodeHeader } from './EpisodeHeader';
import { MobilePlaybackSheet } from '../MovieDetailModal/MobilePlaybackSheet';
import { useModalHost } from '@/contexts/ModalHostContext';
import type { PlexSeason } from '@/services/playbackApi';
import { posterUrl, finalBackdropUrl } from '@/utils/image';
import { RATINGS_SLOT_SM } from '@/components/media/RatingsBar';
import { useImdbRatingsState, ratingsDone } from '@/hooks/useImdbRatings';
import { useCompletedRatings } from '@/hooks/useCompletedRatings';
import { useRatingsSettle } from '@/hooks/useRatingsSettle';
import { RatingsSettle } from '@/components/media/RatingsSettle';
import type { TvModalViewProps } from './types';
import { useAuth } from '@/contexts/AuthContext';
import { seasonTitle, seasonEyebrow, seasonShortLabel, sourcesTargetName } from './seasonLabels';
import { SourcesBadge } from './SourcesBadge';
import { apiUrl, withBase } from '@/urlHelpers';

function resolveEpisodeThumbnail(ep: TvEpisode): string | null {
  if (ep.still_path) {
    // Prefer bare TMDb path via posterUrl (CDN). Always encode when proxying.
    const direct = posterUrl(ep.still_path, 'w500');
    if (direct) return direct;
    return apiUrl(`/api/img/tmdb?path=${encodeURIComponent(ep.still_path)}&size=w500`);
  }
  return null;
}

/** 'Not in Library': one muted line centred over the round buttons (the placeholder draws it too when the tap knew). */
function NotInLibrary() {
  return (
    <p data-not-in-library="" style={{ textAlign: 'center', fontSize: '13px', fontWeight: 600, color: 'rgba(255,255,255,0.6)',
      margin: '16px 16px -8px' }}>
      Not in Library
    </p>
  );
}

// ---------------------------------------------------------------------------
// ActionButton — circular icon button with label underneath
// ---------------------------------------------------------------------------

function ActionButton({
  icon,
  label,
  onClick,
  disabled = false,
  testId,
}: {
  icon: React.ReactNode;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  testId?: string;
}) {
  return (
    <div
      data-testid={testId}
      className={disabled ? undefined : 'm-interactive'}
      aria-disabled={disabled || undefined}
      onClick={() => { if (disabled) return; onClick(); }}
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: '6px',
        cursor: disabled ? 'default' : 'pointer',
        opacity: disabled ? 0.5 : 1,
        WebkitTapHighlightColor: 'transparent',
        touchAction: 'manipulation',
        WebkitTouchCallout: 'none',
        userSelect: 'none',
      }}
    >
      <div
        style={{
          width: '44px',
          height: '44px',
          borderRadius: '50%',
          background: 'rgba(255, 255, 255, 0.18)',
          border: '1px solid rgba(255, 255, 255, 0.15)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: '#fff',
        }}
      >
        {icon}
      </div>
      <span
        style={{
          fontSize: '12px',
          color: 'rgba(255, 255, 255, 0.9)',
          fontWeight: 500,
        }}
      >
        {label}
      </span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

export function CompactLayout(props: TvModalViewProps) {
  const { user } = useAuth();
  const isOwner = !!user?.is_admin;
  const tapFallback = useRef(tapShell()).current;
  const seedOwned = tapFallback?.owned ?? null;
  const {
    show,
    seasons,
    ownership,
    showOwned,
    tvStatus,
    loading,
    error,
    sheetColors: detailColors = null,
    selectedSeason,
    setSelectedSeason,
    phase,
    onClose,
    onExitComplete,
    onRetry,
    showAddShow,
    setShowAddShow,
    onPersonSearch,
    grabToast,
    watchlistToast,
    onShowAdded,
    onSourcesGrabbed,
    tvdbId,
    resolvedTmdbId,
    showSources,
    setShowSources,
    showPlayback,
    setShowPlayback,
    episodeContext,
    episodeData,
    episodeLoading,
    showFullShow,
    setShowFullShow,
    onEpisodeClick,
    playbackRatingKey,
    playbackTitle,
    onPlayEpisode,
    plexSeasons,
    shuffleTarget,
    setShuffleTarget,
    seed,
  } = props;

  const detailsIn = !loading && !error && !!show;
  const showOwnedNow = (loading || !show) ? (showOwned || seedOwned === true) : (showOwned || !!show.isOwned);

  const tvRatings = useCompletedRatings('tv', show?.title, show?.year, show?.ratingKey, show?.ratings, show?.ratingsPartial);
  const ratingsState = useImdbRatingsState(show?.title, tvRatings.ratings, tvRatings.ratings !== undefined && !tvRatings.settled);
  const ratingsLoading = ratingsState.loading;
  const ratingsSettle = useRatingsSettle(ratingsState.ratings, !!show && ratingsDone(ratingsState, show?.title), props.openKey, !!show);
  const hasRatings = !!ratingsSettle.ratings;

  const isEpisodeIntent = !showFullShow && !!episodeContext;
  const inEpisodeMode = isEpisodeIntent && !!episodeData && !episodeLoading;

  const ratingsExpected = useRef(ratingsExpectedAtTap(false)).current;
  const [reserveRatings, setReserveRatings] = useState(ratingsExpected);
  useEffect(() => { setReserveRatings(ratingsExpected); }, [show?.title, ratingsExpected]);
  useEffect(() => {
    if (detailsIn && (ratingsLoading || hasRatings)) setReserveRatings(true);
  }, [detailsIn, ratingsLoading, hasRatings]);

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

  const [plotExpanded, setPlotExpanded] = useState(false);
  const [addErrorToast, setAddErrorToast] = useState<{ msg: string; ok: boolean } | null>(null);
  const [seasonDetailMode, setSeasonDetailMode] = useState<number | null>(null);
  const [showSeasonsSheet, setShowSeasonsSheet] = useState(false);
  const [showEpisodesSheet, setShowEpisodesSheet] = useState(false);
  const modalHost = useModalHost();
  const { registerBackHandler } = modalHost;
  const scrollRef = useRef<HTMLDivElement>(null);

  // System/gesture back while a nested sheet is open -> close that sheet only
  // (keep the TV/series modal). Same stack discipline as Movie Sources/Collection.
  useEffect(() => {
    if (showSeasonsSheet) {
      registerBackHandler(() => {
        setShowSeasonsSheet(false);
        return true;
      });
      return () => registerBackHandler(null);
    }
    if (showEpisodesSheet) {
      registerBackHandler(() => {
        setShowEpisodesSheet(false);
        if (!showFullShow && episodeContext) {
          setSeasonDetailMode(null);
        }
        return true;
      });
      return () => registerBackHandler(null);
    }
    if (!showSources) {
      registerBackHandler(null);
      return;
    }
    registerBackHandler(() => {
      setShowSources(null);
      return true;
    });
    return () => registerBackHandler(null);
  }, [
    showSeasonsSheet,
    showEpisodesSheet,
    showSources,
    setShowSources,
    showFullShow,
    episodeContext,
    registerBackHandler,
  ]);

  // Swipe-to-dismiss: drag down from top to close modal
  const { handlers: swipeHandlers } = useSwipeToDismiss({
    scrollRef,
    onDismiss: onClose,
    enabled: phase === 'visible' && props.active !== false && !showSources && !showPlayback && !showAddShow && !showSeasonsSheet && !showEpisodesSheet,
  });

  // Show-level add confirmation. The parent flips `watchlistToast` true only on
  // a successful add, so mirror it into a persistent session flag to flip
  // the primary action to an "In watchlist" state immediately (optimistic, and
  // it survives the 2s toast timeout until `tvStatus.exists` catches up).
  const [showAddedThisSession, setShowAddedThisSession] = useState(false);
  useEffect(() => {
    if (watchlistToast) setShowAddedThisSession(true);
  }, [watchlistToast]);

  // Seasons the user just added (shows "monitored" before the refreshed status lands).
  const [addedSeasons, setAddedSeasons] = useState<Set<number>>(new Set());
  const [addingSeason, setAddingSeason] = useState(false);

  // Monitor one season and search it now. With several TV libraries the dialog asks where a new show goes.
  const handleAddSeasonToWatchlist = useCallback((season: number) => {
    if (!resolvedTmdbId || addingSeason) return;
    setAddingSeason(true);
    void addToTv(resolvedTmdbId, [season]).then((r) => {
      if (r.ok) {
        setAddedSeasons(prev => { const next = new Set(prev); next.add(season); return next; });
        onShowAdded?.();
      } else if (r.chooseLibrary) {
        setShowAddShow(true);
      } else {
        setAddErrorToast({ msg: r.error, ok: false });
        setTimeout(() => setAddErrorToast(null), 2500);
      }
    }).finally(() => setAddingSeason(false));
  }, [resolvedTmdbId, addingSeason, onShowAdded, setShowAddShow]);

  // -----------------------------------------------------------------------
  // Derived values
  // -----------------------------------------------------------------------
  const creatorsForDisplay = show?.creators ?? [];
  const seasonOwnership = computeSeasonOwnership(seasons, ownership);

  // Episode modal: episode cast/guest stars. Series modal: creators + series cast.
  const episodeCast = (inEpisodeMode && episodeData?.cast && episodeData.cast.length > 0)
    ? episodeData.cast
    : null;
  const rawCast = episodeCast ?? (show?.cast.slice(0, 20) ?? []);
  const allCastForDisplay: CastMember[] = episodeCast
    ? rawCast
    : [
        ...creatorsForDisplay.map((c) => ({
          name: c.name,
          character: 'Creator',
          role: 'Creator',
          thumb: c.thumb ?? undefined,
          profilePath: c.profilePath ?? undefined,
          tmdbPersonId: c.tmdbPersonId,
        })),
        ...rawCast,
      ];

  const creatorNames = creatorsForDisplay.map((c) => c.name).filter(Boolean);
  const seasonsNum = show?.numberOfSeasons || (seasons.length > 0 ? seasons.length : seed?.seasonsCount || 0);
  const seasonsCountDisplay = seasonsNum
    ? `${seasonsNum} Season${seasonsNum !== 1 ? 's' : ''}`
    : '';

  // Season detail mode derived values
  const activeSeasonData = seasonDetailMode != null
    ? seasons.find(s => s.season_number === seasonDetailMode) ?? null
    : null;
  const activeSeasonPlexData = activeSeasonData
    ? (plexSeasons ?? []).find(ps => ps.index === seasonDetailMode)
    : null;
  const seasonDetailIsOwned = !!activeSeasonPlexData?.ratingKey;

  // Phase 1 / 2 / 4 derived values (seeded immediately at t = 0ms, enriched by show)
  const resolvedPalette = detailColors ?? seed?.paletteColors ?? null;
  const heroArtworkUrl =
    finalBackdropUrl(show?.backdropTextlessUrl ?? show?.backdropUrl) ||
    seed?.heroArtworkUrl ||
    null;
  const clearLogoUrl = (show?.clearLogoUrl ? withBase(show.clearLogoUrl) : null) || seed?.clearLogoUrl || null;
  const logoSettled = !!show?.logoSettled || (!loading && !!error) || seed?.hasLogo === false;
  const displayTitle = show?.title || seed?.title || tapFallback?.title || '';

  const yearValue = show?.year ?? seed?.year ?? tapFallback?.year ?? null;
  const networkValue = show?.network ?? seed?.network ?? null;
  const contentRatingValue = activeSeasonData ? null : (show?.contentRating ?? seed?.contentRating ?? null);

  // Build meta info items (joined with • separators, contentRating as bordered pill)
  const metaItems: string[] = [];
  if (activeSeasonData) {
    if (activeSeasonData.air_date) metaItems.push(String(new Date(activeSeasonData.air_date + 'T00:00:00').getFullYear()));
    metaItems.push(`${activeSeasonData.episode_count} Episode${activeSeasonData.episode_count !== 1 ? 's' : ''}`);
    if (networkValue) metaItems.push(networkValue);
  } else {
    if (yearValue) metaItems.push(String(yearValue));
    if (seasonsCountDisplay) metaItems.push(seasonsCountDisplay);
    if (networkValue) metaItems.push(networkValue);
  }

  const revealedNotifiedRef = useRef(false);
  useEffect(() => {
    revealedNotifiedRef.current = false;
  }, [props.openKey]);

  if (phase === 'gone') return null;

  const overlays = (
    <>
      {showPlayback && playbackRatingKey && !shuffleTarget && (
        <MobilePlaybackSheet
          ratingKey={playbackRatingKey}
          title={playbackTitle ?? show?.title ?? ''}
          onClose={() => setShowPlayback(false)}
        />
      )}

      {shuffleTarget && (
        <MobilePlaybackSheet
          ratingKey={shuffleTarget.ratingKey}
          title={show?.title ?? ''}
          shuffle
          shuffleLabel={shuffleTarget.label}
          onClose={() => setShuffleTarget?.(null)}
        />
      )}

      {showAddShow && resolvedTmdbId && show && (
        <AddShowModal
          tmdbId={resolvedTmdbId}
          seasons={seasons}
          onClose={() => setShowAddShow(false)}
          onAdded={() => { setShowAddShow(false); onShowAdded?.(); }}
        />
      )}

      {showSources && (tvdbId || show?.title) && (
        <TvSourcesPanel
          target={showSources}
          targetName={sourcesTargetName(showSources, seasons, episodeData)}
          tmdbId={resolvedTmdbId}
          title={show?.title}
          year={show?.year ?? null}
          seedQuery={props.searchQuery}
          onClose={() => setShowSources(null)}
          onGrabbed={() => onSourcesGrabbed?.()}
        />
      )}

      {showSeasonsSheet && (
        <SeasonsShelf
          seasons={seasons}
          seasonOwnership={seasonOwnership}
          plexSeasons={plexSeasons ?? []}
          showPosterUrl={show?.posterUrl}
          onSelectSeason={(num) => {
            setShowSeasonsSheet(false);
            setShowFullShow(true);
            setSeasonDetailMode(num);
            setSelectedSeason(num);
          }}
          onSeasonSources={isOwner ? (num) => setShowSources({ type: 'season', season: num }) : undefined}
          onClose={() => setShowSeasonsSheet(false)}
        />
      )}

      {showEpisodesSheet && seasonDetailMode != null && (
        <EpisodesBrowsingSheet
          season={seasons.find(s => s.season_number === seasonDetailMode)!}
          seasonNumber={seasonDetailMode}
          ownership={ownership}
          onEpisodeClick={(s, e) => {
            setShowEpisodesSheet(false);
            if (!showFullShow && episodeContext) {
              setSeasonDetailMode(null);
            }
            onEpisodeClick?.(s, e);
          }}
          onEpisodeSources={isOwner ? (s, e) => setShowSources({ type: 'episode', season: s, episode: e }) : undefined}
          onClose={() => {
            setShowEpisodesSheet(false);
            if (!showFullShow && episodeContext) {
              setSeasonDetailMode(null);
            }
          }}
        />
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

      {watchlistToast && (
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
          Added to watchlist
        </div>
      )}

      {addErrorToast && createPortal(
        <div className="luma-fullscreen luma-bleed"
          style={{
            position: 'fixed',
            inset: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 10010,
            pointerEvents: 'none',
          }}
        >
          <div
            style={{
              background: '#1e1e1e',
              color: '#fff',
              padding: '20px 32px',
              borderRadius: '14px',
              fontSize: '16px',
              fontWeight: 600,
              boxShadow: '0 8px 32px rgba(0,0,0,0.6)',
              animation: 'searchPopupFadeIn var(--m-dur-crossfade) var(--m-ease-standard)',
            }}
          >
            {addErrorToast.msg}
          </div>
        </div>,
        document.body,
      )}

      <style>{`
        @keyframes mobileTvModalSpin { to { transform: rotate(360deg); } }
        @keyframes searchPopupFadeIn { from { opacity: 0; transform: scale(0.95); } to { opacity: 1; transform: scale(1); } }
      `}</style>
    </>
  );

  return (
    <DetailSheet
      name="TvDetailModal"
      open={phase !== 'exiting'}
      active={props.active}
      phase={phase}
      composed={detailsIn}
      paletteColors={resolvedPalette}
      heroArtworkUrl={heroArtworkUrl}
      onClose={onClose}
      onExitComplete={onExitComplete}
      scrollRef={scrollRef}
      swipeHandlers={swipeHandlers}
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
              maxWidth="700px"
            />

            {/* Season detail: season name */}
            {activeSeasonData && !isEpisodeIntent && (
              <div style={{ textAlign: 'center', marginTop: '4px', marginBottom: '2px' }}>
                {seasonEyebrow(activeSeasonData.name, seasonDetailMode!) && (
                  <p data-season-eyebrow style={{ fontSize: '12px', fontWeight: 600, color: 'rgba(255,255,255,0.55)', margin: '0 0 3px', textShadow: '0 1px 4px rgba(0,0,0,0.5)' }}>
                    {seasonEyebrow(activeSeasonData.name, seasonDetailMode!)}
                  </p>
                )}
                <p style={{ fontSize: '17px', fontWeight: 600, color: 'rgba(255,255,255,0.9)', margin: 0, textShadow: '0 1px 4px rgba(0,0,0,0.5)' }}>
                  {seasonTitle(activeSeasonData.name, seasonDetailMode!)}
                </p>
              </div>
            )}

            {/* Phase 1: Instant Pre-Hydrated Basic Metadata Row (hidden in episode mode; fixed minHeight for 0 CLS) */}
            {!isEpisodeIntent && (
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
                {metaItems.map((item, i) => (
                  <span
                    key={i}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: '10px',
                    }}
                  >
                    {i > 0 && <span style={{ color: 'rgba(255, 255, 255, 0.45)' }}>•</span>}
                    <span>{item}</span>
                  </span>
                ))}
                {contentRatingValue && (
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '10px' }}>
                    {metaItems.length > 0 && <span style={{ color: 'rgba(255, 255, 255, 0.45)' }}>•</span>}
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
                      {contentRatingValue}
                    </span>
                  </span>
                )}
              </div>
            )}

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
              {show && (
                <div>
                  {/* === EPISODE MODE while fetching: reserved space, no spinner === */}
                  {isEpisodeIntent && !inEpisodeMode && (
                    <div data-episode-pending="" style={{ padding: '40px 0', minHeight: '28px' }} />
                  )}

                  {/* === EPISODE MODE HEADER === */}
                  {inEpisodeMode && episodeData && (
                    <EpisodeHeader
                      episodeData={episodeData}
                      onPlay={episodeData.isOwned && episodeContext?.episodeRatingKey
                        ? () => onPlayEpisode?.(
                            episodeContext!.episodeRatingKey!,
                            `${show?.title ?? ''} - S${episodeData.seasonNumber}E${episodeData.episodeNumber} - ${episodeData.title}`,
                          )
                        : undefined}
                      onViewShow={() => {
                        setSeasonDetailMode(null);
                        setSelectedSeason(-1);
                        setPlotExpanded(false);
                        setShowFullShow(true);
                      }}
                      onOpenSeasons={() => setShowSeasonsSheet(true)}
                      onOpenEpisodes={() => {
                        const sn = episodeData?.seasonNumber ?? episodeContext?.seasonNumber;
                        if (sn == null) return;
                        setSeasonDetailMode(sn);
                        setSelectedSeason(sn);
                        setShowEpisodesSheet(true);
                      }}
                      onOpenSources={isOwner
                        ? () => setShowSources({
                            type: 'episode',
                            season: episodeData.seasonNumber,
                            episode: episodeData.episodeNumber,
                          })
                        : undefined}
                    />
                  )}

                  {/* === SHOW MODE — ratings, primary CTA, actions === */}
                  {!isEpisodeIntent && (
                    <>
                      <RatingsSettle settle={ratingsSettle} reserve={reserveRatings || (detailsIn && (ratingsLoading || hasRatings)) ? RATINGS_SLOT_SM : 0} />

                      {activeSeasonData && <div style={{ marginTop: '10px' }} />}

                      <div>
                    {/* Ownership the seed couldn't know: only an owned title has the Watch pill, so its box stays
                        reserved (empty) for the sheet's life unless Watch lands in it; the rows below never move. */}
                    {seedOwned === null && !activeSeasonData && !showOwnedNow && (
                      <div data-box="watchlist" aria-hidden="true" style={{ ...PILL, visibility: 'hidden' }}>
                        <svg width="16" height="16" aria-hidden="true" /><span>{'\u00a0'}</span>
                      </div>
                    )}
                    {(activeSeasonData ? seasonDetailIsOwned : showOwnedNow) ? (
                      /* Watch button — full-width white pill */
                      <button data-box="watchlist"
                        type="button"
                        className="m-interactive"
                        data-owned-watch=""
                        onClick={() => {
                          if (activeSeasonData && activeSeasonPlexData?.ratingKey) {
                            onPlayEpisode?.(activeSeasonPlexData.ratingKey, `${show?.title ?? 'TV show'} – ${activeSeasonData.name || `Season ${seasonDetailMode}`}`);
                          } else if (show?.ratingKey) {
                            onPlayEpisode?.(show.ratingKey, show?.title ?? 'TV show');
                          }
                        }}
                        style={{
                          ...PILL,
                          background: '#ffffff',
                          color: '#000000',
                          border: 'none',
                          cursor: 'pointer',
                        }}
                      >
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                          <polygon points="6,3 20,12 6,21" />
                        </svg>
                        Watch
                      </button>
                    ) : (activeSeasonData && (addedSeasons.has(seasonDetailMode!) || isSeasonMonitored(tvStatus, seasonDetailMode!))) ? (
                      /* Season already monitored — show status, not an action */
                      <div data-box="watchlist"
                        style={{
                          ...PILL,
                          // the 1px border sits inside the pill's box (padding - 1px), same 52px as every pill
                          padding: '13px 19px',
                          background: 'rgba(74,222,128,0.12)',
                          color: '#4ade80',
                          border: '1px solid rgba(74,222,128,0.35)',
                        }}
                      >
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                        Monitoring Season
                      </div>
                    ) : (!activeSeasonData && (tvStatus?.exists || showAddedThisSession)) ? (
                      /* Show already in Luma's TV — status, not an action */
                      <div data-box="watchlist"
                        style={{
                          ...PILL,
                          // the 1px border sits inside the pill's box (padding - 1px), same 52px as every pill
                          padding: '13px 19px',
                          background: 'rgba(74,222,128,0.12)',
                          color: '#4ade80',
                          border: '1px solid rgba(74,222,128,0.35)',
                        }}
                      >
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                        In watchlist
                      </div>
                    ) : null}
                    </div>{/* end action stagger wrapper */}

                    {/* Not in Library (Dec 16, the owner): centred above the buttons when Plex lacks the show, or the season. */}
                    {!(activeSeasonData ? seasonDetailIsOwned : showOwnedNow) && <div data-reveal-group="actions"><NotInLibrary /></div>}

                    {/* Action buttons row — circular icons */}
                    <div data-reveal-group="actions"
                      style={{
                        display: 'flex',
                        justifyContent: 'center',
                        gap: '18px',
                        padding: '20px 16px',
                      }}
                    >

                      {/* Sources (owner) */}
                      {isOwner && (
                        <ActionButton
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
                        onClick={() => {
                          const season = activeSeasonData
                            ? seasonDetailMode!
                            : selectedSeason >= 0 ? selectedSeason : (seasons[0]?.season_number ?? 1);
                          setShowSources({ type: 'season', season });
                        }}
                      />
                      )}

                      {/* + Watchlist (owner) for a show or season not in Plex and not yet in Luma's TV (Dec 16, the owner:
                          "a normal sized button next to sources labeled + Watchlist"; an owned show has no watchlist).
                          The dialog asks seasons, monitoring and quality profile; a season is added straight away.
                          It needs the show's TMDb id: dimmed and inert until that lands. */}
                      {isOwner && !(activeSeasonData ? seasonDetailIsOwned : showOwnedNow) && !(activeSeasonData
                        ? addedSeasons.has(seasonDetailMode!) || isSeasonMonitored(tvStatus, seasonDetailMode!)
                        : tvStatus?.exists || showAddedThisSession) && (
                        <ActionButton
                          testId="tv-add-watchlist"
                          disabled={!resolvedTmdbId || addingSeason}
                          icon={
                            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                              <line x1="12" y1="5" x2="12" y2="19" />
                              <line x1="5" y1="12" x2="19" y2="12" />
                            </svg>
                          }
                          label="Watchlist"
                          onClick={() => {
                            if (activeSeasonData) handleAddSeasonToWatchlist(seasonDetailMode!);
                            else setShowAddShow(true);
                          }}
                        />
                      )}

                      {/* Seasons / Episodes toggle — show as soon as we know
                          the show has seasons (numberOfSeasons from show detail
                          or light seasons summary). Do not wait on full episode
                          ownership / library grid. */}
                      {/* v217: Episodes / Seasons, as the original app (1b4ea74). */}
                      {(seasons.length > 0 || (show?.numberOfSeasons ?? 0) > 0) && (
                        <>{activeSeasonData ? (
                          <ActionButton
                            icon={
                              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                <rect x="2" y="3" width="20" height="4" rx="1" />
                                <rect x="2" y="10" width="20" height="4" rx="1" />
                                <rect x="2" y="17" width="20" height="4" rx="1" />
                              </svg>
                            }
                            label="Episodes"
                            onClick={() => setShowEpisodesSheet(true)}
                          />
                        ) : (
                          <ActionButton
                            icon={
                              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                <rect x="2" y="3" width="20" height="4" rx="1" />
                                <rect x="2" y="10" width="20" height="4" rx="1" />
                                <rect x="2" y="17" width="20" height="4" rx="1" />
                              </svg>
                            }
                            label="Seasons"
                            onClick={() => setShowSeasonsSheet(true)}
                          />
                        )}</>
                      )}

                      {/* Shuffle — season-level in season detail mode, show-level otherwise */}
                      <span data-tv-shuffle="" style={{ display: 'contents' }}>
                      {setShuffleTarget && (
                        activeSeasonData
                          ? (seasonDetailIsOwned && activeSeasonPlexData?.ratingKey && (
                              <ActionButton
                                icon={
                                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                    <polyline points="16 3 21 3 21 8" />
                                    <line x1="4" y1="20" x2="21" y2="3" />
                                    <polyline points="21 16 21 21 16 21" />
                                    <line x1="15" y1="15" x2="21" y2="21" />
                                    <line x1="4" y1="4" x2="9" y2="9" />
                                  </svg>
                                }
                                label="Shuffle"
                                onClick={() => setShuffleTarget!({ ratingKey: activeSeasonPlexData.ratingKey, label: `Shuffling ${activeSeasonData.name || `Season ${seasonDetailMode}`}...` })}
                              />
                            ))
                          : (showOwnedNow && show?.ratingKey && (
                              <ActionButton
                                icon={
                                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                    <polyline points="16 3 21 3 21 8" />
                                    <line x1="4" y1="20" x2="21" y2="3" />
                                    <polyline points="21 16 21 21 16 21" />
                                    <line x1="15" y1="15" x2="21" y2="21" />
                                    <line x1="4" y1="4" x2="9" y2="9" />
                                  </svg>
                                }
                                label="Shuffle"
                                onClick={() => setShuffleTarget!({ ratingKey: show.ratingKey!, label: `Shuffling ${show.title}...` })}
                              />
                            ))
                      )}
                      </span>

                      {/* Series — jump from season detail back to show-level modal */}
                      {activeSeasonData && (
                        <ActionButton
                          icon={
                            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                              <rect x="2" y="3" width="20" height="14" rx="2" ry="2" />
                              <line x1="8" y1="21" x2="16" y2="21" />
                              <line x1="12" y1="17" x2="12" y2="21" />
                            </svg>
                          }
                          label="Series"
                          onClick={() => setSeasonDetailMode(null)}
                        />
                      )}
                    </div>
                  </>
                )}

                  {/* Plot summary + creators */}
                  {!isEpisodeIntent && (activeSeasonData?.overview || show.summary || creatorNames.length > 0) && (
                    <div style={OVERVIEW_WRAP}>
                      {(activeSeasonData?.overview || show.summary) && (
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
                            {activeSeasonData?.overview || show.summary}
                          </p>
                          {!plotExpanded && (activeSeasonData?.overview || show.summary || '').length > 150 && (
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
                      {creatorNames.length > 0 && (
                        <p
                          data-created-by=""
                          style={{
                            margin: (activeSeasonData?.overview || show.summary) ? '10px 0 0' : 0,
                            fontSize: '14px',
                            color: 'rgba(255, 255, 255, 0.65)',
                            lineHeight: 1.4,
                          }}
                        >
                          Created by{' '}
                          <span style={{ color: 'rgba(255, 255, 255, 0.92)', fontWeight: 500 }}>
                            {creatorNames.join(', ')}
                          </span>
                        </p>
                      )}
                    </div>
                  )}

                  {/* Cast & Crew */}
                  <PhoneCastRow cast={allCastForDisplay} ready={phase3Ready} onPersonSearch={onPersonSearch} />

                  {/* Bottom spacing */}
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

// ---------------------------------------------------------------------------
// SeasonRow — vertical season row matching episode list card style
// ---------------------------------------------------------------------------

function SeasonRow({
  onSelect,
  children,
}: {
  onSelect: () => void;
  children: React.ReactNode;
}) {
  const [pressed, setPressed] = useState(false);
  return (
    <div
      onClick={() => {
        setPressed(true);
        setTimeout(() => { setPressed(false); onSelect(); }, 160);
      }}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '16px',
        padding: '14px 16px',
        borderRadius: '16px',
        background: 'rgba(255,255,255,0.03)',
        border: '1px solid rgba(255,255,255,0.05)',
        cursor: 'pointer',
        transform: pressed ? 'scale(var(--m-press-scale))' : 'scale(1)',
        transition: 'transform var(--m-dur-press) var(--m-ease-standard)',
      }}
    >
      {children}
    </div>
  );
}

// ---------------------------------------------------------------------------
// SeasonsShelf — slide-up sheet with vertical season rows (same chrome as episodes)
// ---------------------------------------------------------------------------

function SeasonsShelf({
  seasons,
  seasonOwnership,
  plexSeasons,
  showPosterUrl,
  onSelectSeason,
  onSeasonSources,
  onClose,
}: {
  seasons: TvSeason[];
  seasonOwnership: Record<number, { owned: number; total: number }>;
  plexSeasons: PlexSeason[];
  showPosterUrl?: string | null;
  onSelectSeason: (seasonNumber: number) => void;
  onSeasonSources?: (seasonNumber: number) => void;
  onClose: () => void;
}) {
  const [entered, setEntered] = useState(false);
  const [dismissing, setDismissing] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let raf2 = 0;
    const raf1 = requestAnimationFrame(() => { raf2 = requestAnimationFrame(() => setEntered(true)); });
    return () => { cancelAnimationFrame(raf1); cancelAnimationFrame(raf2); };
  }, []);

  const handleDismiss = useCallback(() => {
    setDismissing(true);
    setTimeout(onClose, MODAL_MOTION.exitMs);
  }, [onClose]);

  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape' && !document.querySelector('[data-sources-title]')) { e.stopPropagation(); handleDismiss(); }
    }
    window.addEventListener('keydown', handleKey, true);
    return () => window.removeEventListener('keydown', handleKey, true);
  }, [handleDismiss]);

  const { dragOffset, dragHandlers } = useSheetDrag({ onDismiss: handleDismiss });

  const sheetTranslate = dismissing ? '100%' : entered ? `${dragOffset}px` : '100%';

  return createPortal(
    <div className="luma-fullscreen luma-bleed"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 10001,
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'flex-end',
        background: entered && !dismissing ? 'rgba(0,0,0,0.5)' : 'transparent',
        transition: 'background var(--m-dur-modal-enter) var(--m-ease-standard)',
      }}
      onClick={(e) => { if (e.target === e.currentTarget) handleDismiss(); }}
    >
      <div className="luma-bleed-panel"
        {...dragHandlers}
        style={{
          height: '78%',
          maxHeight: 'calc(100% - 140px)',
          display: 'flex',
          flexDirection: 'column',
          background: 'var(--color-luma-navy)',
          borderRadius: '20px 20px 0 0',
          overflow: 'hidden',
          transform: `translateY(${sheetTranslate})`,
          transition: dragOffset > 0 ? 'none' : dismissing ? 'transform var(--m-dur-modal-exit) var(--m-ease-modal-exit)' : 'transform var(--m-dur-modal-enter) var(--m-ease-modal-enter)',
          willChange: 'transform',
        }}
      >
        {/* Grab handle — same chrome as episodes sheet */}
        <div data-sheet-handle style={{ display: 'flex', justifyContent: 'center', padding: '12px 0 8px', cursor: 'grab', touchAction: 'none' }}>
          <div style={{ width: '40px', height: '5px', borderRadius: '3px', background: 'rgba(255,255,255,0.3)' }} />
        </div>

        {/* Header */}
        <div style={{
          flexShrink: 0,
          padding: '0 20px 12px',
          borderBottom: '1px solid rgba(255,255,255,0.08)',
        }}>
          <h3 style={{
            fontSize: '18px',
            fontWeight: 700,
            color: '#fff',
            margin: 0,
            textAlign: 'center',
          }}>
            Seasons
          </h3>
        </div>

        {/* Vertical season rows — same card rhythm as episode list */}
        <div
          ref={scrollRef}
          data-scroll-container
          className="luma-scroll-y"
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            WebkitOverflowScrolling: 'touch',
            overscrollBehavior: 'contain',
            touchAction: 'pan-y',
            padding: '12px 16px',
          }}
        >
          {seasons.length === 0 ? (
            <p style={{
              margin: '24px auto',
              textAlign: 'center',
              color: 'rgba(255,255,255,0.55)',
              fontSize: '14px',
            }}>
              Loading seasons…
            </p>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
              {seasons.map((season) => {
                const sOwn = seasonOwnership[season.season_number];

                const plexSeason = plexSeasons.find(ps => ps.index === season.season_number);
                const plexThumbUrl = plexSeason?.thumbPath
                  ? apiUrl(`/api/img/plex?url=${encodeURIComponent(plexSeason.thumbPath)}`)
                  : null;
                const tmdbPosterUrl = season.poster_path
                  ? posterUrl(season.poster_path, 'w342')
                  : null;
                const imgSrc = tmdbPosterUrl || plexThumbUrl || showPosterUrl || undefined;
                const airYear = season.air_date
                  ? season.air_date.slice(0, 4)
                  : null;

                return (
                  <SeasonRow
                    key={season.season_number}
                    onSelect={() => onSelectSeason(season.season_number)}
                  >
                    {/* Season poster thumb — same row height language as episode still */}
                    <div style={{
                      width: '100px',
                      height: '150px',
                      borderRadius: '12px',
                      overflow: 'hidden',
                      flexShrink: 0,
                      background: 'rgba(255,255,255,0.06)',
                      position: 'relative',
                    }}>
                      {imgSrc ? (
                        <img
                          src={imgSrc}
                          alt={season.name || `Season ${season.season_number}`}
                          loading="lazy"
                          style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                        />
                      ) : (
                        <div style={{
                          width: '100%', height: '100%',
                          display: 'flex', alignItems: 'center', justifyContent: 'center',
                          color: 'rgba(255,255,255,0.25)',
                          fontSize: '18px', fontWeight: 700,
                        }}>
                          {season.season_number}
                        </div>
                      )}
                      {/* Orb + have/total pill */}
                      <div data-season-count style={{
                        position: 'absolute', top: '6px', left: '6px',
                        display: 'flex', alignItems: 'center', gap: '5px',
                      }}>
                        <div style={{
                          width: '12px', height: '12px', borderRadius: '50%', flexShrink: 0,
                          background: seasonDot(sOwn), boxShadow: '0 1px 3px rgba(0,0,0,0.5)',
                        }} />
                        {sOwn && sOwn.total > 0 && (
                          <div style={OVERLAY_PILL}>{sOwn.owned}/{sOwn.total}</div>
                        )}
                      </div>
                      {/* Season number badge — same style as the episode "E1" badge */}
                      <div data-season-badge style={{ ...OVERLAY_PILL, position: 'absolute', bottom: '6px', left: '6px' }}>
                        {seasonShortLabel(season.season_number)}
                      </div>
                    </div>

                    <div style={{
                      flex: 1,
                      minWidth: 0,
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'center',
                      gap: '8px',
                      paddingRight: '4px',
                    }}>
                      <p style={{
                        fontSize: '20px',
                        fontWeight: 700,
                        letterSpacing: '-0.02em',
                        color: 'rgba(255,255,255,0.96)',
                        margin: 0,
                        lineHeight: 1.25,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}>
                        {seasonTitle(season.name, season.season_number)}
                      </p>
                      {airYear && (
                      <p style={{
                        margin: 0,
                        fontSize: '14px',
                        fontWeight: 500,
                        letterSpacing: '0.01em',
                        color: 'rgba(255,255,255,0.45)',
                        lineHeight: 1.35,
                      }}>
                        {airYear}
                      </p>
                      )}
                    </div>
                    {onSeasonSources && <SourcesBadge onOpen={() => onSeasonSources(season.season_number)} />}
                  </SeasonRow>
                );
              })}
            </div>
          )}

          <div style={{ height: 'calc(env(safe-area-inset-bottom, 0px) + 16px)' }} />
        </div>
      </div>
    </div>,
    document.body,
  );
}

function EpisodesBrowsingSheet({
  season,
  seasonNumber,
  ownership,
  onEpisodeClick,
  onEpisodeSources,
  onClose,
}: {
  season: TvSeason;
  seasonNumber: number;
  ownership: OwnershipMap | null;
  onEpisodeClick: (season: number, episode: number) => void;
  onEpisodeSources?: (season: number, episode: number) => void;
  onClose: () => void;
}) {
  const [entered, setEntered] = useState(false);
  const [dismissing, setDismissing] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let raf2 = 0;
    const raf1 = requestAnimationFrame(() => { raf2 = requestAnimationFrame(() => setEntered(true)); });
    return () => { cancelAnimationFrame(raf1); cancelAnimationFrame(raf2); };
  }, []);

  const handleDismiss = useCallback(() => {
    setDismissing(true);
    setTimeout(onClose, MODAL_MOTION.exitMs);
  }, [onClose]);

  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape' && !document.querySelector('[data-sources-title]')) { e.stopPropagation(); handleDismiss(); }
    }
    window.addEventListener('keydown', handleKey, true);
    return () => window.removeEventListener('keydown', handleKey, true);
  }, [handleDismiss]);

  const { dragOffset, dragHandlers } = useSheetDrag({ onDismiss: handleDismiss });

  const episodes = season?.episodes ?? [];
  const sheetTranslate = dismissing ? '100%' : entered ? `${dragOffset}px` : '100%';

  return createPortal(
    <div className="luma-fullscreen luma-bleed"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 10001,
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'flex-end',
        background: entered && !dismissing ? 'rgba(0,0,0,0.5)' : 'transparent',
        transition: 'background var(--m-dur-modal-enter) var(--m-ease-standard)',
      }}
      onClick={(e) => { if (e.target === e.currentTarget) handleDismiss(); }}
    >
      <div className="luma-bleed-panel"
        {...dragHandlers}
        style={{
          height: '78%',
          maxHeight: 'calc(100% - 140px)',
          display: 'flex',
          flexDirection: 'column',
          background: 'var(--color-luma-navy)',
          borderRadius: '20px 20px 0 0',
          overflow: 'hidden',
          transform: `translateY(${sheetTranslate})`,
          transition: dragOffset > 0 ? 'none' : dismissing ? 'transform var(--m-dur-modal-exit) var(--m-ease-modal-exit)' : 'transform var(--m-dur-modal-enter) var(--m-ease-modal-enter)',
          willChange: 'transform',
        }}
      >
        {/* Grab handle */}
        <div data-sheet-handle style={{ display: 'flex', justifyContent: 'center', padding: '12px 0 8px', cursor: 'grab', touchAction: 'none' }}>
          <div style={{ width: '40px', height: '5px', borderRadius: '3px', background: 'rgba(255,255,255,0.3)' }} />
        </div>

        {/* Header */}
        <div style={{
          flexShrink: 0,
          padding: '0 20px 12px',
          borderBottom: '1px solid rgba(255,255,255,0.08)',
        }}>
          <h3 style={{
            fontSize: '18px',
            fontWeight: 700,
            color: '#fff',
            margin: 0,
            textAlign: 'center',
          }}>
            {season?.name || `Season ${seasonNumber}`}
          </h3>
        </div>

        {/* Episode list */}
        <div
          ref={scrollRef}
          data-scroll-container
          className="luma-scroll-y"
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            WebkitOverflowScrolling: 'touch',
            overscrollBehavior: 'contain',
            touchAction: 'pan-y',
            padding: '12px 16px',
          }}
        >
          {episodes.length === 0 ? (
            <p style={{ textAlign: 'center', color: 'rgba(255,255,255,0.5)', fontSize: '14px', padding: '24px 0' }}>
              {(season?.episode_count ?? 0) > 0 ? 'Loading episodes…' : 'No episodes available'}
            </p>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
              {episodes.map((ep) => {
                const thumbUrl = resolveEpisodeThumbnail(ep);
                const airDate = ep.air_date
                  ? new Date(ep.air_date + 'T00:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
                  : null;
                const runtime = ep.runtime ? `${ep.runtime}m` : null;

                return (
                  <div
                    key={ep.episode_number}
                    onClick={() => onEpisodeClick(seasonNumber, ep.episode_number)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '14px',
                      padding: '12px 14px',
                      borderRadius: '14px',
                      background: 'rgba(255,255,255,0.03)',
                      border: '1px solid rgba(255,255,255,0.05)',
                      cursor: 'pointer',
                    }}
                  >
                    {/* Episode thumbnail */}
                    <div style={{
                      width: '170px',
                      height: '96px',
                      borderRadius: '10px',
                      overflow: 'hidden',
                      flexShrink: 0,
                      background: 'rgba(255,255,255,0.06)',
                      position: 'relative',
                    }}>
                      {thumbUrl ? (
                        <img
                          src={thumbUrl}
                          alt={ep.name}
                          loading="lazy"
                          style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                        />
                      ) : (
                        <div style={{
                          width: '100%', height: '100%',
                          display: 'flex', alignItems: 'center', justifyContent: 'center',
                          color: 'rgba(255,255,255,0.2)',
                          fontSize: '24px', fontWeight: 700,
                        }}>
                          {ep.episode_number}
                        </div>
                      )}
                      {/* Episode number badge */}
                      <div style={{
                        position: 'absolute',
                        bottom: '6px',
                        left: '6px',
                        padding: '3px 8px',
                        borderRadius: '5px',
                        background: 'rgba(0,0,0,0.7)',
                        fontSize: '12px',
                        fontWeight: 700,
                        color: '#fff',
                      }}>
                        E{ep.episode_number}
                      </div>
                      {/* Ownership indicator */}
                      <div style={{
                        position: 'absolute',
                        top: '6px',
                        left: '6px',
                        width: '10px',
                        height: '10px',
                        borderRadius: '50%',
                        background: episodeDot(ownership, seasonNumber, ep.episode_number),
                        boxShadow: '0 1px 3px rgba(0,0,0,0.5)',
                      }} />
                    </div>

                    {/* Episode info — 2-line title + typography hierarchy */}
                    <div style={{
                      flex: 1,
                      minWidth: 0,
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'center',
                      gap: '7px',
                      paddingRight: '2px',
                    }}>
                      <p style={{
                        fontSize: '15px',
                        fontWeight: 600,
                        letterSpacing: '-0.015em',
                        color: 'rgba(255,255,255,0.96)',
                        margin: 0,
                        lineHeight: 1.3,
                        display: '-webkit-box',
                        WebkitLineClamp: 2,
                        WebkitBoxOrient: 'vertical',
                        overflow: 'hidden',
                        wordBreak: 'break-word',
                      }}>
                        {ep.name}
                      </p>
                      <p style={{
                        margin: 0,
                        fontSize: '12px',
                        fontWeight: 500,
                        letterSpacing: '0.015em',
                        color: 'rgba(255,255,255,0.40)',
                        lineHeight: 1.35,
                      }}>
                        {airDate && <span style={{ whiteSpace: 'nowrap' }}>{airDate}</span>}
                        {airDate && runtime && <span>{' \u00b7 '}</span>}
                        {runtime && <span style={{ whiteSpace: 'nowrap' }}>{runtime}</span>}
                      </p>
                    </div>

                    {onEpisodeSources && <SourcesBadge onOpen={() => onEpisodeSources(seasonNumber, ep.episode_number)} />}
                  </div>
                );
              })}
            </div>
          )}

          {/* Safe area bottom */}
          <div style={{ height: 'calc(env(safe-area-inset-bottom, 0px) + 16px)' }} />
        </div>
      </div>
    </div>,
    document.body,
  );
}

/** Small dark label on artwork — matches the episode "E1" badge. */
const OVERLAY_PILL: React.CSSProperties = {
  padding: '3px 8px',
  borderRadius: '5px',
  background: 'rgba(0,0,0,0.7)',
  fontSize: '12px',
  fontWeight: 700,
  color: '#fff',
  lineHeight: 1.2,
  whiteSpace: 'nowrap',
};
