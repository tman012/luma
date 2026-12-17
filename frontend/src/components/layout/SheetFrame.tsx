/** The phone bottom sheet frame (MOTION.md §1): scrim + card portaled at --z-sheet.
 *
 * - Enter: the card mounts at its final layout, translateY(100%), opaque, and slides to 0 over
 *   MOTION.dur.sheetEnter / MOTION.ease.sheet; the scrim ramps 0 -> MOTION.scrim over MOTION.dur.sheetScrimEnter /
 *   MOTION.ease.sheetScrimEnter, both from the same first frame (WAAPI, no transition-less mount, no opacity gate).
 * - Exit: from wherever the card is now (mid-enter or mid-drag) to translateY(100%) over
 *   MOTION.dur.sheetExit / MOTION.ease.sheetExit; the scrim with MOTION.dur.sheetScrimExit / ease.sheetScrimExit.
 *   All of these are SHEET_MOTION in theme/motion.ts (the one place to change them). Re-entering cancels the exit.
 * - Reduced motion: opacity only, --m-dur-fast.
 * - Body scroll lock and the <html> background (#111318) from enter start to unmount.
 * `data-composed` stays on the root for the composed_ms hooks; it no longer gates visibility.
 */
import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { APP_BG, MOTION, SHEET_REVEAL_IN_SLIDE_MIN_MS, reducedMotion } from '@/theme/motion';
import { useCloseOnce } from '@/components/motion/useSurfacePresence';
import { BACKDROP_HEIGHT } from '@/hooks/useBackdropEffects';
import { SHEET_MOVING_EVENT, tapShell } from '@/services/modalPrefetch';
import type { UltraBlurColors } from '@/utils/modalParsers';
import { SHEET_HELD_ATTR, settleAnimations } from '@/loading/sheetPresent';

/** On the sheet root from its first commit until the content is ready (`revealed`), then off one painted frame later:
 *  the movie and TV popups keep their content hidden under it (index.css), so the art, title and details fade in once,
 *  together, from a frame painted hidden, whether that is while the sheet rises or after it has landed.
 *  Dec 16 (the owner's screen recording): it used to be set by a layout effect after the children's (PlexBlur's reads
 *  the card's size, which computes styles first), so the first frame's art started visible and faded out while the
 *  sheet slid; and it came off at the slide's end even when the content landed later, so the art's own box had
 *  already faded most of the way in, empty, and the image popped in at ~85%. */
export const SHEET_HOLD_ATTR = 'data-sheet-hold';
/** On the root when the content's fade began while the sheet was rising (its duration then is the slide's remaining
 *  time, `--m-dur-sheet-reveal` on the root); SHEET_SETTLED_ATTR is added the moment the slide ends: index.css then
 *  turns those boxes' transitions off, so WebKit cannot replay the fade when the slide's animation ends. */
export const REVEAL_IN_SLIDE_ATTR = 'data-reveal-in-slide';
export const SHEET_SETTLED_ATTR = 'data-reveal-settled';

export type SheetPhase = 'entering' | 'visible' | 'exiting' | 'gone';

const CardRef = createContext<React.RefObject<HTMLDivElement | null> | null>(null);
/** True while the enter or the exit animation runs (MOTION.md §6: no detail render on the animating frames). */
const Entering = createContext(false);
export const useSheetEntering = () => useContext(Entering);

/** Duration the owner should wait after phase 'exiting' before unmounting. */
export const SHEET_EXIT_MS = MOTION.dur.sheetExit;
/** Enter fallback: the sheet counts as entered this long after the enter duration even without `finished`. */
export const ENTER_FALLBACK_SLACK_MS = MOTION.dur.settleSlack;
export { useCloseOnce };

function currentY(el: HTMLElement): number {
  const t = getComputedStyle(el).transform;
  if (!t || t === 'none') return 0;
  const m = t.match(/matrix(3d)?\(([^)]+)\)/);
  if (!m) return 0;
  const v = m[2]!.split(',').map(Number);
  return m[1] ? v[13]! : v[5]!;
}

/** The phone sheet opens on the tap, never held for the network: this is its hero while the details are not composed
 *  yet (Designer 10:16 PM): built once,
 *  at the slide's start, from what the tapped card already had (its poster art, its poster-seeded colors, its
 *  title) and kept for the sheet's life, so the art, wash, body tint and title never restyle; only the detail
 *  boxes fade in when the data lands. `seeded` false: the composed details drive the hero as before. */
export function useSeededHero(composed: boolean, colors: UltraBlurColors | null) {
  const tap = useRef(tapShell()).current;
  const seeded = useRef<boolean | null>(null);
  if (seeded.current === null) seeded.current = !composed && !!tap;
  const on = seeded.current === true;
  return { go: true, seeded: on, art: on ? tap!.poster : null, title: on ? tap!.title : '', colors };
}

export function SheetFrame({ name, variant = 'mobile', phase, composed, go = true, revealed = true, onScrimClick, children }: {
  name: string; variant?: string; phase: SheetPhase; composed: boolean; go?: boolean;
  /** The content is ready to show (the popups' one reveal): the hold stays on until then. */
  revealed?: boolean;
  onScrimClick?: () => void; children: ReactNode;
}) {
  const cardRef = useRef<HTMLDivElement>(null);
  const scrimRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const anims = useRef<Animation[]>([]);
  const entered = useRef(false);
  const prevPhase = useRef<SheetPhase>(phase);
  const [entering, setEntering] = useState(true);
  const [held, setHeld] = useState(true);
  /** performance.now() when the current slide lands. */
  const enterEnds = useRef(0);
  // Unmount: nothing left running on a detached card (Reviewer: the prime's rAF; the prime is gone, the enter is
  // started synchronously, so cancel whatever animations are still live).
  useLayoutEffect(() => () => { anims.current.forEach((a) => a.cancel()); anims.current = []; }, []);

  // Scroll lock + app background paint, from the frame the sheet is actually shown until unmount.
  useLayoutEffect(() => {
    if (!go) return;
    const prevOverflow = document.body.style.overflow;
    const h = document.documentElement;
    const n = Number(h.dataset.lumaSheet || 0) + 1;   // index.css: html[data-luma-sheet] paints #111318
    document.body.style.overflow = 'hidden';
    h.dataset.lumaSheet = String(n);
    return () => {
      document.body.style.overflow = prevOverflow;
      const left = Number(h.dataset.lumaSheet || 1) - 1;
      if (left > 0) h.dataset.lumaSheet = String(left); else delete h.dataset.lumaSheet;
    };
  }, [go]);

  useLayoutEffect(() => {
    if (!go) {
      anims.current.forEach((a) => a.cancel());
      anims.current = [];
      setEntering(true);
      return;
    }
    const card = cardRef.current;
    const scrim = scrimRef.current;
    if (!card || !scrim || typeof card.animate !== 'function') { setEntering(false); return; }
    // Held off-screen while `go` is false: no frame is drawn before the slide.
    // Closed during the hold and the details landed later: it never entered, so there is no exit to play.
    if ((!go || phase === 'exiting') && !entered.current) {
      // Held: hidden, with no scrim and no slide.
      card.style.visibility = 'hidden'; scrim.style.opacity = '0';
      rootRef.current?.setAttribute(SHEET_HELD_ATTR, '');
      prevPhase.current = phase;
      return;
    }
    card.style.visibility = '';
    if (rootRef.current?.hasAttribute(SHEET_HELD_ATTR)) {
      rootRef.current.removeAttribute(SHEET_HELD_ATTR);
      scrim.style.opacity = String(MOTION.scrim);
      // The reveal's fades ran while it was held: the open motion starts on the finished frame.
      settleAnimations(card);
    }
    const rm = reducedMotion();
    const stop = () => { anims.current.forEach((a) => a.cancel()); anims.current = []; };
    if (phase === 'exiting') {
      prevPhase.current = phase;
      const y = currentY(card);
      const h = card.offsetHeight || window.innerHeight;
      stop();
      // Compositor-only exit: transform/opacity on promoted layers, nothing that re-rasters mid-exit.
      card.style.willChange = rm ? 'opacity' : 'transform';
      scrim.style.willChange = 'opacity';
      const exitMs = rm ? MOTION.dur.fast : Math.max(MOTION.dur.sheetDragMin, MOTION.dur.sheetExit * Math.max(0, h - y) / h);
      anims.current = [
        rm
          ? card.animate([{ opacity: 1 }, { opacity: 0 }], { duration: exitMs, easing: MOTION.ease.standard, fill: 'forwards' })
          : card.animate([{ transform: `translate3d(0, ${y}px, 0)` }, { transform: 'translate3d(0, 100%, 0)' }],
            { duration: exitMs, easing: MOTION.ease.sheetExit, fill: 'forwards' }),
        scrim.animate([{ opacity: getComputedStyle(scrim).opacity }, { opacity: 0 }],
          { duration: rm ? exitMs : Math.round(exitMs * MOTION.dur.sheetScrimExit / MOTION.dur.sheetExit), easing: MOTION.ease.sheetScrimExit, fill: 'forwards' }),
      ];
      return;
    }
    const wasExiting = prevPhase.current === 'exiting';
    prevPhase.current = phase;
    if (entered.current) {
      // A re-open while exiting cancels the exit: back to rest from where the card is.
      if (wasExiting) {
        const y = currentY(card);
        stop();
        if (y > 0 && !rm) {
          anims.current = [card.animate([{ transform: `translate3d(0, ${y}px, 0)` }, { transform: 'translate3d(0, 0, 0)' }],
            { duration: MOTION.dur.sheetEnter, easing: MOTION.ease.sheet })];
        }
      }
      return;
    }
    entered.current = true;
    setEntering(true);
    setHeld(true);
    const root = rootRef.current;
    root?.removeAttribute(REVEAL_IN_SLIDE_ATTR); root?.removeAttribute(SHEET_SETTLED_ATTR);
    root?.style.removeProperty('--m-dur-sheet-reveal');
    enterEnds.current = performance.now() + (rm ? MOTION.dur.fast : MOTION.dur.sheetEnter);
    card.style.willChange = 'transform';
    // WAAPI from the first frame (a re-render can't reset it the way it resets inline styles).
    const enter = rm
      ? card.animate([{ opacity: 0 }, { opacity: 1 }], { duration: MOTION.dur.fast, easing: MOTION.ease.standard })
      : card.animate([{ transform: 'translate3d(0, 100%, 0)' }, { transform: 'translate3d(0, 0, 0)' }],
        { duration: MOTION.dur.sheetEnter, easing: MOTION.ease.sheet });
    const fade = scrim.animate([{ opacity: 0 }, { opacity: MOTION.scrim }],
      { duration: rm ? MOTION.dur.fast : MOTION.dur.sheetScrimEnter, easing: rm ? MOTION.ease.standard : MOTION.ease.sheetScrimEnter });
    anims.current = [enter, fade];
    // No primed frame (the 150 ms tap-to-motion budget, Designer 10:16 PM): the enter plays from the first painted frame.
    const start = () => {
    window.dispatchEvent(new Event(SHEET_MOVING_EVENT));   // releases the tapped card's press
    anims.current = [enter, fade];
    // The held details commit when the slide ends, then fade in place (Designer 7:30 PM: the fade must not drop
    // slide frames; a commit at 60% of the slide dropped 5-9 frames at 1x/4x, sheetmeasure.py).
    let done = false;
    const finish = () => {
      if (done) return; done = true;
      window.clearTimeout(fallback);
      // Synchronously, before the next style pass (a React commit could come after it): see REVEAL_IN_SLIDE_ATTR.
      const r = rootRef.current;
      if (r?.hasAttribute(REVEAL_IN_SLIDE_ATTR)) { r.setAttribute(SHEET_SETTLED_ATTR, ''); r.style.removeProperty('--m-dur-sheet-reveal'); }
      setEntering(false);
      card.style.willChange = '';
      anims.current = anims.current.filter((a) => a !== enter && a !== fade);
      card.dispatchEvent(new CustomEvent('luma:sheet-entered', { bubbles: true }));
    };
    // A finish that never resolves (throttled tab, missed animation event) can't hang the sheet.
    const fallback = window.setTimeout(finish, (rm ? MOTION.dur.fast : MOTION.dur.sheetEnter) + ENTER_FALLBACK_SLACK_MS);
    enter.finished.then(finish, () => { window.clearTimeout(fallback); setEntering(false); });
    };
    start();
  }, [phase, go]);

  // The content is ready and committed (hidden): the hold comes off from a frame on, so that frame paints it hidden and
  // every piece fades in from 0 together (in the same frame it would appear without its fade). It does not wait for
  // the slide to end (Dec 17, the owner: popups must open as fast as Plex's): a prepared title's content fades in as the
  // sheet rises, one opacity fade, so it is fully in about when the slide lands; a slow one fades in when it is ready.
  // Ready while the sheet rises: the fade takes the slide's remaining time, so it ends as the sheet lands; with less
  // than SHEET_REVEAL_IN_SLIDE_MIN_MS left it waits for the landing (this effect runs again when `entering` clears).
  useEffect(() => {
    if (!revealed || !held) return;
    const raf = requestAnimationFrame(() => {
      const left = entering ? enterEnds.current - performance.now() : 0;
      if (entering && left < SHEET_REVEAL_IN_SLIDE_MIN_MS) return;
      const root = rootRef.current;
      if (entering && root) {
        root.style.setProperty('--m-dur-sheet-reveal', `${Math.round(left)}ms`);
        root.setAttribute(REVEAL_IN_SLIDE_ATTR, '');
      }
      setHeld(false);
    });
    return () => cancelAnimationFrame(raf);
  }, [revealed, held, entering]);

  // Closed until the slide may start, and closed again if readiness drops (a reload).
  // `entered` must reset or the next open skips its slide and a held reload stays on screen.
  if (!go) entered.current = false;
  if (phase === 'gone' || !go) return null;
  return createPortal(
    <div className="luma-fullscreen luma-bleed" ref={rootRef}
      data-modal={name}
      data-variant={variant}
      data-composed={composed ? 'true' : 'false'}
      data-phase={phase}
      data-sheet-hold={held ? '' : undefined}
      style={{ position: 'fixed', inset: 0, zIndex: MOTION.z.sheet, pointerEvents: phase === 'exiting' ? 'none' : undefined,
        // Held: nothing inside may paint (a child's own visibility or a reveal fade can't show through opacity 0).
        opacity: !entered.current && phase === 'exiting' ? 0 : undefined }}
    >
      <div ref={scrimRef} data-sheet-scrim="" aria-hidden="true"
        onClick={entering ? undefined : onScrimClick}
        style={{ position: 'absolute', inset: 0, background: '#000', opacity: MOTION.scrim }} />
      <Entering.Provider value={(go && entering) || phase === 'exiting'}><CardRef.Provider value={cardRef}>{children}</CardRef.Provider></Entering.Provider>
    </div>,
    document.body,
  );
}

/** The sheet card: rounded top, full height under the safe area, slides with the frame. */
export function SheetCard({ background, hold = true, children }: { background: string; hold?: boolean; children: ReactNode }) {
  const ref = useContext(CardRef);
  const entering = useContext(Entering);
  // `hold`: while the card slides in, freeze the content as of the render that set it (same element identity, so
  // React skips the subtree on the slide's frames); what lands later commits once, at enter end. A sheet that opens
  // before its details exist passes hold={false} until its content has revealed, so seed, details and reveal all
  // commit the moment they are ready and fade in on the sliding card (transform and opacity only), and nothing after
  // that re-renders the shelves, cast and buttons on the animating frames.
  const snap = useRef<ReactNode>(children);
  const frozen = useRef(false);
  if (!entering || !hold) { snap.current = children; frozen.current = false; }
  else if (!frozen.current) { snap.current = children; frozen.current = true; }
  const style: CSSProperties = {
    position: 'absolute',
    top: 'max(env(safe-area-inset-top, 0px), 6px)',
    left: 0, right: 0, bottom: 0,
    borderTopLeftRadius: '14px', borderTopRightRadius: '14px',
    overflow: 'hidden',
    backgroundColor: background,
    display: 'flex', flexDirection: 'column',
    transform: 'translate3d(0, 0, 0)',
    backfaceVisibility: 'hidden',
  };
  return (
    <div ref={ref} className="luma-bleed-down" data-sheet-card="" style={style}>
      {snap.current}
    </div>
  );
}

/** The sheet's first frame while details load (MOTION.md §1.2-1.3): the final layout's top (backdrop box,
 *  title block, reserved rows) filled from what the tapped card showed; the details crossfade in over it. */
export interface SeedHero { art: ReactNode; title: ReactNode;
  /** The seed's art is the tapped card's poster, not the details' own hero: it fades out over the details' reveal
   *  (SEED_HERO_FADE_OUT) instead of leaving at once. */
  fade?: boolean }

export function SeedShell({ overlap, rows, hero }: { overlap: number; rows?: ReactNode; hero?: SeedHero }) {
  const seed = tapShell();
  // Seeded hero: the layout's own BackdropHero, wash and title block with the frozen seed inputs (same pixels
  // as the details' hero underneath); only the reserved rows differ (invisible here).
  if (hero) return (
    <div data-seed-shell="" data-seed-hero="" aria-busy="true">
      {hero.art}
      <div style={{ position: 'relative', zIndex: 3, marginTop: -overlap, textAlign: 'center' }}>
        {hero.title}
        {/* ReservedRows' 24px top margin collapses with the title block's 24px bottom margin, as in the details. */}
        <div style={{ padding: '0 16px' }}>{rows}</div>
      </div>
    </div>
  );
  return (
    <div data-seed-shell="" aria-busy="true">
      <div style={{ position: 'relative', height: BACKDROP_HEIGHT, overflow: 'hidden', background: APP_BG }}>
        {seed?.poster && (
          <img src={seed.poster} alt="" decoding="sync" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }} />
        )}
        <div style={{ position: 'absolute', inset: 0, background: `linear-gradient(to bottom, transparent 40%, ${APP_BG})` }} />
      </div>
      <div style={{ position: 'relative', marginTop: -overlap, textAlign: 'center', padding: '0 16px' }}>
        <div style={{ height: 140, display: 'flex', alignItems: 'flex-end', justifyContent: 'center' }}>
          <h1 style={{ fontSize: 28, fontWeight: 700, color: '#fff', lineHeight: 1.2, margin: 0, textShadow: '0 2px 8px rgba(0,0,0,0.5)' }}>
            {seed?.title ?? ''}
          </h1>
        </div>
        {rows}
      </div>
    </div>
  );
}

/** The seed stays on top (hero + title, nothing else drawn) until the details can show composed (title
 *  revealed, hero image ready), then fades out (CSS animation, so it starts on the frame the details
 *  actually commit, also when SheetCard held them during the slide) while the details fade in at their
 *  final boxes underneath (the sheet's hold): no placeholder bars, never a blank hero. Removed on animationend. */
export function SeedLayer({ show, ready, overlap, rows, hero }: { show: boolean; ready: boolean; overlap: number; rows?: ReactNode; hero?: SeedHero }) {
  const [done, setDone] = useState(false);
  useLayoutEffect(() => { if (!ready) setDone(false); }, [ready]);
  // animationend can be skipped (animations off, hidden tab): drop the seed after the fade's length + slack anyway.
  useLayoutEffect(() => {
    if (!show || !ready || done) return;
    const t = window.setTimeout(() => setDone(true), Math.max(MOTION.dur.crossfade, hero?.fade ? MOTION.dur.sheetReveal : 0) + SEED_FALLBACK_SLACK_MS);
    return () => window.clearTimeout(t);
  }, [show, ready, done, hero?.fade]);
  // A seeded hero whose art is the details' own leaves at once: the details' hero underneath is pixel-identical; their boxes fade in themselves.
  if (!show || done || (hero && ready && !hero.fade)) return null;
  return (
    <div data-seed-layer={ready ? 'fading' : 'on'} aria-hidden="true"
      onAnimationEnd={(e) => { if (e.target === e.currentTarget && ready) setDone(true); }}
      style={{ position: 'absolute', top: 0, left: 0, right: 0, zIndex: 5, pointerEvents: 'none',
        animation: ready ? (hero?.fade ? SEED_HERO_FADE_OUT : SEED_FADE_OUT) : 'none' }}>
      <SeedShell overlap={overlap} rows={rows} hero={hero} />
    </div>
  );
}
export const SEED_FALLBACK_SLACK_MS = MOTION.dur.settleSlack;
export const SEED_FADE_OUT = 'm-crossfade var(--m-dur-crossfade) var(--m-ease-standard) reverse both';
/** A poster seed leaves on the details' own reveal fade (the backdrop and title fade in over it with the same duration and ease). */
export const SEED_HERO_FADE_OUT = 'm-crossfade var(--m-dur-sheet-reveal) var(--m-ease-sheet-reveal) reverse both';

/** The bottom sheets' motion (PersonDetail, SimpleSheet), the phone sheet rule: an opaque card slides up from
 *  translateY(100%) and the scrim fades; once `phase` is 'exiting' both play back from where they are. Reduced
 *  motion: opacity only, --m-dur-fast. WAAPI, transform/opacity only. */
export function useModalMotion(phase: string, scrimRef: React.RefObject<HTMLElement | null>,
  cardRef: React.RefObject<HTMLElement | null>) {
  const anims = useRef<Animation[]>([]);
  const entered = useRef(false);
  const [entering, setEntering] = useState(true);
  // html[data-luma-modal] while a modal is up: surfaces under it drop their backdrop blur (index.css /
  // the palette css), so the enter/exit stay compositor-only instead of re-blurring every frame.
  useLayoutEffect(() => {
    const h = document.documentElement;
    h.dataset.lumaModal = String(Number(h.dataset.lumaModal || 0) + 1);
    return () => { const n = Number(h.dataset.lumaModal || 1) - 1; if (n > 0) h.dataset.lumaModal = String(n); else delete h.dataset.lumaModal; };
  }, []);
  useLayoutEffect(() => {
    const card = cardRef.current; const scrim = scrimRef.current;
    const ok = (el: HTMLElement | null): el is HTMLElement => !!el && typeof el.animate === 'function';
    card?.setAttribute('data-modal-card', 'bottom');
    // A close before it shows plays nothing.
    if (!entered.current && phase === 'exiting') {
      if (scrim) { scrim.style.visibility = 'hidden'; scrim.style.opacity = '0'; scrim.style.pointerEvents = 'none'; scrim.setAttribute(SHEET_HELD_ATTR, ''); }
      return;
    }
    if (scrim?.hasAttribute(SHEET_HELD_ATTR)) {
      scrim.removeAttribute(SHEET_HELD_ATTR); scrim.style.visibility = ''; scrim.style.opacity = ''; scrim.style.pointerEvents = '';
      settleAnimations(card);
    }
    const rm = reducedMotion();
    const stop = () => { anims.current.forEach((a) => a.cancel()); anims.current = []; };
    const down = 'translate3d(0, 100%, 0)';
    if (phase === 'exiting') {
      const cs = ok(card) ? getComputedStyle(card) : null;
      const curT = cs && cs.transform !== 'none' ? cs.transform : 'none';
      const curO = cs ? cs.opacity : '1';
      const so = ok(scrim) ? getComputedStyle(scrim).opacity : '1';
      stop();
      const d = rm ? MOTION.dur.fast : MOTION.dur.sheetExit;
      if (ok(card)) anims.current.push(card.animate(rm ? [{ opacity: curO }, { opacity: 0 }]
        : [{ transform: curT, opacity: curO }, { transform: down, opacity: 1 }], { duration: d, easing: MOTION.ease.sheetExit, fill: 'forwards' }));
      if (ok(scrim) && scrim !== card) anims.current.push(scrim.animate([{ opacity: so }, { opacity: 0 }], { duration: rm ? d : MOTION.dur.sheetScrimExit, easing: MOTION.ease.sheetScrimExit, fill: 'forwards' }));
      return;
    }
    if (entered.current) {
      if (anims.current.length) stop(); // a re-open during exit cancels the exit (back to rest)
      return;
    }
    entered.current = true;
    if (ok(scrim) && scrim !== card) anims.current.push(scrim.animate([{ opacity: 0 }, { opacity: 1 }],
      { duration: rm ? MOTION.dur.fast : MOTION.dur.sheetScrimEnter, easing: rm ? MOTION.ease.standard : MOTION.ease.sheetScrimEnter }));
    if (ok(card)) anims.current.push(card.animate(rm ? [{ opacity: 0 }, { opacity: 1 }]
      : [{ transform: down, opacity: 1 }, { transform: 'none', opacity: 1 }],
      { duration: rm ? MOTION.dur.fast : MOTION.dur.sheetEnter, easing: MOTION.ease.sheet }));
    const enter = anims.current[anims.current.length - 1];
    window.dispatchEvent(new Event(SHEET_MOVING_EVENT));   // releases the tapped card's press, as the phone sheet does
    if (!enter) { setEntering(false); return; }
    let done = false;
    const finish = () => {
      if (done) return; done = true; window.clearTimeout(fallback);
      setEntering(false);
      anims.current = anims.current.filter((x) => x !== enter);
      card?.dispatchEvent(new CustomEvent('luma:sheet-entered', { bubbles: true }));
    };
    const fallback = window.setTimeout(finish, (rm ? MOTION.dur.fast : MOTION.dur.sheetEnter) + ENTER_FALLBACK_SLACK_MS);
    enter.finished.then(finish, () => { window.clearTimeout(fallback); setEntering(false); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase === 'exiting']);
  return entering;
}
