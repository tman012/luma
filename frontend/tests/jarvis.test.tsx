import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const listen = vi.hoisted(() => vi.fn());
vi.mock('@/features/jarvis/listen', async (load) => ({ ...(await load<object>()), listen }));

import { JarvisButton } from '@/features/jarvis/JarvisButton';
import { speechWatch, toPcm16 } from '@/features/jarvis/listen';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const closed = vi.fn(async () => {});
const speechStop = vi.fn();
class FakeContext {
  destination = {};
  close = closed;
  resume = async () => {};
  decodeAudioData = async () => ({});
  createBufferSource = () => {
    const s = { onended: null as (() => void) | null, connect() {}, start() {}, stop: () => { speechStop(); s.onended?.(); } };
    return s;
  };
}
let answers: unknown[];
let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  answers = [];
  fetchMock = vi.fn(async (_url: string, init?: RequestInit) => json(init?.method === 'POST' ? answers.shift() : { ready: true }));
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('AudioContext', FakeContext);
  listen.mockReset();
  listen.mockImplementation(async (_ctx, { onStart }) => { onStart(() => {}); return new Int16Array(4); });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

const asks = () => fetchMock.mock.calls.filter(c => c[1]?.method === 'POST').map(c => String(c[0]));
const open = async () => fireEvent.click(await screen.findByRole('button', { name: 'Ask Jarvis' }));

describe('Jarvis', () => {
  it('has no button until Home Assistant is connected', async () => {
    fetchMock.mockImplementation(async () => json({ ready: false }));
    render(<JarvisButton style={{}} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('listens on opening, shows the answer, and keeps the conversation when Jarvis asks back', async () => {
    answers = [{ ok: true, heard: 'play a movie', say: 'Which one?', conversation: 'c1', listen: true }, { ok: true, heard: 'Heat', say: 'Playing Heat.' }];
    render(<JarvisButton style={{}} />);
    await open();
    expect(await screen.findByText('Playing Heat.')).toBeTruthy();
    expect(asks()).toEqual([expect.stringMatching(/conversation=$/), expect.stringMatching(/conversation=c1$/)]);
    expect(listen).toHaveBeenCalledTimes(2);
  });

  it('a tap stops the spoken answer', async () => {
    answers = [{ ok: true, say: 'A long answer.', audio: btoa('x'), audio_type: 'audio/mpeg' }];
    render(<JarvisButton style={{}} />);
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Stop talking' }));
    await waitFor(() => expect(speechStop).toHaveBeenCalled());
    expect(screen.getByText('A long answer.')).toBeTruthy();
  });

  it('says so when the microphone is not allowed', async () => {
    listen.mockRejectedValue(new DOMException('no', 'NotAllowedError'));
    render(<JarvisButton style={{}} />);
    await open();
    expect(await screen.findByText(/may not use the microphone/)).toBeTruthy();
    expect(asks()).toEqual([]);
  });

  it('lets go of the microphone when the app goes to the background', async () => {
    let cancel!: AbortSignal;
    listen.mockImplementation((_ctx, o) => { cancel = o.cancel; o.onStart(() => {}); return new Promise(() => {}); });
    render(<JarvisButton style={{}} />);
    await open();
    await screen.findByText('Listening');
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    expect(cancel.aborted).toBe(true);
    vi.restoreAllMocks();
  });
});

describe('the recording', () => {
  const run = (levels: number[]) => {
    const w = speechWatch();
    const at = levels.findIndex(l => w.over(l, 100));
    return { at, heard: w.heard };
  };
  it('ends a second after the speech does, and gives up on silence', () => {
    expect(run([...Array(5).fill(0.002), ...Array(10).fill(0.1), ...Array(30).fill(0.002)])).toEqual({ at: 24, heard: true });
    expect(run(Array(100).fill(0.002))).toEqual({ at: 59, heard: false });
    expect(run(Array(300).fill(0.03))).toEqual({ at: 59, heard: false });     // a steady hum is not speech
  });
  it('is brought to 16 kHz and clipped', () => {
    const pcm = toPcm16([new Float32Array(2400).fill(0.5), new Float32Array(2400).fill(2)], 48000);
    expect(pcm.length).toBe(1600);
    expect([pcm[0], pcm[1599]]).toEqual([16383, 32767]);
  });
});
