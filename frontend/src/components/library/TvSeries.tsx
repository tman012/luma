/** Settings > TV > Series (desktop web): every library show as a 2:3 poster,
 * A–Z ignoring punctuation and a leading The/A/An, with a downloaded-share bar and "N of M
 * episodes", and a sticky # – Z rail. A poster opens Edit series (v158a); Select picks shows
 * for the bulk Missing episodes opt-in. v181: a Posters/List toggle; the list view is the Sonarr-style bulk editor
 * (TvBulk: a checkbox per show, select all, the action bar) and a title opens the show sheet (episode select). */
import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ShowSheet } from './TvBulk';
import { FONT } from '@/components/start/StartUI';
import { posterUrl } from '@/utils/image';
import type { Show } from './tvLibraryApi';

const W95 = 'rgba(255,255,255,0.95)';
const ACCENT = '#3b82f6';
export const LETTERS = ['#', ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'];

/** The sort key (mirrors tv_scan.sort_title): accents folded, lower case, periods and
 * apostrophes dropped (S.W.A.T. -> swat), other symbols as spaces, a leading The/A/An ignored. */
export const sortKey = (title: string) => {
  const t = (title || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[.'\u2019\u2018`]/g, '').replace(/[^0-9a-z]+/g, ' ').trim();
  return t.replace(/^(?:the|a|an) (?=\S)/, '') || t;
};
const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
export const letterOf = (title: string) => {
  const c = sortKey(title).charAt(0).toUpperCase();
  return c >= 'A' && c <= 'Z' ? c : '#';
};
export const sortShows = (shows: Show[]) =>
  [...shows].sort((a, b) => cmp(sortKey(a.title), sortKey(b.title)) || (a.year ?? 0) - (b.year ?? 0));

/** Bar color: red when aired episodes are missing, blue when it continues with none missing, green when complete. */
export function progress(s: Show): { fill: number; color: string; state: 'missing' | 'continuing' | 'complete' } {
  const aired = s.aired ?? 0;
  const have = Math.min(s.have ?? 0, aired);
  const fill = aired > 0 ? have / aired : 0;
  if (have < aired) return { fill, color: '#ef4444', state: 'missing' };
  if (s.continuing) return { fill, color: ACCENT, state: 'continuing' };
  return { fill, color: '#22c55e', state: 'complete' };
}
export const episodesText = (s: Show) => `${Math.min(s.have ?? 0, s.aired ?? 0)} of ${s.aired ?? 0} episodes`;

export function TvSeries({ shows, onChanged, onOpen, add }: {
  shows: Show[] | null; onChanged?: () => void;
  /** v182: the Add series button (its own flow), at the end of the bar row */
  add?: React.ReactNode;
  /** v182: open the show's detail page (else a poster opens Edit and a list title the show sheet) */
  onOpen?: (s: Show) => void;
}) {
  const sorted = useMemo(() => (shows ? sortShows(shows) : []), [shows]);
  const [sheet, setSheet] = useState<Show | null>(null);

  if (shows === null) {
    return (
      <div data-testid="tv-series-loading" aria-busy="true" style={{ ...grid }}>
        {Array.from({ length: 12 }, (_, i) => (
          <span key={i} style={{ display: 'block', aspectRatio: '2 / 3', borderRadius: 8, background: 'rgba(255,255,255,0.04)' }} />
        ))}
      </div>
    );
  }
  if (!sorted.length) {
    const empty = <div data-testid="tv-series-empty" style={emptyCard}>No shows</div>;
    return add ? (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, fontFamily: FONT }}>
        <div data-testid="tv-series-bar-row" style={{ display: 'flex', justifyContent: 'flex-end', minHeight: 36 }}>{add}</div>
        {empty}
      </div>
    ) : empty;
  }
  const sheetEl = sheet && (
    <ShowSheet seriesId={sheet.id} title={sheet.title} onClose={() => setSheet(null)} onChanged={() => onChanged?.()} />
  );
  return (
      <div data-testid="tv-series-wrap" data-layout="phone" style={{ display: 'flex', flexDirection: 'column', gap: 12, fontFamily: FONT }}>
        <PhoneSeriesList shows={sorted} onOpen={onOpen || setSheet} />
        {sheetEl}
      </div>
    );
}



/** Caption type: 13/600, normal tracking, 17px lines; the count sits right under the name.
 * Steps: a name that would need a 3rd line at 13 is set 12/16 on 2 lines; still over, it is set 12/16 on
 * as many lines as it needs (v168: PM defers to Designer: no line cap, no ellipsis, never below 12px). The
 * full name is also the card's title and accessible name. The grid row stretches every tile to the row's
 * height and the caption block fills it, so all captions in a row share one height. */
export const CAPTION_TYPE = { size: 13, line: 17 };
export const CAPTION_FIT = { size: 12, line: 16 };
const over = (n: HTMLElement) => n.scrollHeight > n.clientHeight + 1;
const setType = (n: HTMLElement, t: { size: number; line: number }, lines: number) => {
  n.style.display = '-webkit-box'; n.style.overflow = 'hidden';
  n.style.fontSize = `${t.size}px`; n.style.lineHeight = `${t.line}px`;
  n.style.setProperty('-webkit-line-clamp', String(lines)); n.style.maxHeight = `${t.line * lines}px`;
};
/** No clamp at all: 12/16 on every line the name needs (nothing hidden, so nothing to ellipsize). */
const setFull = (n: HTMLElement) => {
  n.style.display = 'block'; n.style.overflow = 'visible';
  n.style.fontSize = `${CAPTION_FIT.size}px`; n.style.lineHeight = `${CAPTION_FIT.line}px`;
  n.style.removeProperty('-webkit-line-clamp'); n.style.maxHeight = 'none';
};
/** Batched (reset and read all, then write the next step to those still over); returns how many are
 * still cut (0: every name is shown in full). */
export function fitCaptions(root: HTMLElement | null): number {
  const names = [...(root?.querySelectorAll<HTMLElement>('[data-testid=tv-series-name]') || [])];
  for (const n of names) { setType(n, CAPTION_TYPE, 2); delete n.dataset.fit; delete n.dataset.lines; }
  let left = names.filter(over);
  for (const n of left) { setType(n, CAPTION_FIT, 2); n.dataset.fit = String(CAPTION_FIT.size); n.dataset.lines = '2'; }
  left = left.filter(over);
  for (const n of left) setFull(n);
  for (const n of left) n.dataset.lines = String(Math.max(3, Math.round(n.scrollHeight / CAPTION_FIT.line)));
  return names.filter(n => n.style.display !== 'block' && over(n)).length;
}
const grid: React.CSSProperties = { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(128px, 1fr))', gap: 16 };
const emptyCard: React.CSSProperties = {
  borderRadius: 16, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', height: 160,
  display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, fontWeight: 500, color: 'rgba(255,255,255,0.7)', fontFamily: FONT,
};

/** v226 (Taylor's S1): the phone row's bar is green when every aired episode is downloaded, else blue. */
export const phoneBarColor = (s: Show) => ((s.aired ?? 0) > 0 && (s.have ?? 0) >= (s.aired ?? 0) ? '#22c55e' : ACCENT);

/** v226.1 (Reviewer): the phone bar's share, clamped to 0..1; 0 of 0 is an empty bar. */
export const phoneFill = (s: Show) => { const aired = s.aired ?? 0; return aired > 0 ? Math.max(0, Math.min(1, (s.have ?? 0) / aired)) : 0; };

/** The rail's height: from its top (or the sticky 8px once scrolled) to 16px above the viewport bottom. */
export const railFit = (top: number, vh: number) => Math.max(27 * 14, Math.round(vh - Math.max(top, 8) - 16));

/** The phone row's 40x60 poster: the show's TMDB poster, else a neutral glass tile. */
function PhonePoster({ s }: { s: Show }) {
  const src = posterUrl(s.poster_path, 'w185');
  const [broken, setBroken] = useState(false);
  const box: React.CSSProperties = { flex: 'none', width: 40, height: 60, borderRadius: 6, overflow: 'hidden',
    background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.1)', boxSizing: 'border-box' };
  return src && !broken ? (
    <img data-testid="tv-phone-poster" src={src} alt="" loading="lazy" onError={() => setBroken(true)}
      style={{ ...box, display: 'block', objectFit: 'cover' }} />
  ) : <span data-testid="tv-phone-poster-empty" aria-hidden="true" style={{ ...box, display: 'block' }} />;
}

/** v226 (Taylor's S1) phone list: glass card rows with a 40x60 poster, the title, "Year · N of M" and a thin
 * progress bar; an A–Z scrub rail. No filter chips, no Add series, no per-row monitored button, no state edge. */
export function PhoneSeriesList({ shows, onOpen }: { shows: Show[]; onOpen: (s: Show) => void }) {
  const [cur, setCur] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const railRef = useRef<HTMLDivElement | null>(null);
  // v226.1 (Designer): the rail keeps reaching the bottom once it sticks (no gap under Z after scrolling)
  useLayoutEffect(() => {
    const fit = () => {
      const r = railRef.current, l = listRef.current;
      if (r && l) r.style.height = `${railFit(l.getBoundingClientRect().top, window.innerHeight)}px`;
    };
    // v228 (Tester on 1fcc3c3): also once the rows have rendered and the sheet has finished opening (its
    // slide-in put the list off screen at mount, squeezing the rail to its minimum until the first scroll)
    fit();
    const frame = requestAnimationFrame(fit);
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(fit) : null;
    if (ro && listRef.current) ro.observe(listRef.current);
    document.addEventListener('scroll', fit, { capture: true, passive: true });
    document.addEventListener('animationend', fit, true);
    document.addEventListener('transitionend', fit, true);
    window.addEventListener('resize', fit);
    return () => {
      cancelAnimationFrame(frame); ro?.disconnect();
      document.removeEventListener('scroll', fit, { capture: true });
      document.removeEventListener('animationend', fit, true);
      document.removeEventListener('transitionend', fit, true);
      window.removeEventListener('resize', fit);
    };
  }, [shows.length]);
  const shown = shows;
  const firstOf = new Map<string, number>();
  shown.forEach(s => { const l = letterOf(s.title); if (!firstOf.has(l)) firstOf.set(l, s.id); });
  const jump = (l: string) => {
    setCur(l);
    const i = LETTERS.indexOf(l);
    const hit = LETTERS.slice(i).find(x => firstOf.has(x)) ?? [...LETTERS.slice(0, i)].reverse().find(x => firstOf.has(x));
    if (!hit) return;
    listRef.current?.querySelector(`[data-show-id="${firstOf.get(hit)}"]`)?.scrollIntoView?.({ block: 'start' });
  };
  const scrub = (y: number) => {
    const r = railRef.current?.getBoundingClientRect();
    if (!r || !r.height) return;
    const i = Math.min(LETTERS.length - 1, Math.max(0, Math.floor(((y - r.top) / r.height) * LETTERS.length)));
    jump(LETTERS[i]!);
  };
  return (
    <div data-testid="tv-series-phone-wrap" style={{ display: 'flex', flexDirection: 'column' }}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 6, marginRight: -6 }}>
        <div ref={listRef} data-testid="tv-series-phone" style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 6 }}>
          {shown.map(s => {
            const aired = s.aired ?? 0;
            const have = Math.min(s.have ?? 0, aired);
            const meta = [s.year ? String(s.year) : '', `${have} of ${aired}`].filter(Boolean).join(' · ');
            const fill = phoneFill(s);
            return (
              <div key={s.id} data-testid="tv-phone-row" data-show-id={s.id} data-letter={letterOf(s.title)} role="button" tabIndex={0}
                className="lp-focus" aria-label={s.title} onClick={() => onOpen(s)}
                onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen(s); } }}
                style={{ display: 'flex', alignItems: 'center', gap: 12, minHeight: 76, padding: '8px 10px', boxSizing: 'border-box', borderRadius: 12,
                  background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', cursor: 'pointer', scrollMarginTop: 8 }}>
                <PhonePoster s={s} />
                <span style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
                  <span data-testid="tv-phone-title" style={{ fontSize: 15, fontWeight: 600, color: W95, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.title}</span>
                  <span data-testid="tv-phone-meta" style={{ fontSize: 12, color: 'rgba(255,255,255,0.65)', marginTop: 3 }}>{meta}</span>
                  <span data-testid="tv-phone-bar" role="progressbar" aria-label={`${s.title}: ${have} of ${aired}`} aria-valuemin={0} aria-valuemax={aired} aria-valuenow={have}
                    style={{ display: 'block', height: 3, borderRadius: 2, background: 'rgba(255,255,255,0.12)', marginTop: 7 }}>
                    <span style={{ display: 'block', height: 3, borderRadius: 2, width: `${Math.round(fill * 1000) / 10}%`, background: phoneBarColor(s) }} />
                  </span>
                </span>
              </div>
            );
          })}
        </div>
        {shown.length > 0 && (
          <div ref={railRef} data-testid="tv-phone-rail" role="navigation" aria-label="Jump to letter"
            onTouchStart={e => scrub(e.touches[0]!.clientY)} onTouchMove={e => { e.preventDefault(); scrub(e.touches[0]!.clientY); }}
            // sticky in the sheet's scroller: the whole # – Z column fits the visible list and stays while it scrolls
            style={{ position: 'sticky', top: 8, flex: 'none', width: 28, height: 'calc(100dvh - 260px)', display: 'flex', flexDirection: 'column',
              justifyContent: 'space-between', alignItems: 'center', touchAction: 'none', userSelect: 'none' }}>
            {LETTERS.map(l => (
              <button key={l} type="button" data-testid="tv-phone-rail-letter" data-letter={l} aria-label={l} onClick={() => jump(l)}
                style={{ flex: 1, minHeight: 0, width: 28, padding: 0, border: 'none', background: 'none', fontFamily: FONT, fontSize: 12, fontWeight: 600, lineHeight: 1,
                  color: cur === l ? ACCENT : 'rgba(255,255,255,0.7)', cursor: 'pointer' }}>{l}</button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
