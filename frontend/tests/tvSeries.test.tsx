import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TvSeries, letterOf, sortKey, sortShows } from '@/components/library/TvSeries';
import type { Show } from '@/components/library/tvLibraryApi';

const show = (id: number, title: string, o: Partial<Show> = {}): Show => ({
  id, tmdb_id: id, title, year: 2020, path_id: 'p', path_name: 'TV', folder: title, poster_path: `/p${id}.jpg`, monitored: false,
  files: 0, episodes: 0, linked: 0, mismatch: 0, unrecognized: 0, aired: 30, have: 24, continuing: false, ...o,
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('Series grid', () => {
  it('A–Z ignoring a leading The; # for digits and symbols', () => {
    const s = sortShows([show(1, 'The Wire'), show(2, 'Andor'), show(3, 'the Bear'), show(4, '24'), show(5, 'Severance')]);
    expect(s.map(x => x.title)).toEqual(['24', 'Andor', 'the Bear', 'Severance', 'The Wire']);
    expect([letterOf('The Wire'), letterOf('24'), letterOf('¡Ay!'), letterOf('...')]).toEqual(['W', '#', 'A', '#']);   // symbols are ignored
  });

  it('punctuation and a leading The/A/An are ignored (mirrors tv_scan.sort_title)', () => {
    expect(['S.W.A.T.', "Grey's Anatomy", 'A Knight of the Seven Kingdoms', 'An Idiot Abroad', 'A.P. Bio', 'Shōgun', 'Teen Mom: Family Reunion']
      .map(sortKey)).toEqual(['swat', 'greys anatomy', 'knight of the seven kingdoms', 'idiot abroad', 'ap bio', 'shogun', 'teen mom family reunion']);
    const names = ['The Santa Clauses', 'S.W.A.T.', 'I, Sniper', 'I Will Find You', 'The Marvelous Mrs. Maisel', "Marvel's The Punisher",
      'Teen Mom OG', 'Teen Mom: Family Reunion', 'SWAT Kats', 'A Knight of the Seven Kingdoms'];
    expect(sortShows(names.map((t, i) => show(i + 1, t))).map(x => x.title)).toEqual(['I, Sniper', 'I Will Find You', 'A Knight of the Seven Kingdoms',
      'The Marvelous Mrs. Maisel', "Marvel's The Punisher", 'The Santa Clauses', 'S.W.A.T.', 'SWAT Kats', 'Teen Mom: Family Reunion', 'Teen Mom OG']);
    expect(letterOf('S.W.A.T.')).toBe('S');
  });

  it('loading: 2:3 glass .04 tiles; empty: No shows', () => {
    render(<TvSeries shows={null} onOpen={() => {}} />);
    const loading = screen.getByTestId('tv-series-loading');
    expect(loading.children).toHaveLength(12);
    expect((loading.firstElementChild as HTMLElement).style.aspectRatio).toBe('2 / 3');
    cleanup();
    render(<TvSeries shows={[]} onOpen={() => {}} />);
    expect(screen.getByTestId('tv-series-empty').textContent).toBe('No shows');
  });
});
