import { describe, expect, it } from 'vitest';
import { seasonWatch } from '@/components/media/TvDetailModal/seasonWatch';

const PLEX = [{ index: 1, ratingKey: 101 }, { index: 2, ratingKey: 102 }];

describe("a season's Watch (desktop season page)", () => {
  it('plays that season, not the show', () => {
    expect(seasonWatch(PLEX, 2, 100)).toEqual({ key: 102, isSeason: true });
  });
  it('is not offered for a season Plex does not have', () => {
    expect(seasonWatch(PLEX, 3, 100)).toEqual({ key: null, isSeason: false });
  });
  it.each([null, undefined, []])('plays the owned show while the season list is unknown (%j)', list => {
    expect(seasonWatch(list, 2, 100)).toEqual({ key: 100, isSeason: false });
    expect(seasonWatch(list, 2, null)).toEqual({ key: null, isSeason: false });
  });
});
