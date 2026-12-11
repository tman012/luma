/**
 * tvSourcesUtils — pure utility functions for TV sources (Sonarr releases).
 *
 * Extracted from TvSourcesPanel.tsx so that the component file contains only
 * presentation logic.
 */

import type { TvProcessedRelease } from './useTvSourcesData';
import { NEUTRAL_GLASS, type ChipColor } from '@/components/media/chipGlass';
import type { SonarrStatus } from '@/services/sonarrApi';
import { SOURCE_TYPE_SEGMENT_ORDER, orderResolutions } from '@/components/media/sourcesShared';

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
// Tracker chips: neutral glass for every tracker (v173, Designer)
// ---------------------------------------------------------------------------

export type BadgeColor = ChipColor;

export function getBadgeColor(_indexer: string): BadgeColor {
  return NEUTRAL_GLASS;
}

// ---------------------------------------------------------------------------
// Quality grouping types
// ---------------------------------------------------------------------------

export interface SourceTypeGroup {
  type: string;
  items: TvProcessedRelease[];
}

export interface QualitySegment {
  quality: string;
  totalCount: number;
  sourceTypes: SourceTypeGroup[];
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

// ---------------------------------------------------------------------------
// Grouping
// ---------------------------------------------------------------------------

export function buildQualityGroups(releases: TvProcessedRelease[]): QualitySegment[] {
  const grouped: Record<string, Record<string, TvProcessedRelease[]>> = {};
  for (const r of releases) {
    if (!grouped[r.resolution]) grouped[r.resolution] = {};
    if (!grouped[r.resolution]![r.sourceType]) grouped[r.resolution]![r.sourceType] = [];
    grouped[r.resolution]![r.sourceType]!.push(r);
  }
  const sourceTypeOrder = SOURCE_TYPE_SEGMENT_ORDER;
  const sortedQualities = orderResolutions(Object.keys(grouped));
  return sortedQualities.map((quality) => {
    const sourceTypes = grouped[quality]!;
    const sortedTypes = Object.keys(sourceTypes).sort((a, b) => {
      const aIdx = sourceTypeOrder.indexOf(a);
      const bIdx = sourceTypeOrder.indexOf(b);
      return (aIdx === -1 ? 999 : aIdx) - (bIdx === -1 ? 999 : bIdx);
    });
    const totalCount = Object.values(sourceTypes).reduce((sum, arr) => sum + arr.length, 0);
    return {
      quality,
      totalCount,
      sourceTypes: sortedTypes.map((type) => ({
        type,
        items: sourceTypes[type]!.sort((a, b) => b.seeders - a.seeders),
      })),
    };
  });
}
