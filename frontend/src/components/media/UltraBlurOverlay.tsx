import { useEffect, useRef, useState } from 'react';
// ---------------------------------------------------------------------------
// UltraBlurOverlay — Shared blob-based color bleed overlay for media modals.
//
// Replaces per-layout radial-gradient overlays with organic, Plex-like blurred
// circular blobs that fade in naturally below the backdrop area. Eliminates the
// hard horizontal seam artifact caused by radial-gradient corner approach.
//
// Usage: <UltraBlurOverlay colors={ultraBlurColors} />
// ---------------------------------------------------------------------------

import type { UltraBlurColors } from '@/utils/modalParsers';
import { MOTION } from '@/theme/motion';

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

interface UltraBlurOverlayProps {
  /** Stays invisible while true, then fades in with the backdrop and title
   *  (useTitleReveal). Replaces the delayed keyframe fade when set. */
  hold?: boolean;
  /** No fade of its own on reveal (the phone sheet fades in as one). */
  instant?: boolean;
  colors: UltraBlurColors | null;
}

const BRIGHTNESS = 1.25;
const SATURATION = 1.4;
const BLOB_OPACITY = 0.6;
/** Blob width/height as percentage of container. */
const BLOB_SIZE = 65;

// ---------------------------------------------------------------------------
// Blob position mapping from legacy 4-corner data
// ---------------------------------------------------------------------------

interface BlobDef {
  color: string;
  x: number;
  y: number;
}

function buildBlobsFromCorners(colors: UltraBlurColors): BlobDef[] {
  // If the new palette format is available, use it directly
  if (colors.format === 'palette' && colors.blobs) {
    return colors.blobs.map((b) => ({
      color: b.color,
      x: b.x,
      y: b.y,
    }));
  }

  // Map non-null corners to positioned blobs
  const blobs: BlobDef[] = [];
  const cornerColors: string[] = [];

  if (colors.topLeft) {
    blobs.push({ color: colors.topLeft, x: 0.12, y: 0.2 });
    cornerColors.push(colors.topLeft);
  }
  if (colors.topRight) {
    blobs.push({ color: colors.topRight, x: 0.88, y: 0.2 });
    cornerColors.push(colors.topRight);
  }
  if (colors.bottomRight) {
    blobs.push({ color: colors.bottomRight, x: 0.85, y: 0.85 });
    cornerColors.push(colors.bottomRight);
  }
  if (colors.bottomLeft) {
    blobs.push({ color: colors.bottomLeft, x: 0.15, y: 0.85 });
    cornerColors.push(colors.bottomLeft);
  }

  // Generate a 5th "center" blob by averaging the non-null corner colors
  if (cornerColors.length > 0) {
    const avgColor = averageColors(cornerColors);
    blobs.push({ color: avgColor, x: 0.5, y: 0.55 });
  }

  return blobs;
}

// ---------------------------------------------------------------------------
// Color averaging helper (parses rgb/rgba/hex strings)
// ---------------------------------------------------------------------------

function parseColor(color: string): [number, number, number] {
  // Handle rgb(r, g, b) or rgba(r, g, b, a)
  const rgbMatch = color.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/);
  if (rgbMatch) {
    return [
      parseInt(rgbMatch[1]!, 10),
      parseInt(rgbMatch[2]!, 10),
      parseInt(rgbMatch[3]!, 10),
    ];
  }

  // Handle hex (#rrggbb or #rgb)
  let hex = color.replace('#', '');
  if (hex.length === 3) {
    hex = hex[0]! + hex[0]! + hex[1]! + hex[1]! + hex[2]! + hex[2]!;
  }
  if (hex.length === 6) {
    return [
      parseInt(hex.substring(0, 2), 16),
      parseInt(hex.substring(2, 4), 16),
      parseInt(hex.substring(4, 6), 16),
    ];
  }

  // Fallback: dark gray
  return [30, 30, 30];
}

function averageColors(colors: string[]): string {
  let r = 0;
  let g = 0;
  let b = 0;
  for (const c of colors) {
    const [cr, cg, cb] = parseColor(c);
    r += cr;
    g += cg;
    b += cb;
  }
  const n = colors.length;
  return `rgb(${Math.round(r / n)}, ${Math.round(g / n)}, ${Math.round(b / n)})`;
}

/** Perceived brightness 0..1 (BT.601 luma weights). */
function perceivedLuminance(color: string): number {
  const [r, g, b] = parseColor(color);
  return (0.299 * r + 0.587 * g + 0.114 * b) / 255;
}


// ---------------------------------------------------------------------------
// Phone sheet blobs: radial gradients, not blurred elements
// ---------------------------------------------------------------------------
// A blob blurred with filter: blur(100px) is re-rastered by the first commit of the sheet, and on the phone sheet that
// raster (five filtered blobs per overlay, masked and contained) held the main thread for 250-350 ms right after the
// slide's first frame, so the slide's own frames were never painted. The same soft color field is one element with
// radial gradients that fall off like the blurred disk: no filter, nothing to re-raster, drawn with the sheet's own layer.

/** CSS saturate() then brightness() applied to the blob color here, since the gradient has no filter. */
function adjustColor(color: string, saturation: number, brightness: number): [number, number, number] {
  const [r, g, b] = parseColor(color);
  const s = saturation;
  const m = [
    0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s,
    0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s,
    0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s,
  ];
  const out = [0, 1, 2].map((i) => {
    const v = (m[i * 3]! * r + m[i * 3 + 1]! * g + m[i * 3 + 2]! * b) * brightness;
    return Math.max(0, Math.min(255, Math.round(v)));
  });
  return out as [number, number, number];
}

/** Alpha along the gradient's radius for a blob of the phone's size blurred by 100px: the blurred disk's own profile
 *  (peak below 1, a tail about 260px past the disk), sampled at tenths of the gradient radius. */
const FALLOFF = [0.752, 0.727, 0.655, 0.539, 0.403, 0.269, 0.154, 0.077, 0.032, 0.011, 0] as const;
const BLUR_REACH_PX = 260;

export function blobGradient(blob: BlobDef, size: number, opacity: number, saturation: number, brightness: number): string {
  const [r, g, b] = adjustColor(blob.color, saturation, brightness);
  const reach = `calc(${size / 2}% + ${BLUR_REACH_PX}px)`;
  const stops = FALLOFF.map((a, i) => `rgba(${r},${g},${b},${+(a * opacity).toFixed(3)}) ${Math.round((i / (FALLOFF.length - 1)) * 100)}%`).join(',');
  return `radial-gradient(ellipse ${reach} ${reach} at ${blob.x * 100}% ${blob.y * 100}%,${stops})`;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

function BlurLayer({ colors, hold, instant }: UltraBlurOverlayProps) {
  if (!colors) return null;
  const blobs = buildBlobsFromCorners(colors);
  if (blobs.length === 0) return null;

  // Auto-dim for bright backdrops: compute average perceived luminance of all
  // blob colors.  When the colors are very bright (luminance > 0.65) we gently
  // reduce opacity and brightness boost so overlaid text stays readable.
  // Threshold raised from 0.55 and curves softened to preserve color vibrancy.
  const avgLum =
    blobs.reduce((sum, b) => sum + perceivedLuminance(b.color), 0) / blobs.length;
  const bright = avgLum > 0.65;
  const opacity = BLOB_OPACITY * (bright ? Math.max(0.6, 1 - (avgLum - 0.65) * 1.0) : 1);
  const brightness = bright ? 1.0 + (BRIGHTNESS - 1.0) * Math.max(0.3, 1 - (avgLum - 0.65) * 1.5) : BRIGHTNESS;

  // Last blob on top, as the blurred blobs stacked.
  const layers = blobs.map((blob) => blobGradient(blob, BLOB_SIZE, opacity, SATURATION, brightness)).reverse().join(',');
  return (
    <div data-ultrablur-overlay="" data-blur-flat=""
      style={{
        position: 'absolute', inset: 0, zIndex: 0, overflow: 'hidden', pointerEvents: 'none', contain: 'strict',
        borderRadius: '0px', backfaceVisibility: 'hidden', backgroundImage: layers,
        ...(hold !== undefined ? { opacity: hold ? 0 : 1, transition: instant ? 'none' : 'opacity var(--m-dur-reveal) var(--m-ease-reveal)' } : {}),
      }}
    />
  );
}

// ---------------------------------------------------------------------------
// Public component: when the palette changes after it's shown (the poster-
// derived seed giving way to the fetched palette), the new layer fades in over
// the old one, which is then dropped: an invisible crossfade, never a pop.
// ---------------------------------------------------------------------------

export const CROSSFADE_MS = MOTION.dur.palette;

export function UltraBlurOverlay(props: UltraBlurOverlayProps) {
  const { colors } = props;
  const [prev, setPrev] = useState<UltraBlurColors | null>(null);
  const shown = useRef<UltraBlurColors | null>(colors);
  useEffect(() => {
    const old = shown.current;
    shown.current = colors;
    if (!old || !colors || old === colors) { setPrev(null); return; }
    setPrev(old);
    const t = window.setTimeout(() => setPrev(null), CROSSFADE_MS + 50);
    return () => window.clearTimeout(t);
  }, [colors]);
  if (!prev) return <BlurLayer {...props} />;
  return (
    <>
      <BlurLayer {...props} colors={prev} />
      <div data-blur-crossfade style={{ position: 'absolute', inset: 0, animation: `ultraBlurFadeIn ${CROSSFADE_MS}ms var(--m-ease-standard) both` }}>
        <BlurLayer {...props} />
      </div>
      <style>{'@keyframes ultraBlurFadeIn { from { opacity: 0; } to { opacity: 1; } }'}</style>
    </>
  );
}
