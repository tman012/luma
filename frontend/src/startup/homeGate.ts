/** The readiness gate for Home's first screen: the data has loaded AND the artwork above the fold has decoded.
 *  Nothing shows before both (the splash covers the wait); a hard cap hands Home over with whatever loaded. */
export type GateReason = 'ready' | 'timeout' | 'error';
export interface GateResult<T> { data: T | null; reason: GateReason }

export interface GateDeps<T> {
  load: () => Promise<T>;
  /** The artwork URLs of the first screen, from the loaded data. */
  urls: (data: T) => string[];
  decode: (urls: string[], capMs: number) => Promise<void>;
  /** The longest the data may take (from the gate's start). */
  capMs: number;
  /** The longest the artwork may take after the data arrived (also never past the cap). Infinity: only the cap. */
  holdMs: number;
  now?: () => number;
}

export function runHomeGate<T>(deps: GateDeps<T>): { promise: Promise<GateResult<T>>; cancel: () => void } {
  const now = deps.now ?? Date.now;
  const t0 = now();
  let settled = false;
  let timer = 0;
  let resolve!: (r: GateResult<T>) => void;
  const promise = new Promise<GateResult<T>>(r => { resolve = r; });
  const settle = (r: GateResult<T>) => { if (settled) return; settled = true; window.clearTimeout(timer); resolve(r); };
  let data = false;
  timer = window.setTimeout(() => { if (!data) settle({ data: null, reason: 'timeout' }); }, deps.capMs);
  deps.load().then(d => {
    if (settled) return;
    data = true;
    window.clearTimeout(timer);
    const left = Math.max(0, Math.min(deps.holdMs, deps.capMs - (now() - t0)));
    void deps.decode(deps.urls(d), left).then(() => settle({ data: d, reason: 'ready' }), () => settle({ data: d, reason: 'ready' }));
  }, () => { if (!settled && !data) settle({ data: null, reason: 'error' }); });
  return { promise, cancel: () => { settled = true; window.clearTimeout(timer); } };
}

/** Home's first load, tried again before it is ever called a failure. A load that times out or errors is usually the
 *  server's first answer after an idle spell (a cold Plex index), so the next try, a moment later, succeeds. Each try
 *  is its own gate (deps(attempt) gives its cap); nothing shows between tries, the caller keeps its loading screen.
 *  Only the last try's timeout or error is the result. */
export const HOME_ATTEMPTS = 3;
export const HOME_RETRY_BACKOFF_MS = [700, 1500];

export function runHomeGateRetrying<T>(
  deps: (attempt: number) => GateDeps<T>,
  opts: { attempts?: number; backoffMs?: number[] } = {},
): { promise: Promise<GateResult<T>>; cancel: () => void } {
  const attempts = Math.max(1, opts.attempts ?? HOME_ATTEMPTS);
  const backoff = opts.backoffMs ?? HOME_RETRY_BACKOFF_MS;
  let cancelled = false;
  let current: { cancel: () => void } | null = null;
  let wake: (() => void) | null = null;
  let waitTimer = 0;
  const promise = (async (): Promise<GateResult<T>> => {
    let last: GateResult<T> = { data: null, reason: 'error' };
    for (let n = 0; n < attempts; n++) {
      if (cancelled) return last;
      const gate = runHomeGate(deps(n));
      current = gate;
      last = await gate.promise;
      if (cancelled || last.reason === 'ready') return last;
      if (n < attempts - 1) {
        await new Promise<void>(done => {
          wake = done;
          waitTimer = window.setTimeout(done, backoff[Math.min(n, backoff.length - 1)] ?? 0);
        });
        wake = null;
      }
    }
    return last;
  })();
  return {
    promise,
    cancel: () => { cancelled = true; current?.cancel(); window.clearTimeout(waitTimer); wake?.(); },
  };
}
