/** Shared bottom-sheet motion helper (`useModalMotion`) for PersonDetailModal and SimpleSheet
 *  (MovieDetailModal and TvDetailModal now use DetailSheet with Framer Motion).
 *  Reduced motion: opacity only, --m-dur-fast. WAAPI, transform/opacity only. */
import { createContext, useContext, useLayoutEffect, useRef, useState } from 'react';
import { MOTION, reducedMotion } from '@/theme/motion';
import { useCloseOnce } from '@/components/motion/useSurfacePresence';
import { SHEET_MOVING_EVENT } from '@/services/modalPrefetch';
import { SHEET_HELD_ATTR, settleAnimations } from '@/loading/sheetPresent';

const Entering = createContext(false);
export const useSheetEntering = () => useContext(Entering);

/** Enter fallback: the sheet counts as entered this long after the enter duration even without `finished`. */
export const ENTER_FALLBACK_SLACK_MS = MOTION.dur.settleSlack;
export { useCloseOnce };

/** The bottom sheets' motion (PersonDetail, SimpleSheet), the phone sheet rule: an opaque card slides up from
 *  translateY(100%) and the scrim fades; once `phase` is 'exiting' both play back from where they are. Reduced
 *  motion: opacity only, --m-dur-fast. WAAPI, transform/opacity only. */
export function useModalMotion(
  phase: string,
  scrimRef: React.RefObject<HTMLElement | null>,
  cardRef: React.RefObject<HTMLElement | null>,
) {
  const anims = useRef<Animation[]>([]);
  const entered = useRef(false);
  const [entering, setEntering] = useState(true);
  // html[data-luma-modal] while a modal is up: surfaces under it drop their backdrop blur, so the enter/exit
  // stay compositor-only instead of re-blurring every frame.
  useLayoutEffect(() => {
    const h = document.documentElement;
    h.dataset.lumaModal = String(Number(h.dataset.lumaModal || 0) + 1);
    return () => {
      const n = Number(h.dataset.lumaModal || 1) - 1;
      if (n > 0) h.dataset.lumaModal = String(n);
      else delete h.dataset.lumaModal;
    };
  }, []);
  useLayoutEffect(() => {
    const card = cardRef.current;
    const scrim = scrimRef.current;
    const ok = (el: HTMLElement | null): el is HTMLElement => !!el && typeof el.animate === 'function';
    card?.setAttribute('data-modal-card', 'bottom');
    // A close before it shows plays nothing.
    if (!entered.current && phase === 'exiting') {
      if (scrim) {
        scrim.style.visibility = 'hidden';
        scrim.style.opacity = '0';
        scrim.style.pointerEvents = 'none';
        scrim.setAttribute(SHEET_HELD_ATTR, '');
      }
      return;
    }
    if (scrim?.hasAttribute(SHEET_HELD_ATTR)) {
      scrim.removeAttribute(SHEET_HELD_ATTR);
      scrim.style.visibility = '';
      scrim.style.opacity = '';
      scrim.style.pointerEvents = '';
      settleAnimations(card);
    }
    const rm = reducedMotion();
    const stop = () => {
      anims.current.forEach((a) => a.cancel());
      anims.current = [];
    };
    const down = 'translate3d(0, 100%, 0)';
    if (phase === 'exiting') {
      const cs = ok(card) ? getComputedStyle(card) : null;
      const curT = cs && cs.transform !== 'none' ? cs.transform : 'none';
      const curO = cs ? cs.opacity : '1';
      const so = ok(scrim) ? getComputedStyle(scrim).opacity : '1';
      stop();
      const d = rm ? MOTION.dur.fast : MOTION.dur.sheetExit;
      if (ok(card)) {
        anims.current.push(
          card.animate(
            rm ? [{ opacity: curO }, { opacity: 0 }] : [{ transform: curT, opacity: curO }, { transform: down, opacity: 1 }],
            { duration: d, easing: MOTION.ease.sheetExit, fill: 'forwards' },
          ),
        );
      }
      if (ok(scrim) && scrim !== card) {
        anims.current.push(
          scrim.animate([{ opacity: so }, { opacity: 0 }], {
            duration: rm ? d : MOTION.dur.sheetScrimExit,
            easing: MOTION.ease.sheetScrimExit,
            fill: 'forwards',
          }),
        );
      }
      return;
    }
    if (entered.current) {
      if (anims.current.length) stop();
      return;
    }
    entered.current = true;
    if (ok(scrim) && scrim !== card) {
      anims.current.push(
        scrim.animate([{ opacity: 0 }, { opacity: 1 }], {
          duration: rm ? MOTION.dur.fast : MOTION.dur.sheetScrimEnter,
          easing: rm ? MOTION.ease.standard : MOTION.ease.sheetScrimEnter,
        }),
      );
    }
    if (ok(card)) {
      anims.current.push(
        card.animate(
          rm ? [{ opacity: 0 }, { opacity: 1 }] : [{ transform: down, opacity: 1 }, { transform: 'none', opacity: 1 }],
          { duration: rm ? MOTION.dur.fast : MOTION.dur.sheetEnter, easing: MOTION.ease.sheet },
        ),
      );
    }
    const enter = anims.current[anims.current.length - 1];
    window.dispatchEvent(new Event(SHEET_MOVING_EVENT));
    if (!enter) {
      setEntering(false);
      return;
    }
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      window.clearTimeout(fallback);
      setEntering(false);
      anims.current = anims.current.filter((x) => x !== enter);
      card?.dispatchEvent(new CustomEvent('luma:sheet-entered', { bubbles: true }));
    };
    const fallback = window.setTimeout(finish, (rm ? MOTION.dur.fast : MOTION.dur.sheetEnter) + ENTER_FALLBACK_SLACK_MS);
    enter.finished.then(finish, () => {
      window.clearTimeout(fallback);
      setEntering(false);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase === 'exiting']);
  return entering;
}
