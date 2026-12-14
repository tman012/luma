import { useState, useMemo } from 'react';
import { PhoneSourcesSheet } from '../PhoneSourcesSheet';
import { createPortal } from 'react-dom';
import { useTvSourcesData } from './useTvSourcesData';
import { sourcesTargetLabel } from './seasonLabels';
import { buildScopeOptions, filterByScope } from './tvSourcesUtils';
import type { SourcesTarget } from './types';

/** What a download from here is for: the season, or one episode of it. */
const grabTargetOf = (target: SourcesTarget) => ({
  season: target.season,
  episode: target.type === 'episode' && typeof target.episode === 'number' ? target.episode : null,
});

// ---------------------------------------------------------------------------
// CompactTvSourcesView — the phone sheet
// ---------------------------------------------------------------------------

const SEASON_SCOPES = { options: buildScopeOptions, filter: filterByScope };

function CompactTvSourcesView({
  target, tmdbId, title, year, onClose, onGrabbed, indexerQuery, seedQuery, onIndexerQueryApply, onIndexerQueryClear,
  targetName = null,
}: TvSourcesViewProps) {
  const { loading, error, releases, trackers, retry } = useTvSourcesData({
    target, tmdbId, title, year, indexerQuery,
  });
  const grabTarget = useMemo(() => grabTargetOf(target), [target]);
  const label = sourcesTargetLabel(target, targetName);
  return (
    <PhoneSourcesSheet
      mediaType="tv"
      releases={releases}
      loading={loading}
      error={error}
      trackers={trackers}
      onRetry={retry}
      grabContext={{ tmdbId, title: title ?? '', year: year ?? null }}
      grabTarget={grabTarget}
      heading={loading ? `Searching for ${label}` : label}
      scopes={target.type === 'season' ? SEASON_SCOPES : undefined}
      zIndex={10020}
      indexerQuery={indexerQuery}
      seedQuery={seedQuery}
      onIndexerQueryApply={onIndexerQueryApply}
      onIndexerQueryClear={onIndexerQueryClear}
      onClose={onClose}
      onGrabbed={onGrabbed}
    />
  );
}

// ---------------------------------------------------------------------------
// TvSourcesPanel — unified entry point, switches on layout mode
// ---------------------------------------------------------------------------

interface TvSourcesPanelProps {
  target: SourcesTarget;
  tmdbId?: number;
  /** Show title — feeds the ungated indexer sweep + grab-to-library identity. */
  title?: string;
  /** Show first-air year. */
  year?: number | null;
  onClose: () => void;
  onGrabbed: () => void;
  /** Original app-search query — default plain-text override draft. */
  seedQuery?: string | null;
  /** Episode or season name for the sheet title. */
  targetName?: string | null;
}

interface TvSourcesViewProps extends TvSourcesPanelProps {
  /** Plain-text indexer override (owned by TvSourcesPanel). */
  indexerQuery: string | null;
  onIndexerQueryApply: (query: string) => void;
  onIndexerQueryClear: () => void;
}

export function TvSourcesPanel(props: TvSourcesPanelProps) {
  // Plain-text override for indexer/Prowlarr only — never replaces modal identity.
  // seedQuery only prefills the Override draft; do NOT auto-apply as indexerQuery
  // (same Search vs Home segmentation fix as movie SourcesPanel).
  const [indexerQuery, setIndexerQuery] = useState<string | null>(null);
  const overrideProps = {
    indexerQuery,
    onIndexerQueryApply: setIndexerQuery,
    onIndexerQueryClear: () => setIndexerQuery(null),
  };

  // Portal to body so Sources always layers above whichever sheet/grid opened it.
  return createPortal(<CompactTvSourcesView {...props} {...overrideProps} />, document.body);
}
