/** Dec 16, the owner: "We should never do giant buttons like that. It's not 2003." No accent (blue) button in the
 *  app is full-width; actions are compact (TvEdit's primaryBtn) or round icon buttons. The TV popup's watchlist is a
 *  round + button labelled Watchlist beside Sources, under a centred 'Not in Library', only for a show (or season)
 *  that isn't in Plex. And no build-time rule hides popup controls any more (the old html.luma-minimal rule hid
 *  'Add to watchlist' and the season view's Series button on every install). */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = resolve(__dirname, '../src');
const walk = (d: string): string[] => readdirSync(d).flatMap(f => {
  const p = join(d, f);
  return statSync(p).isDirectory() ? walk(p) : /\.tsx$/.test(f) ? [p] : [];
});
/** Every <button ...> opening tag (its props) that is a styled action button (accent, glass or ghost) at full width. */
export function giantBlue(src: string): string[] {
  const out: string[] = [];
  const re = /<button\b/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(src))) {
    let depth = 0, i = m.index;
    for (; i < src.length; i++) {           // the opening tag ends at the first '>' outside braces
      const c = src[i];
      if (c === '{') depth++; else if (c === '}') depth--; else if (c === '>' && depth === 0) break;
    }
    const tag = src.slice(m.index, i);
    if (/width: '100%'/.test(tag) && /#3b82f6|primaryBtn|glassBtn|secondaryBtn|tve-primary|tve-glass|lt-primary|lt-ghost/i.test(tag)) out.push(tag.slice(0, 120));
  }
  return out;
}

describe('no giant buttons (Dec 16)', () => {
  it('catches the old full-width blue buttons (fixtures)', () => {
    expect(giantBlue(`<button type="button" onClick={handleAdd} style={{ width: '100%', padding: '16px', borderRadius: '50px',
      background: added ? '#4ade80' : '#3b82f6', color: '#ffffff' }}>Add to watchlist</button>`)).toHaveLength(1);
    expect(giantBlue(`<button style={{ ...primaryBtn(true), display: 'inline-flex' }}>Add</button>`)).toHaveLength(0);
  });
  it('no action button in the app is full-width', () => {
    const bad = walk(SRC).flatMap(f => giantBlue(readFileSync(f, 'utf8')).map(t => `${f.slice(SRC.length)}: ${t}`));
    expect(bad).toEqual([]);
  });
  it('the Add to watchlist dialog and the Sources sheet use the compact accent button', () => {
    expect(readFileSync(join(SRC, 'components/media/TvDetailModal/AddShowModal.tsx'), 'utf8')).toMatch(/primaryBtn\(!adding && canAdd\)/);
    const s = readFileSync(join(SRC, 'components/media/PhoneSourcesSheet.tsx'), 'utf8');
    const at = s.indexOf('data-testid="sources-add-watchlist"');
    expect(s.slice(at, s.indexOf('</button>', at))).toContain('...primaryBtn(true)');
  });
});

describe('the TV popup watchlist (Dec 16)', () => {
  const c = readFileSync(join(SRC, 'components/media/TvDetailModal/CompactLayout.tsx'), 'utf8');
  it('is a round + Watchlist button right after Sources, owner only, never for an owned show', () => {
    const sources = c.indexOf('label="Sources"');
    const wl = c.indexOf('testId="tv-add-watchlist"');
    expect(sources).toBeGreaterThan(0);
    expect(wl).toBeGreaterThan(sources);
    const block = c.slice(c.lastIndexOf('{isOwner && !(activeSeasonData ? seasonDetailIsOwned : showOwnedNow)', wl), c.indexOf('label="Watchlist"', wl) + 20);
    expect(block).toContain('<ActionButton');
    expect(block).toContain('label="Watchlist"');
    expect(c).not.toContain("'Add to watchlist'");          // the old full-width pill
    expect(c).not.toContain('tv-owned-watchlist');           // owned shows have no watchlist button
  });
  it("'Not in Library' sits centred above the round buttons when the show or season isn't in Plex", () => {
    const line = c.indexOf('{!(activeSeasonData ? seasonDetailIsOwned : showOwnedNow) && <div data-reveal-group="actions"><NotInLibrary /></div>}');
    expect(line).toBeGreaterThan(0);
    expect(c.indexOf('{/* Action buttons row — circular icons */}', line)).toBeGreaterThan(line);
    expect(c).toMatch(/textAlign: 'center'[^\n]*\n?[^\n]*>\s*Not in Library/);
  });
  it('nothing hides popup controls: no luma-minimal class, rule or keep marks', () => {
    for (const f of walk(SRC)) expect(readFileSync(f, 'utf8'), f).not.toMatch(/luma-minimal|data-modal-keep|data-modal-sources|data-modal-actions/);
    expect(readFileSync(join(SRC, 'index.css'), 'utf8')).not.toMatch(/luma-minimal|data-modal-actions/);
  });
});
