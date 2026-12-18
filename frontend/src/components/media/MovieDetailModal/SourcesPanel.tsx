import { useState } from 'react';
import { useMovieSourcesData } from './useMovieSourcesData';
import { MOTION } from '@/theme/motion';
import { PhoneSourcesSheet } from '@/components/media/PhoneSourcesSheet';

interface SourcesPanelProps {
  tmdbId?: number;
  title: string;
  year: number | null;
  onClose: () => void;
  onGrabbed?: () => void;
  onAddToWatchlist?: () => void;
  /** Original app-search query — default plain-text override draft. */
  seedQuery?: string | null;
}

export function SourcesPanel({
  tmdbId,
  title,
  year,
  onClose,
  onGrabbed,
  onAddToWatchlist,
  seedQuery = null,
}: SourcesPanelProps) {
  // Plain-text override for indexer/Prowlarr only — never replaces modal identity.
  // seedQuery only prefills the Override draft (defaultQuery); do NOT auto-apply
  // it as indexerQuery. Auto-apply forced flatOverride (no resolution→type
  // segmentation) whenever Search opened a movie whose query text differed from
  // the title — Home path stayed segmented. User must Apply Override explicitly.
  const [indexerQuery, setIndexerQuery] = useState<string | null>(null);
  // All results are fetched up front (rejected + indexer rows included). We show
  // everything, segmented by resolution → type and sorted by seeders within each
  // segment — no filtering, no toggle.
  const { loading, error, timedOut, releases, trackers, retry } = useMovieSourcesData({
    tmdbId,
    title,
    year,
    indexerQuery,
  });

  return (
    <PhoneSourcesSheet
      mediaType="movie"
      releases={releases}
      loading={loading}
      error={error}
      errorText={timedOut ? 'Search timed out' : undefined}
      trackers={trackers}
      onRetry={retry}
      grabContext={{ tmdbId, title, year }}
      zIndex={MOTION.z.sheetNested}
      indexerQuery={indexerQuery}
      seedQuery={seedQuery}
      onIndexerQueryApply={setIndexerQuery}
      onIndexerQueryClear={() => setIndexerQuery(null)}
      onClose={onClose}
      onGrabbed={onGrabbed}
      onAddToWatchlist={onAddToWatchlist}
    />
  );
}
