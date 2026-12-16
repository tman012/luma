/**
 * v276 (Taylor): phone movie sheets keep poster colorblur on minimal (:5002).
 * v207 had wrongly nulled ultraBlurColors when isMinimal() — flat navy behind title.
 * The original app (1b4ea74) always uses paletteColors; since Dec 15, 2026 the sheets draw them as Plex's own render (PlexBlur).
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = join(__dirname, '..', 'src');

describe('v276 movie phone colorblur (prod match)', () => {
  it('CompactLayout does not null ultraBlurColors on minimal', () => {
    const t = readFileSync(join(SRC, 'components/media/MovieDetailModal/CompactLayout.tsx'), 'utf8');
    expect(t).not.toMatch(/isMinimal\(\)\s*\?\s*null/);
    expect(t).not.toMatch(/import \{ isMinimal \} from '@\/minimal'/);
    expect(t).toMatch(/useSeededHero\(composed, paletteColors\)/);
    expect(t).toMatch(/const ultraBlurColors = hero\.colors;/);
    expect(t).toMatch(/<PlexBlur colors=\{ultraBlurColors\} hold=\{!reveal\.revealed\} \/>/);
  });
  it('TV CompactLayout was never gated (still uses palette)', () => {
    const t = readFileSync(join(SRC, 'components/media/TvDetailModal/CompactLayout.tsx'), 'utf8');
    expect(t).not.toMatch(/isMinimal\(\)\s*\?\s*null/);
    expect(t).toMatch(/<PlexBlur colors=\{ultraBlurColors\} hold=\{!reveal\.revealed\} \/>/);
  });
});
