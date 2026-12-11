import { useState, useEffect, useRef } from 'react';
import { useVoice } from '@/contexts/VoiceContext';
import { STARTERS } from '@/components/voice/LocalVoiceSheet';

const EMBER_FAMILY = "'Amazon Ember', -apple-system, BlinkMacSystemFont, sans-serif";

export function HeroOrb() {
  const { voiceEnabled, openVoice } = useVoice();
  const [quoteIndex, setQuoteIndex] = useState(0);
  const [fade, setFade] = useState(true);
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // Cycle quotes every 8 seconds with fade transition
  useEffect(() => {
    intervalRef.current = setInterval(() => {
      setFade(false);
      setTimeout(() => {
        setQuoteIndex((i) => (i + 1) % STARTERS.length);
        setFade(true);
      }, 400);
    }, 8000);
    return () => { if (intervalRef.current) clearInterval(intervalRef.current); };
  }, []);

  if (!voiceEnabled) return null;

  return (
    <p
      onClick={openVoice}
      className="absolute inset-x-0 z-30"
      style={{
        fontFamily: EMBER_FAMILY,
        fontSize: 24,
        fontWeight: 300,
        fontStyle: 'italic',
        color: 'rgba(255,255,255,0.55)',
        letterSpacing: '0.02em',
        textAlign: 'center',
        bottom: 28,
        opacity: fade ? 1 : 0,
        transition: 'opacity 0.4s ease',
        userSelect: 'none',
        cursor: 'pointer',
      }}
    >
      Tap the orb and say &ldquo;{STARTERS[quoteIndex % STARTERS.length]}&rdquo;
    </p>
  );
}
