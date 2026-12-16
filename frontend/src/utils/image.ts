import { getUrlBase, withBase } from '@/urlHelpers';

const TMDB_IMAGE_BASE = 'https://image.tmdb.org/t/p';

type PosterSize = 'w185' | 'w342' | 'w500' | 'w780' | 'original';
type BackdropSize = 'w780' | 'w1280' | 'original';

/**
 * Returns a usable image URL. If the path is already a proxy URL
 * (starts with /api/), returns it as-is. If it's a TMDB path,
 * prepends the TMDB image base.
 */
function resolveImageUrl(
  path: string | undefined | null,
  size: string,
): string | null {
  if (!path) return null;
  // Already a proxy URL — keep it, under the URL base
  if (path.startsWith('/api/')) return withBase(path);
  if (path.startsWith('http')) return tmdbImg(path);
  // TMDB path — through our proxy
  if (path.startsWith('/')) return tmdbProxy(path, size);
  return `${TMDB_IMAGE_BASE}/${size}${path}`;
}

const TMDB_URL = /^https?:\/\/image\.tmdb\.org\/t\/p\/(w\d+|h\d+|original)(\/[^?#]+)$/;

function tmdbProxy(path: string, size: string): string {
  return withBase(`/api/img/tmdb?path=${encodeURIComponent(path)}&size=${encodeURIComponent(size)}`);
}

/**
 * TMDb CDN images load through our /api/img/tmdb proxy, so a browser or network that can't
 * reach image.tmdb.org still gets posters. Anything else is returned as-is.
 */
export function tmdbImg(url: string | undefined | null): string | null {
  if (!url) return null;
  const m = TMDB_URL.exec(url);
  return m ? tmdbProxy(m[2]!, m[1]!) : url;
}

const TVDB_ART = /^https:\/\/artworks\.thetvdb\.com(\/[A-Za-z0-9/_.-]+)$/;

/** A TheTVDB artwork URL through Luma's image proxy (never loaded direct); anything else is null. */
export function tvdbImg(url: string | undefined | null): string | null {
  const m = url ? TVDB_ART.exec(url) : null;
  if (!m || m[1]!.includes('..') || m[1]!.includes('//')) return null;
  return withBase(`/api/img/tmdb?host=tvdb&path=${encodeURIComponent(m[1]!)}`);
}

export function posterUrl(
  path: string | undefined | null,
  size: PosterSize = 'w500',
): string | null {
  return resolveImageUrl(path, size);
}

export function backdropUrl(
  path: string | undefined | null,
  size: BackdropSize = 'original',
): string | null {
  // w780 instead of the multi-MB original, so the popup's
  // backdrop decodes fast enough to reveal with everything else.
  return resolveImageUrl(path, size === 'original' ? 'w780' : size);
}

/** The sharp version of a popup backdrop, which first loads small (w780 / a 780px Plex transcode):
 *  TMDb w1280 (a 390pt phone at 3x is ~1170px wide), Plex 1280x720. Null when the URL is already the sharp one.
 *  The sheet shows the small or seeded art first and crossfades to this once it has decoded. */
export function backdropHiRes(url: string | null | undefined): string | null {
  if (!url) return null;
  let up = url
    .replace(/([?&]size=)w780(?=&|$)/, '$1w1280')
    .replace(/\/t\/p\/w780\//, '/t/p/w1280/');
  if (/\/api\/img\/plex/.test(up)) up = up.replace(/([?&])w=780(&h=439)?(?=&|$)/, (_m, sep) => `${sep}w=1280&h=720`);
  return up === url ? null : up;
}

/** The one backdrop a movie/TV sheet shows: the sharp size (backdropHiRes). */
export function finalBackdropUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  return backdropHiRes(url) ?? url;
}
export function plexArtSize(): [number, number] {
  return [780, 439];
}
export function plexBackdrop(url: string | null | undefined): string | null {
  if (!url) return null;
  // One URL per art: an encoded path (Home's cards) and the raw one (the details) load the same image once.
  url = url.replace(/([?&]url=)(%2F[^&]*)/i, (_m, k: string, v: string) => k + decodeURIComponent(v));
  const [w, h] = plexArtSize();
  return sizedPlexImg(url, w, h);
}

/** The Plex art as the sheet shows it (finalBackdropUrl of plexBackdrop): a tap or a warm-up preloads this exact URL. */
export function plexSheetArt(url: string | null | undefined): string | null {
  return finalBackdropUrl(plexBackdrop(url));
}

/** A clearlogo URL as the popup loads it: w500 (TMDb or Plex), through the TMDb proxy. The logo is the popup's title,
 *  up to ~240 CSS px wide: w300 was 1.25x on a 3x phone and its edges looked soft; w500 is ~2x, short of an original. */
export function logoImg(url: string | null | undefined): string | null {
  if (!url) return null;
  return sizedPlexImg(tmdbImg(url.replace('/t/p/original/', '/t/p/w500/')), 500);
}

/**
 * Requests a resized copy of a Plex-proxied image (/api/img/plex?url=...).
 * Plex serves ~1MB full-res originals by default; for thumbnails and grid
 * cards this appends w/h so the backend transcodes to a much smaller copy.
 * Non-Plex-proxy URLs (TMDb CDN, etc.) are returned unchanged.
 */
export function sizedPlexImg(
  url: string | undefined | null,
  w: number,
  h?: number,
): string | null {
  if (!url) return null;
  const base = getUrlBase();
  const local = base && url.startsWith(`${base}/`) ? url.slice(base.length) : url;
  if (!local.startsWith('/api/img/plex')) return url;
  url = withBase(local);
  if (/[?&]w=/.test(url)) return url; // already sized
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}w=${w}${h ? `&h=${h}` : ''}`;
}

export function formatRuntime(ms: number | undefined | null): string {
  if (!ms) return '';
  const minutes = Math.floor(ms / 60_000);
  const hours = Math.floor(minutes / 60);
  const mins = minutes % 60;
  return hours > 0 ? `${hours}h ${mins}m` : `${mins}m`;
}

/** Plex's own people photos (metadata-static.plex.tv) are multi-MB originals:
 *  load them as a small transcode through the image proxy instead, as wide as the 90 px cast circle (PhoneCastRow)
 *  draws on a 3x phone (120 px was a third of that and looked soft). */
const PLEX_PEOPLE = /^https:\/\/metadata-static\.plex\.tv\/[0-9a-f]\/people\/[0-9a-f]{32}\.(?:jpe?g|png)$/i;
export const CAST_THUMB_W = 270;

export function castThumb(url: string | null | undefined): string | null {
  if (!url) return null;
  if (PLEX_PEOPLE.test(url)) return withBase(`/api/img/plex?url=${encodeURIComponent(url)}&w=${CAST_THUMB_W}`);
  return tmdbImg(url.replace('/t/p/original/', '/t/p/w185/'));
}

/** The Plex art of an owned title the server named by its library path (plex_rating_key/plex_art_path on a TMDb
 *  detail answer, art_path on a Home card): the sheet's backdrop URL (plexBackdrop form), or null for anything
 *  that isn't a library art path. */
export const PLEX_ART_PATH = /^\/library\/metadata\/[0-9]+\/art(?:\/[0-9]+)?$/;
export function plexArtFromPath(path: unknown): string | null {
  return typeof path === 'string' && PLEX_ART_PATH.test(path) ? plexBackdrop(`/api/img/plex?url=${encodeURIComponent(path)}`) : null;
}
