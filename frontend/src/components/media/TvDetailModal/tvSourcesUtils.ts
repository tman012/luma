/**
 * tvSourcesUtils — pure utility functions for TV sources (Sonarr releases).
 *
 * Extracted from TvSourcesPanel.tsx so that the component file contains only
 * presentation logic.
 */

import type { TvProcessedRelease } from './useTvSourcesData';
import type { SonarrStatus } from '@/services/sonarrApi';

/** Whether a given season is currently monitored. */
export function isSeasonMonitored(
  sonarrStatus: SonarrStatus | null,
  seasonNumber: number,
): boolean {
  const seasons = sonarrStatus?.series?.seasons;
  if (!seasons) return false;
  return seasons.some((s) => s.seasonNumber === seasonNumber && s.monitored);
}

// ---------------------------------------------------------------------------
// Season / episode scope segmentation
// ---------------------------------------------------------------------------

export interface ScopeOption {
  /** 'season' for the full-season pack, or `e<n>` for a single episode. */
  key: string;
  label: string;
  count: number;
  /** Episode number for episode scopes; null for the season pack. */
  episode: number | null;
}

/**
 * Split a season search's releases into scopes: the full-season pack and each
 * individual episode present. Season pack first, then episodes ascending. Used
 * so a season browse can be narrowed to "Full season" or one episode before
 * drilling into resolution/type.
 */
export function buildScopeOptions(releases: TvProcessedRelease[]): ScopeOption[] {
  const seasonCount = releases.filter((r) => r.packType === 'season').length;
  const epCounts = new Map<number, number>();
  for (const r of releases) {
    if (r.packType === 'episode' && r.packEpisode != null) {
      epCounts.set(r.packEpisode, (epCounts.get(r.packEpisode) ?? 0) + 1);
    }
  }
  const opts: ScopeOption[] = [];
  if (seasonCount > 0) opts.push({ key: 'season', label: 'Full season', count: seasonCount, episode: null });
  for (const ep of [...epCounts.keys()].sort((a, b) => a - b)) {
    opts.push({ key: `e${ep}`, label: `Episode ${ep}`, count: epCounts.get(ep)!, episode: ep });
  }
  return opts;
}

/** Filter releases to the selected scope (null → all). */
export function filterByScope(releases: TvProcessedRelease[], scopeKey: string | null): TvProcessedRelease[] {
  if (!scopeKey) return releases;
  if (scopeKey === 'season') return releases.filter((r) => r.packType === 'season');
  const ep = parseInt(scopeKey.slice(1), 10);
  return releases.filter((r) => r.packType === 'episode' && r.packEpisode === ep);
}
