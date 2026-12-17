/** Full-screen 4-layer Framer Motion media detail sheet.
 *
 *  Layers (inside the animating motion.div sheet, overflow: hidden):
 *   - Layer 0 (z-0):  Dynamic ambient multi-stop radial gradient derived from paletteColors (+ PlexBlur texture)
 *   - Layer 1 (z-10): Full-bleed Hero Artwork (48dvh, behind top safe area) + bottom vertical scrim (Phase 4)
 *   - Layer 2 (z-20): Scrollable Content Stack (overscroll-behavior: contain) — Phase 1 meta, Phase 2 ClearLogo, Phase 3 detail stack
 *   - Layer 3 (z-30): Fixed top controls (X Close top-left, optional right button) pinned at max(16px, env(safe-area-inset-top))
 *
 *  No backdrop dimming scrim, no layoutId shared-element zoom; underlying Home screen stays static (scale: 1).
 *  State is preserved throughout exit via AnimatePresence until exit completes. */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import { AnimatePresence, motion, useReducedMotion, type Variants } from 'framer-motion';
import { APP_BG, DETAIL_MOTION, MOTION, SHEET_MOTION } from '@/theme/motion';
import { ambientGradientStyle, ambientTopColor } from '@/utils/ambientGradient';
import { PlexBlur } from '@/components/media/PlexBlur';
import { isDecoded } from '@/loading/imageLoader';
import { SHEET_MOVING_EVENT } from '@/services/modalPrefetch';
import type { UltraBlurColors } from '@/utils/modalParsers';

/** Hero artwork region height (45–50dvh per spec). Fixed so Layer 2's ClearLogo overlap never shifts layout. */
export const HERO_HEIGHT = '48dvh';
/** Fixed ClearLogo slot height — reserved from frame 1 for 0 CLS. */
export const CLEARLOGO_SLOT_HEIGHT = 140;
/** Top padding in Layer 2 so the ClearLogo sits over the lower gradient zone of the 48dvh Hero Artwork. */
export const HERO_CONTENT_TOP = 'calc(48dvh - 124px)';
/** Top scroll-fade strip height behind Layer 3 controls. */
const TOP_STRIP_H = 'calc(max(16px, env(safe-area-inset-top, 0px)) + 56px)';

const FOCUSABLE_SEL =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Ref-counted iOS-safe background scroll lock + `<meta name="theme-color">` stack for stacked sheets. */
let scrollLockCount = 0;
let savedScrollY = 0;
let savedBodyStyles: {
  overflow: string;
  position: string;
  top: string;
  left: string;
  right: string;
  width: string;
} | null = null;
let savedHtmlOverflow = '';

function acquireIosScrollLock(): void {
  const h = document.documentElement;
  const b = document.body;
  scrollLockCount += 1;
  h.dataset.lumaSheet = String(scrollLockCount);
  if (scrollLockCount > 1) return;
  savedScrollY = typeof window !== 'undefined' ? window.scrollY || window.pageYOffset || 0 : 0;
  savedHtmlOverflow = h.style.overflow;
  savedBodyStyles = {
    overflow: b.style.overflow,
    position: b.style.position,
    top: b.style.top,
    left: b.style.left,
    right: b.style.right,
    width: b.style.width,
  };
  h.style.overflow = 'hidden';
  b.style.overflow = 'hidden';
  b.style.position = 'fixed';
  b.style.top = savedScrollY ? `-${savedScrollY}px` : '0px';
  b.style.left = '0';
  b.style.right = '0';
  b.style.width = '100%';
}

function releaseIosScrollLock(): void {
  const h = document.documentElement;
  const b = document.body;
  scrollLockCount = Math.max(0, scrollLockCount - 1);
  if (scrollLockCount > 0) {
    h.dataset.lumaSheet = String(scrollLockCount);
    return;
  }
  delete h.dataset.lumaSheet;
  h.style.overflow = savedHtmlOverflow;
  if (savedBodyStyles) {
    b.style.overflow = savedBodyStyles.overflow;
    b.style.position = savedBodyStyles.position;
    b.style.top = savedBodyStyles.top;
    b.style.left = savedBodyStyles.left;
    b.style.right = savedBodyStyles.right;
    b.style.width = savedBodyStyles.width;
    savedBodyStyles = null;
  } else {
    b.style.overflow = '';
  }
  if (savedScrollY > 0 && typeof window !== 'undefined' && typeof window.scrollTo === 'function') {
    window.scrollTo(0, savedScrollY);
  }
  savedScrollY = 0;
}

const themeColorStack: Array<{ id: symbol; color: string }> = [];
let baseThemeColor: string | null = null;

function syncThemeColorMeta(): void {
  if (typeof document === 'undefined') return;
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (!meta) return;
  if (themeColorStack.length === 0) {
    if (baseThemeColor !== null) {
      meta.setAttribute('content', baseThemeColor);
      baseThemeColor = null;
    }
    return;
  }
  if (baseThemeColor === null) {
    baseThemeColor = meta.getAttribute('content') ?? '#15102a';
  }
  meta.setAttribute('content', themeColorStack[themeColorStack.length - 1]!.color);
}

/** Pure GPU transform variants: top corner radius stays 28px during transit and snaps to 0px on settle
 *  to prevent per-frame border-radius mask re-rasterization alongside backdrop-filter controls on iOS Safari. */
const sheetVariants: Variants = {
  initial: {
    y: '100%',
  },
  animate: {
    y: '0%',
    transition: {
      duration: SHEET_MOTION.enterMs / 1000,
      ease: [...SHEET_MOTION.enterCurve],
    },
  },
  exit: {
    y: '100%',
    transition: {
      duration: SHEET_MOTION.exitMs / 1000,
      ease: [...SHEET_MOTION.exitCurve],
    },
  },
};

const reducedSheetVariants: Variants = {
  initial: { opacity: 0, y: '0%' },
  animate: {
    opacity: 1,
    y: '0%',
    transition: { duration: DETAIL_MOTION.reducedFadeSec, ease: DETAIL_MOTION.ease },
  },
  exit: {
    opacity: 0,
    transition: { duration: DETAIL_MOTION.reducedFadeSec, ease: DETAIL_MOTION.ease },
  },
};

/** Circular translucent dark-glass top control button with immediate press halo (~80ms). */
export function TopControlButton({
  onClick,
  ariaLabel,
  side,
  children,
  dataAttr,
}: {
  onClick: () => void;
  ariaLabel: string;
  side: 'left' | 'right';
  children: ReactNode;
  dataAttr?: Record<string, string | boolean | undefined>;
}) {
  const prefersReduced = useReducedMotion();
  return (
    <motion.button
      type="button"
      onClick={onClick}
      aria-label={ariaLabel}
      className="luma-glass-ctrl"
      whileTap={
        prefersReduced
          ? { opacity: 0.72 }
          : {
              scale: 0.92,
              backgroundColor: 'rgba(255, 255, 255, 0.28)',
              boxShadow: '0 0 0 6px rgba(255, 255, 255, 0.16)',
            }
      }
      transition={{ duration: DETAIL_MOTION.pressFeedbackSec, ease: DETAIL_MOTION.ease }}
      style={{
        position: 'absolute',
        top: 'max(16px, env(safe-area-inset-top, 0px))',
        ...(side === 'left' ? { left: '16px' } : { right: '16px' }),
        zIndex: 30,
        width: '40px',
        height: '40px',
        borderRadius: '50%',
        background: 'rgba(0, 0, 0, 0.36)',
        backdropFilter: 'blur(14px) saturate(1.4)',
        WebkitBackdropFilter: 'blur(14px) saturate(1.4)',
        border: '1px solid rgba(255, 255, 255, 0.12)',
        padding: 0,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        color: '#fff',
        cursor: 'pointer',
        WebkitTapHighlightColor: 'transparent',
        touchAction: 'manipulation',
        WebkitTouchCallout: 'none',
        userSelect: 'none',
      }}
      {...dataAttr}
    >
      {children}
    </motion.button>
  );
}

/** Phase 4 — Hero Artwork independent crossfade (opacity 0 -> 1 over 0.35s easeOut).
 *  Checks both `onLoad` and `imgRef.current?.complete` on mount/URL change so cached
 *  artwork fades in immediately (even mid-slide) and never stalls at opacity 0. */
function HeroArtworkLayer({
  src,
  heroRef,
}: {
  src: string | null;
  heroRef: RefObject<HTMLDivElement | null>;
}) {
  const prefersReduced = useReducedMotion();
  const imgRef = useRef<HTMLImageElement | null>(null);
  const [loadedUrl, setLoadedUrl] = useState<string | null>(() => (src && isDecoded(src) ? src : null));
  const [erroredUrl, setErroredUrl] = useState<string | null>(null);

  useLayoutEffect(() => {
    if (!src) return;
    if (isDecoded(src)) {
      setLoadedUrl(src);
      return;
    }
    const el = imgRef.current;
    if (el && el.complete && el.naturalWidth > 0) {
      setLoadedUrl(src);
    }
  }, [src]);

  const loaded = !!src && loadedUrl === src && erroredUrl !== src;
  const maskGradient =
    'linear-gradient(to bottom, black 0%, black 58%, rgba(0,0,0,0.82) 70%, rgba(0,0,0,0.42) 84%, rgba(0,0,0,0.12) 94%, transparent 100%)';

  return (
    <div
      ref={heroRef}
      data-sheet-layer="hero"
      data-backdrop-loaded={loaded ? 'true' : 'false'}
      aria-hidden="true"
      style={{
        position: 'absolute',
        top: 0,
        left: 0,
        right: 0,
        height: HERO_HEIGHT,
        zIndex: 10,
        pointerEvents: 'none',
        overflow: 'hidden',
        willChange: 'transform, opacity',
        WebkitMaskImage: maskGradient,
        maskImage: maskGradient,
      }}
    >
      {src && erroredUrl !== src && (
        <motion.img
          key={src}
          ref={imgRef}
          src={src}
          alt=""
          decoding="async"
          draggable={false}
          initial={{ opacity: 0 }}
          animate={{ opacity: loaded ? 1 : 0 }}
          transition={{
            duration: prefersReduced ? DETAIL_MOTION.reducedFadeSec : DETAIL_MOTION.heroFadeSec,
            ease: DETAIL_MOTION.ease,
          }}
          onLoad={() => setLoadedUrl(src)}
          onError={() => setErroredUrl(src)}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            objectPosition: '50% 35%',
            display: 'block',
            WebkitTouchCallout: 'none',
            userSelect: 'none',
          }}
        />
      )}
      {/* Vertical scrim over the bottom 38% of the hero artwork so it melts into Layer 0 */}
      <div
        data-hero-scrim=""
        style={{
          position: 'absolute',
          left: 0,
          right: 0,
          bottom: 0,
          height: '38%',
          background: 'linear-gradient(to bottom, transparent 0%, rgba(17, 19, 24, 0.35) 55%, rgba(17, 19, 24, 0.78) 100%)',
          pointerEvents: 'none',
        }}
      />
    </div>
  );
}

/** Phase 2 — ClearLogo async fade-in (0.25s easeOut) inside a fixed-height slot (0 CLS).
 *  Checks both `onLoad` and `imgRef.current?.complete` on mount so browser-cached logos
 *  never stall at opacity 0. Falls back cleanly to a typographic title on missing/error. */
export function ClearLogoSlot({
  logoUrl,
  title,
  hasLogo,
  logoSettled,
  maxWidth = '100%',
  marginBottom = 16,
}: {
  logoUrl: string | null | undefined;
  title: string;
  hasLogo?: boolean;
  logoSettled?: boolean;
  maxWidth?: string;
  marginBottom?: number;
}) {
  const prefersReduced = useReducedMotion();
  const imgRef = useRef<HTMLImageElement | null>(null);
  const [loadedUrl, setLoadedUrl] = useState<string | null>(() =>
    logoUrl && isDecoded(logoUrl) ? logoUrl : null,
  );
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  useLayoutEffect(() => {
    if (!logoUrl) return;
    if (isDecoded(logoUrl)) {
      setLoadedUrl(logoUrl);
      return;
    }
    const el = imgRef.current;
    if (el && el.complete && el.naturalWidth > 0) {
      setLoadedUrl(logoUrl);
    }
  }, [logoUrl]);

  const logoFailed = !!logoUrl && failedUrl === logoUrl;
  const logoLoaded = !!logoUrl && loadedUrl === logoUrl && !logoFailed;
  const showFallbackTitle =
    hasLogo === false || logoFailed || (!!logoSettled && !logoUrl);

  return (
    <div
      data-hero-keep=""
      data-title-box=""
      data-hero-title={logoLoaded ? 'logo' : showFallbackTitle ? 'text' : 'hold'}
      style={{
        position: 'relative',
        margin: `0 auto ${marginBottom}px`,
        maxWidth,
        width: '100%',
        height: `${CLEARLOGO_SLOT_HEIGHT}px`,
        display: 'flex',
        alignItems: 'flex-end',
        justifyContent: 'center',
        overflow: 'hidden',
      }}
    >
      {logoUrl && !logoFailed && (
        <motion.img
          key={logoUrl}
          ref={imgRef}
          data-hero-logo=""
          src={logoUrl}
          alt={title}
          width={300}
          height={CLEARLOGO_SLOT_HEIGHT}
          decoding="async"
          draggable={false}
          initial={{ opacity: 0 }}
          animate={{ opacity: logoLoaded ? 1 : 0 }}
          transition={{
            duration: prefersReduced ? DETAIL_MOTION.reducedFadeSec : DETAIL_MOTION.logoFadeSec,
            ease: DETAIL_MOTION.ease,
          }}
          onLoad={() => setLoadedUrl(logoUrl)}
          onError={() => setFailedUrl(logoUrl)}
          style={{
            display: 'block',
            position: 'absolute',
            left: '16px',
            bottom: 0,
            width: 'calc(100% - 32px)',
            height: '100%',
            maxWidth: '100%',
            maxHeight: '100%',
            objectFit: 'contain',
            objectPosition: 'center bottom',
            filter: 'drop-shadow(0 2px 10px rgba(0, 0, 0, 0.55))',
            WebkitTouchCallout: 'none',
            userSelect: 'none',
          }}
        />
      )}
      {showFallbackTitle && title && (
        <motion.h1
          data-hero-text=""
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{
            duration: prefersReduced ? DETAIL_MOTION.reducedFadeSec : DETAIL_MOTION.logoFadeSec,
            ease: DETAIL_MOTION.ease,
          }}
          style={{
            fontSize: '28px',
            fontWeight: 700,
            color: '#fff',
            lineHeight: 1.2,
            margin: 0,
            padding: '0 16px',
            textShadow: '0 2px 10px rgba(0, 0, 0, 0.55)',
          }}
        >
          {title}
        </motion.h1>
      )}
    </div>
  );
}

/** Phase 3 — Lower detail stack mounted & revealed as a single motion.div (0.14s easeOut)
 *  ONLY after both `isSheetSettled` and `detailData` are ready. */
export function DetailStackReveal({
  ready,
  children,
}: {
  ready: boolean;
  children: ReactNode;
}) {
  const prefersReduced = useReducedMotion();
  if (!ready) return null;
  return (
    <motion.div
      data-detail-stack=""
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{
        duration: prefersReduced ? DETAIL_MOTION.reducedFadeSec : DETAIL_MOTION.detailRevealSec,
        ease: DETAIL_MOTION.ease,
      }}
    >
      {children}
    </motion.div>
  );
}

export interface DetailSheetProps {
  /** Modal identifier for test hooks & stack selectors (`MovieDetailModal` | `TvDetailModal`). */
  name: string;
  /** True while entering/visible; flipping to false triggers Framer Motion exit while preserving state. */
  open: boolean;
  /** True when this sheet is the active top layer (enables focus trap & keyboard handling). */
  active?: boolean;
  /** Phase descriptor for compatibility (`entering` | `visible` | `exiting` | `gone`). */
  phase: 'entering' | 'visible' | 'exiting' | 'gone';
  /** True once full detail data has loaded (exposed via data-composed). */
  composed: boolean;
  /** Palette colors for Layer 0 ambient gradient (passed from card seed on frame 1, upgraded by detail fetch). */
  paletteColors: UltraBlurColors | null;
  /** Hero artwork URL for Layer 1 (Phase 4 independent crossfade). */
  heroArtworkUrl: string | null;
  /** Close handler for top-left X button. */
  onClose: () => void;
  /** Fired when Framer Motion exit animation finishes (unmounts modal). */
  onExitComplete?: () => void;
  /** Optional top-right glass control button (e.g. File Info ⓘ on owned Plex movies). */
  rightControl?: ReactNode;
  /** Ref for Layer 2 scroll container (used by swipe-to-dismiss & scroll handlers). */
  scrollRef: RefObject<HTMLDivElement | null>;
  /** Touch handlers from useSwipeToDismiss for Layer 2. */
  swipeHandlers?: {
    onTouchStart: (e: React.TouchEvent) => void;
    onTouchMove: (e: React.TouchEvent) => void;
    onTouchEnd: () => void;
    onTouchCancel: () => void;
  };
  /** Click handler on Layer 2 scroll body (e.g. dismiss open sources shelf). */
  onContentClick?: () => void;
  /** Nested sub-sheets / portals rendered outside the clipped sheet card. */
  overlays?: ReactNode;
  /** Layer 2 content; receives `isSheetSettled` (true only after enter animation completes). */
  children: (state: { isSheetSettled: boolean }) => ReactNode;
}

export function DetailSheet({
  name,
  open,
  active = true,
  phase,
  composed,
  paletteColors,
  heroArtworkUrl,
  onClose,
  onExitComplete,
  rightControl,
  scrollRef,
  swipeHandlers,
  onContentClick,
  overlays,
  children,
}: DetailSheetProps) {
  const prefersReduced = useReducedMotion();
  const sheetRef = useRef<HTMLDivElement | null>(null);
  const heroLayerRef = useRef<HTMLDivElement | null>(null);
  const topStripRef = useRef<HTMLDivElement | null>(null);
  const [isSheetSettled, setIsSheetSettled] = useState(() => phase === 'visible');
  const settledRef = useRef(phase === 'visible');

  // Keep data-phase, pointer-events, and transit corner radius in sync on the exiting DOM node while
  // AnimatePresence plays exit (so LIVE_SHEET_SEL lets a tap mid-exit open the next title immediately,
  // and corners snap cleanly back to 28px for the exit slide).
  useLayoutEffect(() => {
    const el = sheetRef.current;
    if (!el) return;
    el.setAttribute('data-phase', phase);
    el.style.pointerEvents = phase === 'exiting' ? 'none' : '';
    if (phase === 'exiting' && !prefersReduced) {
      const r = `${SHEET_MOTION.radiusPx}px`;
      el.style.borderTopLeftRadius = r;
      el.style.borderTopRightRadius = r;
    }
  }, [phase, prefersReduced]);

  const markSettled = useCallback(() => {
    if (settledRef.current) return;
    settledRef.current = true;
    setIsSheetSettled(true);
    sheetRef.current?.dispatchEvent(new CustomEvent('luma:sheet-entered', { bubbles: true }));
  }, []);

  // Release tapped Home card press on mount & guard against missed animation callbacks in throttled/jsdom tabs.
  useEffect(() => {
    window.dispatchEvent(new Event(SHEET_MOVING_EVENT));
    const fallbackMs = (prefersReduced ? DETAIL_MOTION.reducedFadeSec * 1000 : SHEET_MOTION.enterMs) + MOTION.dur.settleSlack;
    const t = window.setTimeout(markSettled, fallbackMs);
    return () => window.clearTimeout(t);
  }, [markSettled, prefersReduced]);

  // Lock background scroll in an iOS WebKit-safe way (ref-counted across stacked sheets).
  useLayoutEffect(() => {
    acquireIosScrollLock();
    return () => {
      releaseIosScrollLock();
    };
  }, []);

  // Dynamically sync `<meta name="theme-color">` with Layer 0's top ambient gradient; restore on close/unmount.
  const themeTokenRef = useRef<symbol | null>(null);
  const topThemeColor = useMemo(() => ambientTopColor(paletteColors), [paletteColors]);
  useEffect(() => {
    if (!open) {
      if (themeTokenRef.current) {
        const idx = themeColorStack.findIndex((e) => e.id === themeTokenRef.current);
        if (idx >= 0) themeColorStack.splice(idx, 1);
        themeTokenRef.current = null;
        syncThemeColorMeta();
      }
      return;
    }
    if (!themeTokenRef.current) {
      const id = Symbol('detail-sheet-theme');
      themeTokenRef.current = id;
      themeColorStack.push({ id, color: topThemeColor });
    } else {
      const entry = themeColorStack.find((e) => e.id === themeTokenRef.current);
      if (entry) entry.color = topThemeColor;
    }
    syncThemeColorMeta();
  }, [open, topThemeColor]);
  useEffect(() => {
    return () => {
      if (themeTokenRef.current) {
        const idx = themeColorStack.findIndex((e) => e.id === themeTokenRef.current);
        if (idx >= 0) themeColorStack.splice(idx, 1);
        themeTokenRef.current = null;
        syncThemeColorMeta();
      }
    };
  }, []);

  // Focus management: focus sheet container on mount, trap Tab while active, restore previous focus on unmount.
  useEffect(() => {
    const prevFocus = document.activeElement as HTMLElement | null;
    const el = sheetRef.current;
    if (el && typeof el.focus === 'function') {
      el.focus({ preventScroll: true });
    }
    return () => {
      if (prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
        prevFocus.focus({ preventScroll: true });
      }
    };
  }, []);

  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Tab') return;
      const root = sheetRef.current;
      if (!root) return;
      const focusable = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SEL)).filter(
        (node) => node.offsetParent !== null || node.getClientRects().length > 0,
      );
      if (focusable.length === 0) {
        e.preventDefault();
        root.focus({ preventScroll: true });
        return;
      }
      const first = focusable[0]!;
      const last = focusable[focusable.length - 1]!;
      if (e.shiftKey) {
        if (document.activeElement === first || document.activeElement === root) {
          e.preventDefault();
          last.focus();
        }
      } else if (document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active]);

  // Passive parallax & top-strip scroll handler bridging Layer 2 scroll -> Layer 1 hero + Layer 3 strip.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    let rafId = 0;
    const handleScroll = () => {
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        const scrollY = Math.max(0, el.scrollTop);
        const strip = topStripRef.current;
        if (strip) strip.style.opacity = String(Math.min(1, Math.max(0, (scrollY - 24) / 96)));
        const hero = heroLayerRef.current;
        if (hero) {
          hero.style.transform = `translate3d(0, ${-Math.min(scrollY * 0.4, 250)}px, 0)`;
          hero.style.opacity = String(Math.max(0, 1 - scrollY / 300));
        }
      });
    };
    el.addEventListener('scroll', handleScroll, { passive: true });
    return () => {
      el.removeEventListener('scroll', handleScroll);
      cancelAnimationFrame(rafId);
    };
  }, [scrollRef]);

  const ambientStyle = useMemo<CSSProperties>(() => ambientGradientStyle(paletteColors), [paletteColors]);
  const variants = prefersReduced ? reducedSheetVariants : sheetVariants;

  if (typeof document === 'undefined') return null;

  return createPortal(
    <>
      <AnimatePresence onExitComplete={onExitComplete}>
        {open && (
          <motion.div
            key={name}
            ref={sheetRef}
            className="luma-fullscreen luma-bleed"
            role="dialog"
            aria-modal="true"
            tabIndex={-1}
            data-modal={name}
            data-variant="mobile"
            data-composed={composed ? 'true' : 'false'}
            data-phase={phase}
            data-sheet-card=""
            data-no-scrim=""
            data-sheet-settled={isSheetSettled ? 'true' : 'false'}
            variants={variants}
            initial="initial"
            animate="animate"
            exit="exit"
            onAnimationComplete={(definition) => {
              if (definition === 'animate') markSettled();
            }}
            style={{
              position: 'fixed',
              inset: 0,
              width: '100%',
              height: '100dvh',
              zIndex: MOTION.z.sheet,
              overflow: 'hidden',
              borderTopLeftRadius: prefersReduced || (isSheetSettled && phase !== 'exiting') ? 0 : SHEET_MOTION.radiusPx,
              borderTopRightRadius: prefersReduced || (isSheetSettled && phase !== 'exiting') ? 0 : SHEET_MOTION.radiusPx,
              backgroundColor: APP_BG,
              willChange: 'transform',
              pointerEvents: phase === 'exiting' ? 'none' : undefined,
              outline: 'none',
            }}
          >
            {/* Layer 0 (z-0): Full-bleed dynamic ambient gradient from paletteColors (never flashes solid black) */}
            <div
              data-sheet-layer="ambient"
              aria-hidden="true"
              style={{
                position: 'absolute',
                inset: 0,
                zIndex: 0,
                pointerEvents: 'none',
                transition: 'background-image var(--m-dur-reveal) var(--m-ease-reveal)',
                ...ambientStyle,
              }}
            >
              <PlexBlur colors={paletteColors} />
            </div>

            {/* Layer 1 (z-10): Full-bleed Hero Artwork (48dvh, behind safe area) + vertical bottom scrim */}
            <HeroArtworkLayer src={heroArtworkUrl} heroRef={heroLayerRef} />

            {/* Layer 2 (z-20): Scrollable content stack */}
            <div
              ref={scrollRef}
              data-sheet-layer="content"
              data-scroll-container=""
              className="luma-scroll-y"
              onClick={onContentClick}
              onTouchStart={swipeHandlers?.onTouchStart}
              onTouchMove={swipeHandlers?.onTouchMove}
              onTouchEnd={swipeHandlers?.onTouchEnd}
              onTouchCancel={swipeHandlers?.onTouchCancel}
              style={{
                position: 'relative',
                zIndex: 20,
                width: '100%',
                height: '100%',
                overflowY: 'auto',
                overflowX: 'hidden',
                WebkitOverflowScrolling: 'touch',
                overscrollBehavior: 'contain',
                overscrollBehaviorY: 'contain',
                paddingBottom: 'env(safe-area-inset-bottom, 0px)',
                touchAction: 'pan-y',
              }}
            >
              {children({ isSheetSettled })}
            </div>

            {/* Layer 3 (z-30): Fixed top controls — travel with sheet from frame 1 */}
            <div
              data-sheet-layer="controls"
              style={{
                position: 'absolute',
                top: 0,
                left: 0,
                right: 0,
                zIndex: 30,
                pointerEvents: 'none',
              }}
            >
              {/* Subtle scroll-activated top fade so scrolling content stays legible behind X / ⓘ */}
              <div
                ref={topStripRef}
                aria-hidden="true"
                data-top-scrim=""
                style={{
                  position: 'absolute',
                  top: 0,
                  left: 0,
                  right: 0,
                  height: TOP_STRIP_H,
                  pointerEvents: 'none',
                  opacity: 0,
                  willChange: 'opacity',
                  background: 'linear-gradient(to bottom, rgba(17, 19, 24, 0.88) 0%, rgba(17, 19, 24, 0.55) 65%, transparent 100%)',
                  backdropFilter: 'blur(12px)',
                  WebkitBackdropFilter: 'blur(12px)',
                }}
              />

              <div style={{ pointerEvents: 'auto' }}>
                <TopControlButton side="left" ariaLabel="Close" onClick={onClose}>
                  <svg
                    width="20"
                    height="20"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2.4"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <line x1="18" y1="6" x2="6" y2="18" />
                    <line x1="6" y1="6" x2="18" y2="18" />
                  </svg>
                </TopControlButton>
                {rightControl}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      {overlays}
    </>,
    document.body,
  );
}
