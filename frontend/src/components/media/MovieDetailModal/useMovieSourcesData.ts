/**
 * useMovieSourcesData — the ONE implementation of "search sources for a movie".
 *
 * Used by SourcesPanel (compact + expanded views) and by the ExpandedLayout
 * sources shelf. Every release comes from the owner's trackers (allSourcesApi);
 * the search is bounded by a client-side timeout, so a stalled tracker never
 * reads as an endless spinner.
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import { extractResolution, type ProcessedRelease } from './sourcesUtils';
import { classifySourceType } from '@/components/media/sourcesShared';
import { fetchAllResults, type AllResultsRelease, type TrackerStatus } from '@/services/allSourcesApi';

/** The all-results indexer sweep gets 60s server-side. */
const INDEXER_TIMEOUT_MS = 75_000;
/** How long a search may run before we tell the user it is unusually slow. */
const SLOW_AFTER_MS = 10_000;

interface UseMovieSourcesDataOptions {
  tmdbId?: number;
  title: string;
  year: number | null;
  /**
   * Optional plain-text query used ONLY for the tracker search. The
   * grab/rename identity keeps using title + tmdbId.
   */
  indexerQuery?: string | null;
  /**
   * Skip the search entirely while false. Lets a caller that keeps this hook
   * mounted behind a closed shelf (ExpandedLayout) defer the search until the
   * shelf actually opens.
   */
  enabled?: boolean;
}

interface UseMovieSourcesDataResult {
  loading: boolean;
  error: boolean;
  /** The search was cut off by its client-side timeout rather than refused. */
  timedOut: boolean;
  /** Still loading, and past SLOW_AFTER_MS — the UI should say so. */
  slow: boolean;
  releases: ProcessedRelease[];
  /** Trackers that were not searched or failed (sign-in, limits). */
  trackers: TrackerStatus[];
  /** Search again, skipping the server's caches. */
  retry: () => void;
}

interface SourcesResult {
  releases: ProcessedRelease[];
  trackers: TrackerStatus[];
  /** The search failed — there is nothing to show. */
  failed: boolean;
  timedOut: boolean;
}

/** Adapt a raw all-results indexer release into the ProcessedRelease shape. */
function indexerToProcessed(r: AllResultsRelease): ProcessedRelease {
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
    protocol: r.protocol,
    resolution,
    sourceType,
    sizeGb,
    rejected: r.rejected,
    rejectionReasons: r.rejectionReasons,
    downloadUrl: r.downloadUrl,
    infoHash: r.infoHash,
    trackerType: r.trackerType,
  };
}

/** An abort signal that fires after `ms`, and a way to ask whether it did. */
function deadline(ms: number) {
  const controller = new AbortController();
  let expired = false;
  const timer = setTimeout(() => {
    expired = true;
    controller.abort();
  }, ms);
  return {
    signal: controller.signal,
    clear: () => clearTimeout(timer),
    get expired() {
      return expired;
    },
  };
}

async function loadSources(
  tmdbId: number | undefined,
  title: string,
  year: number | null,
  indexerQuery?: string | null,
  refresh = false,
): Promise<SourcesResult> {
  const clock = deadline(INDEXER_TIMEOUT_MS);
  // Plain-text override replaces only the indexer query string. When overriding,
  // omit year — matched metadata year (often wrong for sports PPVs / fuzzy
  // TMDb hits) turns "aew forbidden door" into "… 2021" and zeroes IPT Sports.
  const indexerTitle = (indexerQuery || '').trim() || title;
  const indexerYear = (indexerQuery || '').trim() ? null : year;
  let trackers: TrackerStatus[] = [];
  try {
    const rows = await fetchAllResults(indexerTitle, 'movie', indexerYear, tmdbId, clock.signal, refresh,
      (t) => { trackers = t; });
    return { releases: rows.map(indexerToProcessed), trackers, failed: false, timedOut: false };
  } catch {
    return { releases: [], trackers, failed: true, timedOut: clock.expired };
  } finally {
    clock.clear();
  }
}

/**
 * In-flight searches, keyed by the movie being searched.
 *
 * Closing and reopening the sources shelf remounts this hook. Without
 * coalescing that starts a SECOND tracker search while the first is still
 * running. Deliberately NOT tied to a consumer's AbortSignal: aborting on
 * unmount would break the shared request for anyone still waiting on it.
 */
const inFlight = new Map<string, Promise<SourcesResult>>();

/** Identity of a search — also what the hook uses to tell searches apart. */
function searchKey(
  tmdbId: number | undefined,
  title: string,
  year: number | null,
  indexerQuery?: string | null,
  refresh = false,
): string {
  const iq = (indexerQuery || '').trim().toLowerCase();
  return `${tmdbId ?? ''}|${title.toLowerCase()}|${year ?? ''}|iq:${iq}${refresh ? '|refresh' : ''}`;
}

function requestSources(
  tmdbId: number | undefined,
  title: string,
  year: number | null,
  indexerQuery?: string | null,
  refresh = false,
): Promise<SourcesResult> {
  const key = searchKey(tmdbId, title, year, indexerQuery, refresh);
  const running = inFlight.get(key);
  if (running) return running;

  const request = loadSources(tmdbId, title, year, indexerQuery, refresh).finally(() => {
    inFlight.delete(key);
  });
  inFlight.set(key, request);
  return request;
}

export function useMovieSourcesData({
  tmdbId,
  title,
  year,
  indexerQuery = null,
  enabled = true,
}: UseMovieSourcesDataOptions): UseMovieSourcesDataResult {
  const [error, setError] = useState(false);
  const [timedOut, setTimedOut] = useState(false);
  const [slow, setSlow] = useState(false);
  const [releases, setReleases] = useState<ProcessedRelease[]>([]);
  const [settledKey, setSettledKey] = useState<string | null>(null);
  const [trackers, setTrackers] = useState<TrackerStatus[]>([]);
  // Bumped by Retry: a new search that skips the server's caches.
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  const base = enabled && title ? searchKey(tmdbId, title, year, indexerQuery) : null;
  const key = base === null ? null : `${base}#${attempt}`;

  // Derived rather than a `loading` state: a state flag only flips once the
  // effect runs, which leaves one painted frame where the panel is enabled,
  // has no rows, and is not "loading" — long enough to flash "No sources
  // found" every time the shelf opens.
  const loading = key !== null && settledKey !== key;
  // Override search / clear override is an explicit retry: skip server caches.
  const lastQuery = useRef<string | null | undefined>(undefined);
  const lastAttempt = useRef(0);

  useEffect(() => {
    if (key === null) return;

    let cancelled = false;
    setError(false);
    setTimedOut(false);
    setSlow(false);
    // Clear rows and the settled marker from any previous search, so a
    // re-search can never leave the panel showing results that no longer
    // belong to it (and so reopening the shelf reads as loading again).
    setReleases([]);
    setTrackers([]);
    setSettledKey(null);

    const slowTimer = setTimeout(() => {
      if (!cancelled) setSlow(true);
    }, SLOW_AFTER_MS);

    const refresh = (lastQuery.current !== undefined && lastQuery.current !== (indexerQuery ?? null))
      || attempt !== lastAttempt.current;
    lastQuery.current = indexerQuery ?? null;
    lastAttempt.current = attempt;
    requestSources(tmdbId, title, year, indexerQuery, refresh)
      .then((result) => {
        if (cancelled) return;
        setReleases(result.releases);
        setTrackers(result.trackers);
        setError(result.failed);
        setTimedOut(result.timedOut);
        setSettledKey(key);
      })
      .catch(() => {
        if (cancelled) return;
        setError(true);
        setSettledKey(key);
      })
      .finally(() => clearTimeout(slowTimer));

    return () => {
      cancelled = true;
      clearTimeout(slowTimer);
    };
  }, [key, tmdbId, title, year, indexerQuery, attempt]);

  return { loading, error, timedOut, slow: loading && slow, releases, trackers, retry };
}
