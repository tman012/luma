/** Main screen: the phone-first Home (#11). */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router';
import { useAuth } from '@/contexts/AuthContext';
import { useBodyScroll } from '@/hooks/useBodyScroll';
import { usePullToRefresh } from '@/hooks/usePullToRefresh';
import { FONT, NAVY_BG } from '@/components/start/StartUI';
import { assetUrl } from '@/urlHelpers';
import { HomeRails, WYM_RAIL_ID, cardArt, cardIds, cardColorsOf, cardLogoOf, railCss } from '@/components/home/Rails';
import { StartupLoading } from '@/components/start/StartupLoading';
import { releaseSplash, splashActive } from '@/startup/splash';
import { runHomeGateRetrying } from '@/startup/homeGate';
import { RailGate } from '@/startup/railGate';
import { decodeAll, firstScreenImages } from '@/startup/decode';
import { img } from '@/components/home/homeApi';
import { backdropUrl as tmdbBackdrop, finalBackdropUrl, logoImg } from '@/utils/image';
import { openWhenReady } from '@/services/modalPrefetch';
import { localArt, parseWlImages, setLocalArt } from '@/services/localArt';
import { useModalHost, type MediaSeed } from '@/contexts/ModalHostContext';
import type { Card } from '@/components/home/homeApi';
import { LUMA_BLUE } from '@/ui/lumaButton';
import { dismissMissing, fetchHome, type HomeData } from '@/components/home/homeApi';
import { JarvisButton } from '@/features/jarvis/JarvisButton';
import { DismissMissingSheet } from '@/features/home/DismissMissingSheet';
import { removeFromWatchlist } from '@/services/watchlistApi';
import { UserMenu } from '@/components/nav/UserMenu';
import { openSearch } from '@/components/search/SearchHost';
import { HomePills } from '@/components/home/HomePills';
import { MobilePushBanner } from '@/components/mobile/MobilePushBanner';
import { SetupChecklist } from '@/components/home/SetupChecklist';

export function HomePage() {
  const { authenticated, loading, needsStart, startInProgress, pinUnlock, user, implicit, logout } = useAuth();
  const navigate = useNavigate();
  useBodyScroll(true);
  const [busy, setBusy] = useState(false);
  const [data, setData] = useState<HomeData | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [slow, setSlow] = useState(false);
  const shown = useRef(false);
  // Startup: every rail's art decodes before the splash hands off; a rail not ready by then stays collapsed (startup/railGate).
  const railGate = useRef<RailGate | null>(null);
  if (!railGate.current) railGate.current = new RailGate(!splashActive());
  const modals = useModalHost();
  // v254 What you're missing: prod's long-press dismiss (MobileHomePage confirmDismissMissing).
  const [dismissTarget, setDismissTarget] = useState<Card | null>(null);
  const [wymOverride, setWymOverride] = useState<Card[] | null>(null);
  // Long-press remove on the Home Watchlist rail (owner only).
  const [removeWatchlistTarget, setRemoveWatchlistTarget] = useState<Card | null>(null);
  // Phone rails: the popup starts opening on the tap (loading/sheetPresent.ts); its details reveal into it.
  const openCard = (c: Card, el?: HTMLElement | null) => {
    const { kind, ratingKey, tmdbId } = cardIds(c);
    // wl-images: a Watchlist rail card's stored images (the sheet uses them; phones get the server's phone copies).
    if (c.wl_images) setLocalArt(kind, tmdbId, parseWlImages(c.wl_images));
    const local = c.wl_images ? localArt(kind, tmdbId)?.backdrop : null;
    void openWhenReady(kind, ratingKey, tmdbId, el ?? null, () => openDetail(modals, c), undefined, local ? [local] : cardArt(c), cardLogoOf(c, kind, tmdbId), cardColorsOf(c, ratingKey));
  };

  const ready = !loading && authenticated && !startInProgress;
  // v259: the original app's (1b4ea74) pull-to-refresh (AuthenticatedHomePage.tsx:815-819), phones only.
  const handleHomeRefresh = useCallback(() => {
    // Visual feedback first; soft refetch isn't on fetchHome.
    window.setTimeout(() => window.location.reload(), 420);
  }, []);
  const { pullPx, refreshing: ptrRefreshing, progress: ptrProgress } = usePullToRefresh(handleHomeRefresh, ready);
  useEffect(() => {
    if (!ready) return;
    let alive = true;
    const keep = shown.current;
    // A first load starts empty. A later run (a retry that already had rows)
    // keeps what is on screen. It does not blank the page for a background refetch.
    if (!keep) {
      setFailed(false);
      setSlow(false);
      setData(null);
      setWymOverride(null);
    }
    // One request returns every ready rail (the server drops a failed or slow one at 6 s). The first posters decode
    // before Home shows, so they don't fill in after the swap. Later (a Retry, a resize) the first load holds at most
    // POSTER_HOLD_MS for them. On startup Home renders under the splash (held at opacity 0) and the splash waits for
    // every rail's art, below the fold included (startup/railGate), up to its hard cap; a rail not ready by the handoff
    // stays collapsed and fades in on its own. Only after every try has timed out or failed does a first load give way
    // to Retry (a late answer from a try that was given up is dropped).
    const splash = !keep && splashActive();
    // A load that times out or errors is tried again (startup/homeGate: 3 tries, a short pause between) before Home
    // says it can't reach Plex; the loading screen stays up meanwhile. Each try gets the full cap: the splash's own
    // 7 s hard cap hands the page over to the same loading screen, it no longer ends the load.
    const gate = runHomeGateRetrying(() => ({
      load: fetchHome,
      urls: d => (splash ? [] : firstPosterUrls(d, window.innerWidth)),
      decode: decodeAll,
      capMs: SKELETON_TIMEOUT_MS,
      holdMs: POSTER_HOLD_MS,
    }));
    void gate.promise.then(r => {
      if (!alive) return;
      if (r.reason === 'ready') { shown.current = true; setData(r.data); }
      else if (r.reason === 'timeout') { if (!keep) setSlow(true); }
      else { shown.current = true; if (!keep) setFailed(true); }
    });
    return () => { alive = false; gate.cancel(); };
  }, [ready, attempt]);

  // Keep the Home Watchlist rail immediately in sync whenever a movie is added or removed.
  useEffect(() => {
    if (!ready) return;
    let alive = true;
    const onWatchlistChanged = (e: Event) => {
      const detail = (e as CustomEvent<{ tmdbId?: number; action?: 'added' | 'removed' }>).detail;
      if (detail?.action === 'removed' && detail.tmdbId) {
        const tid = detail.tmdbId;
        setData(prev => {
          if (!prev || !Array.isArray(prev.rails)) return prev;
          return {
            ...prev,
            rails: prev.rails.map(r => (
              r && r.id === 'watchlist'
                ? { ...r, items: r.items.filter(c => c.tmdb_id !== tid) }
                : r
            )),
          };
        });
      }
      // Silently refresh Home in the background so added items appear and removed rails top up past 25.
      void fetchHome().then(fresh => {
        if (alive && fresh && fresh.plex !== false) setData(fresh);
      }).catch(() => {});
    };
    window.addEventListener('watchlist-changed', onWatchlistChanged);
    return () => {
      alive = false;
      window.removeEventListener('watchlist-changed', onWatchlistChanged);
    };
  }, [ready]);

  const bootSettled = !!data || failed || slow || (!loading && !authenticated);
  // The first screen is on the page (rows, a truthful error, a sign-in redirect): the splash hands off into Home's logo.
  useLayoutEffect(() => {
    if (bootSettled) {
      const gate = railGate.current!;
      void releaseSplash({
        images: () => firstScreenImages(), ready: () => gate.whenReady(), onHandoff: () => gate.close(),
        target: () => document.querySelector<HTMLElement>('[data-splash-target]'),
      });
    }
  }, [bootSettled]);

  if (loading && !data) return <StartupLoading />;
  if (!authenticated) return <Navigate to={needsStart ? '/start' : pinUnlock ? '/unlock' : '/login'} replace />;
  if (startInProgress) return <Navigate to="/start" replace />;

  const confirmDismiss = async () => {
    const card = dismissTarget;
    setDismissTarget(null);
    if (!card?.tmdb_id) return;
    const tid = card.tmdb_id;
    const base = wymOverride ?? data?.rails.find(r => r.id === WYM_RAIL_ID)?.items ?? [];
    setWymOverride(base.filter(c => c.tmdb_id !== tid));
    try {
      const result = await dismissMissing(tid);
      if (result.ok) setWymOverride(result.items);
    } catch {
      // Keep the optimistic removal.
    }
  };

  const confirmRemoveWatchlist = async () => {
    const card = removeWatchlistTarget;
    setRemoveWatchlistTarget(null);
    if (!card?.tmdb_id) return;
    await removeFromWatchlist(card.tmdb_id);
  };

  const signOut = async () => {
    setBusy(true);
    await logout();
    navigate('/login', { replace: true });
  };

  // Home has only the logo and the avatar; the avatar menu holds Settings (admins) and Sign out.
  const menu = (size: number, prodTrigger = false) => !implicit ? (
    <UserMenu name={user?.name || ''} admin={!!user?.is_admin} busy={busy} onSignOut={signOut} size={size}
      prodTrigger={prodTrigger} />
  ) : <span style={{ width: size, flexShrink: 0 }} />;

  // Startup and a full document refresh have no rows yet: the navy loading screen, not skeletons.
  if (!data && !failed && !slow) return <StartupLoading />;

  // v259 (Taylor): the phone header is the original app's (1b4ea74) TopBar (AuthenticatedHomePage.tsx:394-428) and the page
  // shell around it (:979-1077): a solid fixed bar outside the page wrapper, content 16 px below it, 48 px at the end.
  return (
    <>
      <div
        style={{
          ...page,
          position: 'relative',
          transform: pullPx > 0 ? `translateY(${pullPx}px)` : undefined,
          transition: pullPx > 0 || ptrRefreshing ? 'none' : 'transform 180ms ease-out',
        }}
        data-step="home"
      >
        <style>{railCss}</style>
        {/* Pull-to-refresh indicator: Luma purple spinner (prod :991-1025) */}
        {(pullPx > 0 || ptrRefreshing) && (
          <div
            aria-hidden={!ptrRefreshing}
            aria-busy={ptrRefreshing || undefined}
            data-testid="ptr-indicator"
            style={{
              position: 'absolute',
              top: 'calc(56px + env(safe-area-inset-top, 0px) - 8px)',
              left: 0,
              right: 0,
              height: 40,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              zIndex: 2,
              pointerEvents: 'none',
              opacity: ptrRefreshing ? 1 : Math.max(0.25, ptrProgress),
            }}
          >
            <div
              style={{
                width: 26,
                height: 26,
                borderRadius: '50%',
                border: '3px solid hsla(280, 85%, 65%, 0.22)',
                borderTopColor: 'hsla(280, 90%, 68%, 1)',
                boxShadow: '0 0 12px hsla(280, 90%, 55%, 0.35)',
                animation: (ptrRefreshing || ptrProgress >= 1)
                  ? 'luma-ptr-spin 0.75s linear infinite'
                  : undefined,
                transform: ptrRefreshing ? undefined : `rotate(${pullPx * 2.4}deg)`,
              }}
            />
          </div>
        )}
        <div data-shift-root>
          <div style={phoneContent}>
            {/* Prod's first rail title sits right at the 16 px gap under the bar: drop the rails' 28 px top margin on the first one. */}
            <style>{phoneFirstRailCss}</style>
            {/* v280: MobilePushBanner — permission + push subscribe on the phone Home. */}
            <MobilePushBanner />
            <div style={{ padding: '0 16px', marginBottom: 8 }}><SetupChecklist owner={!!user?.is_admin && !implicit} /></div>
            <main data-phone-rails>
              {homeView(
                withMissing(data, wymOverride),
                failed || slow,
                () => setAttempt(a => a + 1),
                openCard,
                setDismissTarget,
                user?.is_admin ? setRemoveWatchlistTarget : undefined,
                railGate.current!,
              )}
            </main>
            {/* v259 Tester LOW: prod's last rail keeps its 28 px bottom margin (Rail <section style={{ marginBottom: 28 }}>,
                AuthenticatedHomePage.tsx:272) above the 48 px spacer; Luma's rails have top margins only. */}
            <div style={{ height: 28 }} data-testid="phone-last-rail-gap" />
            <div style={{ height: 48 }} />
          </div>
        </div>
      </div>
      <style>{`@keyframes luma-ptr-spin { to { transform: rotate(360deg); } }`}</style>
      {dismissTarget && (
        <DismissMissingSheet
          item={{ title: dismissTarget.title, year: dismissTarget.subtitle || null }}
          onConfirm={() => { void confirmDismiss(); }}
          onClose={() => setDismissTarget(null)}
        />
      )}
      {removeWatchlistTarget && (
        <DismissMissingSheet
          item={{ title: 'Remove from Watchlist?' }}
          ariaLabel="Remove from Watchlist"
          kicker={null}
          centered
          confirmLabel="Remove"
          confirmBackground={LUMA_BLUE}
          onConfirm={() => { void confirmRemoveWatchlist(); }}
          onClose={() => setRemoveWatchlistTarget(null)}
        />
      )}
      {/* TopBar: z 50 (prod) */}
      <header style={phoneBar} data-testid="phone-header">
        <div style={phoneRow}>
          <img src={assetUrl(PHONE_LOGO_SRC)} alt="Luma" style={phoneLogo} draggable={false} data-testid="phone-logo" data-splash-target="" data-splash-art={PHONE_LOGO_ART} />
          <div style={{ flex: 1 }} />
          {user?.is_admin && !implicit && <JarvisButton style={{ ...searchBtn, marginRight: 0 }} />}
          <button type="button" style={searchBtn} aria-label="Search" onClick={openSearch} data-testid="search-button">
            <ProdSearchIcon />
          </button>
          {menu(42, true)}
        </div>
      </header>
    </>
  );
}

/** The server's 6 s rail budget (app/home_rails.HOME_DEADLINE_S) plus 2 s to reach the phone, per try. */
export const SKELETON_TIMEOUT_MS = 8000;

/** v251: after /api/home answers, the skeleton waits at most this long for the first posters to decode. */
export const POSTER_HOLD_MS = 1500;

/** How many cards of a rail fit the first screen width (Rails.tsx sizes: padding, clamp() widths, 12px gap). */
function fits(vw: number, card: number, pad: number): number {
  return Math.max(1, Math.ceil((vw - pad) / (card + 12)));
}

/** v251: the image URLs the first on-screen tiles of every rail will show, exactly as the tiles build them
 * (img(art || poster) for Continue watching, img(poster) otherwise), so the decoded copies are the ones used. */
export function firstPosterUrls(data: HomeData | null, vw: number): string[] {
  if (!data || data.plex === false) return [];
  const clamp = (lo: number, v: number, hi: number) => Math.min(hi, Math.max(lo, v));
  const urls: string[] = [];
  const add = (cards: Card[], n: number, wide: boolean) => {
    for (const c of cards.slice(0, n)) {
      const u = img(wide ? (c.art || c.poster) : c.poster);
      if (u && !urls.includes(u)) urls.push(u);
    }
  };
  const { cw, rails } = homeParts(data);
  add(cw, fits(vw, clamp(240, vw * 0.72, 320), 20), true);
  for (const r of rails) {
    add(r.items, r.id === 'watchlist' ? fits(vw, 116, 12) : fits(vw, clamp(112, vw * 0.3, 160), 20), false);
  }
  return urls;
}

export { decodeAll };

/** Build Phase-1 summary seed props directly from the clicked Home card. */
export function cardSeed(c: Card): MediaSeed {
  const { kind, ratingKey, tmdbId } = cardIds(c);
  const yearMatch = typeof c.year === 'number' && c.year > 0
    ? c.year
    : /^\d{4}$/.test(c.subtitle || '') ? Number(c.subtitle) : null;
  const local = c.wl_images ? localArt(kind, tmdbId) : null;
  const heroArt = local?.backdrop
    || cardArt(c)[0]
    || (c.backdrop_path ? finalBackdropUrl(tmdbBackdrop(c.backdrop_path)) : null)
    || null;
  const logoUrl = local?.logo || (c.clearlogo_url ? logoImg(c.clearlogo_url) : null) || null;
  return {
    id: ratingKey ?? tmdbId ?? c.key,
    title: c.title,
    year: yearMatch,
    durationMs: c.duration_ms ?? null,
    genres: c.genres,
    contentRating: c.content_rating ?? null,
    network: c.network ?? null,
    seasonsCount: c.seasons_count ?? null,
    paletteColors: cardColorsOf(c, ratingKey) ?? null,
    clearLogoUrl: logoUrl,
    hasLogo: c.has_logo,
    heroArtworkUrl: heroArt,
    posterUrl: img(c.poster),
  };
}

/** Opens main's movie or TV popup; episodes and seasons open their show. */
export function openDetail(modals: { openMovie: (o: object) => void; openTv: (o: object) => void }, c: Card) {
  const seed = cardSeed(c);
  if (c.tmdb_id) {
    return c.type === 'movie'
      ? modals.openMovie({ tmdbId: c.tmdb_id, ...(cardIds(c).ratingKey ? { ratingKey: cardIds(c).ratingKey } : {}), origin: 'trakt_movies', seed })
      // An owned show (a Plex card) also passes its Plex key: the sheet opens over the Plex art (see openIds).
      : modals.openTv({ tmdbId: c.tmdb_id, ...(cardIds(c).ratingKey ? { ratingKey: cardIds(c).ratingKey } : {}), origin: 'trakt_shows', seed });
  }
  const key = Number(c.key);
  // cw-logo: with the card's TMDb hint the sheet opens like a search row (Plex key + TMDb id): the logo starts at once.
  const hint = c.tmdb_hint ? { tmdbId: c.tmdb_hint } : {};
  if (c.type === 'movie') return modals.openMovie({ ratingKey: key, ...hint, origin: 'continue_watching', seed });
  const show = Number(c.show_key || c.key);
  // A Continue Watching episode opens its show's sheet, as every other rail's TV card does (same sheet, show logo,
  // one reveal); the episode-intent sheet (episodeContext) hid the show's hero and logo.
  modals.openTv({ ratingKey: show, ...hint, origin: 'recently_added_tv', seed });
}

/** The parts of a /api/home answer Home renders, tolerating {} or a missing / malformed field. */
type HomeParts = { cw: HomeData['continue_watching']; rails: HomeData['rails'] };
export function homeParts(data: Partial<HomeData> | null | undefined): HomeParts {
  const cw = Array.isArray(data?.continue_watching) ? data!.continue_watching.filter(Boolean) : [];
  const rails = Array.isArray(data?.rails) ? data!.rails.filter(r => r && Array.isArray(r.items)) : [];
  return { cw, rails };
}

/** v254: the What you're missing rail after a dismiss (the optimistic removal, then the server's top-up). */
export function withMissing(data: HomeData | null, items: Card[] | null): HomeData | null {
  if (!data || !items || !Array.isArray(data.rails)) return data;
  return { ...data, rails: data.rails.map(r => (r && r.id === WYM_RAIL_ID ? { ...r, items } : r)) };
}

function homeView(data: HomeData | null, down: boolean, retry: () => void, onOpen: (c: Card) => void,
                  onDismiss: (c: Card) => void, onRemoveWatchlist?: (c: Card) => void, gate?: RailGate) {
  if (data && data.plex !== false) {
    // Tester LOW: /api/home answering {} (or without rails / continue_watching) shows the empty state, not a crash
    const { cw, rails } = homeParts(data);
    const any = cw.length > 0 || rails.some(r => r.items.length > 0);
    if (any) return <HomeRails cw={cw} rails={rails} onOpen={onOpen} onDismiss={onDismiss} onRemoveWatchlist={onRemoveWatchlist} afterFirst={<HomePills after />} gate={gate} />;
    return <><HomePills /><div style={emptyBox} data-testid="home-empty"><p style={emptyLine}>Nothing here yet</p></div></>;
  }
  // Down / unreachable: no CW rail — pills at top (same as empty).
  if (data || down) {
    return (
      <>
        <HomePills />
        <div style={emptyBox} role="alert" data-testid="home-down">
          <p style={emptyLine}>Can't reach Plex</p>
          <button type="button" onClick={retry} style={retryBtn}>Retry</button>
        </div>
      </>
    );
  }
  return null;
}

// Centered in the space under the header: one muted line, optional Retry pill.
const emptyBox: React.CSSProperties = {
  display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 16,
  minHeight: 'calc(100dvh - 160px)', padding: '0 20px',
};
const emptyLine: React.CSSProperties = { margin: 0, color: 'rgba(255,255,255,0.6)', fontSize: 15 };
const retryBtn: React.CSSProperties = {
  padding: '10px 22px', borderRadius: 999, border: 0, background: LUMA_BLUE,
  color: '#fff', font: 'inherit', fontWeight: 600, cursor: 'pointer',
};

export const homePage: React.CSSProperties = {
  minHeight: 'calc(100dvh + var(--luma-screen-gap, 0px))', color: '#fff', fontFamily: FONT, WebkitFontSmoothing: 'antialiased',
  background: NAVY_BG, backgroundAttachment: 'fixed',
};
/** v213 (Designer): the home page behind the rails is the original app's (1b4ea74) flat navy, no glow (settings keep homePage's). */
const page: React.CSSProperties = { ...homePage, background: 'var(--color-luma-navy)', backgroundAttachment: undefined };
/** v259: the original app's (1b4ea74) first phone rail starts at the content offset (no top margin). */
const phoneFirstRailCss = '[data-phone-rails] > section:first-child, [data-phone-rails] > * > section:first-child, [data-phone-rails] > * > * > section:first-child, [data-phone-rails] .luma-skel-out > * > section:first-child { margin-top: 0 !important; }';
/** v259: the original app's (1b4ea74) phone TopBar (AuthenticatedHomePage.tsx:394-428): fixed, z 50, solid kiosk black, the safe
 * area above a 56 px row (6 px left, 12 px right). No blur, border, shadow or scroll-driven state. */
export const phoneBar: React.CSSProperties = {
  position: 'fixed', top: 0, left: 0, right: 0, zIndex: 50, margin: 0,
  paddingTop: 'env(safe-area-inset-top, 0px)',
  background: 'var(--color-luma-navy)',
};
const phoneRow: React.CSSProperties = { height: 56, display: 'flex', alignItems: 'center', paddingLeft: 6, paddingRight: 12 };
/** Prod's text logo: luma_text.webp, 100 px tall in the 56 px row, 2 px up. */
export const PHONE_LOGO_SRC = '/static/images/luma_text.webp';
/** luma_text.webp is 1520 x 1024; the logo artwork is the 916 x 416 crop at (215, 258): the splash logo lands on that box. */
const PHONE_LOGO_ART = '215 258 916 416 1520 1024';
const phoneLogo: React.CSSProperties = { height: 100, aspectRatio: '1520 / 1024', objectFit: 'contain', marginTop: -2 };
/** Prod's content offset (:1026): the bar plus 16 px. */
const phoneContent: React.CSSProperties = {
  position: 'relative', zIndex: 1, paddingTop: 'calc(56px + env(safe-area-inset-top, 0px) + 16px)',
};
/** Prod's search button (:411-421): a bare 46 px button, 28 px icon, 85 % white, 10 px before the avatar. */
const searchBtn: React.CSSProperties = {
  display: 'flex', alignItems: 'center', justifyContent: 'center', width: 46, height: 46, marginRight: 10,
  background: 'none', border: 'none', cursor: 'pointer', padding: 0, flexShrink: 0, color: 'rgba(255,255,255,0.85)',
  touchAction: 'manipulation',
};
function ProdSearchIcon() {
  return (
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"
      strokeLinejoin="round" aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <line x1="16.5" y1="16.5" x2="21" y2="21" />
    </svg>
  );
}
export const iconBtn: React.CSSProperties = {
  width: 40, height: 40, borderRadius: 20, display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
  background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.1)', color: '#fff', cursor: 'pointer',
};
