/** Records one spoken request: opens the microphone, stops by itself when the speaker goes quiet, and gives the recording
 *  as Home Assistant wants it (16 kHz mono 16-bit PCM). The microphone is closed again on every way out. */
import workletUrl from './capture.worklet.js?url&no-inline';

const RATE = 16000;
const QUIET_MS = 1000;        // this much quiet after speech ends the request
const NO_SPEECH_MS = 6000;    // give up when nobody starts talking
const LONGEST_MS = 15000;

/** Call with each block's loudness; true once the request is over. `heard` says whether anyone spoke. */
export function speechWatch() {
  let floor = Infinity, total = 0, quiet = 0;
  const watch = {
    heard: false,
    over(loudness: number, ms: number): boolean {
      total += ms;
      floor = Math.min(floor, loudness);
      if (loudness > Math.max(0.012, floor * 3)) { watch.heard = true; quiet = 0; } else quiet += ms;
      return total >= LONGEST_MS || (watch.heard ? quiet >= QUIET_MS : total >= NO_SPEECH_MS);
    },
  };
  return watch;
}

/** Each output sample is the average of the input samples it covers, which also keeps higher tones from folding back. */
export function toPcm16(blocks: Float32Array[], rate: number): Int16Array<ArrayBuffer> {
  const all = new Float32Array(blocks.reduce((n, b) => n + b.length, 0));
  let at = 0;
  for (const b of blocks) { all.set(b, at); at += b.length; }
  const step = rate / RATE;
  const out = new Int16Array(Math.floor(all.length / step));
  for (let i = 0; i < out.length; i++) {
    const from = Math.floor(i * step), to = Math.max(from + 1, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = from; j < to; j++) sum += all[j]!;
    out[i] = Math.max(-1, Math.min(1, sum / (to - from))) * 0x7fff;
  }
  return out;
}

export async function listen(ctx: AudioContext, { cancel, onStart, onLevel }: {
  cancel: AbortSignal;
  /** The microphone is open; `finish` ends the request now. */
  onStart: (finish: () => void) => void;
  onLevel: (loudness: number) => void;
}): Promise<Int16Array<ArrayBuffer> | null> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
  });
  let source: AudioNode | undefined, capture: AudioWorkletNode | undefined;
  try {
    await ctx.audioWorklet.addModule(workletUrl);
    await ctx.resume();
    cancel.throwIfAborted();
    source = ctx.createMediaStreamSource(stream);
    capture = new AudioWorkletNode(ctx, 'jarvis-capture');
    const { port } = capture;
    const blocks: Float32Array[] = [];
    const watch = speechWatch();
    await new Promise<void>((finish, reject) => {
      cancel.addEventListener('abort', () => reject(cancel.reason), { once: true });
      port.onmessage = ({ data }: MessageEvent<Float32Array>) => {
        blocks.push(data);
        const loudness = Math.sqrt(data.reduce((sum, x) => sum + x * x, 0) / data.length);
        onLevel(loudness);
        if (watch.over(loudness, data.length / ctx.sampleRate * 1000)) finish();
      };
      source!.connect(capture!).connect(ctx.destination);      // silent: the worklet writes no output
      onStart(finish);
    });
    return watch.heard ? toPcm16(blocks, ctx.sampleRate) : null;
  } finally {
    source?.disconnect();
    capture?.disconnect();
    stream.getTracks().forEach(t => t.stop());
  }
}
