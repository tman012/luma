import type { MediaDetail, Ratings, UltraBlurColors } from '@/utils/modalParsers';
import type { MediaSeed, ModalSource } from '@/contexts/ModalHostContext';
import type { FixMatchResult } from './FixMatchSheet';

export interface MovieModalViewProps {
  /** Identifies one open of the sheet (the title it was opened for): its backdrop latches once per open. */
  openKey?: string;
  /** Plex ratingKey known at tap time (lets top-right ⓘ render on frame 0 alongside ✕). */
  ratingKey?: number;
  /** Pre-hydrated summary props from the clicked card (Phase 1 instant shell). */
  seed?: MediaSeed;
  /** Called by DetailSheet when its Framer Motion exit animation finishes (unmounts modal). */
  onExitComplete?: () => void;
  /** Retry fetching details inline after an offline/network error. */
  onRetry?: () => void;
  // Data from useMovieDetail
  detail: MediaDetail | null;
  ratings: Ratings | null;
  /** Ratings still loading (the phone sheet reserves their row meanwhile). */
  ratingsLoading?: boolean;
  ratingsSettled?: boolean;
  trailerKey: string | null | undefined;
  /** The fetched palette alone (null until it answers): the phone sheet's blur draws this, never the poster seed. */
  sheetColors?: UltraBlurColors | null;
  resolvedTmdbId: number | undefined;
  loading: boolean;
  error: boolean;
  // Phase animation
  phase: 'entering' | 'visible' | 'exiting' | 'gone';
  /** False while another sheet is on top of this one: no swipe, no Escape. */
  active?: boolean;
  // Sub-modal visibility
  showSources: boolean;
  showTrailer: boolean;
  showFullPlot: boolean;
  showUpgrade: boolean;
  showReviews: boolean;
  showPlayback: boolean;
  showSimilar: boolean;
  // Handlers
  onClose: () => void;
  setShowSources: (v: boolean) => void;
  setShowTrailer: (v: boolean) => void;
  setShowFullPlot: (v: boolean) => void;
  setShowUpgrade: (v: boolean) => void;
  setShowReviews: (v: boolean) => void;
  setShowPlayback: (v: boolean) => void;
  setShowSimilar: (v: boolean) => void;
  onPersonSearch?: (name: string, personId?: number) => void;
  origin?: ModalSource;
  // Watchlist state
  inWatchlist: boolean;
  // Toast state
  grabToast: boolean;
  watchlistToast: boolean;
  // Callbacks for sub-modal success
  onSourcesGrabbed?: () => void;
  onUpgradeAdded?: () => void;
  /** Fired after successful remove-from-watchlist (unmonitor). */
  onWatchlistRemoved?: () => void;
  /** Original app-search query — seeds Sources plain-text override. */
  searchQuery?: string;
  /** Fired after Fix Match / Unmatch succeeds — reloads the popup. */
  onMatched?: (r: FixMatchResult) => void;
}

export interface MovieDetailModalProps {
  /** False while another sheet is on top of this one (it stays mounted underneath). Default true. */
  active?: boolean;
  /** The sheet started closing (its exit is playing); `onClose` follows when the exit is done. */
  onLeave?: () => void;
  ratingKey?: number;
  tmdbId?: number;
  onClose: () => void;
  origin?: ModalSource;
  onPersonSearch?: (name: string, personId?: number) => void;
  /** Reopen Similar panel when this modal is restored from the stack. */
  restoreSimilar?: boolean;
  /** Original app-search query — seeds Sources plain-text override. */
  searchQuery?: string;
  /** Pre-hydrated summary props from the clicked card (Phase 1 instant shell). */
  seed?: MediaSeed;
}
