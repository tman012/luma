import { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { LocalVoiceSheet } from '@/components/voice/LocalVoiceSheet';
import { primeVoiceAudio } from '@/utils/voiceAudio';
import { useWakeWord } from '@/hooks/useWakeWord';
import { useAuth } from '@/contexts/AuthContext';
import { useLayoutMode } from '@/contexts/LayoutModeContext';
import { apiFetch } from '../apiClient';

interface VoiceContextValue {
  voiceEnabled: boolean;
  voiceOpen: boolean;
  openVoice: () => void;
  closeVoice: () => void;
  /** Increments each time the wake word fires — sheet uses this to start listening */
  wakeSignal: number;
  /** Called by the sheet to report its current phase so wake word knows when to listen */
  setVoicePhase: (phase: 'idle' | 'listening' | 'processing' | 'speaking') => void;
}

const VoiceCtx = createContext<VoiceContextValue>({
  voiceEnabled: false,
  voiceOpen: false,
  openVoice: () => {},
  closeVoice: () => {},
  wakeSignal: 0,
  setVoicePhase: () => {},
});

export function useVoice() {
  return useContext(VoiceCtx);
}

export function VoiceProvider({ children }: { children: React.ReactNode }) {
  const { authenticated } = useAuth();
  const { mode } = useLayoutMode();
  const isCompact = mode === 'compact';
  const [voiceEnabled, setVoiceEnabled] = useState(false);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [wakeSignal, setWakeSignal] = useState(0);
  const [, setVoicePhase] = useState<'idle' | 'listening' | 'processing' | 'speaking'>('idle');

  // Voice is on when the on-server speech service is.
  useEffect(() => {
    if (!authenticated) return;
    let cancelled = false;
    (async () => {
      const local = await apiFetch('/api/voice/local/status')
        .then((r) => r.ok ? r.json() : null).catch(() => null);
      if (!cancelled && local?.enabled) setVoiceEnabled(true);
    })();
    return () => { cancelled = true; };
  }, [authenticated]);

  // Manual open (mic tap) — just shows the sheet in idle mode, wake word listens.
  // IMPORTANT: prime the AudioContext SYNCHRONOUSLY here because this is called
  // from inside a user-gesture click handler. iOS PWAs require audio unlock to
  // happen inside the gesture itself; async resume() from later code is silent.
  const openVoice = useCallback(() => {
    try { primeVoiceAudio(); } catch { /* */ }
    setVoiceOpen(true);
  }, []);
  const closeVoice = useCallback(() => { setVoiceOpen(false); setVoicePhase('idle'); }, []);

  // Wake word is active ONLY when the sheet is closed.
  // When the sheet is open, SpeechRecognition must be fully stopped so
  // getUserMedia can acquire the mic exclusively (mobile browsers only
  // allow one mic consumer at a time).
  const wakeWordEnabled = voiceEnabled && !voiceOpen && !isCompact;

  useWakeWord({
    enabled: wakeWordEnabled,
    // Local voice keeps all audio in the house: only the kiosk app's
    // on-device recognizer may listen for the wake word.
    nativeOnly: true,
    onWake: useCallback(() => {
      setVoiceOpen(true);
      setWakeSignal((c) => c + 1);
    }, []),
  });

  return (
    <VoiceCtx.Provider value={{ voiceEnabled, voiceOpen, openVoice, closeVoice, wakeSignal, setVoicePhase }}>
      {children}
      {voiceEnabled && !isCompact && (
        <LocalVoiceSheet open={voiceOpen} onClose={closeVoice} />
      )}
    </VoiceCtx.Provider>
  );
}
