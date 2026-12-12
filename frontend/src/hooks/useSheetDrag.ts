import { useCallback, useRef, useState, type TouchEvent } from 'react';

/** Drag a bottom sheet down by its grab handle (`[data-sheet-handle]`) to close it. Only the handle drags, so the
 *  list inside always scrolls. An interrupted touch (a call, the app switcher) puts the sheet back.
 *  SimpleSheet has its own drag (it moves the panel without re-rendering). */
export function useSheetDrag({ onDismiss, threshold = 120, canDismiss = true, nested = false }: {
  onDismiss: () => void;
  /** A release past this distance (px) closes the sheet. */
  threshold?: number;
  canDismiss?: boolean;
  /** The sheet sits inside another swipeable sheet: keep its touches from reaching that one. */
  nested?: boolean;
}) {
  const drag = useRef({ active: false, startY: 0, dy: 0 });
  const [dragOffset, setDragOffset] = useState(0);

  const onTouchStart = useCallback((e: TouchEvent) => {
    if (nested) e.stopPropagation();
    const onHandle = !!(e.target as HTMLElement).closest('[data-sheet-handle]');
    drag.current = { active: canDismiss && onHandle && e.touches.length > 0, startY: e.touches[0]?.clientY ?? 0, dy: 0 };
  }, [canDismiss, nested]);

  const onTouchMove = useCallback((e: TouchEvent) => {
    const d = drag.current;
    if (!d.active || e.touches.length === 0) return;
    if (nested) e.stopPropagation();
    d.dy = Math.max(0, e.touches[0]!.clientY - d.startY);
    setDragOffset(d.dy);
  }, [nested]);

  const onTouchCancel = useCallback(() => {
    drag.current.active = false;
    setDragOffset(0);
  }, []);

  const onTouchEnd = useCallback((e: TouchEvent) => {
    if (nested) e.stopPropagation();
    const d = drag.current;
    if (!d.active) return;
    if (d.dy > threshold && canDismiss) { d.active = false; onDismiss(); } else onTouchCancel();
  }, [nested, threshold, canDismiss, onDismiss, onTouchCancel]);

  return { dragOffset, dragHandlers: { onTouchStart, onTouchMove, onTouchEnd, onTouchCancel } };
}
