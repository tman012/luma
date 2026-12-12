/** Which episodes are in the library, for the season and episode dots. A null map is "unknown" (Plex didn't answer):
 *  it shows as neither owned nor missing. */
import type { OwnershipMap } from '@/services/sonarrApi';

const OWNED = '#4ade80', PARTIAL = '#fbbf24', MISSING = '#ef4444', UNKNOWN = '#9ca3af';

export interface SeasonCount { owned: number; total: number }

export function episodeKey(season: number, episode: number): string {
  return `s${season}e${episode}`;
}

/** Owned and total episodes per season number; empty while ownership is unknown. */
export function computeSeasonOwnership(
  seasons: { season_number: number; episode_count?: number; episodes: { episode_number: number }[] }[],
  ownership: OwnershipMap | null,
): Record<number, SeasonCount> {
  const result: Record<number, SeasonCount> = {};
  if (!ownership) return result;
  for (const season of seasons) {
    let owned = 0;
    if (season.episodes.length > 0) {
      for (const ep of season.episodes) {
        if (ownership[episodeKey(season.season_number, ep.episode_number)]?.owned) owned++;
      }
      result[season.season_number] = { owned, total: season.episodes.length };
    } else {
      // Light seasons (no episode rows yet): count ownership keys + TMDb count
      const prefix = `s${season.season_number}e`;
      for (const key of Object.keys(ownership)) {
        if (key.startsWith(prefix) && ownership[key]?.owned) owned++;
      }
      result[season.season_number] = { owned, total: season.episode_count || owned };
    }
  }
  return result;
}

export function seasonDot(count: SeasonCount | undefined): string {
  if (!count) return UNKNOWN;
  if (count.owned === 0) return MISSING;
  return count.owned === count.total ? OWNED : PARTIAL;
}

export function episodeDot(ownership: OwnershipMap | null, season: number, episode: number): string {
  if (!ownership) return UNKNOWN;
  return ownership[episodeKey(season, episode)]?.owned ? OWNED : MISSING;
}
