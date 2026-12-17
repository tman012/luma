/** The detail popup's colour blur: Plex's own render of the title's UltraBlurColors (/api/plex/ultrablur/image, a
 * 48x104 render that enlarges to within half a level of Plex's full-size one), enlarged to the sheet and given
 * Plex's fine grain (Plex's noise=1: about 0.74 levels per channel), so it is the picture Plex shows, not a copy of
 * it. It fills the sheet card behind everything and does not move with the scroll.
 *
 * A render already decoded (the tap or the warm-up loaded it) paints on the first frame; one still loading fades in
 * when it lands. Until then the sheet shows its own dark background. A render that fails leaves the sheet dark. */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { plexBlurUrl } from '@/services/modalColors';
import type { UltraBlurColors } from '@/utils/modalParsers';
import { MOTION, SHEET_REVEAL, reducedMotion } from '@/theme/motion';
import { fadeIn, fadeInAfterReveal } from '@/components/layout/sheetReveal';
import { decodedImage, loadImage } from '@/loading/imageLoader';

/** Plex's grain: the noise=1 render minus the noise=0 one has a standard deviation of 0.74 levels per channel. Rounding
 *  to whole levels adds to the spread: a sum of three uniforms scaled by GRAIN_SCALE rounds to exactly that. */
export const GRAIN_STD = 0.74;
const GRAIN_SCALE = 1.36;
const TILE = 128;
/** The canvas's resolution against the sheet's CSS pixels (PlexBlur's paint). */
const SCALE = 0.5;

/** `n` grain values: a sum of three uniforms (near-Gaussian), rounded to whole levels with Plex's spread. */
export function grainNoise(n: number): Int8Array {
  let s = 0x9e3779b9;
  const rnd = () => { s ^= s << 13; s ^= s >>> 17; s ^= s << 5; return (s >>> 0) / 4294967296; };
  const out = new Int8Array(n);
  for (let i = 0; i < n; i++) out[i] = Math.round((rnd() + rnd() + rnd() - 1.5) * GRAIN_SCALE);
  return out;
}

/** The grain as two tiles, its negative and its positive part: subtracted ('difference') then added ('lighter'), they
 *  add Plex's signed grain on the GPU, about 3 ms a paint where a per-pixel pass took 80. Made once (about 30 ms),
 *  when the browser is idle after the first open; until then the render paints without it (under a level apart). */
let tiles: { neg: HTMLCanvasElement; pos: HTMLCanvasElement } | null | undefined;
function makeTiles(): void {
  const noise = grainNoise(TILE * TILE * 3);
  const part = (sign: 1 | -1) => {
    const c = document.createElement('canvas');
    c.width = c.height = TILE;
    const ctx = c.getContext('2d');
    if (!ctx) return null;
    const d = ctx.createImageData(TILE, TILE);
    for (let q = 0, i = 0; q < TILE * TILE; q++, i += 4) {
      for (let ch = 0; ch < 3; ch++) { const v = noise[q * 3 + ch]! * sign; d.data[i + ch] = v > 0 ? v : 0; }
      d.data[i + 3] = 255;
    }
    ctx.putImageData(d, 0, 0);
    return c;
  };
  const neg = part(-1), pos = part(1);
  tiles = neg && pos ? { neg, pos } : null;
}

/** The render enlarged to w x h (the card), on a canvas `ch` rows tall (the card's, or a strip's top rows). */
function draw(ctx: CanvasRenderingContext2D, img: HTMLImageElement, w: number, h: number, ch: number): void {
  ctx.globalCompositeOperation = 'source-over';
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'low';                      // bilinear, as measured against Plex's full-size render
  ctx.drawImage(img, 0, 0, w, h);
  if (!tiles) return;
  for (const [tile, op] of [[tiles.neg, 'difference'], [tiles.pos, 'lighter']] as const) {
    const pattern = ctx.createPattern(tile, 'repeat');
    if (!pattern) continue;
    ctx.globalCompositeOperation = op;
    ctx.fillStyle = pattern;
    ctx.fillRect(0, 0, w, ch);
  }
  ctx.globalCompositeOperation = 'source-over';
}

const idle = (fn: () => void): (() => void) => {
  if (typeof requestIdleCallback === 'function') { const id = requestIdleCallback(fn, { timeout: 1000 }); return () => cancelIdleCallback(id); }
  const t = window.setTimeout(fn, 300);
  return () => window.clearTimeout(t);
};

const FILL: CSSProperties = { position: 'absolute', top: 0, left: 0, width: '100%', pointerEvents: 'none' };

/** Plex's blur at the size of the sheet card it is in, from the card's top. A copy in a short strip (the bar behind
 *  ✕ / ⓘ) passes `rows`, the strip's height: it draws only the card's top rows, the same pixels as the card's own
 *  layer under it. New colours fade in over the render they replace, which leaves once the new one is in. */
export function PlexBlur({ colors, rows, hold = false }: { colors: UltraBlurColors | null; rows?: number; hold?: boolean }) {
  const url = plexBlurUrl(colors);
  // Only a blur whose colours AND decoded render were present on the sheet's own first render paints instantly;
  // colours arriving later always fade in smoothly (even if the 4 KB render finished decoding beforehand).
  const mountedWithBlur = useRef(!!url && !!decodedImage(url)).current;
  const [layers, setLayers] = useState<string[]>(url ? [url] : []);
  if (url && layers[layers.length - 1] !== url) setLayers([...layers.slice(-1), url]);
  const top = layers[layers.length - 1];
  const [inAt, setInAt] = useState<string | null>(null);
  useEffect(() => {
    if (layers.length < 2 || inAt !== top) return;
    const t = window.setTimeout(() => setLayers((l) => l.slice(-1)), reducedMotion() ? 0 : MOTION.dur.reveal);
    return () => window.clearTimeout(t);
  }, [layers, inAt, top]);
  if (!url && !layers.length) return null;
  return <>{layers.map((u, i) => <BlurCanvas key={u} url={u} rows={rows} replaces={i > 0} initialReady={i === 0 && mountedWithBlur} hold={hold} onShown={setInAt} />)}</>;
}

function BlurCanvas({ url, rows, replaces, initialReady, hold, onShown }: { url: string; rows?: number; replaces: boolean; initialReady: boolean; hold: boolean; onShown: (url: string) => void }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [shown, setShown] = useState(false);
  // Decoded at the first frame (the tap or the warm-up loaded it): painted at once, no fade.
  const instant = useRef(!replaces && initialReady && !!decodedImage(url)).current;

  useLayoutEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const card = canvas.closest('[data-sheet-card]') as HTMLElement | null;
    let live = true;
    let stopIdle = () => {};
    const paint = (img: HTMLImageElement) => {
      if (!live) return;
      const box = card ?? canvas.parentElement;
      const w = Math.max(1, Math.round(box?.clientWidth || window.innerWidth));
      const h = Math.max(1, Math.round(box?.clientHeight || window.innerHeight));
      const ch = rows ? Math.min(rows, h) : h;
      // Half resolution, enlarged by the GPU: a quarter of the pixels to paint on the first frame, and the render is
      // a smooth gradient (measured against Plex's full-size render: the same within its own grain).
      const sw = Math.ceil(w * SCALE), sh = Math.ceil(h * SCALE), sch = Math.ceil(ch * SCALE);
      canvas.width = sw;
      canvas.height = sch;
      canvas.style.height = `${ch}px`;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      draw(ctx, img, sw, sh, sch);
      setShown(true);
      onShown(url);
      if (tiles === undefined) stopIdle = idle(() => { if (tiles === undefined) makeTiles(); if (live && tiles) draw(ctx, img, sw, sh, sch); });
    };
    const now = decodedImage(url);
    if (now) paint(now);
    else void loadImage(url, 'high').then(() => { const img = decodedImage(url); if (img) paint(img); });
    return () => { live = false; stopIdle(); };
  }, [url, rows, onShown]);

  // The first blur of an open that was not painted at the tap joins the sheet's reveal (`hold` until then, and
  // data-blur-late keeps it out while the sheet slides): it never fades in on its own before the content, and comes in
  // with the art (sheetReveal.ts); painted after the reveal, it fades in itself. New colours fade in over the render they
  // replace. Web Animations, not CSS transitions (WebKit replays transitions that ran under the slide, Dec 17).
  const late = !instant && !replaces;
  const visible = shown && !(late && hold);
  useLayoutEffect(() => {
    const canvas = ref.current;
    if (!visible || instant || !canvas) return;
    if (late) fadeInAfterReveal(canvas, SHEET_REVEAL.ms, SHEET_REVEAL.ease);
    else fadeIn(canvas, MOTION.dur.reveal, MOTION.ease.reveal);
  }, [visible, instant, late]);
  return (
    <canvas ref={ref} aria-hidden="true" data-plex-blur={shown ? 'shown' : 'loading'} data-blur-late={late ? '' : undefined}
      style={{ ...FILL, opacity: visible ? 1 : 0 }} />
  );
}

export function _resetPlexBlur(): void {
  tiles = undefined;
}
