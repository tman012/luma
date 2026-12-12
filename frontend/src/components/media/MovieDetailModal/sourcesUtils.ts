/**
 * sourcesUtils — pure utility functions for movie sources.
 *
 * Extracted from SourcesPanel.tsx so that component files contain only
 * presentation logic and other modules (ExpandedLayout, useMovieSourcesData)
 * don't need to import from a React component file.
 */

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
