/** Luma is a phone app. On a computer it is only the place to set it up: Get Started, sign-in and Settings.
 * A computer is a wide window with a mouse; a tablet, at any width, gets the phone app. */
import { useEffect, useState } from 'react';

export const DESKTOP_QUERY = '(min-width: 1024px) and (hover: hover) and (pointer: fine)';

/** True on a computer, kept live as the window resizes. */
export function useDesktop(): boolean {
  const [desktop, setDesktop] = useState(() => typeof window !== 'undefined' && !!window.matchMedia?.(DESKTOP_QUERY).matches);
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia(DESKTOP_QUERY);
    const sync = () => setDesktop(mq.matches);
    sync();
    mq.addEventListener?.('change', sync);
    return () => mq.removeEventListener?.('change', sync);
  }, []);
  return desktop;
}
