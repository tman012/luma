/** Full-bleed dark multi-stop radial mesh gradient derived synchronously from a title's
 *  UltraBlur palette colors (Layer 0 of DetailSheet). Renders at frame 1 so the modal
 *  never flashes solid black even before any network/canvas decode finishes. */
import type { CSSProperties } from 'react';
import type { UltraBlurColors } from '@/utils/modalParsers';
import { APP_BG } from '@/theme/motion';

function hexToRgb(hex: string | null | undefined): [number, number, number] | null {
  if (!hex || typeof hex !== 'string') return null;
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const n = parseInt(m[1]!, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function dampenedRgb(rgb: [number, number, number]): [number, number, number] {
  // Gently dampen very bright colors so white foreground typography stays readable on Layer 2.
  const lum = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255;
  const scale = lum > 0.65 ? 0.62 : lum > 0.45 ? 0.78 : 0.92;
  return [Math.round(rgb[0] * scale), Math.round(rgb[1] * scale), Math.round(rgb[2] * scale)];
}

function rgba(rgb: [number, number, number] | null, alpha: number, fallback: string): string {
  if (!rgb) return fallback;
  const [r, g, b] = dampenedRgb(rgb);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

/** Multi-stop dark radial mesh gradient style for Layer 0 (z-0). */
export function ambientGradientStyle(colors: UltraBlurColors | null | undefined): CSSProperties {
  const tl = hexToRgb(colors?.topLeft);
  const tr = hexToRgb(colors?.topRight);
  const br = hexToRgb(colors?.bottomRight);
  const bl = hexToRgb(colors?.bottomLeft);
  const hasAny = !!(tl || tr || br || bl);

  if (!hasAny) {
    // Rich dark navy-slate ambient mesh fallback — never solid #000 black.
    return {
      backgroundColor: '#12131c',
      backgroundImage: [
        'radial-gradient(ellipse 85% 65% at 15% 12%, rgba(56, 46, 98, 0.58) 0%, transparent 70%)',
        'radial-gradient(ellipse 80% 60% at 88% 18%, rgba(36, 52, 86, 0.52) 0%, transparent 68%)',
        'radial-gradient(ellipse 90% 70% at 78% 85%, rgba(28, 34, 62, 0.55) 0%, transparent 72%)',
        'radial-gradient(ellipse 85% 65% at 18% 88%, rgba(40, 30, 68, 0.5) 0%, transparent 72%)',
        `linear-gradient(180deg, #161426 0%, ${APP_BG} 100%)`,
      ].join(', '),
    };
  }

  const cTL = rgba(tl ?? tr ?? bl, 0.72, 'rgba(42, 36, 72, 0.6)');
  const cTR = rgba(tr ?? tl ?? br, 0.64, 'rgba(30, 42, 68, 0.55)');
  const cBR = rgba(br ?? bl ?? tr, 0.68, 'rgba(24, 28, 48, 0.6)');
  const cBL = rgba(bl ?? br ?? tl, 0.68, 'rgba(32, 26, 54, 0.6)');
  const baseMix = rgba(bl ?? br ?? tl, 0.34, '#13141f');

  return {
    backgroundColor: '#12131a',
    backgroundImage: [
      `radial-gradient(ellipse 90% 68% at 12% 10%, ${cTL} 0%, transparent 72%)`,
      `radial-gradient(ellipse 85% 65% at 88% 14%, ${cTR} 0%, transparent 70%)`,
      `radial-gradient(ellipse 95% 75% at 84% 86%, ${cBR} 0%, transparent 74%)`,
      `radial-gradient(ellipse 90% 72% at 14% 88%, ${cBL} 0%, transparent 74%)`,
      `linear-gradient(180deg, ${baseMix} 0%, #111318 100%)`,
    ].join(', '),
  };
}
