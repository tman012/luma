import { useState, useEffect, useCallback, useMemo } from 'react';
import { invalidateDetails } from '@/services/modalPrefetch';
import { useSurfacePresence } from '@/components/motion/useSurfacePresence';
import { useDetailMounted } from '@/loading/sheetOpenGate';
import { useTvDetail } from '@/hooks/useTvDetail';
import { useEpisodeData } from '@/hooks/useEpisodeData';
import { lumaTvStatus, type TvStatus } from '@/services/tvApi';
import { fetchPlexSeasons, type PlexSeason } from '@/services/playbackApi';
import type { TvDetailModalProps, SourcesTarget } from './types';
import { CompactLayout } from './CompactLayout';

export function TvDetailModal({
  ratingKey,
  tmdbId,
  onClose,
  active = true,
  onLeave,
  origin,
  onPersonSearch,
  episodeContext,
  initialSeason,
  searchQuery,
  seed,
}: TvDetailModalProps) {
  // Data fetching via shared hook
  const [reloadNonce, setReloadNonce] = useState(0);
  const tvData = useTvDetail(ratingKey, tmdbId, reloadNonce);
  const {
    show,
    seasons,
    tvdbId,
    ownership,
    showOwned,
    tvStatus: hookTvStatus,
    loading,
    error,
    seasonsLoading,
    sheetColors,
    resolvedTmdbId,
  } = tvData;

  // Local episode context state — initialized from prop, updated by episode row clicks
  const [localEpisodeContext, setLocalEpisodeContext] = useState(episodeContext);
  // Sync from prop when it changes externally
  useEffect(() => {
    setLocalEpisodeContext(episodeContext);
  }, [episodeContext]);

  // Episode-mode data fetching. The season grid is library-numbered, so pass
  // the matching grid row as a fallback for episodes TMDb can't be keyed on.
  const gridEpisode = useMemo(() => {
    if (!localEpisodeContext) return null;
    const season = seasons.find(
      (s) => s.season_number === localEpisodeContext.seasonNumber,
    );
    return season?.episodes.find(
      (e) => e.episode_number === localEpisodeContext.episodeNumber,
    ) ?? null;
  }, [seasons, localEpisodeContext]);

  const { episodeData, episodeLoading } = useEpisodeData(
    localEpisodeContext, resolvedTmdbId, gridEpisode,
  );

  // Refreshed after adding the show or a season
  const [tvStatusOverride, setTvStatusOverride] = useState<TvStatus | null>(null);
  const tvStatus = tvStatusOverride ?? hookTvStatus;

  // UI-only state
  const [selectedSeason, setSelectedSeason] = useState<number>(-1);
  const [showFullShow, setShowFullShow] = useState(false);

  // Auto-select season from episodeContext once seasons are loaded
  // (suppressed when user navigated to full show view via clearlogo)
  useEffect(() => {
    if (showFullShow) return;
    if (localEpisodeContext && seasons.length > 0 && selectedSeason === -1) {
      const match = seasons.find(
        (s) => s.season_number === localEpisodeContext.seasonNumber,
      );
      if (match) {
        setSelectedSeason(localEpisodeContext.seasonNumber);
      }
    }
  }, [localEpisodeContext, seasons, selectedSeason, showFullShow]);

  // Auto-select season from initialSeason prop (notification deep link)
  // Only fires when no episodeContext and season hasn't been selected yet
  useEffect(() => {
    if (initialSeason != null && seasons.length > 0 && selectedSeason === -1 && !localEpisodeContext) {
      const match = seasons.find(s => s.season_number === initialSeason);
      if (match) setSelectedSeason(initialSeason);
    }
  }, [initialSeason, seasons, selectedSeason, localEpisodeContext]);
  const [showSources, setShowSources] = useState<SourcesTarget | null>(null);
  const [showAddShow, setShowAddShow] = useState(false);
  const [showFullPlot, setShowFullPlot] = useState(false);
  const [showPlayback, setShowPlayback] = useState(false);
  const [playbackRatingKey, setPlaybackRatingKey] = useState<number | undefined>();
  const [playbackTitle, setPlaybackTitle] = useState<string>('');
  const [grabToast, setGrabToast] = useState(false);
  const [watchlistToast, setWatchlistToast] = useState(false);
  const [plexSeasons, setPlexSeasons] = useState<PlexSeason[]>([]);
  const [shuffleTarget, setShuffleTarget] = useState<{ ratingKey: number; label: string } | null>(null);

  // Fetch Plex season children when show is owned (for season grid + shuffle)
  useEffect(() => {
    if (!showOwned || !show?.ratingKey) return;
    let cancelled = false;
    fetchPlexSeasons(show.ratingKey).then((seasons) => {
      if (!cancelled) setPlexSeasons(seasons);
    });
    return () => { cancelled = true; };
  }, [showOwned, show?.ratingKey]);

  // One lifecycle for the sheet (useSurfacePresence): enter phase, a single close, AnimatePresence exit
  // completion (`completeExit`) with safety fallback timer, and Escape / Back only while active.
  const nestedOpen = !!showSources || showAddShow || showFullPlot || showPlayback;
  const { phase, requestClose: handleClose, completeExit } = useSurfacePresence({
    onExited: onClose, active, escapeBlocked: nestedOpen, managedExit: true,
    onClosing: () => { setShowSources(null); setShowAddShow(false); setShowFullPlot(false); onLeave?.(); },
  });

  // Navigate to episode detail view from an episode row click
  const handleEpisodeClick = useCallback((seasonNumber: number, episodeNumber: number) => {
    const key = `s${seasonNumber}e${episodeNumber}`;
    const episodeRatingKey = ownership?.[key]?.rating_key;
    setLocalEpisodeContext({ seasonNumber, episodeNumber, episodeRatingKey });
    setShowFullShow(false);
  }, [ownership]);

  // Sources always opens the release browser (manual grab). A show that
  // isn't in Luma's TV yet is added unmonitored by the backend on demand, so a
  // manual grab never turns on monitoring.
  const requestSources = useCallback((v: SourcesTarget | null) => {
    setShowSources(v);
  }, []);

  // Handle sources grab success
  const handleSourcesGrabbed = useCallback(() => {
    setShowSources(null);
    setGrabToast(true);
    setTimeout(() => setGrabToast(false), 2000);
  }, []);

  // Build view-model props
  const viewProps = {
    show,
    seasons,
    tvdbId,
    ownership,
    showOwned,
    tvStatus,
    loading,
    error,
    seasonsLoading,
    sheetColors,
    resolvedTmdbId,
    selectedSeason,
    setSelectedSeason,
    phase,
    active,
    showSources,
    showAddShow,
    showFullPlot,
    showPlayback,
    onClose: handleClose,
    setShowSources: requestSources,
    setShowAddShow,
    setShowFullPlot,
    setShowPlayback,
    onPersonSearch,
    origin,
    grabToast,
    watchlistToast,
    // Episode mode
    episodeContext: localEpisodeContext,
    episodeData,
    episodeLoading,
    showFullShow,
    setShowFullShow,
    onEpisodeClick: handleEpisodeClick,
    // Playback
    playbackRatingKey,
    playbackTitle,
    onPlayEpisode: (rk: number, t: string) => {
      setPlaybackRatingKey(rk);
      setPlaybackTitle(t);
      setShowPlayback(true);
    },
    plexSeasons,
    shuffleTarget,
    setShuffleTarget,
    searchQuery,
  };

  const handleShowAdded = useCallback(() => {
    if (resolvedTmdbId) {
      void lumaTvStatus(resolvedTmdbId).then(setTvStatusOverride);
      try {
        window.dispatchEvent(new CustomEvent('tv-watchlist-changed', { detail: { tmdbId: resolvedTmdbId, action: 'added' } }));
      } catch { /* ignore */ }
    }
    setWatchlistToast(true);
    setTimeout(() => setWatchlistToast(false), 2000);
  }, [resolvedTmdbId]);

  // Whole-show "Add to Watchlist" routing: ALWAYS open the monitoring modal so
  // the user explicitly picks what to monitor (All / First Season / Latest /
  // Future / None / specific seasons) instead of blindly grabbing every season.
  // This also guarantees visible feedback — no silent background add.
  const requestAddToWatchlist = useCallback((open: boolean) => {
    setShowAddShow(open);
  }, []);

  const extendedProps = {
    ...viewProps,
    openKey: `${ratingKey ?? ''}:${tmdbId ?? ''}`,
    seed,
    onExitComplete: completeExit,
    onRetry: () => {
      invalidateDetails();
      setReloadNonce((n) => n + 1);
    },
    setShowAddShow: requestAddToWatchlist,
    onSourcesGrabbed: handleSourcesGrabbed,
    onShowAdded: handleShowAdded,
  };

  useDetailMounted();

  if (phase === 'gone') return null;

  return <CompactLayout {...extendedProps} />;
}
