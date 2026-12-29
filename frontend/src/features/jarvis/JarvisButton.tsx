/** The microphone in Home's header: talks to Jarvis, Home Assistant's voice assistant (app/jarvis.py). Only the owner gets
 *  it, and only once Home Assistant is connected. */
import { lazy, Suspense, useEffect, useState, type CSSProperties } from 'react';
import { apiFetch } from '@/apiClient';

const JarvisSheet = lazy(() => import('./JarvisSheet').then(m => ({ default: m.JarvisSheet })));

export function JarvisButton({ style }: { style: CSSProperties }) {
  const [ready, setReady] = useState(false);
  const [ctx, setCtx] = useState<AudioContext | null>(null);
  useEffect(() => {
    let alive = true;
    apiFetch('/api/jarvis').then(r => (r.ok ? r.json() : null))
      .then(b => { if (alive) setReady(b?.ready === true); })
      .catch(() => {});       // no answer: no button
    return () => { alive = false; };
  }, []);
  if (!ready) return null;
  return (
    <>
      {/* Phones only let a page play sound from an AudioContext made inside a tap, so it is made here. */}
      <button type="button" style={style} aria-label="Ask Jarvis" onClick={() => setCtx(new AudioContext())}>
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"
          strokeLinejoin="round" aria-hidden="true">
          <rect x="9" y="2" width="6" height="12" rx="3" />
          <path d="M5 11a7 7 0 0 0 14 0M12 18v4" />
        </svg>
      </button>
      {ctx && <Suspense fallback={null}><JarvisSheet ctx={ctx} onClosed={() => setCtx(null)} /></Suspense>}
    </>
  );
}
