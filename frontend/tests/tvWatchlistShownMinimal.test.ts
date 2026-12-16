/** Dec 16: the owner never saw "Add to watchlist" on a show he doesn't own (Dexter: New Blood). Luma always runs with
 *  html.luma-minimal, whose rule hides everything in the popup's [data-modal-actions] that isn't marked
 *  data-modal-keep; Watch was marked, the watchlist controls weren't. Every one of them must carry the mark. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';

const src = (p: string) => readFileSync(resolve(__dirname, '../src', p), 'utf8');

describe('the TV popup shows its watchlist controls in Luma (html.luma-minimal)', () => {
  const c = src('components/media/TvDetailModal/CompactLayout.tsx');
  it('every watchlist pill (Add, In watchlist, Monitoring Season, Watch) is kept', () => {
    const pills = c.match(/<(?:div|button) data-box="watchlist"[^>]*/g) || [];
    expect(pills.length).toBeGreaterThanOrEqual(5);
    for (const p of pills) expect(p).toContain('data-modal-keep=""');
  });
  it('the owned-show Watchlist button is kept', () => {
    expect(c).toMatch(/<span data-testid="tv-owned-watchlist" data-modal-keep=""/);
  });
  it('the minimal rule that hides unmarked actions is what this guards against', () => {
    expect(src('index.css')).toContain('html.luma-minimal [data-modal-actions]:has(> [data-modal-sources], > [data-modal-keep]) > :not([data-modal-sources]):not([data-modal-keep])');
  });
});
