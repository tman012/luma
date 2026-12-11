// ---------------------------------------------------------------------------
// Pre-unlocked AudioContext for TTS playback.
// Mobile browsers block audio unless an AudioContext has been resumed during
// a user gesture. We create one on the first touch/click so that later
// programmatic playback (e.g. after the wake word) works.
// ---------------------------------------------------------------------------
let _sharedTtsCtx: AudioContext | null = null;

// Null where Web Audio is missing (older browsers, test DOMs), so the
// gesture listener never throws.
function getSharedTtsContext(): AudioContext | null {
  if (!_sharedTtsCtx || _sharedTtsCtx.state === 'closed') {
    const Ctor = typeof window !== 'undefined'
      ? (window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext)
      : undefined;
    if (!Ctor) return null;
    try { _sharedTtsCtx = new Ctor(); } catch { return null; }
  }
  return _sharedTtsCtx;
}

function _unlockAudio() {
  const ctx = getSharedTtsContext();
  if (!ctx) return;
  if (ctx.state === 'suspended') {
    ctx.resume().catch(() => {});
  }
  // Also unlock HTMLAudioElement path by playing a silent buffer
  try {
    const buf = ctx.createBuffer(1, 1, 22050);
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(ctx.destination);
    src.start(0);
  } catch { /* */ }
}

/**
 * Call this synchronously inside a user gesture (click/touch) to (re)prime
 * the shared AudioContext for later TTS playback. Required on iOS PWAs where
 * the AudioContext becomes silently muted after idle periods and async
 * resume() from non-gesture code does not actually re-enable output.
 */
export function primeVoiceAudio(): void {
  _unlockAudio();
}

// One-time listener — fires on first user interaction, then removes itself
if (typeof window !== 'undefined') {
  // Not on a card/row tap that opens a sheet (.luma-pressable): creating the AudioContext there ran inside the
  // tap's click handler (tens of ms, and a stall of 0.3-0.6 s when the audio service is slow) before the sheet could
  // start: the first tap after load was a dead tap. Those taps leave the listener armed for the next gesture; the
  // voice UI also primes on its own button (primeVoiceAudio in VoiceContext).
  const unlock = (e: Event) => {
    if ((e.target as Element | null)?.closest?.('.luma-pressable')) return;
    _unlockAudio();
    window.removeEventListener('touchstart', unlock, true);
    window.removeEventListener('click', unlock, true);
  };
  window.addEventListener('touchstart', unlock, true);
  window.addEventListener('click', unlock, true);
}
