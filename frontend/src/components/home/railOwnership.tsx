/**
 * v180: prod's library ownership on Home's rails. Plex library cards are owned
 * (prod's ratingKey fast path); Trakt cards resolve through prod's batch check
 * (POST /api/check-ownership-batch, read-only) plus movie & TV watchlist IDs
 * (GET /api/home/watchlist-ids) so watchlisted items show a blue orb.
 * v181: as prod, all-owned library rails show no orb; only mixed (Trakt) rails do.
 */
import { useEffect, useState } from 'react';
import { apiFetch } from '@/apiClient';
import { resolveOwnership, mediaKey } from '@/services/ownership';
import { getOrbColor, type OrbColors } from '@/utils/orbColor';
import type { Card } from './homeApi';

export interface CardOwnership {
  owned: boolean;
  ownerType?: 'self' | 'shared';
  inWatchlist?: boolean;
}

const yearOf = (c: Card): number | null => (/^\d{4}$/.test(c.subtitle || '') ? Number(c.subtitle) : null);
const typeOf = (c: Card): 'movie' | 'tv' => (c.type === 'movie' ? 'movie' : 'tv');

/** Ownership known without a request: a Plex library card is in the library. */
export function plexOwned(c: Card): CardOwnership | null {
  // A TMDb card the server marked as in the library (rating_key) is owned too, with no batch check.
  return c.tmdb_id && !c.rating_key ? null : { owned: true, ownerType: 'self' };
}

async function fetchWatchlistSets(): Promise<{ movies: Set<number>; tv: Set<number> }> {
  try {
    const resp = await apiFetch('/api/home/watchlist-ids');
    if (!resp.ok) return { movies: new Set(), tv: new Set() };
    const data = (await resp.json()) as { movies?: unknown[]; tv?: unknown[] };
    const toSet = (arr: unknown) => new Set(
      Array.isArray(arr) ? arr.map(Number).filter(n => Number.isFinite(n) && n > 0) : [],
    );
    return { movies: toSet(data.movies), tv: toSet(data.tv) };
  } catch {
    return { movies: new Set(), tv: new Set() };
  }
}

export function useRailOwnership(cards: Card[]): Record<string, CardOwnership> {
  const [map, setMap] = useState<Record<string, CardOwnership>>({});
  const sig = cards.map(c => c.key).join('|');
  useEffect(() => {
    let cancelled = false;
    const base: Record<string, CardOwnership> = {};
    const toCheck: Card[] = [];
    for (const c of cards) {
      const known = plexOwned(c);
      if (known) base[c.key] = known;
      else if (c.title) toCheck.push(c);
    }
    setMap(base);
    if (toCheck.length === 0) return;
    Promise.all([
      resolveOwnership(toCheck.map(c => ({
        title: c.title, year: yearOf(c), tmdbId: c.tmdb_id ?? null, ratingKey: null, mediaType: typeOf(c),
      }))),
      fetchWatchlistSets(),
    ]).then(([res, wl]) => {
      if (cancelled) return;
      const next = { ...base };
      for (const c of toCheck) {
        const kind = typeOf(c);
        const m = res.get(mediaKey({ title: c.title, year: yearOf(c), mediaType: kind }));
        const inWl = !!(c.tmdb_id && (kind === 'movie' ? wl.movies.has(c.tmdb_id) : wl.tv.has(c.tmdb_id)));
        next[c.key] = { owned: !!m?.owned, ownerType: m?.ownerType, inWatchlist: inWl };
      }
      setMap(next);
    }).catch(() => {});

    const patchKind = (kind: 'movie' | 'tv') => (e: Event) => {
      const d = (e as CustomEvent<{ tmdbId?: number; action?: 'added' | 'removed' }>).detail;
      if (!d?.tmdbId) return;
      const added = d.action !== 'removed';
      setMap(prev => {
        let changed = false;
        const next = { ...prev };
        for (const c of toCheck) {
          if (typeOf(c) === kind && c.tmdb_id === d.tmdbId && next[c.key]) {
            next[c.key] = { ...next[c.key]!, inWatchlist: added };
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    };
    const onMovieWl = patchKind('movie');
    const onTvWl = patchKind('tv');
    window.addEventListener('watchlist-changed', onMovieWl);
    window.addEventListener('tv-watchlist-changed', onTvWl);
    return () => {
      cancelled = true;
      window.removeEventListener('watchlist-changed', onMovieWl);
      window.removeEventListener('tv-watchlist-changed', onTvWl);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig]);
  return map;
}

/** Prod's orb for a card; null until ownership is resolved. */
export function cardOrb(o: CardOwnership | undefined): OrbColors | null {
  return getOrbColor({ isInPlex: o?.owned, isInWatchlist: o?.inWatchlist, ownerType: o?.ownerType, resolved: !!o });
}

export function OwnedOrb({ own }: { own: CardOwnership | undefined }) {
  const orb = cardOrb(own);
  if (!orb) return null;
  const state = own?.owned ? (own.ownerType === 'shared' ? 'shared' : 'owned') : own?.inWatchlist ? 'watchlist' : 'missing';
  return (
    <div className="absolute left-3 top-3" data-owned-orb={state}>
      <span className={`block h-3 w-3 rounded-full ${orb.bg}`} style={{ boxShadow: orb.glow }} />
    </div>
  );
}
