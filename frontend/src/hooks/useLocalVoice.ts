import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '../apiClient';

/**
 * Local voice: record a command, send it to Luma (which proxies to the
 * on-server speech service + MCP tools), speak the reply with the device's
 * built-in voice. No cloud speech or AI APIs.
 *
 * Recording stops on its own when the speaker goes quiet (simple
 * energy-based end-of-speech detection), after MAX_MS, or if nobody speaks.
 */

export type LocalVoicePhase = 'idle' | 'listening' | 'thinking' | 'speaking';

export interface LocalVoiceItem {
  title: string;
  year?: number | string | null;
  media_type?: string | null;
  subtitle?: string | null;
  overview?: string | null;
  genres?: string[];
  cast?: string[];
  rating?: number | null;
}

export interface LocalVoiceChoice {
  label: string;
  request: Record<string, unknown>;
}

export interface LocalVoiceReply {
  ok: boolean;
  say: string;
  transcript?: string;
  intent?: string;
  heading?: string;
  items?: LocalVoiceItem[];
  choices?: LocalVoiceChoice[];
  hints?: string[];
  detail?: string;
  /** The action happened (e.g. playback started): say it, then close. */
  done?: boolean;
  timing_ms?: { speech?: number; total?: number; audio_seconds?: number };
}

const MAX_MS = 10000;          // longest command we record
const NO_SPEECH_MS = 6000;     // give up if nobody starts talking
const END_SILENCE_MS = 900;    // this much quiet after speech ends the command
const CALIBRATE_MS = 300;      // measure room noise before deciding what "speech" is

function pickMime(): string {
  const options = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
  for (const m of options) {
    if (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported?.(m)) return m;
  }
  return '';
}

function speak(text: string, onEnd: () => void): () => void {
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : undefined;
  if (!synth || !text) { onEnd(); return () => {}; }
  synth.cancel();
  const u = new SpeechSynthesisUtterance(text);
  // Prefer an on-device English voice so the reply never leaves the device.
  const voices = synth.getVoices();
  const local = voices.find((v) => v.localService && v.lang?.startsWith('en'));
  if (local) u.voice = local;
  u.rate = 1.02;
  let done = false;
  const finish = () => { if (!done) { done = true; onEnd(); } };
  u.onend = finish;
  u.onerror = finish;
  synth.speak(u);
  // Some engines never fire onend; don't get stuck in "speaking".
  const guard = window.setTimeout(finish, Math.max(4000, text.length * 90));
  return () => { window.clearTimeout(guard); synth.cancel(); finish(); };
}

export function useLocalVoice() {
  const [phase, setPhase] = useState<LocalVoicePhase>('idle');
  const [reply, setReply] = useState<LocalVoiceReply | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [analyserNode, setAnalyserNode] = useState<AnalyserNode | null>(null);

  const streamRef = useRef<MediaStream | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const timerRef = useRef<number | null>(null);
  const stopSpeakingRef = useRef<() => void>(() => {});
  const cancelledRef = useRef(false);

  const releaseMic = useCallback(() => {
    if (timerRef.current) { window.clearInterval(timerRef.current); timerRef.current = null; }
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    ctxRef.current?.close().catch(() => {});
    ctxRef.current = null;
    setAnalyserNode(null);
  }, []);

  const deliver = useCallback((r: LocalVoiceReply) => {
    setReply(r);
    setPhase('speaking');
    stopSpeakingRef.current = speak(r.say, () => setPhase((p) => (p === 'speaking' ? 'idle' : p)));
  }, []);

  const post = useCallback(async (path: string, init: RequestInit) => {
    setPhase('thinking');
    try {
      const resp = await apiFetch(path, init);
      const body = (await resp.json().catch(() => null)) as LocalVoiceReply | null;
      deliver(body && typeof body.say === 'string'
        ? body
        : { ok: false, say: `Voice request failed (${resp.status}).` });
    } catch {
      deliver({ ok: false, say: "I can't reach Luma right now." });
    }
  }, [deliver]);

  const sendAudio = useCallback(async (blob: Blob) => {
    const form = new FormData();
    const ext = blob.type.includes('mp4') ? 'm4a' : blob.type.includes('ogg') ? 'ogg' : 'webm';
    form.append('audio', blob, `speech.${ext}`);
    await post('/api/voice/local', { method: 'POST', body: form });
  }, [post]);

  const stopListening = useCallback(() => {
    const rec = recorderRef.current;
    if (rec && rec.state !== 'inactive') rec.stop();
  }, []);

  const cancel = useCallback(() => {
    cancelledRef.current = true;
    stopListening();
    stopSpeakingRef.current();
    releaseMic();
    setPhase('idle');
  }, [releaseMic, stopListening]);

  const startListening = useCallback(async () => {
    if (recorderRef.current && recorderRef.current.state !== 'inactive') return;
    stopSpeakingRef.current();
    setError(null);
    cancelledRef.current = false;
    // Browsers only allow the microphone on HTTPS pages (or localhost).
    if (typeof window !== 'undefined' && (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia)) {
      setError('The microphone only works when Luma is opened over HTTPS (or in the Luma kiosk app). '
        + 'You can still tap a suggestion below.');
      deliver({ ok: false, say: 'I can\'t use the microphone on this connection.', hints: [
        'Do we have Bluey?', "What's downloading?", "What's on the watchlist?",
      ] });
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch {
      setError('Microphone access was blocked. Allow the microphone for this site and try again.');
      setPhase('idle');
      return;
    }
    streamRef.current = stream;
    const ctx = new AudioContext();
    ctxRef.current = ctx;
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    src.connect(analyser);
    setAnalyserNode(analyser);

    const mime = pickMime();
    const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    recorderRef.current = rec;
    const chunks: Blob[] = [];
    let heardSpeech = false;
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      recorderRef.current = null;
      releaseMic();
      if (cancelledRef.current) return;
      if (!heardSpeech || !chunks.length) {
        deliver({ ok: false, say: "I didn't hear anything. Tap the orb and try again." });
        return;
      }
      void sendAudio(new Blob(chunks, { type: rec.mimeType || mime || 'audio/webm' }));
    };
    rec.start(250);
    setPhase('listening');

    // End-of-speech detection on the analyser's level.
    const buf = new Float32Array(analyser.fftSize);
    const started = performance.now();
    let noise = 0, noiseSamples = 0, lastLoud = 0;
    timerRef.current = window.setInterval(() => {
      analyser.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const x of buf) sum += x * x;
      const rms = Math.sqrt(sum / buf.length);
      const now = performance.now();
      const elapsed = now - started;
      if (elapsed < CALIBRATE_MS) { noise += rms; noiseSamples++; return; }
      const floor = noiseSamples ? noise / noiseSamples : 0.005;
      const threshold = Math.max(0.012, floor * 3);
      if (rms > threshold) { heardSpeech = true; lastLoud = now; }
      const quietFor = now - lastLoud;
      if ((heardSpeech && quietFor > END_SILENCE_MS) || elapsed > MAX_MS || (!heardSpeech && elapsed > NO_SPEECH_MS)) {
        if (timerRef.current) { window.clearInterval(timerRef.current); timerRef.current = null; }
        if (rec.state !== 'inactive') rec.stop();
      }
    }, 50);
  }, [deliver, releaseMic, sendAudio]);

  const choose = useCallback(async (request: Record<string, unknown>) => {
    stopSpeakingRef.current();
    await post('/api/voice/local/choice', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ request }),
    });
  }, [post]);

  const ask = useCallback(async (text: string) => {
    stopSpeakingRef.current();
    await post('/api/voice/local/text', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
    });
  }, [post]);

  const stopSpeaking = useCallback(() => { stopSpeakingRef.current(); setPhase('idle'); }, []);

  useEffect(() => () => { cancelledRef.current = true; stopSpeakingRef.current(); releaseMic(); }, [releaseMic]);

  return { phase, reply, error, analyserNode, startListening, stopListening, stopSpeaking, cancel, choose, ask,
           clear: () => setReply(null) };
}
