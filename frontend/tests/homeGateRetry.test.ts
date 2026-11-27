import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { HOME_ATTEMPTS, runHomeGateRetrying, type GateDeps } from '@/startup/homeGate';

// Home's first load is tried again (timeout or error) before it is ever a failure.
const deps = (load: () => Promise<string>, capMs = 8000): GateDeps<string> =>
  ({ load, urls: () => [], decode: () => Promise.resolve(), capMs, holdMs: 0 });

describe('runHomeGateRetrying', () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it('answers on the first try without waiting', async () => {
    const load = vi.fn(async () => 'home');
    const g = runHomeGateRetrying(() => deps(load));
    await expect(g.promise).resolves.toEqual({ data: 'home', reason: 'ready' });
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('retries an error after the backoff and returns the later answer', async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error('x')).mockResolvedValue('home');
    const g = runHomeGateRetrying(() => deps(load));
    let out: unknown = null;
    void g.promise.then(r => { out = r; });
    await vi.advanceTimersByTimeAsync(600);
    expect(load).toHaveBeenCalledTimes(1);
    expect(out).toBeNull();
    await vi.advanceTimersByTimeAsync(200);
    expect(load).toHaveBeenCalledTimes(2);
    expect(out).toEqual({ data: 'home', reason: 'ready' });
  });

  it('retries a timeout (8 s cap) and returns the later answer', async () => {
    const load = vi.fn().mockImplementationOnce(() => new Promise<string>(() => {})).mockResolvedValue('home');
    const g = runHomeGateRetrying(() => deps(load));
    let out: unknown = null;
    void g.promise.then(r => { out = r; });
    await vi.advanceTimersByTimeAsync(8600);
    expect(out).toBeNull();
    await vi.advanceTimersByTimeAsync(200);
    expect(out).toEqual({ data: 'home', reason: 'ready' });
  });

  it('after every try fails, the last result stands (error, then timeout)', async () => {
    const err = runHomeGateRetrying(() => deps(() => Promise.reject(new Error('x'))));
    const p = err.promise;
    await vi.advanceTimersByTimeAsync(5000);
    await expect(p).resolves.toEqual({ data: null, reason: 'error' });
    const hang = runHomeGateRetrying(() => deps(() => new Promise<string>(() => {})));
    let out: unknown = null;
    void hang.promise.then(r => { out = r; });
    await vi.advanceTimersByTimeAsync(3 * 8000 + 700 + 1500 - 1);
    expect(out).toBeNull();
    await vi.advanceTimersByTimeAsync(2);
    expect(out).toEqual({ data: null, reason: 'timeout' });
  });

  it('asks each try for its own gate and stops at HOME_ATTEMPTS', async () => {
    const make = vi.fn((_n: number) => deps(() => Promise.reject(new Error('x'))));
    const g = runHomeGateRetrying(make);
    await vi.advanceTimersByTimeAsync(5000);
    await g.promise;
    expect(make.mock.calls.map(c => c[0])).toEqual([0, 1, 2]);
    expect(HOME_ATTEMPTS).toBe(3);
  });

  it('cancel stops everything, including a pending backoff', async () => {
    const load = vi.fn(() => Promise.reject(new Error('x')));
    const g = runHomeGateRetrying(() => deps(load));
    await vi.advanceTimersByTimeAsync(100);
    g.cancel();
    await vi.advanceTimersByTimeAsync(10000);
    expect(load).toHaveBeenCalledTimes(1);
  });
});
