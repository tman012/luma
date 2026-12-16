/** What holds Settings > Automation back until its cards have loaded (AutomationPage.tsx): a card's loading placeholder
 *  registers here while it is mounted, and the page fades in once none is left (or REVEAL_CAP_MS has passed). */
import { createContext, useCallback, useContext, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { MOTION } from '@/theme/motion';
import { panel } from './automationStyles';

/** The longest the page waits for a slow card: then it shows, and that card's placeholder with it. */
export const REVEAL_CAP_MS = 3000;

const Pending = createContext<{ add: () => () => void } | null>(null);

/** A card still loading its settings: holds the page back while it is mounted. */
export function CardLoading() {
  const pending = useContext(Pending);
  useLayoutEffect(() => pending?.add(), [pending]);
  return <div aria-busy="true" style={{ ...panel, height: 120 }} />;
}

export function AutomationReveal({ children }: { children: ReactNode }) {
  const count = useRef(0);
  const [shown, setShown] = useState(false);
  const show = useCallback(() => setShown(true), []);
  const api = useMemo(() => ({
    add: () => {
      count.current += 1;
      return () => { count.current -= 1; if (count.current === 0) show(); };
    },
  }), [show]);
  // Runs after every card's own layout effect: a page whose cards all answered from cache shows at once.
  useLayoutEffect(() => {
    if (count.current === 0) show();
    const t = window.setTimeout(show, REVEAL_CAP_MS);
    return () => window.clearTimeout(t);
  }, [show]);
  return (
    <Pending.Provider value={api}>
      <div data-testid="automation-page" data-shown={shown ? 'true' : 'false'} aria-busy={!shown}
        style={{ display: 'flex', flexDirection: 'column', gap: 24, opacity: shown ? 1 : 0,
          transition: `opacity ${MOTION.dur.standard}ms ${MOTION.ease.contentFade}` }}>
        {children}
      </div>
    </Pending.Provider>
  );
}
