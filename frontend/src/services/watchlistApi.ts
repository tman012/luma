/**
 * watchlistApi.ts — Canonical watchlist helpers.
 *
 * Reads and changes the native movie watchlist (movies.db).
 */

import { apiFetch } from '../apiClient';

/** Dispatch after add/remove so Home rails + Watchlist sheets can refresh. */
export function notifyWatchlistChanged(
  detail: { tmdbId: number; action: 'added' | 'removed' },
): void {
  try {
    window.dispatchEvent(new CustomEvent('watchlist-changed', { detail }));
  } catch {
    // ignore
  }
}

export const NATIVE_WATCHLIST_URL = '/api/movies/watchlist';

export async function addToNativeWatchlist(m: { tmdbId: number; title: string; year?: number | null; profileId?: number | null }):
  Promise<{ ok: boolean; error?: string }> {
  try {
    const resp = await apiFetch(NATIVE_WATCHLIST_URL, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tmdb_id: m.tmdbId, title: m.title, ...(m.year ? { year: m.year } : {}),
        ...(m.profileId != null ? { profile_id: m.profileId } : {}) }),
    });
    if (!resp.ok) return { ok: false, error: "Couldn't add" };
    notifyWatchlistChanged({ tmdbId: m.tmdbId, action: 'added' });
    return { ok: true };
  } catch {
    return { ok: false, error: "Couldn't add" };
  }
}

/** Remove a movie from the watchlist. Does not delete the movie. */
export async function removeFromWatchlist(tmdbId: number): Promise<{ ok: boolean; error?: string }> {
  try {
    const resp = await apiFetch(`${NATIVE_WATCHLIST_URL}/${tmdbId}`, { method: 'DELETE' });
    if (!resp.ok && resp.status !== 404) return { ok: false, error: "Couldn't remove" };
    notifyWatchlistChanged({ tmdbId, action: 'removed' });
    return { ok: true };
  } catch {
    return { ok: false, error: "Couldn't remove" };
  }
}
