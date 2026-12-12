import { useEffect, useRef } from 'react';

/**
 * Wake word for the kiosk app only. The LumaKiosk Android app listens on the device (Vosk) and exposes
 * `window.LumaKiosk`; here we pass it the wake word and wait for its `luma-native-wake` event. A browser never listens:
 * its SpeechRecognition would send audio out of the house.
 */
interface LumaKioskBridge {
  isNativeWakeWordAvailable?: () => boolean;
  pauseWakeWord?: () => void;
  resumeWakeWord?: () => void;
  setWakeWord?: (word: string) => void;
}

const WAKE_WORD = 'alfred';
/** Ignore a second wake this soon after the first. */
const COOLDOWN_MS = 1500;

function getLumaBridge(): LumaKioskBridge | null {
  const b = (window as unknown as { LumaKiosk?: LumaKioskBridge }).LumaKiosk;
  if (!b || typeof b.isNativeWakeWordAvailable !== 'function') return null;
  try {
    return b.isNativeWakeWordAvailable() ? b : null;
  } catch {
    return null;
  }
}

export function useWakeWord({ enabled, onWake }: {
  /** Listen now (the app stops its recognizer otherwise, so the mic is free). */
  enabled: boolean;
  onWake: () => void;
}) {
  const onWakeRef = useRef(onWake);
  onWakeRef.current = onWake;
  const lastWakeRef = useRef(0);

  useEffect(() => {
    const bridge = getLumaBridge();
    if (!bridge) return;
    try { bridge.setWakeWord?.(WAKE_WORD); } catch { /* */ }
    if (!enabled) {
      try { bridge.pauseWakeWord?.(); } catch { /* */ }
      return;
    }
    try { bridge.resumeWakeWord?.(); } catch { /* */ }

    const handleWake = () => {
      const now = Date.now();
      if (now - lastWakeRef.current < COOLDOWN_MS) return;
      lastWakeRef.current = now;
      onWakeRef.current();
    };
    window.addEventListener('luma-native-wake', handleWake);
    return () => {
      window.removeEventListener('luma-native-wake', handleWake);
      try { bridge.pauseWakeWord?.(); } catch { /* */ }
    };
  }, [enabled]);
}
