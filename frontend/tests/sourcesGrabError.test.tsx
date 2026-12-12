/** A refused download says why on the card that was tapped (phone TV and movie Sources): the list is
 *  scrolled to that card, so a message at the top was never seen. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';

vi.mock('@/contexts/LayoutModeContext', async (orig) => ({
  ...(await orig<object>()), useLayoutMode: () => ({ mode: 'compact', isTablet: false }),
}));

import { TvSourcesPanel } from '@/components/media/TvDetailModal/TvSourcesPanel';
import { SourcesPanel } from '@/components/media/MovieDetailModal/SourcesPanel';

const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } });
const row = (title: string) => ({ title, guid: title, download_url: `/api/sources/link/${title}`, indexer: 'T', indexer_id: 1, size: 1, seeders: 5, quality: '1080p' });

beforeEach(() => { Element.prototype.scrollTo ??= () => {}; });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function refuse(panel: ReactElement, title: string, grabUrl: string) {
  const posts: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
    const url = String(u);
    if (init?.method === 'POST') posts.push(url);
    if (url.includes('/api/sources/all-results')) return json({ releases: [row(title)] });
    if (url.includes(grabUrl)) return json({ ok: false, error: 'Not grabbed: already has a file' }, grabUrl.includes('/tv/') ? 200 : 409);
    return json({});
  }));
  render(panel);
  // One resolution and one type: the panel opens both, then the release card is tapped.
  fireEvent.click(await screen.findByText(title));
  fireEvent.click(await screen.findByText('Download'));
  const alert = await screen.findByRole('alert');
  expect(alert.textContent).toBe('Not grabbed: already has a file');
  expect(alert.parentElement!.contains(screen.getByText('Download'))).toBe(true);
  await waitFor(() => expect(posts.some((p) => p.includes(grabUrl))).toBe(true));
}

describe('phone Sources: a refused download', () => {
  it('TV: the reason is on the card, by its Download button', async () => {
    await refuse(
      <TvSourcesPanel target={{ type: 'season', season: 1 }} tmdbId={343253} title="Timberlake" year={2026} onClose={() => {}} onGrabbed={() => {}} />,
      'Timberlake S01E02 1080p WEB h264-GRACE', '/api/settings/tv/grab');
  });

  it('movie: the same', async () => {
    await refuse(
      <SourcesPanel tmdbId={949} title="Heat" year={1995} onClose={() => {}} onGrabbed={() => {}} />,
      'Heat 1995 1080p WEB h264-GRP', '/api/downloads/add');
  });
});
