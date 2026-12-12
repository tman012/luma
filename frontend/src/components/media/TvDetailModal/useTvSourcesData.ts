/**
 * useTvSourcesData — shared hook for fetching TV releases from the trackers.
 *
 * Extracts the fetch logic previously duplicated between TvSourcesPanel (expanded)
 * and TvMobileSourcesPanel (compact). Both modes now use this single hook.
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import { downloadRelease } from '@/services/sonarrApi';
import { fetchAllResults, type AllResultsRelease, type TrackerStatus } from '@/services/allSourcesApi';
import { classifySourceType } from '@/components/media/sourcesShared';
import type { SourcesTarget } from './types';

export interface TvProcessedRelease {
  guid: string;
  title: string;
  indexer: string;
  indexerId: number;
  size: number;
  seeders: number;
  leechers: number;
  quality: string;
  age: number | null;
  resolution: string;
  sourceType: string;
  sizeGb: string | null;
  rejected?: boolean;
  rejectionReasons?: string[];
  /** Where the release came from. 'arr' = Sonarr (default), 'indexer' = raw indexer sweep. */
  origin?: 'arr' | 'indexer';
  /** Direct download link (indexer rows). Feeds grab-to-library. */
  downloadUrl?: string;
  /** Torrent info hash (lowercased dedup key). May be empty. */
  infoHash?: string;
  /** Protocol — usenet rows can't ride the qBit pipeline. */
  protocol?: string;
  /** Tracker type for rows from Settings > Trackers (drives the IPT preference). */
  trackerType?: string;
  /** Whether the release is a full-season pack or a single episode, parsed from
   *  the title. Drives the season/episode segmentation in the TV sources panel. */
  packType: 'season' | 'episode';
  /** Episode number when packType === 'episode' (null for season packs). */
  packEpisode: number | null;
}

/**
 * Classify a release as a full-season pack or a single episode from its title.
 * A single `SxxEyy` (not part of a range like `S01E01-E10`) is an episode;
 * `1x05` style counts too. Everything else — season packs, complete-series,
 * multi-episode ranges — is treated as a season-scoped pack.
 */
export function detectTvScope(title: string): { packType: 'season' | 'episode'; packEpisode: number | null } {
  const t = title || '';
  // Multi-episode range (S01E01-E10 / S01E01-10 / E01-E10) → season-scoped pack.
  if (/S\d{1,2}\s?E\d{1,3}\s?-\s?E?\d{1,3}/i.test(t) || /\bE\d{1,3}\s?-\s?E\d{1,3}\b/i.test(t)) {
    return { packType: 'season', packEpisode: null };
  }
  // Single SxxEyy (not immediately followed by a range dash).
  const m = t.match(/S\d{1,2}\s?E(\d{1,3})(?!\s?-\s?E?\d)/i);
  if (m) return { packType: 'episode', packEpisode: parseInt(m[1]!, 10) };
  // 1x05 style single episode.
  const m2 = t.match(/\b\d{1,2}x(\d{1,3})\b/i);
  if (m2) return { packType: 'episode', packEpisode: parseInt(m2[1]!, 10) };
  return { packType: 'season', packEpisode: null };
}

function extractResolution(quality: string, title: string): string {
  const combined = `${quality || ''} ${title || ''}`;
  if (/2160p/i.test(combined)) return '2160p';
  if (/\b(4k|uhd)\b/i.test(combined)) return '2160p';
  if (/1080p/i.test(combined)) return '1080p';
  if (/720p/i.test(combined)) return '720p';
  if (/480p/i.test(combined)) return '480p';
  const match = combined.match(/(\d{3,4}p)/i);
  if (match?.[1]) return match[1].toLowerCase();
  return 'Unknown';
}

/** Adapt a raw all-results indexer release into the TvProcessedRelease shape. */
function indexerToProcessed(r: AllResultsRelease): TvProcessedRelease {
  const resolution = extractResolution(r.quality, r.title);
  const sourceType = classifySourceType(`${r.quality} ${r.title}`);
  const sizeGb = r.size ? (r.size / (1024 * 1024 * 1024)).toFixed(2) : null;
  return {
    guid: r.guid,
    title: r.title,
    indexer: r.indexer,
    indexerId: r.indexerId,
    size: r.size,
    seeders: r.seeders,
    leechers: r.leechers,
    quality: r.quality,
    age: null,
    resolution,
    sourceType,
    sizeGb,
    rejected: r.rejected,
    rejectionReasons: r.rejectionReasons,
    origin: 'indexer',
    downloadUrl: r.downloadUrl,
    infoHash: r.infoHash,
    protocol: r.protocol,
    trackerType: r.trackerType,
    ...detectTvScope(r.title),
  };
}

const pad2 = (n: number) => String(n).padStart(2, '0');

/**
 * Tracker queries for a season browse or an episode. A season asks twice:
 * `Title S01` (the season and its episodes) and the bare title, which is
 * what catches multi-season packs ("S01-S05", "Complete") on trackers that
 * match whole words. The results are then kept only if they cover the season.
 */
export function tvIndexerQueries(title: string | undefined, target: SourcesTarget): string[] {
  const q = tvIndexerQuery(title, target);
  if (!q) return [];
  const bare = (title || '').trim();
  return target.type === 'season' && q !== bare ? [q, bare] : [q];
}

/** Whether a release title covers *season*: S01 / S01E05 / 1x05 / Season 1,
 * a range like S01-S05 / S01-05 / Seasons 1-5, or a complete-series pack
 * with no season marker. A title that names only other seasons does not. */
export function coversSeason(title: string, season: number): boolean {
  const t = (title || '').replace(/[._]+/g, ' ');
  let marked = false;
  for (const m of t.matchAll(/\b(?:S|Seasons?\s*)(\d{1,2})\s*(?:-|–|to)\s*(?:S|Season\s*)?(\d{1,2})\b/gi)) {
    marked = true;
    const lo = parseInt(m[1]!, 10), hi = parseInt(m[2]!, 10);
    if (season >= Math.min(lo, hi) && season <= Math.max(lo, hi)) return true;
  }
  const stripped = t.replace(/\b(?:S|Seasons?\s*)\d{1,2}\s*(?:-|–|to)\s*(?:S|Season\s*)?\d{1,2}\b/gi, ' ');
  for (const m of stripped.matchAll(/\bS(\d{1,2})(?:\s?E\d{1,3})*\b|\bSeason\s*(\d{1,2})\b|\b(\d{1,2})x\d{2,3}\b/gi)) {
    marked = true;
    if (parseInt(m[1] ?? m[2] ?? m[3]!, 10) === season) return true;
  }
  if (marked) return false;
  return /\b(complete|collection|all seasons)\b/i.test(t);
}

/** The tracker query for a show: its title plus S01E05 for an episode or S01 for a season. */
export function tvIndexerQuery(title: string | undefined, target: SourcesTarget): string {
  const t = (title || '').trim();
  if (!t) return '';
  if (typeof target.season !== 'number' || !Number.isFinite(target.season)) return t;
  if (target.type === 'season') return `${t} S${pad2(target.season)}`;
  if (typeof target.episode === 'number') return `${t} S${pad2(target.season)}E${pad2(target.episode)}`;
  return t;
}

interface UseTvSourcesDataOptions {
  target: SourcesTarget;
  tmdbId?: number;
  /** Show title — used for the ungated indexer sweep in all-results mode. */
  title?: string;
  /** Show first-air year. Not sent to the indexer sweep (see below). */
  year?: number | null;
  /**
   * Optional plain-text query used ONLY for the ungated indexer / Prowlarr
   * sweep. Sonarr search + grab/rename identity keep using title + tmdbId.
   */
  indexerQuery?: string | null;
}

interface UseTvSourcesDataResult {
  loading: boolean;
  error: boolean;
  releases: TvProcessedRelease[];
  handleGrab: (guid: string, indexerId: number) => Promise<boolean>;
  /** Trackers that were not searched or failed (sign-in, limits). */
  trackers: TrackerStatus[];
  /** Search again, skipping the server's caches. */
  retry: () => void;
}

export function useTvSourcesData({
  target,
  tmdbId,
  title,
  year,
  indexerQuery = null,
}: UseTvSourcesDataOptions): UseTvSourcesDataResult {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [releases, setReleases] = useState<TvProcessedRelease[]>([]);
  // Override search / clear override is an explicit retry: skip server caches.
  const lastQuery = useRef<string | null | undefined>(undefined);
  const [trackers, setTrackers] = useState<TrackerStatus[]>([]);
  // Bumped by Retry: a new search that skips the server's caches.
  const [attempt, setAttempt] = useState(0);
  const lastAttempt = useRef(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    const refresh = (lastQuery.current !== undefined && lastQuery.current !== (indexerQuery ?? null))
      || attempt !== lastAttempt.current;
    lastQuery.current = indexerQuery ?? null;
    lastAttempt.current = attempt;

    async function fetchReleases() {
      setLoading(true);
      setError(false);
      setTrackers([]);
      try {
        // Every release comes from the owner's trackers (the indexer sweep).
        // Plain-text override replaces only this indexer query string. Omit year
        // while overriding so wrong matched metadata does not narrow to zero.
        // TV release names carry SxxEyy (or Sxx for a season), never the
        // first-air year: the year is never sent for TV.
        const override = (indexerQuery || '').trim();
        const queries = override ? [override] : tvIndexerQueries(title, target);
        const indexerYear = null;
        // An answered sweep is an answer even with no rows: only one that failed outright is an error.
        let indexerOk = queries.length > 0;
        let answered = 0;
        const statuses = new Map<string, TrackerStatus>();
        const runs = await Promise.all(queries.map((q) =>
          fetchAllResults(q, 'tv', indexerYear, tmdbId, controller.signal, refresh,
            (t) => t.forEach((x) => statuses.set(x.name, x)))
            .then((rows) => { answered++; return rows; })
            .catch((err: unknown) => {
              if ((err as { name?: string })?.name === 'AbortError') throw err;
              return [] as AllResultsRelease[];
            })));
        if (queries.length && !answered) indexerOk = false;
        const seen = new Set<string>();
        const indexerRaw = runs.flat().filter((r) => {
          const k = r.downloadUrl || r.guid || r.title;
          if (seen.has(k)) return false;
          seen.add(k);
          // The bare-title query also brings other seasons: keep what covers this one.
          return override || target.type !== 'season' || coversSeason(r.title, target.season);
        });
        const found = indexerRaw.map(indexerToProcessed).sort((a, b) => b.seeders - a.seeders);
        if (!cancelled) {
          setReleases(found);
          setTrackers([...statuses.values()]);
          // Only surface an error when we truly have nothing to show.
          if (!indexerOk && found.length === 0) setError(true);
        }
      } catch (err: unknown) {
        const e = err as { name?: string };
        if (e?.name !== 'AbortError' && !cancelled) setError(true);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    fetchReleases();
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [tmdbId, target, title, year, indexerQuery, attempt]);

  const handleGrab = async (
    guid: string,
    indexerId: number,
  ): Promise<boolean> => {
    try {
      const result = await downloadRelease(guid, indexerId, {
        season: target.type === 'season' ? target.season : undefined,
        tmdbId,
      });
      return result.success;
    } catch {
      return false;
    }
  };

  return { loading, error, releases, handleGrab, trackers, retry };
}
