/** A cast photo that never gates the popup: it starts loading only after the
 * popup has revealed (`ready`), off-screen, and only then swaps in, already
 * decoded, dissolving softly over the placeholder (instant on repeat opens). */
import { memo, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { MOTION, reducedMotion } from '@/theme/motion';

interface CastPhotoProps { src: string | null; alt: string; ready: boolean; fallback: string; style: React.CSSProperties }

const decodedCast = new Set<string>();
const DECODED_CAST_MAX = 300;
function rememberCast(url: string): void {
  decodedCast.delete(url);
  decodedCast.add(url);
  if (decodedCast.size > DECODED_CAST_MAX) decodedCast.delete(decodedCast.values().next().value as string);
}

/** Re-rendered only when what it draws changes: the sheet re-renders for every landing detail, and a shelf of cast
 *  photos re-rendering with it was most of that cost. `style` is one constant per call site. */
export const CastPhoto = memo(CastPhotoView, (a, b) => a.src === b.src && a.alt === b.alt && a.ready === b.ready && a.fallback === b.fallback);

function CastPhotoView({ src, alt, ready, fallback, style }: CastPhotoProps) {
  const warm = !!(ready && src && decodedCast.has(src));
  const [shown, setShown] = useState<string | null>(warm ? src : null);
  const fadeOnPaint = useRef(!warm);
  const imgRef = useRef<HTMLImageElement>(null);
  useEffect(() => {
    if (ready && src && decodedCast.has(src)) { fadeOnPaint.current = false; setShown(src); return; }
    fadeOnPaint.current = true;
    setShown(null);
    if (!ready || !src || typeof Image === 'undefined') return;
    let alive = true;
    const img = new Image();
    img.decoding = 'async';
    img.onload = () => {
      const done = () => { if (alive) { rememberCast(src); setShown(src); } };
      const d = typeof img.decode === 'function' ? img.decode() : Promise.resolve();
      d.then(done, done);
    };
    img.src = src;
    return () => { alive = false; img.onload = null; };
  }, [src, ready]);
  const loaded = !!src && shown === src;
  useLayoutEffect(() => {
    const el = imgRef.current;
    if (!loaded || !fadeOnPaint.current || !el || reducedMotion() || typeof el.animate !== 'function') return;
    fadeOnPaint.current = false;
    const a = el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: MOTION.dur.rowImage, easing: MOTION.ease.reveal, fill: 'both' });
    a.finished.then(() => a.cancel(), () => {});
    return () => a.cancel();
  }, [loaded, src]);
  if (!loaded) {
    return <div role="img" aria-label={alt} data-cast-photo="placeholder"
      style={{ ...style, display: 'block', backgroundImage: `url("${fallback}")`, backgroundSize: 'cover' }} />;
  }
  // Same box as the placeholder (block, explicit size): swapping in moves nothing.
  const w = typeof style.width === 'string' ? parseInt(style.width, 10) : (style.width as number | undefined);
  const h = typeof style.height === 'string' ? parseInt(style.height, 10) : (style.height as number | undefined);
  return <img ref={imgRef} src={src} alt={alt} width={w} height={h} data-cast-photo="loaded"
    style={{ ...style, display: 'block', backgroundImage: `url("${fallback}")`, backgroundSize: 'cover' }} />;
}
