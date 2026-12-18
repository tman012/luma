import { ownedKey } from '@/services/ownership';
/** Phone-first rails on Luma's purple-navy glass. */
import { CARD_SIZES, cardSrcSet, img, type Card, type Rail } from './homeApi';
import { backdropUrl as tmdbBackdrop, finalBackdropUrl, logoImg, plexSheetArt, PLEX_ART_PATH } from '@/utils/image';
import type { KnownLogo } from '@/services/modalPrefetch';
import type { UltraBlurColors } from '@/utils/modalParsers';
import { FONT } from '@/components/start/StartUI';
import { Fragment, useEffect, useLayoutEffect, useRef } from 'react';
import type { RailGate } from '@/startup/railGate';
import { canPrefetch, preloadImage, scheduleWarm, startWarmLoad, warmDetail } from '@/services/modalPrefetch';
import { afterSheetPriority, sheetOpening } from '@/loading/sheetPriority';
import { modalColors, plexBlurUrl } from '@/services/modalColors';
import { OwnedOrb, plexOwned, useRailOwnership, type CardOwnership } from './railOwnership';
import { LONG_PRESS_STYLE, useLongPress } from './useLongPress';

export const GLASS: React.CSSProperties = {
  background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)',
};

export function RailRow({ title, children, testId, prod }: { title: string; children: React.ReactNode; testId?: string; prod?: boolean }) {
  return (
    <section style={prod ? wlRailWrap : railWrap} data-testid={testId}>
      <h2 style={prod ? wlRailTitle : railTitle}>{title}</h2>
      <div style={prod ? wlScroller : scroller} className="luma-rail">{children}</div>
    </section>
  );
}

/** The ids openDetail will open a card's popup with. */
export function cardIds(c: Card): { kind: 'movie' | 'tv'; ratingKey?: number; tmdbId?: number } {
  const kind = c.type === 'movie' ? 'movie' : 'tv';
  // A Plex card (numeric key) that also names its TMDb id opens with both: owned, so its Plex art loads from the tap.
  // A TMDb card the ownership check found owned opens with its Plex key too: owned titles always show Plex art.
  if (c.tmdb_id) {
    const rk = Number(c.key) || Number(c.rating_key) || (c.title ? ownedKey({ title: c.title, year: /^\d{4}$/.test(c.subtitle || '') ? Number(c.subtitle) : null, mediaType: kind, tmdbId: c.tmdb_id }) : undefined);
    return rk ? { kind, tmdbId: c.tmdb_id, ratingKey: rk } : { kind, tmdbId: c.tmdb_id };
  }
  const ratingKey = Number(kind === 'movie' ? c.key : (c.show_key || c.key));
  // cw-logo: a Plex card that names the TMDb id of what it opens starts that title's details and clearlogo at the tap,
  // as a search row does (Plex's validated id still decides in the sheet).
  return c.tmdb_hint ? { kind, ratingKey, tmdbId: c.tmdb_hint } : { kind, ratingKey };
}

/** The card's own Plex colours for what its tap opens. Not when this phone alone matched a TMDb card to the library
 *  (the server's colours are then for the TMDb backdrop, the popup's are the library title's). */
export function cardColorsOf(c: Card, ratingKey?: number): UltraBlurColors | undefined {
  if (c.tmdb_id && ratingKey && !Number(c.key) && !c.rating_key) return undefined;
  return c.ultrablur;
}

/** The card's known logo answer for its TMDb id (primes the sheet's clearlogo lookup), or undefined. */
export function cardLogoOf(c: Card, kind: 'movie' | 'tv', tmdbId?: number): KnownLogo | undefined {
  if (!tmdbId) return undefined;
  if (c.clearlogo_url) return { kind, tmdbId, url: c.clearlogo_url };
  if (c.has_logo === false) return { kind, tmdbId, url: null };
  return undefined;
}

/** Warm the detail popup (metadata, backdrop, logo, color blur); `images: false` warms its metadata only. */
export function warmCard(c: Card, images = true): Promise<void> {
  const { kind, ratingKey, tmdbId } = cardIds(c);
  if (images) {
    if (c.clearlogo_url && !c.wl_images) {
      const lu = logoImg(c.clearlogo_url);
      if (lu) void preloadImage(lu, 'low');
    }
    if (!c.art_path && !c.wl_images && c.backdrop_path) {
      const bu = finalBackdropUrl(tmdbBackdrop(c.backdrop_path));
      if (bu) void preloadImage(bu, 'low');
    }
  }
  return warmDetail(kind, ratingKey, tmdbId, { art: cardArt(c), logo: cardLogoOf(c, kind, tmdbId), colors: cardColorsOf(c, ratingKey), images }).catch(() => {});
}

/** The proxy's exact art pattern (app/main.py _PLEX_IMG_PATH, art only). */
const ART_PATH = PLEX_ART_PATH;

/** The card's Plex art as its sheet loads it (none for a TMDb-keyed card). */
export function cardArt(c: Card): string[] {
  const u = c.art_path && ART_PATH.test(c.art_path) ? plexSheetArt(`/api/img/plex?url=${encodeURIComponent(c.art_path)}`) : null;
  return u ? [u] : [];
}

/** Home's background warm-ups share one cap where the link can't be checked (UNKNOWN_LINK_CAP). */
export const HOME_WARM_GROUP = 'home';

/** One warm-up per title (the same title in two rails shares it). */
export function warmKey(c: Card): string {
  const { kind, ratingKey, tmdbId } = cardIds(c);
  return `${kind}:${ratingKey ?? ''}:${tmdbId ?? ''}`;
}

type OnOpen = ((card: Card, el?: HTMLElement | null) => void) | undefined;

/** The popup's blur for a card near the screen, outside the warm-up's cap: Plex's render of the card's own colours
 *  (about 4 KB, the popup's background), or for a card without them its palette (a small answer) and then the render.
 *  Dec 16 (the owner's recording): an iPhone warms only the first UNKNOWN_LINK_CAP titles on Home, so a What you're
 *  missing card past them opened on the plain dark sheet and its blur arrived with the content. */
function warmBlur(card: Card): void {
  const { kind, ratingKey, tmdbId } = cardIds(card);
  const own = cardColorsOf(card, ratingKey);
  if (own) { void preloadImage(plexBlurUrl(own), 'low'); return; }
  if (canPrefetch()) void modalColors(kind, ratingKey, tmdbId).then((c) => preloadImage(plexBlurUrl(c), 'low'));
}

/** Wake a horizontal rail card's poster <img> once the card approaches the viewport.
 *  iOS Safari / WebKit can drop native `loading="lazy"` triggers inside horizontal `overflow-x` rails,
 *  especially after `sheetPriority` temporarily strips/restores `src` and `srcset` while a modal opens.
 *  Promoting intersecting/near-viewport cards to `loading="eager"` (and retrying once if an aborted fetch left
 *  `complete && naturalWidth === 0`) guarantees every scrolled card paints without loading far-off rails at boot. */
export function ensureCardImage(host: HTMLElement | null): void {
  if (!host) return;
  const im = host.querySelector<HTMLImageElement>('img');
  if (!im || im.hasAttribute('data-sheet-held')) return;
  const src = im.getAttribute('src');
  if (!src) return;
  if (im.getAttribute('loading') === 'lazy') {
    im.setAttribute('loading', 'eager');
  }
  if (im.complete && im.naturalWidth === 0 && im.dataset.lumaRetriedSrc !== src) {
    im.dataset.lumaRetriedSrc = src;
    const srcset = im.getAttribute('srcset');
    im.removeAttribute('srcset');
    im.removeAttribute('src');
    if (srcset) im.setAttribute('srcset', srcset);
    im.setAttribute('src', src);
  }
}

/** Cards on or near the screen get warmed (4 at a time); one that scrolls
 *  away before its turn is dropped. Each one's blur (warmBlur) loads when it first comes near the screen, outside the
 *  warm-up's cap, so the popup draws it on its first frame. Also wakes the card's lazy poster image reliably on iOS Safari. */
function useWarmWhenVisible(ref: React.RefObject<HTMLElement | null>, card: Card, on: boolean): void {
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === 'undefined') return;
    let cancel = () => {};
    let alive = true;
    const wakeImage = () => {
      if (!alive) return;
      if (sheetOpening()) {
        afterSheetPriority(() => {
          if (alive) ensureCardImage(el);
        });
      } else {
        ensureCardImage(el);
      }
    };
    const io = new IntersectionObserver((entries) => {
      const e = entries[entries.length - 1];
      cancel();
      if (e?.isIntersecting) {
        wakeImage();
        if (on) warmBlur(card);
      }
      cancel = on && e?.isIntersecting ? scheduleWarm(warmKey(card), () => warmCard(card), HOME_WARM_GROUP, () => warmCard(card, false)) : () => {};
    }, { rootMargin: '250px' });
    io.observe(el);
    return () => { alive = false; io.disconnect(); cancel(); };
  }, [ref, card, on]);
}

type OnLongPress = ((card: Card) => void) | undefined;

/** A card is a plain button when it can open the detail popup. v254: with *onLongPress* (What you're missing),
 * a long press opens the dismiss sheet instead (prod's MobilePosterCard gesture, useLongPress). */
function CardShell({ card, onOpen, onLongPress, style, children, own }: { card: Card; onOpen: OnOpen; onLongPress?: OnLongPress; style: React.CSSProperties; children: React.ReactNode; own?: CardOwnership }) {
  const ref = useRef<HTMLButtonElement>(null);
  useWarmWhenVisible(ref, card, !!onOpen);
  const lp = useLongPress(onLongPress ? () => onLongPress(card) : undefined);
  if (!onOpen && !lp) return <div style={style}>{children}</div>;
  const warm = () => { void warmCard(card); };
  return (
    <button ref={ref} type="button" aria-label={card.title}
      onClick={(e) => { if (lp?.consumeClick()) return; onOpen?.(card, e.currentTarget); }}
      onPointerEnter={warm} onPointerDown={warm} onFocus={warm}
      onTouchStart={(e) => { warm(); lp?.onTouchStart(e); }}
      onTouchMove={lp?.onTouchMove} onTouchEnd={lp?.onTouchEnd} onTouchCancel={lp?.onTouchCancel}
      onContextMenu={lp?.onContextMenu}
      data-testid={`card-${card.key}`} data-owned={own ? String(own.owned) : undefined} className={lp ? 'luma-pressable m-interactive longpress-poster' : 'luma-pressable m-interactive'}
      style={{ ...cardButton, ...style, ...(lp ? LONG_PRESS_STYLE : null) }}>
      {children}
    </button>
  );
}

export function PosterCard({ card, onOpen, own, onLongPress }: { card: Card; onOpen?: OnOpen; own?: CardOwnership; onLongPress?: OnLongPress }) {
  const src = img(card.poster);
  return (
    <CardShell card={card} onOpen={onOpen} onLongPress={onLongPress} style={posterCard} own={own ?? plexOwned(card) ?? undefined}>
      <div style={{ ...posterImg, ...GLASS }}>
        {src && <img src={src} srcSet={cardSrcSet(src, 'poster')} sizes={CARD_SIZES.poster} alt="" loading="lazy" style={fill} draggable={false} />}
        <OwnedOrb own={own} />
      </div>
      {card.label && <div style={cardLabel} data-testid="card-label">{card.label}</div>}
      <div style={card.label ? { ...cardTitle, marginTop: 2 } : cardTitle}>{card.title}</div>
      {card.subtitle && <div style={cardSub}>{card.subtitle}</div>}
    </CardShell>
  );
}

/** v213 (Designer): the Watchlist rail card is the original app's (1b4ea74) AuthenticatedHomePage poster card as is: 116x174,
 * radius 10, no border; label 10/600 above a 12/500 title and a 10px year, prod's font stack. */
export function WatchlistPosterCard({ card, onOpen, onLongPress }: { card: Card; onOpen?: OnOpen; onLongPress?: (card: Card) => void }) {
  const src = img(card.poster);
  return (
    <CardShell card={card} onOpen={onOpen} onLongPress={onLongPress} style={wlCard}>
      <div style={wlPoster}>
        {src && <img src={src} srcSet={cardSrcSet(src, 'watchlist')} sizes={CARD_SIZES.watchlist} alt="" loading="lazy" style={fill} draggable={false} />}
      </div>
      <div style={wlText}>
        {card.label && <p style={wlLabel} data-testid="card-label">{card.label}</p>}
        <p style={wlTitle}>{card.title}</p>
        {card.subtitle && <p style={wlSub}>{card.subtitle}</p>}
      </div>
    </CardShell>
  );
}

export function WideCard({ card, onOpen, own }: { card: Card; onOpen?: OnOpen; own?: CardOwnership }) {
  const src = img(card.art || card.poster);
  const pct = Math.max(0, Math.min(1, card.progress || 0));
  return (
    <CardShell card={card} onOpen={onOpen} style={wideCard}>
      <div style={{ ...wideImg, ...GLASS }}>
        {src && <img src={src} srcSet={cardSrcSet(src, 'wide')} sizes={CARD_SIZES.wide} alt="" loading="lazy" style={fill} draggable={false} />}
        {pct > 0 && (
          <div style={barTrack}><div data-testid="progress" style={{ ...barFill, width: `${pct * 100}%` }} /></div>
        )}
        <OwnedOrb own={own} />
      </div>
      <div style={cardTitle}>{card.title}</div>
      {card.subtitle && <div style={cardSub}>{card.subtitle}</div>}
    </CardShell>
  );
}

/** v254: What you're missing (app/daily_missing), a regular Home rail; its cards long-press to dismiss. */
export const WYM_RAIL_ID = 'what_youre_missing';

/** How many cards of a rail fit the screen width (Rails.tsx sizes: padding, clamp() widths, 12px gap): the art the startup
 *  gate waits for, the partly visible card included. The cards past them are lazy, off the first screen sideways. */
export function cardsAcross(kind: 'wide' | 'watchlist' | 'poster', vw: number): number {
  const clamp = (lo: number, v: number, hi: number) => Math.min(hi, Math.max(lo, v));
  const [card, pad] = kind === 'wide' ? [clamp(240, vw * 0.72, 320), 20] : kind === 'watchlist' ? [116, 12] : [clamp(112, vw * 0.3, 160), 20];
  return Math.max(1, Math.ceil((vw - pad) / (card + 12)));
}

export function HomeRails({ cw, rails, onOpen, onDismiss, onRemoveWatchlist, afterFirst, gate }: { cw: Card[]; rails: Rail[]; onOpen?: (card: Card, el?: HTMLElement | null) => void; onDismiss?: (card: Card) => void; onRemoveWatchlist?: (card: Card) => void; afterFirst?: React.ReactNode; gate?: RailGate }) {
  // v181: prod's rule: no orb on all-owned library rails (Continue watching, every Plex library rail),
  // Watchlist rail, or What you're missing (already known missing); only mixed (Trakt) rails show orbs.
  const own = useRailOwnership(
    rails
      .filter(r => r.id !== WYM_RAIL_ID && r.id !== 'watchlist')
      .flatMap(r => r.items)
      .filter(c => c.tmdb_id && !c.label && !c.key.startsWith('watchlist-')),
  );
  const root = useRef<HTMLDivElement>(null);
  // Each Home load starts a fresh warm-up id.
  useEffect(() => { startWarmLoad(); }, []);
  // The startup gate: every rail's art (the cards across the screen) loads and decodes before Home is shown; a rail that is not
  // ready at the handoff stays collapsed and fades in on its own (startup/railGate). Runs before the page releases the splash.
  useLayoutEffect(() => {
    const host = root.current;
    if (!gate || !host) return;
    const vw = window.innerWidth, vh = window.innerHeight;
    Array.from(host.children).filter((e): e is HTMLElement => e.tagName === 'SECTION' && !!e.getAttribute('data-testid')?.startsWith('rail-')).forEach((el, i) => {
      const id = el.getAttribute('data-testid')!;
      const kind = id === 'rail-continue' ? 'wide' : id === 'rail-watchlist' ? 'watchlist' : 'poster';
      const r = el.getBoundingClientRect();
      gate.bind(id, el, Array.from(el.querySelectorAll('img')).slice(0, cardsAcross(kind, vw)), r.height > 0 ? r.top < vh : i < 2);
    });
  });
  return (
    <div ref={root} data-testid="home-rails" className="luma-rails-in">
      {cw.length > 0 && (
        <RailRow title="Continue Watching" testId="rail-continue">
          {cw.map(c => <WideCard key={c.key} card={c} onOpen={onOpen} />)}
        </RailRow>
      )}
      {/* v260: prod's Home row goes after Continue watching, else after the first rail. */}
      {cw.length > 0 && afterFirst}
      {rails.filter(r => r.items.length > 0).map((r, i) => (
        <Fragment key={r.id}>
        <RailRow title={r.title} testId={`rail-${r.id}`} prod={r.id === 'watchlist'}>
          {r.id === 'watchlist' ? r.items.map(c => <WatchlistPosterCard key={c.key} card={c} onOpen={onOpen} onLongPress={onRemoveWatchlist} />) : r.items.map(c => <PosterCard key={c.key} card={c} onOpen={onOpen} own={r.id !== WYM_RAIL_ID && c.tmdb_id && !c.label && !c.key.startsWith('watchlist-') ? own[c.key] : undefined}
            onLongPress={r.id === WYM_RAIL_ID && r.dismiss && onDismiss ? onDismiss : undefined} />)}
        </RailRow>
        {cw.length === 0 && i === 0 && afterFirst}
        </Fragment>
      ))}
    </div>
  );
}

export const railCss = `
.luma-rail{scrollbar-width:none;-webkit-overflow-scrolling:touch}
.luma-rail::-webkit-scrollbar{display:none}
[data-rail-pending]{display:none !important}
[data-rail-reveal]{animation:lumaRailReveal var(--m-dur-reveal) var(--m-ease-reveal) both}
@keyframes lumaRailReveal{from{opacity:0}to{opacity:1}}
@media (prefers-reduced-motion: reduce){[data-rail-reveal]{animation:none}}
`;

const cardButton: React.CSSProperties = {
  display: 'block', padding: 0, margin: 0, border: 0, background: 'none', color: 'inherit',
  font: 'inherit', textAlign: 'left', cursor: 'pointer', WebkitTapHighlightColor: 'transparent',
  touchAction: 'manipulation', WebkitTouchCallout: 'none', userSelect: 'none', WebkitUserSelect: 'none',
};
const railWrap: React.CSSProperties = { marginTop: 28 };
const railTitle: React.CSSProperties = {
  margin: '0 20px 12px', fontSize: 19, fontWeight: 600, letterSpacing: '-0.01em', fontFamily: FONT, color: '#fff',
};
const scroller: React.CSSProperties = {
  display: 'flex', gap: 12, overflowX: 'auto', overflowY: 'hidden', padding: '0 20px', scrollSnapType: 'x mandatory',
  scrollPaddingLeft: 20, marginTop: 12,
  // Sideways swipes scroll the rail, up/down swipes still scroll the page.
  touchAction: 'pan-x pan-y', overscrollBehaviorX: 'contain', WebkitOverflowScrolling: 'touch',
};
const posterCard: React.CSSProperties = { flex: 'none', width: 'clamp(112px, 30vw, 160px)', scrollSnapAlign: 'start' };
const posterImg: React.CSSProperties = { position: 'relative', width: '100%', aspectRatio: '2 / 3', borderRadius: 12, overflow: 'hidden' };
const wideCard: React.CSSProperties = { flex: 'none', width: 'clamp(240px, 72vw, 320px)', scrollSnapAlign: 'start' };
const wideImg: React.CSSProperties = { position: 'relative', width: '100%', aspectRatio: '16 / 9', borderRadius: 14, overflow: 'hidden' };
const fill: React.CSSProperties = {
  position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover',
  WebkitTouchCallout: 'none', userSelect: 'none', WebkitUserSelect: 'none',
};
const cardTitle: React.CSSProperties = {
  marginTop: 8, fontSize: 14, fontWeight: 500, color: 'rgba(255,255,255,0.92)', fontFamily: FONT,
  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
};
// Prod MobilePosterCard digitalReleaseLabel: 9px semibold, wide tracking, white/70, centered, mt-1.
const cardLabel: React.CSSProperties = {
  marginTop: 4, fontSize: 9, fontWeight: 600, letterSpacing: '0.025em', color: 'rgba(255,255,255,0.7)',
  textAlign: 'center', fontFamily: FONT,
};
const cardSub: React.CSSProperties = { marginTop: 2, fontSize: 12, color: 'rgba(255,255,255,0.5)', fontFamily: FONT };
const barTrack: React.CSSProperties = { position: 'absolute', left: 10, right: 10, bottom: 10, height: 4, borderRadius: 2, background: 'rgba(255,255,255,0.25)' };
const barFill: React.CSSProperties = { height: '100%', borderRadius: 2, background: '#3b82f6' };

/** The original app's (1b4ea74) font stack (Tailwind's default sans, inherited by its home page). */
export const PROD_FONT = 'ui-sans-serif, system-ui, sans-serif, "Apple Color Emoji", "Segoe UI Emoji", "Segoe UI Symbol", "Noto Color Emoji"';
const wlRailWrap: React.CSSProperties = { marginTop: 28, fontFamily: PROD_FONT };
const wlRailTitle: React.CSSProperties = {
  margin: '0 12px 12px', fontSize: 18, fontWeight: 600, color: 'rgba(255,255,255,0.92)', letterSpacing: '-0.3px', fontFamily: PROD_FONT,
};
const wlScroller: React.CSSProperties = {
  display: 'flex', gap: 12, paddingLeft: 12, paddingRight: 12, overflowX: 'auto', paddingBottom: 8,
};
const wlCard: React.CSSProperties = { flexShrink: 0, width: 116, fontFamily: PROD_FONT };
const wlPoster: React.CSSProperties = {
  position: 'relative', width: 116, height: 174, borderRadius: 10, overflow: 'hidden', background: 'rgba(255,255,255,0.06)',
};
const wlText: React.CSSProperties = { marginTop: 6, width: 116 };
const wlLabel: React.CSSProperties = {
  margin: '0 0 2px', fontSize: 10, fontWeight: 600, letterSpacing: '0.04em', textTransform: 'uppercase',
  color: 'rgba(255,255,255,0.7)', textAlign: 'center', lineHeight: 1.2,
};
const wlTitle: React.CSSProperties = {
  margin: 0, fontSize: 12, fontWeight: 500, color: 'rgba(255,255,255,0.88)', whiteSpace: 'nowrap', overflow: 'hidden',
  textOverflow: 'ellipsis', lineHeight: 1.3,
};
const wlSub: React.CSSProperties = { margin: '2px 0 0', fontSize: 10, color: 'rgba(255,255,255,0.38)' };
