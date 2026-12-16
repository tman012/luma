// v217 (PM): test builds stop hiding the original app (1b4ea74) features behind isMinimal(): reviews fetch ('Cast & Reviews'),
// the RT score fill, TV Seasons / Cast (wide) and Episodes / Seasons (phone).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const S = resolve(__dirname, '../src');
const read = (f: string) => readFileSync(resolve(S, f), 'utf8');

describe('minimal builds match the original app (1b4ea74) (v217)', () => {
  it('reviews are fetched in minimal builds', () => {
    expect(read('components/media/TopReviews.tsx')).not.toMatch(/isMinimal/);
    expect(read('hooks/useReviews.ts')).not.toMatch(/isMinimal/);
    expect(read('components/media/TopReviews.tsx')).toContain('/api/reviews/top');
  });
  it('the RT fill runs; the movie sheet never asks OMDb itself', () => {
    const s = read('hooks/useMovieDetail.ts');
    expect(s).not.toMatch(/noRatings/);
    expect(s).toMatch(/if \(missingRtCritic \|\| missingRtAudience\) \{/);
    expect(s).not.toMatch(/omdbPromise|\/api\/ratings\//);
  });
  it('phone TV Episodes / Seasons are in the action row', () => {
    expect(read('components/media/TvDetailModal/CompactLayout.tsx')).toMatch(/> 0\) && \(\s*<>\{activeSeasonData \? \(/);
  });
});
