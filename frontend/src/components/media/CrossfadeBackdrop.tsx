import { useEffect, useRef } from 'react';

interface CrossfadeBackdropProps {
  /** The backdrop URL for the currently active movie. */
  currentImage: string | null;
  /** The backdrop URL for the previously active movie (used for crossfade). */
  prevImage: string | null;
  /** Swap images with no fade (reduced motion). */
  instant?: boolean;
}

/**
 * Two-layer crossfade backdrop.
 *
 * Key design decisions for smooth transitions:
 * - Two persistent <div> layers — never unmounted/remounted.
 * - Background-image swaps (no <img> key changes that trigger remounts).
 * - Opacity transition for crossfade; CSS handles the timing.
 */
export function CrossfadeBackdrop({
  currentImage,
  prevImage,
  instant,
}: CrossfadeBackdropProps) {
  // Which layer (0 or 1) is currently "on top" (opacity-100).
  const activeLayerRef = useRef(0);
  const prevUrlRef = useRef(currentImage);
  const layerARef = useRef<HTMLDivElement>(null);
  const layerBRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (currentImage === prevUrlRef.current) return;

    const incoming = activeLayerRef.current === 0 ? layerBRef.current : layerARef.current;
    const outgoing = activeLayerRef.current === 0 ? layerARef.current : layerBRef.current;

    if (incoming && currentImage) {
      // Set the new image on the hidden layer before fading it in.
      incoming.style.backgroundImage = `url(${currentImage})`;
    }

    // Small rAF delay so the browser paints the new background-image
    // before we start the opacity transition.
    requestAnimationFrame(() => {
      if (incoming) incoming.style.opacity = '1';
      if (outgoing) outgoing.style.opacity = '0';
    });

    activeLayerRef.current = activeLayerRef.current === 0 ? 1 : 0;
    prevUrlRef.current = currentImage;
  }, [currentImage]);

  // Set the initial image on mount.
  useEffect(() => {
    if (currentImage && layerARef.current) {
      layerARef.current.style.backgroundImage = `url(${currentImage})`;
      layerARef.current.style.opacity = '1';
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  if (!currentImage && !prevImage) return null;

  const shared =
    'absolute inset-0 h-full w-full bg-cover bg-center bg-no-repeat transition-opacity duration-[1200ms] ease-in-out';

  return (
    <div className="absolute inset-0 overflow-hidden">
      {/* Layer A — starts visible */}
      <div
        ref={layerARef}
        className={shared}
        style={{ opacity: 1, ...(instant ? { transition: 'none' } : null) }}
      />
      {/* Layer B — starts hidden */}
      <div
        ref={layerBRef}
        className={shared}
        style={{ opacity: 0, ...(instant ? { transition: 'none' } : null) }}
      />
    </div>
  );
}
