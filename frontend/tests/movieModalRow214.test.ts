// v214 (PM, Taylor): no Search automatically / Interactive search in the movie sheet.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const DIR = 'frontend/src/components/media/MovieDetailModal';
const ROOT = resolve(__dirname, '../..');
const src = (f: string) => readFileSync(resolve(ROOT, DIR, f), 'utf8');

describe('movie sheet buttons (v214)', () => {
  it('no search buttons in any movie popup layout', () => {
    for (const f of ['CompactLayout.tsx', 'index.tsx']) {
      expect(src(f), f).not.toMatch(/MovieSearchActions|Search automatically|Interactive search/);
    }
  });
});
