/**
 * releaseRecommend — ranking helpers for Sources UI "Recommended" picks.
 *
 * Product UX (resolution → one Recommended per source type → See all):
 *   - pickBestInGroup works for EVERY resolution
 *     including 4K/2160p. Tester no-4K rules apply only to bot grabs, not UX.
 *
 * standard eligibility (matchesStandard) is still used as a ranking preference for
 * non-4K WEB-DL / WEBRip / BLURAY (prefer IPT, prefer x264 over x265). For 4K
 * we still pick a best recommendation — we never refuse to recommend 4K.
 *
 * Remux stays its own source type via classifySourceType; it gets its own
 * Recommended row when present. UX type buckets are REMUX / BLURAY / WEB-DL /
 * Other (WEBRip and junk fold into Other).
 */

/** Minimal release shape both movie + TV ProcessedRelease satisfy. */
export interface ReleaseLike {
  resolution: string;
  sourceType: string;
  title: string;
  quality?: string;
  indexer: string;
  seeders: number;
  guid?: string;
  downloadUrl?: string;
  infoHash?: string;
  /** Settings > Trackers type ('iptorrents', ...), when the row came from one. */
  trackerType?: string;
}

const STANDARD_RESOLUTIONS = new Set(['720p', '1080p']);
/** Frontend classifySourceType labels that map to Radarr standard sources. */
const STANDARD_SOURCE_TYPES = new Set(['WEB-DL', 'BLURAY']);
/** Title/quality tokens that still count as standard sources when bucketing folds WEBRip into Other. */
const STANDARD_SOURCE_BLOB_RE = /\b(?:WEB[ -]?DL|WEBDL|WEB[ -]?RIP|WEBRIP|BLU[ -]?RAY|BLURAY)\b/i;
const X265_RE = /x\.?\s?265|h\.?\s?265|hevc/i;
const IPT_RE = /(^|[^A-Z0-9])(IPT|IPTORRENTS)($|[^A-Z0-9])/i;

/** Stable identity (the same for grab, open and recommended state): indexer rows can have an empty guid. */
export function releaseKey(r: ReleaseLike): string {
  return r.guid || r.downloadUrl || r.infoHash || r.title;
}

export function isIptIndexer(indexer: string): boolean {
  return IPT_RE.test((indexer || '').toUpperCase());
}

/** IPTorrents row: a Settings > Trackers IPTorrents tracker (whatever the
 *  owner named it), or a Prowlarr indexer named IPT / IPTorrents. */
export function isIptRelease(r: Pick<ReleaseLike, 'indexer' | 'trackerType'>): boolean {
  return r.trackerType === 'iptorrents' || isIptIndexer(r.indexer);
}

export function is4KResolution(resolution: string): boolean {
  const r = (resolution || '').toLowerCase();
  return r === '2160p' || r === '4k' || r === 'uhd' || r.includes('2160');
}

/** UI label for a resolution bucket — show "4K" for 2160p. */
export function displayResolution(resolution: string): string {
  if (is4KResolution(resolution)) return '4K';
  return resolution || 'Unknown';
}

function releaseBlob(r: ReleaseLike): string {
  return `${r.quality || ''} ${r.title || ''}`;
}

export function isX265Release(r: ReleaseLike): boolean {
  return X265_RE.test(releaseBlob(r));
}

/**
 * Eligibility mirror of `_matches_standard` (bot / profile rules):
 * - 720p / 1080p only (not 4K/2160p)
 * - WEB-DL / WEBRip / Bluray only (not remux, not cam/hdtv/bdrip, …)
 * - NOT x265 / HEVC / H.265 in title or quality string
 *
 * Used as a ranking preference for non-4K picks — NOT as a gate that hides 4K
 * from the product UI.
 */
export function matchesStandard(r: ReleaseLike): boolean {
  const resolution = (r.resolution || '').toLowerCase();
  if (!STANDARD_RESOLUTIONS.has(resolution)) return false;

  const sourceType = r.sourceType || '';
  if (sourceType === 'REMUX') return false;
  const blob = releaseBlob(r);
  if (/\bREMUX\b/i.test(blob)) return false;

  // Prefer classified WEB-DL/BLURAY; also accept WEBRip (now in Other) via title blob.
  if (!STANDARD_SOURCE_TYPES.has(sourceType) && !STANDARD_SOURCE_BLOB_RE.test(blob)) return false;

  if (X265_RE.test(blob)) return false;

  return true;
}

/**
 * Compare two releases for a single resolution+type bucket.
 * Prefer IPT → (non-4K: standard-eligible / non-x265) → seeders.
 * Higher sort priority = comes first when compare returns negative for (a,b)
 * meaning a should rank above b (same convention as compareStandardRank).
 */
export function compareBucketRank(a: ReleaseLike, b: ReleaseLike): number {
  const ipt = Number(isIptRelease(b)) - Number(isIptRelease(a));
  if (ipt !== 0) return ipt;

  // Non-4K: prefer standard-safe / x264 over x265 when choosing among equals.
  // 4K: still recommend — x265 is common at 4K, so don't penalize it.
  if (!is4KResolution(a.resolution) && !is4KResolution(b.resolution)) {
    const std = Number(matchesStandard(b)) - Number(matchesStandard(a));
    if (std !== 0) return std;
    const x265 = Number(isX265Release(a)) - Number(isX265Release(b));
    if (x265 !== 0) return x265;
  }

  return (b.seeders || 0) - (a.seeders || 0);
}

/** Best release inside an already-scoped group (same res + type). Always picks one if non-empty — including 4K. */
export function pickBestInGroup<T extends ReleaseLike>(releases: T[]): T | null {
  let best: T | null = null;
  for (const r of releases) {
    if (!best || compareBucketRank(r, best) < 0) best = r;
  }
  return best;
}

/**
 * Pin recommended to the front of a list. If it is already in the list, move
 * it to index 0 (deduped). No-op when recommended is null.
 */
export function pinRecommendedFirst<T extends ReleaseLike>(
  list: T[],
  recommended: T | null,
): T[] {
  if (!recommended) return list;
  const key = releaseKey(recommended);
  const rest = list.filter((r) => releaseKey(r) !== key);
  return [recommended, ...rest];
}

export function isSameRelease(a: ReleaseLike, b: ReleaseLike): boolean {
  return releaseKey(a) === releaseKey(b);
}
