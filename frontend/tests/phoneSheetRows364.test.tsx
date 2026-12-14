/** v364: the movie sheet keeps its Similar and Upgrade buttons and its reviews row. */
import { act, render, cleanup } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/contexts/AuthContext', async (orig) => ({ ...(await orig<typeof import('@/contexts/AuthContext')>()), useAuth: () => ({ implicit: false, authenticated: true, user: { id: 1, username: 't', isAdmin: true, is_admin: true }, isAdmin: true }) }));
vi.mock('@/contexts/ModalHostContext', async (orig) => ({ ...(await orig<typeof import('@/contexts/ModalHostContext')>()), useModalHost: () => ({ openMovie: vi.fn(), openTv: vi.fn(), openPerson: vi.fn(), registerBackHandler: vi.fn(() => () => {}), closeAll: vi.fn() }) }));
import { MovieDetailModal } from '@/components/media/MovieDetailModal';
import { openWhenReady, _resetModalPrefetch } from '@/services/modalPrefetch';
import { _resetImageLoader } from '@/loading/imageLoader';

const SRC = resolve(__dirname, '../src');
const read = (p: string) => readFileSync(resolve(SRC, p), 'utf8');

class FakeImage {
  private s = ''; fetchPriority = ''; decoding = ''; onload: null | (() => void) = null; onerror: null | (() => void) = null;
  set src(v: string) { this.s = v; if (v) setTimeout(() => this.onload?.(), 10); }
  get src() { return this.s; }
  removeAttribute() { this.s = ''; }
  decode = () => Promise.resolve();
  naturalWidth = 10; complete = true;
}
Object.defineProperty(HTMLImageElement.prototype, 'complete', { configurable: true, get: () => true });
Object.defineProperty(HTMLImageElement.prototype, 'naturalWidth', { configurable: true, get: () => 300 });

const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });
const REVIEWS = [
  { id: 'r1', kind: 'critic', username: 'Pat Critic', display_name: 'Pat Critic', publication: 'The Daily', avatar: null, date: '2024-05-01', rating: 8, score_text: '4/5', fresh: true, top_critic: true, verified: false, message: 'A sharp, tense thriller.', url: null, has_spoilers: false },
  { id: 'r2', kind: 'critic', username: 'Sam Reviewer', display_name: 'Sam Reviewer', publication: 'Film Weekly', avatar: null, date: '2024-05-02', rating: 6, score_text: '3/5', fresh: true, top_critic: false, verified: false, message: 'Solid and well acted.', url: null, has_spoilers: false },
];
const cfg = { reviews: REVIEWS as unknown[] };
let urls: string[] = [];

beforeEach(() => {
  _resetModalPrefetch(); _resetImageLoader(); urls = []; cfg.reviews = REVIEWS;
  vi.useFakeTimers(); vi.stubGlobal('Image', FakeImage);
  vi.stubGlobal('fetch', vi.fn(async (u: string) => {
    const url = String(u); urls.push(url);
    if (url.includes('/api/reviews/top')) return json({ reviews: cfg.reviews });
    if (url.includes('/api/plex/movie/5003')) return json({ title: 'Jaws', year: 1975, tmdb_id: 578, art: '/library/metadata/5003/art/1', cast: [{ name: 'Roy Scheider', role: 'Chief Brody' }], directors: [] });
    if (url.includes('/api/movie/578')) {
      return json({ id: 578, title: 'Jaws', backdrop_path: '/j.jpg', belongs_to_collection: { id: 1, name: 'Jaws Collection' }, videos: { results: [{ site: 'YouTube', type: 'Trailer', key: 'abc', official: true }] },
        credits: { cast: [{ id: 7, name: 'Roy Scheider', character: 'Chief Brody', profile_path: '/rs.jpg' }], crew: [] } });
    }
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

async function openSheet() {
  const row = document.createElement('button'); row.setAttribute('aria-label', 'Jaws'); document.body.appendChild(row);
  void openWhenReady('movie', 5003, 578, row, () => {}, undefined, []);
  render(<MovieDetailModal ratingKey={5003} tmdbId={578} onClose={() => {}} />);
  for (let i = 0; i < 80; i++) await act(async () => { await vi.advanceTimersByTimeAsync(50); });
}

describe('v364: the movie sheet', () => {
  it('the phone sheet still shows Similar and Upgrade for an owned movie, and no Collection (its API is gone)', async () => {
    await openSheet();
    const text = Array.from(document.querySelectorAll('[data-action-row] > div')).map((b) => (b.textContent ?? '').trim());
    expect(text).toEqual(expect.arrayContaining(['Upgrade', 'Similar']));
    expect(text).not.toContain('Collection');
  });
  it('the phone sheet keeps its reviews row on the sheet itself', () => {
    expect(read('components/media/MovieDetailModal/CompactLayout.tsx')).toMatch(/<TopReviewsRow reviews=\{topReviews\} onOpen=\{setOpenReview\} \/>/);
  });
});
