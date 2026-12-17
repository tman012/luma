import { useRef, useCallback, useEffect, type RefObject } from 'react';
import { MOTION } from '@/theme/motion';

/** Release dismisses past this share of the sheet height (or > 0.5 px/ms down). MOTION.md §1.5 */
const DISMISS_FRACTION = 0.33;

interface SwipeToDismissOptions {
  /** Element ref whose scrollTop is checked (modal scroll container) */
  scrollRef: RefObject<HTMLDivElement | null>;
  /** Called when swipe threshold is met */
  onDismiss: () => void;
  /** Whether swipe is enabled (e.g. only in 'visible' phase) */
  enabled?: boolean;
}

interface SwipeToDismissResult {
  /** Touch handlers to spread on the scroll container */
  handlers: {
    onTouchStart: (e: React.TouchEvent) => void;
    onTouchMove: (e: React.TouchEvent) => void;
    onTouchEnd: () => void;
    onTouchCancel: () => void;
  };
}

/**
 * Hook that tracks downward swipe gestures on a modal scroll container.
 * Only activates when scrollTop === 0 and dragging downward.
 * Dismisses on velocity > 0.5px/ms OR distance > 33% of container height.
 *
 * Critical: never leave transform/tracking stuck — that traps native scroll
 * (especially "can't scroll back up" after a cancelled or interrupted gesture).
 */
export function useSwipeToDismiss({
  scrollRef,
  onDismiss,
  enabled = true,
}: SwipeToDismissOptions): SwipeToDismissResult {
  const stateRef = useRef({
    startY: 0,
    startX: 0,
    startTime: 0,
    currentY: 0,
    prevY: 0,
    prevTime: 0,
    lastTime: 0,
    isDragging: false,
    isTracking: false,
    translateY: 0,
    backdropOpacity: 1,
  });

  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  /** True once a swipe crossed the dismiss threshold and is sliding off-screen; prevents the
   *  `enabled` -> false transition on phase='exiting' from snapping the sheet back to y=0. */
  const dismissingRef = useRef(false);

  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([]);
  useEffect(() => () => { timersRef.current.forEach(clearTimeout); }, []);

  const resetGesture = useCallback((opts?: { clearDom?: boolean }) => {
    const s = stateRef.current;
    s.isTracking = false;
    s.isDragging = false;
    s.translateY = 0;
    s.backdropOpacity = 1;
    if (opts?.clearDom !== false && !dismissingRef.current) {
      const el = scrollRef.current;
      if (el) applyTransform(el, 0, 1, '');
    }
  }, [scrollRef]);

  // If swipe is disabled (nested sheet open) or unmounts mid-gesture, drop any
  // stuck card transform so the underlying modal can scroll again — unless we
  // ourselves are finishing a swipe-to-dismiss exit off the bottom of the screen.
  useEffect(() => {
    if (!enabled && !dismissingRef.current) resetGesture();
  }, [enabled, resetGesture]);

  // Non-passive native touchmove listener: once a downward pull at scrollTop <= 0 activates,
  // preventDefault() stops iOS Safari's native overscroll rubber-band bounce from fighting our
  // translate3d drag transform. Normal upward/sideways scrolls remain untouched.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onNativeTouchMove = (e: TouchEvent) => {
      const s = stateRef.current;
      if (!enabledRef.current || !s.isTracking || el.scrollTop > 0) return;
      const touch = e.touches[0];
      if (!touch) return;
      const deltaY = touch.clientY - s.startY;
      const deltaX = touch.clientX - s.startX;
      if (deltaY > 0 && Math.abs(deltaY) >= Math.abs(deltaX) && (s.isDragging || deltaY >= 14)) {
        if (e.cancelable) e.preventDefault();
      }
    };
    el.addEventListener('touchmove', onNativeTouchMove, { passive: false });
    return () => el.removeEventListener('touchmove', onNativeTouchMove);
  }, [scrollRef]);

  const onTouchStart = useCallback((e: React.TouchEvent) => {
    const el = scrollRef.current;
    // Always clear leftover drag from a cancelled prior gesture first —
    // otherwise a stale isTracking/transform blocks upward scroll.
    if (!enabledRef.current || !el || el.scrollTop > 0) {
      resetGesture();
      return;
    }

    const touch = e.touches[0]!;
    const s = stateRef.current;
    const now = Date.now();
    s.startY = touch.clientY;
    s.startX = touch.clientX;
    s.startTime = now;
    s.currentY = touch.clientY;
    s.prevY = touch.clientY;
    s.prevTime = now;
    s.lastTime = now;
    s.isTracking = true;
    s.isDragging = false;
    s.translateY = 0;
    s.backdropOpacity = 1;
  }, [scrollRef, resetGesture]);

  const onTouchMove = useCallback((e: React.TouchEvent) => {
    if (!enabledRef.current) {
      resetGesture();
      return;
    }

    const s = stateRef.current;
    if (!s.isTracking) return;

    const el = scrollRef.current;
    if (!el) return;

    const touch = e.touches[0]!;
    const deltaY = touch.clientY - s.startY;
    const deltaX = touch.clientX - s.startX;

    // Content scrolled away from top — never fight native scroll.
    if (el.scrollTop > 0) {
      resetGesture();
      return;
    }

    // Upward / mostly-horizontal movement = native scroll, not dismiss.
    if (deltaY <= 0 || Math.abs(deltaX) > Math.abs(deltaY) + 6) {
      if (s.isDragging) {
        s.isDragging = false;
        s.translateY = 0;
        s.backdropOpacity = 1;
        applyTransform(el, 0, 1, '');
      }
      // Commit to native scroll once the finger clearly moves up.
      if (deltaY < -8) {
        s.isTracking = false;
      }
      return;
    }

    // Require intentional pull before capturing the gesture (avoids sticky scroll).
    const ACTIVATE_PX = 14;
    if (!s.isDragging && deltaY < ACTIVATE_PX) return;

    const now = Date.now();
    // Keep a recent sample window (~40-100 ms) so a pause-then-flick dismisses naturally like iOS.
    if (now - s.prevTime > 80) {
      s.prevY = s.currentY;
      s.prevTime = s.lastTime;
    }
    s.isDragging = true;
    s.currentY = touch.clientY;
    s.lastTime = now;

    // Subtract the activation deadzone so the sheet begins moving smoothly from 0 px with no jump,
    // tracking nearly 1:1 with the finger for a responsive native sheet feel.
    const dampened = Math.max(0, deltaY - ACTIVATE_PX) * 0.92;
    s.translateY = dampened;

    const containerH = el.parentElement?.clientHeight || window.innerHeight;
    const progress = Math.min(dampened / (containerH * DISMISS_FRACTION), 1);
    s.backdropOpacity = 1 - progress * 0.7;

    applyTransform(el, dampened, s.backdropOpacity, '');
  }, [scrollRef, resetGesture]);

  const finishGesture = useCallback(() => {
    const s = stateRef.current;
    if (!s.isTracking && !s.isDragging) return;
    const wasDragging = s.isDragging;
    s.isTracking = false;

    const el = scrollRef.current;
    if (!el || !wasDragging) {
      resetGesture();
      return;
    }

    const now = Date.now();
    const recentElapsed = now - s.prevTime;
    const recentVel = recentElapsed > 0 && recentElapsed < 200 ? (s.currentY - s.prevY) / recentElapsed : 0;
    const totalElapsed = now - s.startTime;
    const totalVel = totalElapsed > 0 ? (s.currentY - s.startY) / totalElapsed : 0;
    const velocity = Math.max(recentVel, totalVel);
    const containerH = el.parentElement?.clientHeight || window.innerHeight;
    const threshold = containerH * DISMISS_FRACTION;

    if (enabledRef.current && (velocity > 0.45 || s.translateY > threshold)) {
      s.isDragging = false;
      dismissingRef.current = true;
      // Continue smoothly from where the finger left it off the bottom of the screen.
      const outMs = Math.round(Math.max(MOTION.dur.sheetDragMin, MOTION.dur.sheetExit * Math.max(0, containerH - s.translateY) / containerH));
      applyTransform(el, containerH, 0, `transform ${outMs}ms ${MOTION.ease.sheetExit}`, `opacity ${outMs}ms ${MOTION.ease.sheetScrimExit}`);
      const overlay = el.closest('[data-modal]') as HTMLElement | null;
      overlay?.setAttribute('data-swipe-dismissed', 'true');
      timersRef.current.push(setTimeout(() => onDismiss(), outMs));
    } else {
      s.isDragging = false;
      // Snap back smoothly from where it is with the sheet curve (no overshoot), duration scaled by the distance left.
      const backMs = Math.round(Math.max(MOTION.dur.sheetDragMin, MOTION.dur.sheetEnter * Math.min(1, s.translateY / containerH)));
      s.translateY = 0;
      s.backdropOpacity = 1;
      applyTransform(el, 0, 1, `transform ${backMs}ms ${MOTION.ease.sheet}`, `opacity ${backMs}ms ${MOTION.ease.sheetScrimEnter}`);

      timersRef.current.push(setTimeout(() => {
        if (el && !dismissingRef.current) applyTransform(el, 0, 1, '');
      }, backMs + 16));
    }
  }, [scrollRef, onDismiss, resetGesture]);

  const onTouchEnd = useCallback(() => {
    finishGesture();
  }, [finishGesture]);

  const onTouchCancel = useCallback(() => {
    // Interrupted gestures must never leave transform/preventDefault sticky.
    resetGesture();
  }, [resetGesture]);

  return {
    handlers: {
      onTouchStart,
      onTouchMove,
      onTouchEnd,
      onTouchCancel,
    },
  };
}

/** Apply transform + backdrop opacity directly to DOM for 60/120fps during drag.
 *  Prefers `[data-swipe-wrapper]` (decoupled from Framer Motion's transform on `[data-sheet-card]`),
 *  falling back to `[data-sheet-card]` for non-DetailSheet surfaces. */
function applyTransform(
  scrollEl: HTMLElement,
  translateY: number,
  backdropOpacity: number,
  transition: string,
  scrimTransition = '',
) {
  const target =
    (scrollEl.closest('[data-swipe-wrapper]') as HTMLElement | null) ??
    (scrollEl.closest('[data-sheet-card]') as HTMLElement | null) ??
    scrollEl.parentElement;
  if (target) {
    target.style.transition = transition ? transition : '';
    target.style.transform =
      translateY > 0 ? `translate3d(0, ${translateY}px, 0)` : transition ? 'translate3d(0, 0, 0)' : '';
  }

  const overlay = scrollEl.closest('[data-modal]') as HTMLElement | null;
  if (overlay?.hasAttribute('data-no-scrim')) return;
  const scrim = overlay?.querySelector<HTMLElement>('[data-sheet-scrim]');
  if (scrim) { scrim.style.transition = scrimTransition; scrim.style.opacity = String(MOTION.scrim * backdropOpacity); }
  else if (overlay) {
    overlay.style.backgroundColor = `rgba(0,0,0,${MOTION.scrim * backdropOpacity})`;
  }
}
