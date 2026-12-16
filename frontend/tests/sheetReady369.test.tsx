/** A tapped detail sheet answers the tap at once (Dec 15; SW 369 held it hidden until its reveal, up to 1.2 s): it is on
 *  screen and sliding on its first render, before any data, and its details reveal into it later. */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { AppModalHost } from '@/contexts/AppModalHost';
import { useModalHost } from '@/contexts/ModalHostContext';
import { _resetImageLoader } from '@/loading/imageLoader';
import { _resetModalPrefetch } from '@/services/modalPrefetch';

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ implicit: false, authenticated: true, loading: false, user: { id: 1, username: 't', isAdmin: true, is_admin: true }, isAdmin: true }),
}));
class FakeImage { decoding = ''; onload: null | (() => void) = null; onerror: null | (() => void) = null; private s = '';
  set src(v: string) { this.s = v; } get src() { return this.s; } removeAttribute() { this.s = ''; } decode() { return new Promise<void>(() => {}); } }
const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });
function Opener() {
  const { openMovie } = useModalHost();
  return (<>
    <button type="button" onClick={() => openMovie({ tmdbId: 603, origin: 'home' })}>Open A</button>
    <button type="button" onClick={() => openMovie({ tmdbId: 680, origin: 'home' })}>Open B</button>
  </>);
}
const sheets = () => Array.from(document.querySelectorAll<HTMLElement>('[data-modal="MovieDetailModal"]'));
const card = () => sheets()[0]!.querySelector<HTMLElement>('[data-sheet-card]')!;
const animate = vi.fn(() => ({ cancel() {}, finish() {}, finished: Promise.resolve(), addEventListener() {}, removeEventListener() {} }));
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
beforeEach(() => {
  animate.mockClear(); Object.defineProperty(HTMLElement.prototype, 'animate', { configurable: true, value: animate });   // jsdom has no WAAPI
  _resetImageLoader(); _resetModalPrefetch(); vi.useFakeTimers(); vi.stubGlobal('Image', FakeImage);
  vi.stubGlobal('fetch', vi.fn(async () => new Promise<Response>(() => {})));   // details never land
});
afterEach(() => { cleanup(); delete (HTMLElement.prototype as { animate?: unknown }).animate; vi.useRealTimers(); vi.unstubAllGlobals(); });
const host = () => render(<MemoryRouter><AppModalHost><Opener /></AppModalHost></MemoryRouter>);

describe('a sheet opens on the tap', () => {
  it('is on screen and sliding on its first render, though no details have landed', async () => {
    host();
    fireEvent.click(screen.getByText('Open A'));
    expect(sheets()).toHaveLength(1);
    expect(sheets()[0]!.hasAttribute('data-sheet-held')).toBe(false);
    expect(card().style.visibility).toBe('');
    expect(sheets()[0]!.style.opacity).toBe('');
    expect(sheets()[0]!.style.pointerEvents).toBe('');
    expect(animate).toHaveBeenCalled();
    await tick(2000);   // nothing later hides it again
    expect(sheets()[0]!.hasAttribute('data-sheet-held')).toBe(false);
    expect(card().style.visibility).toBe('');
  });
  it('Escape closes it', async () => {
    host();
    fireEvent.click(screen.getByText('Open A'));
    await tick(100);
    fireEvent.keyDown(window, { key: 'Escape' });
    await tick(2000);
    expect(sheets()).toHaveLength(0);
  });
  it('the movie and TV sheets pass no hold to their frame (the slide never waits; `revealed` only holds the content)', () => {
    for (const f of ['MovieDetailModal', 'TvDetailModal']) {
      const src = readFileSync(resolve(__dirname, `../src/components/media/${f}/CompactLayout.tsx`), 'utf8');
      expect(src).toContain(`<SheetFrame name="${f}" phase={phase} composed={composed} go={go} revealed={reveal.revealed || (!loading && !!error)} onScrimClick={onClose}>`);
    }
    const p = readFileSync(resolve(__dirname, '../src/services/modalPrefetch.ts'), 'utf8');
    expect(p).toContain(':not([data-sheet-held])');
  });
});
