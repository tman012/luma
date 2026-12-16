import { readFileSync } from 'fs';
import { resolve } from 'path';
import { render, cleanup } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { sourcesCount, NO_SOURCES, SRC_ROW_BG } from '@/components/media/sourcesTheme';
import { SegmentRow } from '@/components/media/sourcesShared';
import { ManualMatchPicker, MATCH_PICKER_Z } from '@/components/media/ManualMatchPicker';

const read = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');
const SOURCES_FILES = [
  'components/media/PhoneSourcesSheet.tsx',
  'components/media/sourcesShared.tsx',
];

afterEach(() => cleanup());

describe('Sources copy', () => {
  it('counts "1 source" and "2 sources"', () => {
    expect(sourcesCount(1)).toBe('1 source');
    expect(sourcesCount(2)).toBe('2 sources');
    expect(sourcesCount(0)).toBe('0 sources');
  });
  it.each(SOURCES_FILES)('%s has no helper lines or old copy', (p) => {
    const src = read(p);
    for (const s of ['No sources found', 'Sources not found', 'Select Resolution', 'Fancy titles',
      'Taking longer than usual', 'Indexers only', 'Radarr and the indexers', 'Check Sonarr connection', '} sources<']) {
      expect(src, s).not.toContain(s);
    }
  });
  it('empty state reads "No sources"', () => expect(NO_SOURCES).toBe('No sources'));
  it('SegmentRow says "1 source" on a glass row', () => {
    const { container } = render(<SegmentRow label="4K" count={1} onClick={() => {}} />);
    const row = container.querySelector('[data-source-row]') as HTMLElement;
    expect(row.textContent).toContain('1 source');
    expect(row.textContent).not.toContain('1 sources');
    expect(row.style.background.replace(/\s/g, '')).toBe(SRC_ROW_BG);
  });
});

describe('the Sources sheet is navy', () => {
  const src = read('components/media/PhoneSourcesSheet.tsx');
  it('Cancel is glass too', () => {
    expect(src).not.toContain("'1px solid #777'");
  });
});

describe('grab is admin-only in the UI', () => {
  it.each(['components/media/MovieDetailModal/CompactLayout.tsx'])(
    '%s shows Sources only to admins', (p) => {
      const src = read(p);
      const i = src.indexOf('label="Sources"');
      expect(i).toBeGreaterThan(0);
      const open = src.lastIndexOf('{isOwner && (', i);
      expect(open).toBeGreaterThan(0);
      expect(i - open).toBeLessThan(1500);
    });
});

describe('TV search', () => {
  it('sends no year to the indexer search', () => {
    expect(read('components/media/TvDetailModal/useTvSourcesData.ts')).toMatch(/const indexerYear = null;/);
  });
});

describe('ManualMatchPicker z-order', () => {
  it('portals to <body> above every Sources screen', () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"results":[]}', { status: 200 })));
    const host = document.createElement('div');
    host.style.position = 'relative'; host.style.zIndex = '1';
    document.body.appendChild(host);
    render(<ManualMatchPicker initialQuery="x" onSelect={() => {}} onCancel={() => {}} />, { container: host });
    const el = document.querySelector('[data-match-picker]') as HTMLElement;
    expect(el.parentElement).toBe(document.body);
    expect(Number(el.style.zIndex)).toBe(MATCH_PICKER_Z);
    expect(MATCH_PICKER_Z).toBeGreaterThanOrEqual(10100);
    vi.unstubAllGlobals();
    host.remove();
  });
});

describe('Designer pass 2', () => {
  it.each(SOURCES_FILES)('%s: primary buttons use the accent token, sentence case, real ellipsis', (p) => {
    const src = read(p);
    for (const bad of ['#1d4ed8', '#1e3a5f', 'Full Season', 'Season or Episode', 'Add to Watchlist', 'Select Type',
      'Searching for sources...', "'Sending...'", 'srcDot1', 'tvSrcDot1']) {
      expect(src, bad).not.toContain(bad);
    }
  });
  it('TV scope label and heading are sentence case', () => {
    expect(read('components/media/TvDetailModal/tvSourcesUtils.ts')).toContain("label: 'Full season'");
    expect(read('components/media/PhoneSourcesSheet.tsx')).toContain('Full season or episode');
  });
  it('phone Searching uses the ellipsis character', () => {
    expect(read('components/media/PhoneSourcesSheet.tsx')).toContain('Searching\u2026');
  });
});

describe('no qBittorrent: Download is disabled up front', () => {
  it('tracker rows get the reason', async () => {
    const { grabDisabledReason, NO_DOWNLOAD_CLIENT } = await import('@/components/media/sourcesShared');
    const { setDownloadClientReady, fetchIndexerConfigured } = await import('@/services/sourcesAvailability');
    const raw = { protocol: 'torrent' };
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ indexer_configured: true, download_client_configured: false }), { status: 200 })));
    await fetchIndexerConfigured();
    expect(grabDisabledReason(raw)).toBe(NO_DOWNLOAD_CLIENT);
    expect(NO_DOWNLOAD_CLIENT).toBe('qBittorrent isn’t set up');
    setDownloadClientReady(true);
    expect(grabDisabledReason(raw)).toBeNull();
    vi.unstubAllGlobals();
  });
});

describe('explicit retry skips the server caches', () => {
  it('fetchAllResults adds refresh=1 only when asked', async () => {
    const { fetchAllResults } = await import('@/services/allSourcesApi');
    const urls: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (u: string) => { urls.push(String(u)); return new Response('{"releases":[]}', { status: 200 }); }));
    await fetchAllResults('Dune', 'movie', 2021);
    await fetchAllResults('Dune', 'movie', 2021, undefined, undefined, true);
    expect(urls[0]).not.toContain('refresh=');
    expect(urls[1]).toContain('refresh=1');
    vi.unstubAllGlobals();
  });
  it.each(['components/media/MovieDetailModal/useMovieSourcesData.ts', 'components/media/TvDetailModal/useTvSourcesData.ts'])(
    '%s: a changed override (Override search / clear) is a refresh', (p) => {
      const src = read(p);
      expect(src).toContain('lastQuery.current !== undefined && lastQuery.current !== (indexerQuery ?? null)');
    });
});

describe('tracker UI uses theme tokens', () => {
  it('trackersUi.tsx has no hex white left', () => {
    expect(read('components/trackers/trackersUi.tsx')).not.toMatch(/#fff\b/i);
  });
});
