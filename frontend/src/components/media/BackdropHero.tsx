// ---------------------------------------------------------------------------
// BackdropHero — Shared Plex-like cover-cropped backdrop for mobile modals.
//
// Renders the hero backdrop image with:
//  - object-fit: cover (no letterboxing)
//  - upward-biased center crop (default 50% 35%)
//  - post-cover zoom (default scale 1.18, Plex-like tight framing)
//  - gradient mask when UltraBlur palette is active
//  - fallback bottom gradient when no palette
//  - vignette overlay for cinematic rolloff
//
// Used by both MovieDetailModal/CompactLayout and TvDetailModal/CompactLayout.
// ---------------------------------------------------------------------------

import { useCallback, useMemo, useState } from 'react';
import { isDecoded } from '@/loading/imageLoader';
import { APP_BG, reducedMotion } from '@/theme/motion';
import { BACKDROP_HEIGHT } from '@/hooks/useBackdropEffects';
import type { BackdropEffects } from '@/hooks/useBackdropEffects';

export interface BackdropHeroProps {
  /** Keep the art hidden (navy) until the popup reveals it with the title. */
  hold?: boolean;
  /** No fades of its own (the phone sheet fades in as one, composed). */
  instant?: boolean;
  /** Primary backdrop image URL. */
  backdropUrl?: string | null;
  /** Fallback poster URL when no backdrop available. */
  posterUrl?: string | null;
  /** Computed effects from useBackdropEffects hook. */
  effects: BackdropEffects;
  /** Current animation phase. */
  phase: 'entering' | 'visible' | 'exiting' | 'gone';
  /** Optional overlay layers rendered inside the backdrop container. */
  children?: React.ReactNode;
  /** Ref to the container div, for parallax scroll effects. */
  containerRef?: React.RefObject<HTMLDivElement | null>;
}

export function BackdropHero({
  backdropUrl,
  posterUrl,
  effects,
  phase,
  children,
  containerRef,
  hold = false,
  instant = false,
}: BackdropHeroProps) {
  const containerStyle = useMemo<React.CSSProperties>(
    () => ({
      position: 'sticky',
      top: 0,
      width: '100%',
      height: typeof BACKDROP_HEIGHT === 'number' ? `${BACKDROP_HEIGHT}px` : BACKDROP_HEIGHT,
      overflow: 'hidden',
      zIndex: 0,
      borderTopLeftRadius: '14px',
      borderTopRightRadius: '14px',
      // The phone popups (`instant`) leave the box's opacity to index.css: it holds while the sheet slides in, then fades.
      opacity: instant ? undefined : phase === 'visible' ? 1 : 0,
      transition: instant ? undefined : 'opacity var(--m-dur-reveal) var(--m-ease-reveal)',
      willChange: 'opacity',
      ...effects.headerContainerMask,
    }),
    [phase, instant, effects.headerContainerMask],
  );

  // decoding="sync" (Dec 17, the owner's iPhone still flashed after v417): WebKit draws a large image that has no decoded
  // bitmap at that moment asynchronously, so the first frame after a reveal from opacity 0 is empty and the art pops
  // in a frame or two later. The loader's decode() (isDecoded) only keeps a bitmap while iOS chooses to: it drops
  // decoded images under memory pressure (Home holds ~100 posters), which made it title by title and intermittent.
  // Measured in Playwright WebKit (a 2560x1440 JPEG revealed from a masked opacity-0 box): a blank frame in 4 of 4 runs
  // without a decoded bitmap, 0 of 4 with decoding="sync". Chromium paints these synchronously either way.
  // Each image is its own element (keyed by URL) and stays invisible until it
  // has loaded, then fades in over navy: opening another title never shows
  // the previous title's art, and nothing jumps while the new one decodes.
  const src = backdropUrl || posterUrl || null;
  // A decode that finished before this sheet portaled is already display-ready.
  // Starting at opacity 0 would fade the photo in over the wash after the sheet is moving.
  const [loadedSrc, setLoadedSrc] = useState<string | null>(src && isDecoded(src) ? src : null);
  const loaded = !!src && (loadedSrc === src || isDecoded(src)) && !hold;
  const markLoaded = useCallback((el: HTMLImageElement | null) => {
    if (el && src && el.complete && el.naturalWidth > 0) setLoadedSrc(src);
  }, [src]);
  // The one backdrop fades in softly when it paints; reduced motion: no fade. On the phone popups (`instant`) the box
  // owns the fade (the sheet's hold, index.css): the image only switches, so it never fades twice or ahead of the box.
  const fade: React.CSSProperties = { transition: reducedMotion() || instant ? 'none' : 'opacity var(--m-dur-reveal) var(--m-ease-reveal)' };
  return (
    // The phone sheets (`instant`) draw Plex's blur behind the art: the box stays clear until the art paints over it.
    <div ref={containerRef} style={{ ...containerStyle, background: instant ? 'transparent' : APP_BG }} data-backdrop-loaded={loaded ? 'true' : 'false'}>
      {backdropUrl ? (
        <img
          key={backdropUrl}
          ref={markLoaded}
          src={backdropUrl}
          alt=""
          decoding="sync"
          onLoad={() => setLoadedSrc(backdropUrl)}
          style={{ ...effects.headerImgStyle, ...fade, opacity: loaded ? 1 : 0 }}
        />
      ) : posterUrl ? (
        <img
          key={posterUrl}
          ref={markLoaded}
          src={posterUrl}
          alt=""
          decoding="sync"
          onLoad={() => setLoadedSrc(posterUrl)}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            ...fade,
            opacity: loaded ? 0.6 : 0,
          }}
        />
      ) : null}

      {/* Subtle bottom vignette — just enough for text readability.
          The container-level mask handles the smooth fade to transparent. */}
      <div
        style={{
          position: 'absolute',
          bottom: 0,
          left: 0,
          right: 0,
          height: '35%',
          background: 'linear-gradient(to bottom, transparent 0%, rgba(0,0,0,0.25) 100%)',
          pointerEvents: 'none',
        }}
      />

      {children}
    </div>
  );
}
