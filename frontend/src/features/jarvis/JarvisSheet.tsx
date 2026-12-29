/** One conversation with Jarvis: it listens as soon as it opens, shows and speaks the answer, and listens again by itself
 *  when Jarvis asked something back. The orb ends a request early, stops the speech, or starts the next request. */
import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '@/apiClient';
import { SimpleSheet } from '@/components/layout/SimpleSheet';
import { MOTION } from '@/theme/motion';
import { listen } from './listen';

type Phase = 'opening' | 'listening' | 'thinking' | 'speaking' | 'idle';
interface Answer { ok: boolean; say: string; heard?: string; conversation?: string; listen?: boolean; audio?: string; audio_type?: string }

const LABEL: Record<Phase, string> = { opening: '', listening: 'Listening', thinking: 'Thinking', speaking: '', idle: 'Tap to ask' };
const COLOR: Record<Phase, string> = { opening: '#8a7440', listening: '#f5b52e', thinking: '#22c55e', speaking: '#22c55e', idle: '#8a7440' };

const failed = (say: string): Answer => ({ ok: false, say });
const micError = (e: unknown) => failed(e instanceof DOMException && e.name === 'NotAllowedError'
  ? 'Luma may not use the microphone. Allow it for this site, then try again.'
  : "The microphone didn't start.");

async function ask(pcm: Int16Array<ArrayBuffer>, conversation: string, signal: AbortSignal): Promise<Answer> {
  try {
    const r = await apiFetch(`/api/jarvis?conversation=${encodeURIComponent(conversation)}`, {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: pcm, signal,
    });
    const body = await r.json();
    return typeof body.say === 'string' ? body : failed("Luma couldn't answer.");
  } catch {
    return failed("Can't reach Luma.");
  }
}

/** Resolves when the answer has been spoken or `signal` stops it. */
async function speak(ctx: AudioContext, audio: string, signal: AbortSignal) {
  const bytes = Uint8Array.from(atob(audio), c => c.charCodeAt(0));
  await ctx.resume();
  const source = ctx.createBufferSource();
  source.buffer = await ctx.decodeAudioData(bytes.buffer);
  if (signal.aborted) return;
  await new Promise<void>(done => {
    source.onended = () => done();
    signal.addEventListener('abort', () => source.stop(), { once: true });
    source.connect(ctx.destination);
    source.start();
  });
}

export function JarvisSheet({ ctx, onClosed }: { ctx: AudioContext; onClosed: () => void }) {
  const [phase, setPhase] = useState<Phase>('opening');
  const [answer, setAnswer] = useState<Answer | null>(null);
  const orb = useRef<HTMLSpanElement>(null);
  const turn = useRef<AbortController | null>(null);      // the running request; aborting it stops whatever it is doing
  const finish = useRef<() => void>(() => {});
  const conversation = useRef('');

  const start = useCallback(async () => {
    turn.current?.abort();
    const { signal } = (turn.current = new AbortController());
    const level = (x: number) => { if (orb.current) orb.current.style.transform = `scale(${1 + Math.min(0.35, x * 3)})`; };
    for (let again = true; again;) {
      again = false;
      setPhase('opening');
      let pcm: Int16Array<ArrayBuffer> | null = null, got: Answer | undefined;
      try {
        pcm = await listen(ctx, { cancel: signal, onLevel: level, onStart: f => { finish.current = f; setPhase('listening'); } });
      } catch (e) { got = micError(e); }
      level(0);
      if (signal.aborted) return;
      if (pcm) {
        setPhase('thinking');
        got = await ask(pcm, conversation.current, signal);
        if (signal.aborted) return;
      }
      got ??= failed("I didn't hear anything.");
      conversation.current = got.conversation ?? '';
      setAnswer(got);
      if (got.audio) {
        setPhase('speaking');
        await speak(ctx, got.audio, signal).catch(() => {});       // the answer is on screen
        if (signal.aborted) return;
      }
      again = got.listen === true;
    }
    setPhase('idle');
  }, [ctx]);

  const stop = useCallback(() => { turn.current?.abort(); setPhase('idle'); }, []);

  useEffect(() => {
    void start();
    // The microphone never stays open behind another app.
    const onHide = () => { if (document.hidden) stop(); };
    document.addEventListener('visibilitychange', onHide);
    return () => {
      document.removeEventListener('visibilitychange', onHide);
      turn.current?.abort();
    };
  }, [start, stop]);

  const onOrb = () => {
    if (phase === 'listening') finish.current();
    else if (phase === 'speaking') stop();
    else if (phase === 'idle') void start();
  };

  return (
    <SimpleSheet name="JarvisSheet" onClosed={() => { void ctx.close(); onClosed(); }}
      rootClassName="luma-fullscreen luma-bleed" panelClassName="luma-bleed-panel"
      panelStyle={{
        background: 'var(--color-luma-navy)', borderRadius: '20px 20px 0 0', color: '#fff', textAlign: 'center',
        padding: '0 24px calc(28px + env(safe-area-inset-bottom, 0px))',
      }}>
      <div role="dialog" aria-label="Jarvis">
        <div data-sheet-handle style={{ display: 'flex', justifyContent: 'center', padding: '12px 0 28px', cursor: 'grab' }}>
          <div style={{ width: 40, height: 5, borderRadius: 3, background: 'rgba(255,255,255,0.3)' }} />
        </div>
        <button type="button" onClick={onOrb} data-phase={phase}
          aria-label={{ opening: 'Jarvis', listening: 'Done talking', thinking: 'Jarvis is thinking', speaking: 'Stop talking', idle: 'Ask Jarvis' }[phase]}
          style={{ position: 'relative', width: 132, height: 132, padding: 0, border: 0, background: 'none', cursor: 'pointer' }}>
          <span ref={orb} style={{
            position: 'absolute', inset: 16, borderRadius: '50%', transition: `transform ${MOTION.dur.fast}ms ${MOTION.ease.standard}`,
            background: `radial-gradient(circle at 35% 30%, #fff8, transparent 45%), ${COLOR[phase]}`, boxShadow: `0 0 36px ${COLOR[phase]}88`,
          }} />
          {phase === 'thinking' && <span className="animate-spin" style={{
            position: 'absolute', inset: 4, borderRadius: '50%', border: `3px solid ${COLOR.thinking}44`, borderTopColor: COLOR.thinking,
          }} />}
        </button>
        <p style={{ margin: '14px 0 0', minHeight: 20, fontSize: 14, color: 'rgba(255,255,255,0.55)' }}>{LABEL[phase]}</p>
        <div aria-live="polite" style={{ minHeight: 76, marginTop: 12, maxHeight: '40dvh', overflowY: 'auto' }}>
          {answer && (phase === 'speaking' || phase === 'idle') && <>
            {answer.heard && <p style={{ margin: '0 0 6px', fontSize: 14, color: 'rgba(255,255,255,0.55)' }}>{answer.heard}</p>}
            <p style={{ margin: 0, fontSize: 18, lineHeight: 1.4 }}>{answer.say || 'Done.'}</p>
          </>}
        </div>
      </div>
    </SimpleSheet>
  );
}
