/** The phone Sources sheet movies and TV share: what each one sends, and the step only a season has. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/contexts/LayoutModeContext', async (orig) => ({
  ...(await orig<object>()), useLayoutMode: () => ({ mode: 'compact', isTablet: false }),
}));

import { TvSourcesPanel } from '@/components/media/TvDetailModal/TvSourcesPanel';
import { SourcesPanel } from '@/components/media/MovieDetailModal/SourcesPanel';

const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'Content-Type': 'application/json' } });
const row = (title: string, quality = '1080p') => ({ title, guid: title, download_url: `/api/sources/link/${title}`, indexer: 'T', indexer_id: 1, size: 1, seeders: 5, quality });
const none = () => {};
let posts: { url: string; body: Record<string, unknown> }[];

function serve(...releases: object[]) {
  posts = [];
  vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
    if (init?.method === 'POST') posts.push({ url: String(u), body: JSON.parse(String(init.body)) });
    return json(String(u).includes('/api/sources/all-results') ? { releases } : { ok: true, success: true });
  }));
}
async function grab(title: string) {
  fireEvent.click(await screen.findByText(title));
  fireEvent.click(await screen.findByText('Download'));
  await screen.findByText('Sent');
  return posts.find(p => p.url.includes('/grab') || p.url.includes('/downloads/add'))!;
}

beforeEach(() => { Element.prototype.scrollTo ??= () => {}; });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('phone Sources sheet', () => {
  it('a season offers the full season or one episode first, and Back returns there', async () => {
    serve(row('Show S01 1080p WEB h264-A'), row('Show S01E02 1080p WEB h264-B'), row('Show S01E02 2160p WEB h265-C', '2160p'));
    render(<TvSourcesPanel target={{ type: 'season', season: 1 }} tmdbId={1} title="Show" onClose={none} onGrabbed={none} />);
    await screen.findByText('Full season or episode');
    fireEvent.click(screen.getByText('Episode 2'));
    await screen.findByText('Select resolution');
    expect(document.querySelectorAll('[data-source-row]')).toHaveLength(2);
    fireEvent.click(screen.getByLabelText('Back'));
    expect(await screen.findByText('Full season')).toBeTruthy();
  });

  it('a season download carries the season and no episode', async () => {
    serve(row('Show S01E02 1080p WEB h264-B'));
    render(<TvSourcesPanel target={{ type: 'season', season: 1 }} tmdbId={1} title="Show" onClose={none} onGrabbed={none} />);
    const p = await grab('Show S01E02 1080p WEB h264-B');
    expect(p.url).toContain('/api/settings/tv/grab');
    expect(p.body).toMatchObject({ tmdb_id: 1, season: 1, episode: null });
  });

  it('an episode goes straight to its release and carries season and episode', async () => {
    serve(row('Show S01E02 1080p WEB h264-B'));
    render(<TvSourcesPanel target={{ type: 'episode', season: 1, episode: 2 }} tmdbId={1} title="Show" onClose={none} onGrabbed={none} />);
    const p = await grab('Show S01E02 1080p WEB h264-B');
    expect(p.body).toMatchObject({ tmdb_id: 1, season: 1, episode: 2 });
  });

  it('a movie goes to the movie downloads, filed under its own title', async () => {
    serve(row('Heat 1995 1080p WEB h264-GRP'));
    const onGrabbed = vi.fn();
    render(<SourcesPanel tmdbId={949} title="Heat" year={1995} onClose={none} onGrabbed={onGrabbed} />);
    const p = await grab('Heat 1995 1080p WEB h264-GRP');
    expect(p.url).toContain('/api/downloads/add');
    expect(p.body).toMatchObject({ tmdb_data: { tmdb_id: 949, media_type: 'movie' } });
    await waitFor(() => expect(onGrabbed).toHaveBeenCalledOnce());
  });
});
