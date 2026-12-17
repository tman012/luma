// ---------------------------------------------------------------------------
// useBackdropEffects — Reusable hook for Plex-like mobile modal backdrop
// effects: cover-cropped header + UltraBlur color-bleed background.
//
// Returns:
//   headerImgStyle      — CSS for the backdrop <img> (cover + zoom + position)
//   headerContainerMask — mask gradient for the backdrop header when UB active
// ---------------------------------------------------------------------------

import { useMemo } from 'react';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

/** Post-cover zoom scale (1.0 = none). */
const BD_SCALE = 1.0;
/** Horizontal crop anchor (%). 50 = centered. */
const BD_POS_X = 50;
/** Vertical crop anchor (%). Lower = show more of the top of the image. */
const BD_POS_Y = 50;

/** Height of the backdrop header area as a CSS value. */
export const BACKDROP_HEIGHT = '50vh';

// ---------------------------------------------------------------------------
// Return type
// ---------------------------------------------------------------------------

export interface BackdropEffects {
  /** CSS for the header backdrop <img> element. */
  headerImgStyle: React.CSSProperties;
  /** CSS properties for the backdrop header container. */
  headerContainerMask: React.CSSProperties;
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function useBackdropEffects(): BackdropEffects {
  const headerImgStyle: React.CSSProperties = useMemo(
    () => ({
      width: '100%',
      height: '100%',
      objectFit: 'cover' as const,
      objectPosition: `${BD_POS_X}% ${BD_POS_Y}%`,
      transform: `scale(${BD_SCALE})`,
      transformOrigin: `${BD_POS_X}% ${BD_POS_Y}%`,
    }),
    [],
  );

  const headerContainerMask: React.CSSProperties = useMemo(() => {
    // Eased multi-stop alpha rolloff melts the artwork seamlessly into Plex's UltraBlur with no 50% Mach-band crease.
    const mask = 'linear-gradient(to bottom, black 0%, black 42%, rgba(0,0,0,0.92) 54%, rgba(0,0,0,0.68) 68%, rgba(0,0,0,0.34) 82%, rgba(0,0,0,0.1) 92%, transparent 100%)';
    return {
      WebkitMaskImage: mask,
      maskImage: mask,
    };
  }, []);

  return {
    headerImgStyle,
    headerContainerMask,
  };
}
