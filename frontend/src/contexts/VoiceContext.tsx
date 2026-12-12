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
}

const VoiceCtx = createContext<VoiceContextValue>({
  voiceEnabled: false,
  voiceOpen: false,
  openVoice: () => {},
  closeVoice: () => {},
  wakeSignal: 0,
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
  const closeVoice = useCallback(() => setVoiceOpen(false), []);

  // Wake word is active ONLY when the sheet is closed.
  // An open sheet needs the mic to itself.
  const wakeWordEnabled = voiceEnabled && !voiceOpen && !isCompact;

  useWakeWord({
    enabled: wakeWordEnabled,
    onWake: useCallback(() => {
      setVoiceOpen(true);
      setWakeSignal((c) => c + 1);
    }, []),
  });

  return (
    <VoiceCtx.Provider value={{ voiceEnabled, voiceOpen, openVoice, closeVoice, wakeSignal }}>
      {children}
      {voiceEnabled && !isCompact && (
        <LocalVoiceSheet open={voiceOpen} onClose={closeVoice} />
      )}
    </VoiceCtx.Provider>
  );
}
