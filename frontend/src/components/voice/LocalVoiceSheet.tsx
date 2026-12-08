import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { LivingOrb } from '@/components/voice/VoiceAssistantSheet';
import { useVoice } from '@/contexts/VoiceContext';
import { useLocalVoice, type LocalVoiceItem } from '@/hooks/useLocalVoice';

const EMBER_FAMILY = "'Amazon Ember', -apple-system, BlinkMacSystemFont, sans-serif";

export const STARTERS = [
  'Do we have Bluey?',
  'Play Paddington 2 in the family room',
  'Download Severance season 2',
  "What's downloading?",
  "What's on the watchlist?",
  "What's on TV this week?",
];

function kind(mediaType?: string | null): string {
  if (mediaType === 'show' || mediaType === 'tv') return 'TV';
  if (mediaType === 'movie') return 'Movie';
  return '';
}

function ItemCard({ item }: { item: LocalVoiceItem }) {
  const meta = [item.year, kind(item.media_type), item.subtitle].filter(Boolean).join(' · ');
  return (
    <div
      className="rounded-xl px-4 py-3 text-left"
      style={{ background: 'rgba(255,255,255,0.07)', border: '1px solid rgba(255,255,255,0.10)' }}
    >
      <div className="text-[19px] text-white/90" style={{ fontWeight: 500 }}>{item.title}</div>
      {meta && <div className="text-[15px] text-white/50 mt-0.5">{meta}</div>}
      {item.overview && <div className="text-[15px] text-white/60 mt-2 line-clamp-3">{item.overview}</div>}
      {item.cast && item.cast.length > 0 && (
        <div className="text-[14px] text-white/40 mt-2">With {item.cast.join(', ')}</div>
      )}
    </div>
  );
}

/** Floating orb that opens local voice (there is no browser wake word in
 *  local mode, so this is the way in outside the kiosk app). */
function OrbLauncher({ onOpen }: { onOpen: () => void }) {
  return createPortal(
    <button
      type="button"
      onClick={onOpen}
      aria-label="Talk to Luma"
      data-testid="local-voice-launcher"
      className="local-voice-launcher"
      style={{
        position: 'fixed', right: 28, bottom: 28, zIndex: 10000, width: 76, height: 76, borderRadius: '50%',
        border: '1px solid rgba(255,255,255,0.25)', cursor: 'pointer',
        background: 'radial-gradient(circle at 35% 30%, rgba(190,225,255,0.95), rgba(90,140,255,0.75) 38%, rgba(120,60,220,0.6) 70%, rgba(20,10,60,0.4))',
        boxShadow: '0 0 28px rgba(120,150,255,0.55), 0 0 60px rgba(120,80,255,0.25)',
        animation: 'localOrbBreath 4s ease-in-out infinite',
      }}
    >
      <style>{`@keyframes localOrbBreath { 0%,100% { transform: scale(1); filter: brightness(1); }
        50% { transform: scale(1.06); filter: brightness(1.15); } }`}</style>
    </button>,
    document.body,
  );
}

export function LocalVoiceSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const voice = useVoice();
  const v = useLocalVoice();
  const [scale, setScale] = useState(1);
  const lastWake = useRef(voice.wakeSignal);
  const wasOpen = useRef(false);

  // Start listening as soon as the sheet opens (the open itself was a tap or
  // the wake word), and again on each wake word while open.
  useEffect(() => {
    if (open && !wasOpen.current) { v.clear(); void v.startListening(); }
    if (!open && wasOpen.current) v.cancel();
    wasOpen.current = open;
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (open && voice.wakeSignal !== lastWake.current) void v.startListening();
    lastWake.current = voice.wakeSignal;
  }, [voice.wakeSignal, open]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const map: Record<string, 'idle' | 'listening' | 'processing' | 'speaking'> = {
      idle: 'idle', listening: 'listening', thinking: 'processing', speaking: 'speaking',
    };
    voice.setVoicePhase(map[v.phase] ?? 'idle');
  }, [v.phase]); // eslint-disable-line react-hooks/exhaustive-deps

  // Fit the 520 px orb on smaller screens.
  useEffect(() => {
    const fit = () => setScale(Math.min(1, (window.innerHeight * 0.42) / 520, (window.innerWidth * 0.8) / 520));
    fit();
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  // Close on its own once there's nothing left to do: right after saying
  // what it did, a few seconds after an answer, and after 30 s untouched
  // when it asked a question. Any tap in the sheet restarts the clock.
  const [touched, setTouched] = useState(0);
  useEffect(() => {
    const r = v.reply;
    if (!open || !r || v.phase !== 'idle') return;
    const wait = r.done ? 700 : r.choices?.length ? 30000 : r.items?.length ? 15000 : r.ok ? 4000 : 10000;
    const t = window.setTimeout(onClose, wait);
    return () => window.clearTimeout(t);
  }, [open, v.reply, v.phase, touched, onClose]);

  const onOrbTap = () => {
    if (v.phase === 'listening') v.stopListening();
    else if (v.phase === 'speaking') v.stopSpeaking();
    else if (v.phase === 'idle') void v.startListening();
  };

  const r = v.reply;
  const status = v.phase === 'listening' ? 'Listening' : v.phase === 'thinking' ? 'Thinking' : '';
  const showStarters = !r && v.phase !== 'thinking';

  if (!open) return <OrbLauncher onOpen={voice.openVoice} />;

  return createPortal(
    <div
      role="dialog"
      aria-label="Voice"
      data-testid="local-voice-sheet"
      onPointerDown={() => setTouched((n) => n + 1)}
      style={{
        position: 'fixed', inset: 0, zIndex: 10001, display: 'flex', flexDirection: 'column',
        alignItems: 'center', justifyContent: 'flex-start', background: 'rgba(0,0,0,0.88)',
        overflowY: 'auto', fontFamily: EMBER_FAMILY, paddingTop: '4vh', paddingBottom: '4vh',
      }}
    >
      <button
        type="button"
        onClick={onClose}
        aria-label="Close voice"
        className="absolute top-5 right-6 text-white/50 hover:text-white/90 text-[34px] leading-none"
      >
        ×
      </button>

      <div style={{ width: 520 * scale, height: 520 * scale, flexShrink: 0 }}>
        <div style={{ transform: `scale(${scale})`, transformOrigin: 'top left' }}>
          <LivingOrb
            isListening={v.phase === 'listening'}
            isProcessing={v.phase === 'thinking'}
            isSpeaking={v.phase === 'speaking'}
            analyserNode={v.analyserNode}
            onTap={onOrbTap}
          />
        </div>
      </div>

      <div className="w-full px-8 flex flex-col items-center gap-4" style={{ maxWidth: 760 }}>
        {status && (
          <p className="text-center text-[20px] uppercase text-white/50"
             style={{ letterSpacing: '0.2em', fontWeight: 300, animation: 'listeningPulse 2s ease-in-out infinite' }}>
            {status}
          </p>
        )}

        {v.error && <p className="text-center text-[20px] text-red-300">{v.error}</p>}

        {r && v.phase !== 'thinking' && (
          <div className="w-full flex flex-col items-center gap-4" data-testid="local-voice-reply"
               style={{ animation: 'voiceTextFadeIn 0.4s ease-out' }}>
            {r.transcript && (
              <p className="text-center text-[18px] text-white/45 italic">&ldquo;{r.transcript}&rdquo;</p>
            )}
            <p className={`text-center text-[26px] ${r.ok ? 'text-white/90' : 'text-amber-200/90'}`}
               style={{ fontWeight: 400 }}>
              {r.say}
            </p>
            {r.detail && <p className="text-center text-[14px] text-white/35">{r.detail}</p>}

            {r.choices && r.choices.length > 0 && (
              <div className="flex flex-wrap justify-center gap-3 mt-1">
                {r.choices.map((c) => (
                  <button
                    key={c.label + JSON.stringify(c.request)}
                    type="button"
                    onClick={() => void v.choose(c.request)}
                    className="rounded-full px-6 py-3 text-[19px] text-white/90 hover:bg-white/20 active:scale-95 transition"
                    style={{ background: 'rgba(255,255,255,0.12)', border: '1px solid rgba(255,255,255,0.18)' }}
                  >
                    {c.label}
                  </button>
                ))}
              </div>
            )}

            {r.items && r.items.length > 0 && (
              <div className="w-full mt-2">
                {r.heading && <p className="text-[15px] uppercase tracking-widest text-white/40 mb-2">{r.heading}</p>}
                <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))' }}>
                  {r.items.map((it, i) => <ItemCard key={`${it.title}-${i}`} item={it} />)}
                </div>
              </div>
            )}

            {r.hints && r.hints.length > 0 && (
              <div className="flex flex-wrap justify-center gap-2 mt-1">
                {r.hints.map((h) => (
                  <button key={h} type="button" onClick={() => void v.ask(h)}
                          className="rounded-full px-4 py-2 text-[16px] text-white/60 hover:text-white/90"
                          style={{ background: 'rgba(255,255,255,0.06)' }}>
                    &ldquo;{h}&rdquo;
                  </button>
                ))}
              </div>
            )}

            {v.phase === 'idle' && (
              <button type="button" onClick={() => void v.startListening()}
                      className="mt-2 text-[16px] uppercase tracking-widest text-white/40 hover:text-white/80">
                Tap the orb or here to ask again
              </button>
            )}
          </div>
        )}

        {showStarters && v.phase === 'listening' && (
          <div className="flex flex-wrap justify-center gap-2 mt-2">
            {STARTERS.map((h) => (
              <span key={h} className="rounded-full px-4 py-2 text-[16px] text-white/45"
                    style={{ background: 'rgba(255,255,255,0.05)' }}>
                &ldquo;{h}&rdquo;
              </span>
            ))}
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
}
