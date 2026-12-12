import { useState, useEffect, useRef, useCallback } from 'react';
import { formatRuntime } from '@/utils/image';
import { CrossfadeBackdrop } from './CrossfadeBackdrop';
import { useModalHost } from '@/contexts/ModalHostContext';
import { useLayoutMode } from '@/contexts/LayoutModeContext';
import type { HeroMovie } from '@/services/types';

/** How long the next backdrop may take to load before the slide changes anyway. */
const PRELOAD_MS = 6000;
const ROTATE_MS = 8000;

/** True while the page is hidden (another tab, minimized). */
function useDocumentHidden(): boolean {
  const [hidden, setHidden] = useState(() => document.hidden);
  useEffect(() => {
    const sync = () => setHidden(document.hidden);
    sync();
    document.addEventListener('visibilitychange', sync);
    return () => document.removeEventListener('visibilitychange', sync);
  }, []);
  return hidden;
}

/** prefers-reduced-motion: reduce, kept live. */
function useReducedMotion(): boolean {
  const query = '(prefers-reduced-motion: reduce)';
  const [reduced, setReduced] = useState(() => !!window.matchMedia?.(query).matches);
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia(query);
    const sync = () => setReduced(mq.matches);
    sync();
    mq.addEventListener?.('change', sync);
    return () => mq.removeEventListener?.('change', sync);
  }, []);
  return reduced;
}

/** Preload an image URL. Resolves when loaded or after timeout. */
function preloadImage(url: string | null, timeoutMs = PRELOAD_MS): Promise<void> {
  if (!url) return Promise.resolve();
  return new Promise<void>((resolve) => {
    const img = new Image();
    const timer = setTimeout(resolve, timeoutMs);
    img.onload = () => { clearTimeout(timer); resolve(); };
    img.onerror = () => { clearTimeout(timer); resolve(); };
    img.src = url;
  });
}

/** The kiosk home's slideshow (>=1024px). Nothing to interact with but the title, which opens the details popup.
 *  Rotation pauses while the tab is hidden, and fades are instant under reduced motion. */
export function HeroSection({ movies }: { movies: HeroMovie[] }) {
  const [activeIndex, setActiveIndex] = useState(0);
  const activeIndexRef = useRef(0);
  activeIndexRef.current = activeIndex;
  const prevIndexRef = useRef(0);
  const transitioningRef = useRef(false);

  const { openMovie } = useModalHost();
  const { isTablet } = useLayoutMode();
  const pageHidden = useDocumentHidden();
  const reducedMotion = useReducedMotion();

  // A tablet stops rotating under an open popup (less repainting behind it).
  const [modalOpen, setModalOpen] = useState(false);
  useEffect(() => {
    if (!isTablet) return;
    const root = document.getElementById('root');
    if (!root) return;
    const sync = () => setModalOpen(root.hasAttribute('data-modal-open'));
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ['data-modal-open'] });
    return () => observer.disconnect();
  }, [isTablet]);

  /** Advance to a new index after preloading its backdrop, so the crossfade never lands on an empty layer. */
  const advanceTo = useCallback((nextIndex: number) => {
    if (transitioningRef.current) return;
    transitioningRef.current = true;
    preloadImage(movies[nextIndex]?.backdropUrl ?? null).then(() => {
      setActiveIndex((prev) => {
        prevIndexRef.current = prev;
        return nextIndex;
      });
      transitioningRef.current = false;
    });
  }, [movies]);

  useEffect(() => {
    if (movies.length <= 1 || modalOpen || pageHidden) return;
    // Read the index from a ref; no side effects inside a state updater.
    const timer = setInterval(() => advanceTo((activeIndexRef.current + 1) % movies.length), ROTATE_MS);
    return () => clearInterval(timer);
  }, [movies.length, advanceTo, modalOpen, pageHidden]);

  const movie = movies[activeIndex];
  if (!movie) return null;

  const openDetails = () => {
    if (!movie.ratingKey) return;
    openMovie({
      ratingKey: movie.ratingKey,
      tmdbId: movie.tmdbId ?? undefined,
      origin: 'hero',
      onPersonSearch: (name, personId) => {
        window.dispatchEvent(new CustomEvent('search-query', { detail: { query: name, tab: 'people', personId } }));
      },
    });
  };

  const chips: string[] = [];
  if (movie.year) chips.push(String(movie.year));
  if (movie.duration > 0) chips.push(formatRuntime(movie.duration));
  if (movie.contentRating) chips.push(movie.contentRating);

  return (
    <section className="relative h-dvh w-full select-none overflow-hidden" data-hero-display-only aria-roledescription="slideshow">
      <CrossfadeBackdrop currentImage={movie.backdropUrl} prevImage={movies[prevIndexRef.current]?.backdropUrl ?? null}
        instant={reducedMotion} />
      <div className="absolute inset-0 bg-gradient-to-t from-kiosk-black via-kiosk-black/50 to-kiosk-black/20" />

      <div data-hero-content className="pointer-events-none absolute bottom-[72px] left-[64px] z-10" style={{ maxWidth: 760 }}>
        {/* v241 (H2): the title as text, 96px regular; no clearlogo */}
        <h1 data-hero-h2-title className="text-[#e2e2e9]"
          style={{ margin: 0, fontSize: 96, fontWeight: 400, letterSpacing: '-1.5px', lineHeight: 1 }}>
          <button
            type="button"
            data-hero-title
            onClick={openDetails}
            className="pointer-events-auto cursor-pointer rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white"
            style={{ background: 'none', border: 0, padding: 0, font: 'inherit', color: 'inherit', letterSpacing: 'inherit' }}
          >
            {movie.title}
          </button>
        </h1>

        {chips.length > 0 && (
          <p data-hero-chips style={{ margin: '16px 0 12px', fontSize: 16 }}>
            {chips.map(c => (
              <span key={c} data-hero-chip
                style={{ display: 'inline-block', border: '1px solid #8e9099', borderRadius: 8, padding: '4px 12px',
                  fontSize: 14, marginRight: 8, color: '#e2e2e9' }}>{c}</span>
            ))}
          </p>
        )}

        {movie.summary && (
          <p data-hero-plot style={{ margin: 0, fontSize: 18, color: '#e2e2e9', whiteSpace: 'nowrap', overflow: 'hidden',
            textOverflow: 'ellipsis', maxWidth: 720 }}>
            {movie.summary}
          </p>
        )}

        {movie.genres && movie.genres.length > 0 && (
          <div className="mt-5 flex gap-3">
            {movie.genres.map((genre) => (
              <span key={genre} className="rounded-full bg-glass-10 px-4 py-1.5 text-[16px] text-white/70">{genre}</span>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
