import { StagedProvider } from '@/components/motion/useStagedMount';
import { useSheetDrag } from '@/hooks/useSheetDrag';
import { META_ROW, OVERVIEW_CLAMP, OVERVIEW_TEXT, OVERVIEW_WRAP, PILL, ReservedRows, ratingsExpectedAtTap } from '../sheetRows';
import { APP_BG, MODAL_MOTION } from '@/theme/motion';
import { SheetFrame, SheetCard, SeedLayer, useSeededHero } from '@/components/layout/SheetFrame';
import { detailSheetReady } from '@/loading/sheetOpenGate';
import { PhoneCastRow } from '@/components/media/PhoneCastRow';
import { REVEALED_EVENT, tapShell } from '@/services/modalPrefetch';
import { useTitleReveal, logoInput } from '@/hooks/useTitleReveal';
import { useState, useEffect, useRef, useCallback } from 'react';
import { createPortal } from 'react-dom';
import {
  type CastMember,
} from '@/utils/modalParsers';
import type {
  TvSeason,
  TvEpisode,
  OwnershipMap,
} from '@/services/tvApi';
import { computeSeasonOwnership, episodeDot, seasonDot } from './episodeOwnership';
import { isSeasonMonitored } from './tvSourcesUtils';
import { PlexBlur } from '../PlexBlur';
import { useOneReveal, useEndPriorityOnError, useRevealFreeze, TV_TEXT } from '@/hooks/useOneReveal';
import { BackdropHero } from '../BackdropHero';
import { useBackdropEffects } from '@/hooks/useBackdropEffects';
import { useSwipeToDismiss } from '@/hooks/useSwipeToDismiss';
import { AddShowModal } from './AddShowModal';
import { addToTv } from '@/components/library/tvCalendarApi';
import { TvSourcesPanel } from './TvSourcesPanel';
import { EpisodeHeader } from './EpisodeHeader';
import { MobilePlaybackSheet } from '../MovieDetailModal/MobilePlaybackSheet';
import { useModalHost } from '@/contexts/ModalHostContext';
import type { PlexSeason } from '@/services/playbackApi';
import { posterUrl, finalBackdropUrl } from '@/utils/image';
import { useSheetHero } from '@/hooks/useSheetBackdrop';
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

/** The strip behind ✕ that fades in as the content scrolls (same top chrome as MovieDetailModal). */
const TOP_STRIP_H = 92;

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
  // What the tapped card knew about ownership (null: unknown), read once at mount: the seed reserves from it.
  const seedOwned = useRef(tapShell()?.owned ?? null).current;
  const {
    show: liveShow,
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
    // Episode mode
    episodeContext,
    episodeData,
    episodeLoading,
    showFullShow,
    setShowFullShow,
    onEpisodeClick,
    // Playback
    playbackRatingKey,
    playbackTitle,
    onPlayEpisode,
    // Season grid + shuffle
    plexSeasons,
    shuffleTarget,
    setShuffleTarget,
  } = props;
  // The tap-time seed only stands in until the details load; after that the details (or the ownership lookup) decide,
  // so a stale card orb can't keep Watch in place of Add.
  const showOwnedNow = (loading || !liveShow) ? (showOwned || seedOwned === true) : (showOwned || !!liveShow.isOwned);
  const titleState = useTitleReveal(logoInput(liveShow), liveShow?.title, finalBackdropUrl(liveShow?.backdropUrl) || liveShow?.posterUrl);
  // The hero (real logo or text, decoded artwork or a genuine no-art frame) reveals once it is ready.
  const sheetHero = useSheetHero(finalBackdropUrl(liveShow?.backdropTextlessUrl ?? liveShow?.backdropUrl), !!liveShow && !liveShow.backdropPending, liveShow?.clearLogoUrl ? withBase(liveShow.clearLogoUrl) : null, logoInput(liveShow) !== undefined, props.openKey, !!liveShow);
  const sheetArt = sheetHero.art;
  const posterFill = null;
  const composed = detailSheetReady(loading, !!error, !!liveShow, liveShow?.title, sheetHero.state, true);
  const hero = useSeededHero(composed, detailColors);
  useEffect(() => {
    if (composed) window.dispatchEvent(new Event(REVEALED_EVENT));
  }, [composed]);
  // Ratings arrive after the details: as on the movie
  // sheet, keep their row reserved once the sheet shows so nothing below moves.
  const tvRatings = useCompletedRatings('tv', liveShow?.title, liveShow?.year, liveShow?.ratingKey, liveShow?.ratings, liveShow?.ratingsPartial);
  const ratingsState = useImdbRatingsState(liveShow?.title, tvRatings.ratings, tvRatings.ratings !== undefined && !tvRatings.settled);
  const ratingsLoading = ratingsState.loading;
  // The row settles once and fades in together (useRatingsSettle); a later answer is dropped for this open.
  const ratingsSettle = useRatingsSettle(ratingsState.ratings, !!liveShow && ratingsDone(ratingsState, liveShow?.title), props.openKey, !!liveShow);
  const hasRatings = !!ratingsSettle.ratings;
  // Determine if we're in active episode-mode display
  // isEpisodeIntent: episodeContext is set → hide show content immediately
  // inEpisodeMode: data has loaded → render EpisodeHeader
  const isEpisodeIntent = !showFullShow && !!episodeContext;
  const inEpisodeMode = isEpisodeIntent && !!episodeData && !episodeLoading;

  // ONE reveal: backdrop, title/logo, meta, ratings and buttons together, in one coordinated wave (useOneReveal).
  // Hold briefly when episode details or partial local ratings are actively finishing so they reveal cohesively.
  useEndPriorityOnError(!loading && !!error && !liveShow);
  const episodePending = isEpisodeIntent && !inEpisodeMode && episodeLoading;
  const ratingsPending = !isEpisodeIntent && !!liveShow?.ratingsPartial && !ratingsSettle.shown;
  const reveal = useOneReveal(props.openKey, !loading && !error && !!liveShow, sheetHero.state !== 'hold', ratingsSettle.shown,
    sheetHero.deadline, false, false, true, sheetHero.artDeadline,
    episodePending || ratingsPending, episodePending ? 450 : undefined);
  // The revealed text stays for the open: a late TMDb answer changes nothing visible.
  const show = useRevealFreeze(liveShow, reveal.revealed, props.openKey, TV_TEXT);
  // Plex's colour blur (PlexBlur) from the sheet's first frame, as Plex shows it: the tapped card's colours, or the
  // palette when it lands (it fades in then). The details, art and text still reveal together (useOneReveal).
  const ultraBlurColors = hero.colors;
    // Known at tap time: the ratings row may have a source (OMDb/RT); the seed reserves it and the
  // row keeps that box, so a late ratings fetch never moves the rows below.
  const ratingsExpected = useRef(ratingsExpectedAtTap(false)).current;
  const [reserveRatings, setReserveRatings] = useState(ratingsExpected);
  useEffect(() => { setReserveRatings(ratingsExpected); }, [show?.title]);
  useEffect(() => {
    if (composed && (ratingsLoading || hasRatings)) setReserveRatings(true);
  }, [composed, ratingsLoading, hasRatings]);

  const [plotExpanded, setPlotExpanded] = useState(false);
  const [addErrorToast, setAddErrorToast] = useState<{ msg: string; ok: boolean } | null>(null);
  // Season action sheet: which season number has the bottom sheet open
  // Return-to-sheet stack: when a child sheet closes, re-open the parent
  // Season detail mode: when set, the modal shows season-specific content
  const [seasonDetailMode, setSeasonDetailMode] = useState<number | null>(null);
  // Seasons shelf + episodes sheet
  const [showSeasonsSheet, setShowSeasonsSheet] = useState(false);
  const [showEpisodesSheet, setShowEpisodesSheet] = useState(false);
  const modalHost = useModalHost();
  const { registerBackHandler } = modalHost;
  const scrollRef = useRef<HTMLDivElement>(null);
  const topScrimRef = useRef<HTMLDivElement>(null);
  const topBackdropRef = useRef<HTMLDivElement>(null);
  const backdropRef = useRef<HTMLDivElement>(null);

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

  // Plex-like backdrop effects: crop/zoom header + UltraBlur color bleed
  const backdropEffects = useBackdropEffects();

  // Parallax scroll handler (backdrop: translate up + fade out; top strip fades in cleanly like MovieDetailModal)
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    let rafId = 0;
    const handleScroll = () => {
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        const sc = topScrimRef.current;
        // Clamp at 0 so iOS rubber-band overscroll never pulls the artwork down off the sheet's rounded top edge.
        const scrollY = Math.max(0, el.scrollTop);
        if (sc) sc.style.opacity = String(Math.min(1, Math.max(0, (scrollY - 24) / 96)));
        const bdTransform = `translate3d(0, ${-Math.min(scrollY * 0.4, 250)}px, 0)`;
        const bdOpacity = String(Math.max(0, 1 - scrollY / 300));
        for (const bd of [backdropRef.current, topBackdropRef.current]) {
          if (!bd) continue;
          bd.style.transform = bdTransform;
          bd.style.opacity = bdOpacity;
        }
      });
    };
    el.addEventListener('scroll', handleScroll, { passive: true });
    return () => {
      el.removeEventListener('scroll', handleScroll);
      cancelAnimationFrame(rafId);
    };
  }, []);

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

  const seasonsCountDisplay = show?.numberOfSeasons
    ? `${show.numberOfSeasons} Season${show.numberOfSeasons !== 1 ? 's' : ''}`
    : seasons.length > 0
      ? `${seasons.length} Season${seasons.length !== 1 ? 's' : ''}`
      : '';

  // Season detail mode derived values
  const activeSeasonData = seasonDetailMode != null
    ? seasons.find(s => s.season_number === seasonDetailMode) ?? null
    : null;
  const activeSeasonPlexData = activeSeasonData
    ? (plexSeasons ?? []).find(ps => ps.index === seasonDetailMode)
    : null;
  const seasonDetailIsOwned = !!activeSeasonPlexData?.ratingKey;

  // Build meta info items (joined with . separators)
  const metaItems: string[] = [];
  if (activeSeasonData) {
    // Season detail mode: season-specific meta
    if (activeSeasonData.air_date) metaItems.push(String(new Date(activeSeasonData.air_date + 'T00:00:00').getFullYear()));
    metaItems.push(`${activeSeasonData.episode_count} Episode${activeSeasonData.episode_count !== 1 ? 's' : ''}`);
    if (show?.network) metaItems.push(show.network);
  } else {
    if (show?.year) metaItems.push(String(show.year));
    if (seasonsCountDisplay) metaItems.push(seasonsCountDisplay);
    if (show?.network) metaItems.push(show.network);
    if (show?.contentRating) metaItems.push(show.contentRating);
  }

  // -----------------------------------------------------------------------
  // Animation styles
  // -----------------------------------------------------------------------

  // The seed shell (and the details' crossfade over it) only if the sheet had to start before it was composed
  // (open cap): a composed start draws the final hero from frame 0 with nothing fading (Designer F1).
  const go = hero.go;
  const shellShown = useRef(false);
  if (loading && go) shellShown.current = true;
  const detailsIn = !loading && !error && !!show;
  // Do not seed the tapped poster or rail art as a backdrop. The sheet stays dark until the latched hero is ready.
  const seedDone = detailsIn && reveal.revealed || (!loading && !!error);
  const titleEl = (<>
{/* Clearlogo / Title */}
                <div data-hero-keep="" data-title-box=""
                  style={{
                    position: 'relative',
                    margin: '0 auto 24px',
                    maxWidth: '700px',
                    width: '95%',
                    height: '140px',
                    display: 'flex',
                    alignItems: 'flex-end',
                    justifyContent: 'center',
                    overflow: 'hidden',
                  }}
                >
                  <div data-hero-title={sheetHero.state} style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'flex-end', justifyContent: 'center',
                    // The title box owns the fade (index.css, the sheet's hold): this only switches, so nothing fades twice.
                    opacity: sheetHero.state === 'hold' || !reveal.revealed ? 0 : 1 }}>
                  {sheetHero.state === 'logo' && sheetHero.logo ? (
                    <img data-hero-logo="" decoding="sync" ref={sheetHero.logoRef} src={sheetHero.logo} onLoad={sheetHero.logoLoaded} onError={sheetHero.logoFailed} alt={show?.title}
                        width={300} height={140}
                        // Held to the fixed title box: the logo's intrinsic size never drives layout (iOS grew the box).
                        style={{ display: 'block', position: 'absolute', left: '16px', bottom: 0, width: 'calc(100% - 32px)', height: '100%', maxWidth: '100%', maxHeight: '100%', objectFit: 'contain', objectPosition: 'center bottom', filter: 'drop-shadow(0 2px 8px rgba(0,0,0,0.5))' }} />
                  ) : null}
                  <h1
                    data-hero-text=""
                    style={{
                      // v345 (prod): the real title is always on the page; the logo is layered on it and hides it only
                      // once it has loaded (a failed or stalled logo leaves the text).
                      visibility: sheetHero.logoShown ? 'hidden' : 'visible',
                      fontSize: '28px',
                      fontWeight: 700,
                      color: '#fff',
                      lineHeight: 1.2,
                      margin: 0,
                      textShadow: '0 2px 8px rgba(0,0,0,0.5)',
                    }}
                  >
                    {show?.title || hero.title}
                  </h1>
                  </div>
                </div>
  </>);
  // Enter/exit motion, scrim, scroll lock and the app background live in SheetFrame (MOTION.md §1).
  if (phase === 'gone') return null;

  return (
    <SheetFrame name="TvDetailModal" phase={phase} composed={composed} go={go} revealed={reveal.revealed || (!loading && !!error)} onScrimClick={onClose}>
      <SheetCard background={APP_BG} hold={reveal.revealed}>
        <PlexBlur colors={ultraBlurColors} hold={!reveal.revealed} />
        {/* No sheet spinner past the deadline (Taylor 2026-11-02): the pre-reveal surface stays as is. */}
        {/* Scrollable content */}
        <StagedProvider total={1} enabled={detailsIn && reveal.revealed} resetKey={props.openKey}>
        <div
          ref={scrollRef}
          data-scroll-container
          className="luma-scroll-y"
          onTouchStart={swipeHandlers.onTouchStart}
          onTouchMove={swipeHandlers.onTouchMove}
          onTouchEnd={swipeHandlers.onTouchEnd}
          onTouchCancel={swipeHandlers.onTouchCancel}
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            overflowX: 'hidden',
            WebkitOverflowScrolling: 'touch',
            overscrollBehavior: 'contain',
            touchAction: 'pan-y',
            position: 'relative',
            zIndex: 1,
          }}
        >
          {/* Loading */}
          <SeedLayer show={shellShown.current} ready={hero.seeded ? seedDone : composed} overlap={220} hero={hero.seeded ? {
            // Never shown: the seed leaves in the reveal's own commit (the art fades in once, in the details).
            art: <BackdropHero backdropUrl={sheetArt} posterUrl={null} effects={backdropEffects} phase={phase} hold instant />,
            title: titleEl, fade: false } : undefined} rows={
            <ReservedRows pillKept={seedOwned !== false} ratingsH={ratingsExpected ? RATINGS_SLOT_SM : 0} actions={<>
              {seedOwned === false && <NotInLibrary />}
              <div style={{ display: 'flex', justifyContent: 'center', gap: '18px', padding: '20px 16px' }}>
                <ActionButton icon={<svg width="18" height="18" aria-hidden="true" />} label={'\u00a0'} onClick={() => {}} />
              </div></>} />} />

          {/* Error */}
          {!loading && error && (
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                justifyContent: 'center',
                height: '100%',
                gap: '16px',
              }}
            >
              <p style={{ fontSize: '16px', color: 'rgba(255,255,255,0.8)' }}>
                Couldn’t load details
              </p>
              <button
                type="button"
                onClick={onClose}
                style={{
                  padding: '10px 28px',
                  borderRadius: '8px',
                  border: 'none',
                  background: 'var(--color-accent)',
                  color: '#fff',
                  fontSize: '15px',
                  cursor: 'pointer',
                }}
              >
                Close
              </button>
            </div>
          )}

          {/* Content */}
          {detailsIn && (
            <>
              {/* Backdrop — Plex-like cover-cropped header via BackdropHero */}
              <BackdropHero
                backdropUrl={sheetArt}
                posterUrl={posterFill}
                effects={backdropEffects}
                phase={phase}
                containerRef={backdropRef}
                hold={!reveal.revealed} instant
              />

              {/* === CENTERED CONTENT AREA === */}
              <div data-reveal={titleState !== 'hold' ? 'shown' : 'hold'} data-reveal-gate={reveal.revealed ? 'shown' : 'hold'} style={{
                position: 'relative',
                zIndex: 3,
                textAlign: 'center',
                marginTop: '-220px',
              }}>
                {titleEl}

                {/* Season detail: season name (back handled by top-left chevron).
                    Hidden in episode mode so opening Episodes sheet (which sets
                    seasonDetailMode) does not alter episode chrome underneath. */}
                {activeSeasonData && !isEpisodeIntent && (
                  <div data-reveal-group="title" style={{ textAlign: 'center', marginTop: '6px', marginBottom: '2px' }}>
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

                {/* === Stage 3: Details — individually staggered cascade === */}
                <div style={{ position: 'relative', zIndex: 1 }}>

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
                      // Stay in episode mode under the sheet; dismiss returns to episode.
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

                {/* === SHOW MODE — meta, rating, actions (hidden in episode mode) === */}
                {!isEpisodeIntent && (
                  <>
                    {/* Meta info line: year . seasons . network . content_rating */}
                    {metaItems.length > 0 && (
                      <div data-box="meta" data-reveal-group="meta"
                        style={{
                          ...META_ROW,
                          color: 'rgba(255, 255, 255, 0.9)',
                        }}
                      >
                        {metaItems.map((item, i) => (
                          <span
                            key={i}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: '10px',
                            }}
                          >
                            {i > 0 && (
                              <span style={{ color: 'rgba(255, 255, 255, 0.5)' }}>
                                •
                              </span>
                            )}
                            <span>{item}</span>
                          </span>
                        ))}
                      </div>
                    )}

                    {/* Ratings bar — centered icons (same slot as the movie sheet) */}
                    <RatingsSettle settle={ratingsSettle} reserve={reserveRatings || (composed && (ratingsLoading || hasRatings)) ? RATINGS_SLOT_SM : 0} />

                    {activeSeasonData && <div style={{ marginTop: '10px' }} />}

                    {/* Primary action area */}
                    <div data-reveal-group="actions">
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

                {/* The description and everything below it: the reveal's last group (sheetReveal.ts). */}
                <div data-reveal-group="rest">
                {/* Plot summary — season overview in season detail mode, show overview otherwise */}
                {!isEpisodeIntent && (activeSeasonData?.overview || show.summary) && (
                  <div style={OVERVIEW_WRAP}>
                    <p data-box="overview"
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
                          marginTop: '8px',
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
                          marginTop: '8px',
                        }}
                      >
                        Less
                      </button>
                    )}
                  </div>
                )}

                {/* Seasons & Episodes moved to sheet — opened via "Seasons" action button */}

                {/* Cast & Crew — horizontal scroll with circular photos */}
                {/* Creators appear first, then cast */}
                <PhoneCastRow cast={allCastForDisplay} ready={composed} onPersonSearch={onPersonSearch} />
                </div>{/* end the reveal's last group */}

                {/* Bottom spacing — extends past safe area */}
                <div
                  style={{
                    height: 'calc(var(--luma-end-pad) + 40px)',
                  }}
                />

                </div>{/* end stage 3 details wrapper */}
              </div>
            </>
          )}
        </div>
        </StagedProvider>

        {/* Top strip — fades in as the content scrolls so text never sits visibly under ✕ (parity with MovieDetailModal). */}
        <div
          ref={topScrimRef}
          aria-hidden="true"
          data-top-scrim
          style={{
            position: 'absolute',
            top: 0,
            left: 0,
            right: 0,
            height: `${TOP_STRIP_H}px`,
            zIndex: 10,
            pointerEvents: 'none',
            overflow: 'hidden',
            backgroundColor: APP_BG,
            WebkitMaskImage: 'linear-gradient(to bottom, black 0px, black 34px, rgba(0,0,0,0.6) 58px, transparent 92px)',
            maskImage: 'linear-gradient(to bottom, black 0px, black 34px, rgba(0,0,0,0.6) 58px, transparent 92px)',
            opacity: 0,
            willChange: 'opacity',
          }}
        >
          <PlexBlur colors={ultraBlurColors} rows={TOP_STRIP_H} hold={!reveal.revealed} />
          {detailsIn && (
            <BackdropHero
              backdropUrl={sheetArt}
              posterUrl={posterFill}
              effects={backdropEffects}
              phase={phase}
              containerRef={topBackdropRef}
              hold={!reveal.revealed} instant
            />
          )}
        </div>

        {/* Close button — circular frosted glass pill, matching MovieDetailModal */}
        <button
          type="button"
          onClick={onClose}
          style={{
            position: 'absolute',
            top: '12px',
            left: '16px',
            zIndex: 20,
            width: '40px',
            height: '40px',
            borderRadius: '50%',
            background: 'rgba(0,0,0,0.3)',
            backdropFilter: 'blur(12px) saturate(1.4)',
            WebkitBackdropFilter: 'blur(12px) saturate(1.4)',
            border: 'none',
            padding: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: '#fff',
            cursor: 'pointer',
            WebkitTapHighlightColor: 'transparent',
          }}
          className="m-interactive"
          aria-label="Close"
        >
          <svg
            width="20"
            height="20"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      </SheetCard>

      {/* Playback sheet — normal playback */}
      {showPlayback && playbackRatingKey && !shuffleTarget && (
        <MobilePlaybackSheet
          ratingKey={playbackRatingKey}
          title={playbackTitle ?? show?.title ?? ''}
          onClose={() => setShowPlayback(false)}
        />
      )}

      {/* Playback sheet — shuffle mode */}
      {shuffleTarget && (
        <MobilePlaybackSheet
          ratingKey={shuffleTarget.ratingKey}
          title={show?.title ?? ''}
          shuffle
          shuffleLabel={shuffleTarget.label}
          onClose={() => setShuffleTarget?.(null)}
        />
      )}

      {/* Add to watchlist dialog */}
      {showAddShow && resolvedTmdbId && show && (
        <AddShowModal
          tmdbId={resolvedTmdbId}
          seasons={seasons}
          onClose={() => setShowAddShow(false)}
          onAdded={() => { setShowAddShow(false); onShowAdded?.(); }}
        />
      )}

      {/* Sources panel — bottom sheet */}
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

      {/* Seasons shelf */}
      {showSeasonsSheet && (
        <SeasonsShelf
          seasons={seasons}
          seasonOwnership={seasonOwnership}
          plexSeasons={plexSeasons ?? []}
          showPosterUrl={show?.posterUrl}
          onSelectSeason={(num) => {
            setShowSeasonsSheet(false);
            setShowFullShow(true);       // exit episode mode
            setSeasonDetailMode(num);
            setSelectedSeason(num);      // season page; Episodes action opens the list
          }}
          onSeasonSources={isOwner ? (num) => setShowSources({ type: 'season', season: num }) : undefined}
          onClose={() => setShowSeasonsSheet(false)}
        />
      )}

      {/* Episodes browsing sheet — opened from season detail mode */}
      {showEpisodesSheet && seasonDetailMode != null && (
        <EpisodesBrowsingSheet
          season={seasons.find(s => s.season_number === seasonDetailMode)!}
          seasonNumber={seasonDetailMode}
          ownership={ownership}
          onEpisodeClick={(s, e) => {
            setShowEpisodesSheet(false);
            // If still in episode mode, drop seasonDetailMode so chrome stays episode-only.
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

      {/* Grab toast */}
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

      {/* Watchlist toast */}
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

      {/* Auto-search popup — portaled to body so it's always on top of action sheets */}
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

      {/* Keyframes */}
      <style>{`
        @keyframes mobileTvModalSpin { to { transform: rotate(360deg); } }
        @keyframes searchPopupFadeIn { from { opacity: 0; transform: scale(0.95); } to { opacity: 1; transform: scale(1); } }
      `}</style>
    </SheetFrame>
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
