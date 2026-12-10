import { apiFetch } from '../apiClient';
/**
 * Search API layer — mirrors /web search behavior exactly.
 *
 * Endpoints used:
 *   GET  /api/library/search?q=...       → owned Plex results (movies + tv_shows + people)
 *   GET  /search?q=...&type=all          → TMDb external results (movies + tv_shows + people)
 *   POST /api/imdb/votes                 → batch IMDb vote counts for sorting
 *   GET  /api/check-ownership            → single ownership check on click
 *   POST /api/check-ownership-batch      → batch ownership for person filmography
 *   GET  /api/tmdb/person_by_id/:id/credits → person filmography
 */

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface SearchMovie {
  rating_key?: number;
  title: string;
  year: number | null;
  poster_url?: string | null;
  poster_path?: string | null;
  backdrop_url?: string | null;
  /** v341k: an owned row's Plex art path (the server's, proxy pattern only): the sheet's art from the tap. */
  art_path?: string | null;
  backdrop_path?: string | null;
  clearlogo_url?: string | null;
  library_name?: string;
  libraries?: string[];
  added_date?: string | null;
  tmdb_id?: number;
  id?: number; // TMDb ID
  imdb_id?: string;
  media_type?: 'movie' | 'tv';
  release_date?: string;
  first_air_date?: string;
  overview?: string;
  vote_average?: number;
  vote_count?: number;
  name?: string; // TV show name from TMDb
  popularity?: number;
  /** TMDb cross-type relevance position from /search — lower is more relevant. */
  relevance_rank?: number;
  /** v301: an owned row's TMDb title when it differs (ranked by either). */
  alt_title?: string;
  // enriched fields
  isOwned?: boolean;
}

export interface SearchPerson {
  id?: number; // TMDb person ID
  plex_actor_id?: number;
  name: string;
  role?: string;
  known_for_department?: string;
  popularity?: number;
  profile_url?: string | null;
  profile_path?: string | null;
  thumb?: string | null;
}

export interface PersonCredit {
  tmdb_id: number;
  title: string;
  year: number | null;
  rating: number | null;
  vote_count: number;
  poster_url: string | null;
  media_type: 'movie' | 'tv';
  imdb_id: string;
  imdb_votes?: number;
  isOwned?: boolean;
  rating_key?: number;
}

export interface SearchResults {
  /** v301: every title, owned or not, best match first (services/searchRank). */
  ranked?: SearchMovie[];
  owned: SearchMovie[];
  unowned: SearchMovie[];
  ownedPeople: SearchPerson[];
  unownedPeople: SearchPerson[];
  /** TMDb answered 429 recently, so new titles may be missing. */
  rateLimited?: boolean;
  /** v215: both the library and TMDb requests failed (the palette shows "Couldn't search"). */
  failed?: boolean;
}

/** Shown instead of "No results" while TMDb is rate limiting us. */
export const TMDB_BUSY_TEXT = 'TMDB is busy. Try again in a minute.';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

import { posterUrl as tmdbPosterUrl, tmdbImg, backdropUrl as tmdbBackdrop, finalBackdropUrl, plexSheetArt, plexArtFromPath } from '@/utils/image';
import { rankTitles } from '@/services/searchRank';
import { openWhenReady, resetWarmGroup, scheduleWarm, startSearchWarms, warmDetail } from '@/services/modalPrefetch';

function titleKey(title: string, year: number | string | null | undefined): string {
  return `${(title || '').toLowerCase()}_${year || ''}`;
}

function getPosterUrl(item: SearchMovie): string | null {
  if (item.poster_url) return tmdbImg(item.poster_url);
  return tmdbPosterUrl(item.poster_path, 'w342');
}

/** A person's photo: Plex/TMDb URL, else their TMDb profile path. */
function getProfileUrl(person: SearchPerson): string | null {
  if (person.profile_url) return tmdbImg(person.profile_url);
  return tmdbPosterUrl(person.profile_path, 'w185') || (person.thumb ? person.thumb : null);
}

function getTitle(item: SearchMovie): string {
  return item.title || item.name || '';
}

function getYear(item: SearchMovie): number | null {
  if (item.year) return item.year;
  const dateStr = item.release_date || item.first_air_date;
  if (dateStr) {
    const y = parseInt(dateStr.substring(0, 4), 10);
    return isNaN(y) ? null : y;
  }
  return null;
}

// ---------------------------------------------------------------------------
// performSearch — parallel library + TMDb, dedup, TMDb relevance order
//
// Ordering is TMDb's, preserved end to end. This used to re-sort everything by
// IMDb vote count once an /api/imdb/votes round-trip came back, which is a pure
// popularity sort with no relevance term: searching "Superman" ranked "Batman v
// Superman" first (790k votes vs 406k). It also made the list visibly reshuffle
// a beat after rendering. The vote counts were never displayed — they existed
// only to drive that sort — so the whole round-trip is gone.
// ---------------------------------------------------------------------------

export async function performSearch(
  query: string,
  signal?: AbortSignal,
): Promise<SearchResults> {
  // Parallel fetch: library (owned) + TMDb (external)
  let misses = 0;
  const miss = (e: unknown) => {
    if ((e as { name?: string })?.name !== 'AbortError') misses += 1;
    return { movies: [], tv_shows: [], people: [] };
  };
  const [libraryData, tmdbData] = await Promise.all([
    apiFetch(`/api/library/search?q=${encodeURIComponent(query)}`, { signal }).then((r) => r.json()).catch(miss),
    apiFetch(`/search?q=${encodeURIComponent(query)}&type=all`, { signal }).then((r) => r.json()).catch(miss),
  ]);

  // -- Owned results (from Plex) --
  const ownedMovies: SearchMovie[] = (libraryData.movies ?? []).map(
    (m: SearchMovie) => ({ ...m, media_type: 'movie' as const, isOwned: true }),
  );
  const ownedTV: SearchMovie[] = (libraryData.tv_shows ?? []).map(
    (s: SearchMovie) => ({ ...s, media_type: 'tv' as const, isOwned: true }),
  );
  const ownedAll = [...ownedMovies, ...ownedTV];

  // Owned titles by title+year and by TMDb id: a TMDb row for an owned title is dropped, and its popularity and
  // relevance go to the owned row (v301), so the owned title ranks where TMDb would put it.
  const ownedByKey = new Map(ownedAll.map((o) => [`${o.media_type}|${titleKey(getTitle(o), getYear(o))}`, o] as const));
  const ownedById = new Map(ownedAll.filter((o) => o.tmdb_id).map((o) => [`${o.media_type}|${o.tmdb_id}`, o] as const));
  const ownedTwin = (m: SearchMovie) => ownedById.get(`${m.media_type}|${m.id}`) ?? ownedByKey.get(`${m.media_type}|${titleKey(getTitle(m), getYear(m))}`);
  const notOwned = (m: SearchMovie) => {
    const o = ownedTwin(m);
    if (!o) return true;
    if (!o.alt_title && getTitle(m) && getTitle(m) !== getTitle(o)) o.alt_title = getTitle(m);
    // The row's own TMDb id when the library index had none: a Plex key that has since gone still opens from TMDb.
    if (!o.tmdb_id && m.id) o.tmdb_id = m.id;
    if (o.vote_count == null && m.vote_count != null) o.vote_count = m.vote_count;
    if (o.popularity == null && m.popularity != null) o.popularity = m.popularity;
    if (m.relevance_rank != null && (o.relevance_rank == null || m.relevance_rank < o.relevance_rank)) o.relevance_rank = m.relevance_rank;
    return false;
  };

  // -- Unowned results (from TMDb), filtering out already-owned --
  const tmdbMovies: SearchMovie[] = (tmdbData.movies ?? [])
    .map((m: SearchMovie) => ({ ...m, media_type: 'movie' as const }))
    .filter(notOwned);
  const tmdbTV: SearchMovie[] = (tmdbData.tv_shows ?? [])
    .map((s: SearchMovie) => ({ ...s, media_type: 'tv' as const }))
    .filter(notOwned);

  // v301: one ranking for every title, owned or not: how well the title fits the query, then popularity
  // (services/searchRank). Loose library matches (the typo-tolerant index answers "The Boy" for "the box") are
  // dropped when anything fits. `ranked` is the one list; owned/unowned keep that order for the older layouts.
  const ranked = rankTitles(query, [...ownedAll, ...tmdbMovies, ...tmdbTV]);
  const owned = ranked.filter((m) => m.isOwned);
  const unowned = ranked.filter((m) => !m.isOwned);

  // -- People: Plex-owned vs TMDb-unowned, sorted by popularity --
  const ownedPeople: SearchPerson[] = libraryData.people ?? [];
  const ownedPeopleNames = new Set(
    ownedPeople.map((p: SearchPerson) => p.name.toLowerCase()),
  );
  const unownedPeople: SearchPerson[] = (tmdbData.people ?? [])
    .filter((p: SearchPerson) => !ownedPeopleNames.has(p.name.toLowerCase()))
    .sort((a: SearchPerson, b: SearchPerson) => {
      // Images first, then by popularity DESC
      const aHasImg = a.profile_path || a.profile_url ? 1 : 0;
      const bHasImg = b.profile_path || b.profile_url ? 1 : 0;
      if (aHasImg !== bHasImg) return bHasImg - aHasImg;
      return (b.popularity ?? 0) - (a.popularity ?? 0);
    });

  return { ranked, owned, unowned, ownedPeople, unownedPeople, rateLimited: !!tmdbData.rate_limited, failed: misses === 2 };
}

// ---------------------------------------------------------------------------
// checkOwnership — single item, used on click
// ---------------------------------------------------------------------------

export async function checkOwnership(
  title: string,
  year?: number | null,
  tmdbId?: number,
  imdbId?: string,
): Promise<{ owned: boolean; movie?: any }> {
  const params = new URLSearchParams();
  params.set('title', title);
  if (year) params.set('year', String(year));
  if (tmdbId) params.set('tmdb_id', String(tmdbId));
  if (imdbId) params.set('imdb_id', imdbId);
  const resp = await apiFetch(`/api/check-ownership?${params}`);
  return resp.json();
}

// ---------------------------------------------------------------------------
// fetchPersonCredits — filmography for a TMDb person
// ---------------------------------------------------------------------------

export async function fetchPersonCredits(
  tmdbPersonId: number,
): Promise<{ credits: PersonCredit[]; person: { name: string; profile_url: string | null } }> {
  const resp = await apiFetch(`/api/tmdb/person_by_id/${tmdbPersonId}/credits`);
  return resp.json();
}

// ---------------------------------------------------------------------------
// batchCheckOwnership — for person filmography
// ---------------------------------------------------------------------------

export async function batchCheckOwnership(
  payload: {
    movies?: { title: string; year?: number | null; tmdb_id?: number }[];
    tv?: { title: string; year?: number | null; tmdb_id?: number; tvdb_id?: number; imdb_id?: string }[];
    use_media_paths?: boolean;
  },
): Promise<Record<string, { owned: boolean; rating_key?: number }>> {
  const resp = await apiFetch('/api/check-ownership-batch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  return data.results ?? {};
}

// ---------------------------------------------------------------------------
// Re-export helpers for use in components
// ---------------------------------------------------------------------------

/** Warm a result's detail popup colors (hover, focus, tap), with the same
 *  ids the popup will be opened with. */
/** The ids a result's popup opens (and is warmed) with. */
/** Home's ids (MinimalHomePage openDetail): a known TMDb id opens by that id alone, else the Plex key. */
export function openIds(tmdb: unknown, rk: unknown, _kind?: 'movie' | 'tv'): { ratingKey?: number; tmdbId?: number } {
  const t = Number(tmdb) || undefined;
  // An owned show also carries its Plex key (the Home card's path): the sheet opens over the Plex art, and a slow or
  // failing TMDb still reveals at the art deadline instead of waiting or erroring.
  // An owned movie too: its Plex art loads with TMDb's from the tap, so a slow TMDb never leaves it without art.
  if (t && Number(rk)) return { ratingKey: Number(rk), tmdbId: t };
  if (t) return { ratingKey: undefined, tmdbId: t };
  const k = Number(rk) || undefined;
  return { ratingKey: k, tmdbId: undefined };
}
export function resultIds(item: SearchMovie): { kind: 'movie' | 'tv'; ratingKey?: number; tmdbId?: number } {
  return { kind: item.media_type === 'tv' ? 'tv' : 'movie',
    // A row the server gave a Plex key (library search: rating_key + art_path) opens as Home's card does, Plex art
    // requested at the tap, even before ownership is merged in (Tester PREP d704a3db: phone search waited on TMDb).
    ...openIds(item.tmdb_id || item.id, item.isOwned || (item.rating_key && item.art_path) ? item.rating_key : undefined, item.media_type === 'tv' ? 'tv' : 'movie') };
}

/** The backdrops a row's sheet may show, as the sheet loads them: TMDb's, and an owned title's Plex art. */
export function resultArt(item: SearchMovie): (string | null)[] {
  const { ratingKey } = resultIds(item);
  // Owned: its Plex art is the art (TMDb's only when Plex has none), so only that one is requested.
  const plex = !ratingKey ? null
    : finalBackdropUrl(plexArtFromPath(item.art_path))
      ?? (item.backdrop_url?.includes('/api/img/plex') ? plexSheetArt(item.backdrop_url) : null);
  return plex ? [plex] : [item.backdrop_path ? finalBackdropUrl(tmdbBackdrop(item.backdrop_path)) : null];
}

function warmResult(item: SearchMovie, opts?: { images?: boolean; ratings?: boolean; search?: boolean }): Promise<void> {
  const { kind, ratingKey, tmdbId } = resultIds(item);
  return warmDetail(kind, ratingKey, tmdbId, { ...opts, art: resultArt(item) }).catch(() => {});
}

/** A result tap opens its popup exactly like a Home card tap (MinimalHomePage openCard): openWhenReady with
 *  the tapped element, then `open`. The search UI stays mounted under the sheet; `onClosed` runs when the
 *  sheet closes (MOTION.md §3). */
export function openResult(item: SearchMovie, el: HTMLElement | null | undefined, open: () => void,
  onClosed?: () => void): Promise<void> {
  const { kind, ratingKey, tmdbId } = resultIds(item);
  if (!ratingKey && !tmdbId) return Promise.resolve();
  return openWhenReady(kind, ratingKey, tmdbId, el ?? null, open, onClosed, resultArt(item));
}

/** Search warms what's on screen once the results settle (SEARCH_WARM_DEBOUNCE_MS without a change): the top
 *  rows in the viewport fully (details, ratings, backdrop, logo), the next ones' details only, through Home's
 *  4-at-a-time queue. Returns a cancel: a new result set cancels the pending warm-ups. */
export const WARM_FULL_ROWS = 4;
export const WARM_META_ROWS = 10;
export const SEARCH_WARM_DEBOUNCE_MS = 250;
export const SEARCH_WARM_GROUP = 'search';

/** The row attribute that lets the warm-up see which results are on screen. */
export function resultWarmKey(item: SearchMovie): string {
  const { kind, ratingKey, tmdbId } = resultIds(item);
  return `${kind}:${ratingKey ?? ''}:${tmdbId ?? ''}`;
}

function onScreen(items: SearchMovie[]): SearchMovie[] {
  if (typeof document === 'undefined') return items;
  const vh = window.innerHeight, vw = window.innerWidth;
  let marked = false;
  const seen = items.filter((item) => {
    const el = Array.from(document.querySelectorAll('[data-warm-key]')).find((e) => e.getAttribute('data-warm-key') === resultWarmKey(item));
    if (!el) return false;
    marked = true;
    const r = el.getBoundingClientRect();
    return r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw;
  });
  return marked ? seen : items;
}

function warmResults(items: SearchMovie[]): () => void {
  let cancels: (() => void)[] = [];
  const t = window.setTimeout(() => {
    resetWarmGroup(SEARCH_WARM_GROUP);
    startSearchWarms();
    cancels = onScreen(items.slice(0, WARM_META_ROWS)).map((item, i) => {
      const full = i < WARM_FULL_ROWS;
      const key = `search:${resultWarmKey(item)}:${full ? 'full' : 'meta'}`;
      return scheduleWarm(key, () => warmResult(item, { images: full, ratings: full, search: true }), SEARCH_WARM_GROUP);
    });
  }, SEARCH_WARM_DEBOUNCE_MS);
  return () => { window.clearTimeout(t); cancels.forEach((c) => c()); };
}

export { warmResult, warmResults, getPosterUrl, getProfileUrl, getTitle, getYear, titleKey };
