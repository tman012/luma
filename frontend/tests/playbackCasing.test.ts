// The original app (1b4ea74) casing: PlaybackModal 'Not Configured', phone TV popup 'N Season(s)'; colors stay prod's.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
const read = (f: string) => readFileSync(resolve(__dirname, '../src', f), 'utf8');
describe('prod casing', () => {
  it('phone TV popup uses prod Season/Seasons string', () => {
    const s = read('components/media/TvDetailModal/CompactLayout.tsx');
    expect(s).toContain("`${show.numberOfSeasons} Season${show.numberOfSeasons !== 1 ? 's' : ''}`");
    expect(s).not.toContain('seasonsLabel(');
  });
});
