/** v364: the desktop movie sheet drops Similar, Collection and Upgrade, and Reviews is its own view apart from Cast.
 *  The mobile movie sheet and the TV sheets keep their buttons and code. */
import { act, render, cleanup, fireEvent } from '@testing-library/react';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const layoutMode = vi.hoisted(() => ({ mode: 'expanded' as 'compact' | 'expanded' }));
vi.mock('@/contexts/LayoutModeContext', async (orig) => ({ ...(await orig<typeof import('@/contexts/LayoutModeContext')>()),
  useLayoutMode: () => ({ mode: layoutMode.mode, isTablet: false, isCompact: layoutMode.mode === 'compact', isExpanded: layoutMode.mode === 'expanded', layoutMode: layoutMode.mode }) }));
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
  layoutMode.mode = 'expanded';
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
const pillRow = () => document.querySelector('[data-modal-actions]') as HTMLElement | null;
const labels = () => Array.from(pillRow()?.querySelectorAll('button') ?? []).map((b) => (b.textContent ?? '').trim());
const pill = (label: string) => Array.from(pillRow()?.querySelectorAll('button') ?? []).find((b) => (b.textContent ?? '').trim() === label) as HTMLButtonElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await vi.advanceTimersByTimeAsync(100); }); };

describe('v364: the desktop movie sheet button row', () => {
  it('an owned movie in a collection with similar titles has no Similar, Collection or Upgrade button', async () => {
    await openSheet();
    expect(pillRow(), 'the sheet opened to its button row').not.toBeNull();
    const l = labels();
    expect(l).toEqual(expect.arrayContaining(['Play', 'Trailer', 'Sources', 'Cast', 'Reviews']));
    for (const gone of ['Similar', 'Collection', 'Upgrade']) expect(l, gone).not.toContain(gone);
    expect(l.some((x) => /similar|collection|upgrade|cast & reviews/i.test(x))).toBe(false);
    expect(l.indexOf('Reviews')).toBe(l.indexOf('Cast') + 1);
  });

  it('opening the sheet fetches no similar, collection or upgrade data', async () => {
    await openSheet();
    expect(urls.filter((u) => /similar|collections|upgrade/i.test(u))).toEqual([]);
    for (const label of ['Cast', 'Reviews']) { act(() => { fireEvent.click(pill(label)); }); await flush(); act(() => { fireEvent.keyDown(window, { key: 'Escape' }); }); await flush(); }
    expect(urls.filter((u) => /similar|collections|upgrade/i.test(u))).toEqual([]);
  });

  it('Reviews is the same pill as Cast: same component, classes of style, focus zone and tokens', async () => {
    await openSheet();
    const cast = pill('Cast'); const reviews = pill('Reviews');
    for (const prop of ['padding', 'fontSize', 'borderRadius', 'background', 'color', 'fontWeight', 'transition', 'backdropFilter', 'gap', 'display']) {
      expect(reviews.style.getPropertyValue(prop.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)), prop)
        .toBe(cast.style.getPropertyValue(prop.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)));
    }
    expect(reviews.style.transition).toContain('var(--m-dur-hover)');
    expect(reviews.getAttribute('type')).toBe('button');
    expect(reviews.getAttribute('data-focus-zone') ?? reviews.getAttribute('data-zone')).toBe(cast.getAttribute('data-focus-zone') ?? cast.getAttribute('data-zone'));
    expect(reviews.getAttribute('tabindex')).toBe(cast.getAttribute('tabindex'));
    expect(reviews.querySelector('svg')?.getAttribute('width')).toBe(cast.querySelector('svg')?.getAttribute('width'));
  });
});

describe('v364: Reviews opens the reviews view and Cast shows cast only', () => {
  it('Reviews opens the cards, a card opens the full review, and the sheet stays open', async () => {
    await openSheet();
    expect(document.querySelector('[data-reviews-section]')).toBeNull();
    act(() => { fireEvent.click(pill('Reviews')); }); await flush();
    expect(document.querySelector('[data-reviews-section]')).not.toBeNull();
    expect(document.querySelectorAll('[data-review-card]').length).toBe(2);
    expect(urls.some((u) => u.includes('/api/reviews/top?title=Jaws'))).toBe(true);
    expect(document.body.textContent).not.toContain('Roy Scheider');
    act(() => { fireEvent.click(document.querySelectorAll('[data-review-card]')[0]!); }); await flush();
    expect(document.querySelector('[data-review-sheet]')).not.toBeNull();
    expect(document.querySelector('[data-modal="MovieDetailModal"]')).not.toBeNull();
  });

  it('Reviews and the content row use the one shelf transition as Cast: the content hides and the logo lifts', async () => {
    await openSheet();
    const content = () => pillRow()!.parentElement!.parentElement as HTMLElement;
    const logoBox = () => (document.querySelector('[data-modal-logo]') as HTMLElement).firstElementChild as HTMLElement;
    expect(content().style.opacity).toBe('1');
    const lifts: Record<string, string> = {};
    const shelves: Record<string, string> = {};
    for (const label of ['Cast', 'Reviews']) {
      act(() => { fireEvent.click(pill(label)); }); await flush();
      expect(content().style.opacity, label).toBe('0');
      lifts[label] = logoBox().style.transform;
      const shelf = Array.from(document.querySelectorAll<HTMLElement>('div')).find((d) => d.style.animation.includes('castShelfBounce'));
      shelves[label] = shelf?.style.animation ?? '';
      act(() => { fireEvent.keyDown(window, { key: 'Escape' }); }); await flush();
      expect(document.querySelector('[data-reviews-section]'), `${label} closes on Escape`).toBeNull();
      expect(content().style.opacity, `${label} restores the row`).toBe('1');
    }
    expect(lifts.Reviews).toBe('translateY(-15vh)');
    expect(lifts.Reviews).toBe(lifts.Cast);
    expect(shelves.Reviews).toBe('castShelfBounce var(--m-dur-modal-enter) var(--m-ease-modal-enter)');
    expect(shelves.Reviews).toBe(shelves.Cast);
  });

  it('Cast shows the cast and no reviews, and does not fetch them for the view', async () => {
    await openSheet();
    act(() => { fireEvent.click(pill('Cast')); }); await flush();
    expect(document.body.textContent).toContain('Roy Scheider');
    expect(document.querySelector('[data-reviews-section]')).toBeNull();
    expect(document.querySelectorAll('[data-review-card]').length).toBe(0);
    expect(document.body.textContent).not.toMatch(/Ratings & Reviews|Cast & crew|Pat Critic|A sharp, tense thriller/);
  });

  it('only one view is open at a time: Reviews closes Cast and Cast closes Reviews', async () => {
    await openSheet();
    act(() => { fireEvent.click(pill('Cast')); }); await flush();
    act(() => { fireEvent.click(pill('Reviews')); }); await flush();
    expect(document.querySelectorAll('[data-reviews-section]').length).toBe(1);
    expect(document.body.textContent).not.toContain('Roy Scheider');
    act(() => { fireEvent.click(pill('Cast')); }); await flush();
    expect(document.querySelector('[data-reviews-section]')).toBeNull();
    expect(document.body.textContent).toContain('Roy Scheider');
  });

  it('a title with no reviews opens an empty Reviews view once the lookup has settled; the row never moves', async () => {
    cfg.reviews = [];
    await openSheet();
    const before = labels();
    act(() => { fireEvent.click(pill('Reviews')); }); await flush();
    expect(document.querySelector('[data-reviews-empty]')?.textContent).toBe('No reviews');
    expect(document.querySelectorAll('[data-review-card]').length).toBe(0);
    act(() => { fireEvent.keyDown(window, { key: 'Escape' }); }); await flush();
    expect(labels()).toEqual(before);
  });
});

describe('v364: the Reviews view uses the shared motion tokens and no new literals', () => {
  const x = read('components/media/MovieDetailModal/ExpandedLayout.tsx');
  const slice = (from: string, to: string) => x.slice(x.indexOf(from), x.indexOf(to));
  it('ShelfSurface and ReviewsShelf carry no literal duration or easing', () => {
    const code = slice('function ShelfSurface', '// PillButton');
    expect(code).toContain("'castShelfBounce var(--m-dur-modal-enter) var(--m-ease-modal-enter)'");
    expect(code).not.toMatch(/\d+(\.\d+)?m?s\b|cubic-bezier|ease-in|ease-out|ease-in-out|\blinear\b(?!-gradient)|transition:/);
  });
  it('the Reviews pill is a PillButton with the row tokens', () => {
    const pillSrc = x.slice(x.lastIndexOf('<PillButton', x.indexOf('onClick={handleReviewsOpen}')), x.indexOf('onClick={handleReviewsOpen}'));
    expect(pillSrc).toMatch(/<PillButton/);
    expect(pillSrc).toContain('padding={t.pill.padding}');
    expect(pillSrc).toContain('fontSize={t.pill.fontSize}');
    expect(pillSrc).toContain('width={t.pill.iconSize}');
  });
  it('Reviews joins every place Cast joins the shelf logic (hide row, lift logo, Escape, one view at a time)', () => {
    expect(x).toMatch(/transform: showCastShelf \|\| showReviewsShelf \? 'translateY\(-15vh\)'/);
    expect(x).toMatch(/const shelfOpen = \(showSourcesShelf \|\| showCastShelf \|\| showReviewsShelf\) && !openReview;/);
    expect(x.match(/setShowReviewsShelf\(false\)/g)!.length).toBeGreaterThanOrEqual(4);
  });
  it('the desktop sheet no longer imports or renders Similar or Collections', () => {
    expect(x).not.toMatch(/SimilarPanel|CollectionsSheet|setShowSimilar|setShowCollection|showSimilar|showCollection|similarTmdbId|collectionId|mm-info-(similar|collection|upgrade)/);
    expect(x).not.toMatch(/label="(Upgrade|Similar|Collection)"/);
    expect(x).not.toMatch(/Cast & Reviews|Cast &amp; crew|Cast & crew/);
  });
  it('both desktop Watchlist buttons open the native add sheet', () => {
    expect(x).toMatch(/onClick=\{\(\) => inWatchlist \? setShowAlreadyInWatchlist\(true\) : setShowNativeAdd\(true\)\}/);
    const at = x.indexOf('data-testid="sources-add-watchlist-desktop"');
    expect(x.slice(at, at + 120)).toContain('onClick={handleAddFromSources}');
    const open = x.slice(x.indexOf('const handleAddFromSources'), x.indexOf('const handleSourcesOpen'));
    expect(open).toContain('setShowSourcesShelf(false)');   // the sheet never opens behind Sources
    expect(open).toContain('setShowNativeAdd(true)');
    expect(x).toContain('<WatchlistAddSheet');
    expect(x).not.toMatch(/\/api\/watchlist'|UpgradeShelf/);   // the removed route and its quality panel
  });
});

describe('v364: the sheet opens exactly as SW 363 does', () => {
  const x = read('components/media/MovieDetailModal/ExpandedLayout.tsx');
  it('one reveal, the card motion hold and the frame are untouched', () => {
    expect(x).toContain("const modalEntering = useModalMotion(phase, overlayRef, cardRef, 'modal', phase !== 'gone', sheetHeld);");
    expect(x).toContain("const reveal = useOneReveal(props.openKey, !loading && !!liveDetail, sheetHero.state !== 'hold' && artInFrame, ratingsSettle.shown,\n    sheetHero.deadline, !!trailerKey, liveDetail?.isOwned ?? false, ownedKnown, sheetHero.artDeadline);");
    expect(x).toContain('<Hold hold={modalEntering && !sheetHeld}>');
    expect(x).toContain('const detail = useRevealFreeze(liveDetail, reveal.revealed, props.openKey, MOVIE_TEXT);');
    expect(x).toContain("...((loading && !liveDetail) || error ? revealStyle('text') : reveal.revealed ? { opacity: 1, ...CONTENT_WITH_HERO } : { opacity: 0, transition: 'none' }),");
    expect(x).toMatch(/\{\(loading \|\| \(!reveal\.revealed && !error\)\) && \(\s*<div data-sheet-pending=""/);
  });
  it('the shelf views mount only on tap, so opening the sheet mounts neither', async () => {
    await openSheet();
    expect(document.querySelector('[data-reviews-section]')).toBeNull();
    expect(document.querySelector('[data-reviews-empty]')).toBeNull();
    expect(Array.from(document.querySelectorAll<HTMLElement>('div')).some((d) => d.style.animation.includes('castShelfBounce'))).toBe(false);
  });
});

describe('v364: the mobile and TV sheets are unchanged', () => {
  const sha = (p: string) => createHash('sha256').update(readFileSync(resolve(SRC, p))).digest('hex');
  // SHA-256 of each file as it shipped in SW 363 (5678619); the three sheet layouts re-pinned for SW 369 (sheet-ready open);
  // v386 re-pinned MobileUpgradeSheet, MovieDetailModal/index and TvSourcesPanel (comment wording only).
  // Audit batch 1 re-pinned the files whose Collection button, Sonarr add dialog and TV mode hooks went.
  // Audit batch 9 re-pinned the TV files that show an unknown library state.
  const PINNED: Record<string, string> = {
    'components/media/MovieDetailModal/CompactLayout.tsx': 'f50cd3d1c055ef77495646bde30eb15213d261708a7d0a3b3621f6965d6b0cb1',
    'components/media/MovieDetailModal/SimilarPanel.tsx': '0b6acd98f4510146457337e974635c9a341369ea935a586dac2b9fd4d80ea582',
    'components/media/MovieDetailModal/MobileUpgradeSheet.tsx': '434e40ad43454e511de2eb7294d5d57cfde55af41413b4ccbf1370730df193ef',
    'components/media/MovieDetailModal/index.tsx': 'da50e49a5272e1776e350e221160a18aeaca349960c2fa1760817beaf640dc31',
    'components/media/MovieDetailModal/types.ts': '19537505815c528f7acfc95525aefa3e7fc5cc27ac2ecb3fb00455a60841f4eb',
    'hooks/useSimilarMovies.ts': '298b40c12ea1fb3ba767bfa84b12ecfa0f49b3b76349bb926d7dd2c83cf7ca88',
    'components/media/TvDetailModal/CompactLayout.tsx': '12fa8a998b884860ddff3ecf551f1e1771fc0b6980f7e590d648b82c57b430d3',
    'components/media/TvDetailModal/EpisodeHeader.tsx': '2965da2ca620f15f82637a3c11dd4f60916f6bd3e73610569595b24ce62516ee',
    'components/media/TvDetailModal/ExpandedLayout.tsx': 'f3cd32db28319fd60b8e1311692bb3040b300f76fb9e5d938f5a74fe3c3c91de',
    'components/media/TvDetailModal/TvSourcesPanel.tsx': '659bdd4404e09eaeef6881eef41b34688b43939f261898d80612733afba38604',
    'components/media/TvDetailModal/expandedLayoutTokens.ts': '941e5d76260c404efb3dd153db800d10a2a2eb02678d549166d2f664097286e6',
    'components/media/TvDetailModal/index.tsx': '368d75660192169ffef7023eb2685938e917fe47dc77328221ba0bbebe488e93',
    'components/media/TvDetailModal/seasonLabels.ts': '64a8b8657552c982d730e06266ea2fbe652f972ef63d00c7701c32e70fd3ad52',
    'components/media/TvDetailModal/tvSourcesUtils.ts': 'c07fe768d2fcb5eb496dadb9c04ccd4aef6973a6aeca6e1e6dfe109d3ecf2cef',
    'components/media/TvDetailModal/types.ts': 'c86a0537b3d68beb54ec24d48195f7de612705813e6fda85f391770560d25444',
    'components/media/TvDetailModal/useTvSourcesData.ts': '95a08b3be5a11c9559ec82449f483b3bc8b48882fc5f3a2b037510497150ca2b',
  };
  it('the phone sheet and every TV sheet file keep their SW 366 bytes (the poster-seed fix re-pinned the two phone layouts it touches)', () => {
    for (const [file, hash] of Object.entries(PINNED)) expect(sha(file), file).toBe(hash);
  });
  it('the phone sheet still shows Similar and Upgrade for an owned movie, and no Collection (its API is gone)', async () => {
    layoutMode.mode = 'compact';
    await openSheet();
    const text = Array.from(document.querySelectorAll('[data-action-row] > div')).map((b) => (b.textContent ?? '').trim());
    expect(text).toEqual(expect.arrayContaining(['Upgrade', 'Similar']));
    expect(text).not.toContain('Collection');
  });
  it('the phone sheet keeps its reviews row on the sheet itself', () => {
    expect(read('components/media/MovieDetailModal/CompactLayout.tsx')).toMatch(/<TopReviewsRow reviews=\{topReviews\} variant="compact" onOpen=\{setOpenReview\} \/>/);
  });
});
