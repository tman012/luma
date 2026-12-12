/**
 * sourcesUtils — pure utility functions for movie sources.
 *
 * Extracted from SourcesPanel.tsx so that component files contain only
 * presentation logic and other modules (ExpandedLayout, useMovieSourcesData)
 * don't need to import from a React component file.
 */

import { SOURCE_TYPE_SEGMENT_ORDER, orderResolutions } from '@/components/media/sourcesShared';
import { NEUTRAL_GLASS, type ChipColor } from '@/components/media/chipGlass';

// ---------------------------------------------------------------------------
// Tracker chips: neutral glass for every tracker (v173, Designer)
// ---------------------------------------------------------------------------

export function getBadgeColor(_indexer: string): ChipColor {
  return NEUTRAL_GLASS;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

export function extractResolution(qualityName: string, relTitle: string): string {
  // Lowercase the match so "1080P" and "1080p" don't become two segments.
  const match = (qualityName || '').match(/(\d{3,4}p)/i);
  if (match?.[1]) return match[1].toLowerCase();
  const titleMatch = (relTitle || '').match(/(\d{3,4}p)/i);
  if (titleMatch?.[1]) return titleMatch[1].toLowerCase();
  // 4K / UHD without an explicit 2160p token still counts as a 4K bucket in the UI.
  const blob = `${qualityName || ''} ${relTitle || ''}`;
  if (/\b(4k|uhd)\b/i.test(blob)) return '2160p';
  return 'Unknown';
}

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface ProcessedRelease {
  guid: string;
  title: string;
  indexer: string;
  indexerId: number;
  size: number;
  seeders: number;
  leechers: number;
  quality: string;
  age: number | null;
  protocol: string;
  resolution: string;
  sourceType: string;
  sizeGb: string | null;
  rejected?: boolean;
  rejectionReasons?: string[];
  /** Direct download link — feeds grab-to-library. */
  downloadUrl?: string;
  /** Torrent info hash (lowercased dedup key). May be empty. */
  infoHash?: string;
  /** Tracker type for rows from Settings > Trackers (drives the IPT preference). */
  trackerType?: string;
}

export interface SourceTypeGroup {
  type: string;
  items: ProcessedRelease[];
}

export interface QualitySegment {
  quality: string;
  totalCount: number;
  sourceTypes: SourceTypeGroup[];
}

// ---------------------------------------------------------------------------
// Grouping / transformation
// ---------------------------------------------------------------------------

export function buildQualityGroups(releases: ProcessedRelease[]): QualitySegment[] {
  const grouped: Record<string, Record<string, ProcessedRelease[]>> = {};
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
