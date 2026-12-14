/** Settings > TV > Calendar (v1, desktop web): the week's episodes by TMDB air
 * date as an agenda (day headers, 72px rows), capped at 720px and centered.
 * A card opens the show's detail at that episode. The week toolbar: ‹ › (and Today) on the left, the range centered. */
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { ContentReveal } from '@/components/motion/ContentReveal';
import { MOTION } from '@/theme/motion';
import { FONT } from '@/components/start/StartUI';
import { ChevronIcon, ChevronLeftIcon } from '@/components/nav/AppNav';
import { backdropUrl, posterUrl, tvdbImg } from '@/utils/image';
import { getUrlBase } from '@/urlHelpers';
import {
  addDays, code, sortDay, episodeState, loadCalendar, weekStart,
  type CalEpisode, type CalendarData, type Day,
} from './tvCalendarApi';
import { W70 } from '@/theme/tokens';
export const shown = (e: CalEpisode) => e.monitored !== false;

export const OpenShowContext = createContext<((seriesId: number, episodeId?: number | null) => void) | null>(null);
/** Phone calendar: the show's series page. A modified click follows this href. */
export const CAL_SCROLL_KEY = 'luma.tvCalendar.scroll';
export function seriesPath(seriesId: number): string {
  const base = getUrlBase().replace(/\/+$/, '');
  return `${base}/settings/tv?view=series&show=${seriesId}`;
}
export function saveCalendarScroll(y: number) {
  try { sessionStorage.setItem(CAL_SCROLL_KEY, String(Math.max(0, Math.round(y)))); } catch { /* private mode */ }
}
export function readCalendarScroll(): number | null {
  try {
    const raw = sessionStorage.getItem(CAL_SCROLL_KEY);
    if (raw == null) return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 ? n : null;
  } catch { return null; }
}
export function clearCalendarScroll() {
  try { sessionStorage.removeItem(CAL_SCROLL_KEY); } catch { /* private mode */ }
}
export function pageScroll(): number {
  return window.scrollY || document.documentElement.scrollTop || document.body.scrollTop || 0;
}
/** Primary click without a modifier. Anything else is the browser's own (new tab, new window). */
export function plainClick(e: { button: number; metaKey: boolean; ctrlKey: boolean; shiftKey: boolean; altKey: boolean }): boolean {
  return e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;
}
export const REFRESH_RELOAD_MS = 6000;
export const POLL_MS = 60_000;

/** The last answer per week (this session): a sheet reopened on a week it has seen renders it on frame 0. */
const calCache = new Map<string, CalendarData>();
export function _clearCalendarCache() { calCache.clear(); }

export function TvCalendar({ today, week, onWeek, reload = 0, reveal, pickedDay, onDay }: {
  today: Day; week: Day; onWeek: (start: Day) => void; reload?: number;
  /** In a sheet: the first load settles in one ContentReveal (no per-row rise or stagger). */
  reveal?: { id: string; landMs: number };
  /** Phone settings calendar: the selected day lives in the URL so Back can return to it. */
  pickedDay?: Day;
  onDay?: (day: Day, nextWeek?: Day) => void;
}) {
  const key = `${week}/${reload}`;
  const [data, setData] = useState<{ key: string; cal: CalendarData } | null>(() => {
    const c = calCache.get(week); return c ? { key, cal: c } : null;
  });
  const [failed, setFailed] = useState('');
  useEffect(() => {
    let live = true;
    let timer = 0;
    setFailed('');
    void loadCalendar(week, 7).then(r => {
      if (!live) return;
      if (r.ok) { calCache.set(week, r.data); setData(prev => keepIfSame(prev, key, r.data)); } else setFailed(key);
      // air times are being fetched for this week: ask once more, quietly
      if (r.ok && r.data.refreshing) {
        timer = window.setTimeout(() => {
          void loadCalendar(week, 7).then(r2 => { if (live && r2.ok) setData(prev => keepIfSame(prev, key, r2.data)); });
        }, REFRESH_RELOAD_MS);
      }
    });
    return () => { live = false; window.clearTimeout(timer); };
  }, [week, key]);
  // a file that lands shows as downloaded without a reload: ask again quietly on window focus and every
  // POLL_MS while the page is visible (the server links new files within about a minute)
  useEffect(() => {
    let live = true;
    let busy = false;
    const quiet = () => {
      if (busy || document.visibilityState !== 'visible') return;
      busy = true;
      void loadCalendar(week, 7).then(r => { busy = false; if (live && r.ok) setData(prev => keepIfSame(prev, key, r.data)); });
    };
    const onVis = () => { if (document.visibilityState === 'visible') quiet(); };
    const id = window.setInterval(quiet, POLL_MS);
    window.addEventListener('focus', quiet);
    document.addEventListener('visibilitychange', onVis);
    return () => {
      live = false; window.clearInterval(id);
      window.removeEventListener('focus', quiet); document.removeEventListener('visibilitychange', onVis);
    };
  }, [week, key]);
  const [dayPick, setDayPick] = useState<Day>(today);
  const inWeek = (d: Day) => d >= week && d < addDays(week, 7);
  const chosen = onDay ? (pickedDay && inWeek(pickedDay) ? pickedDay : null) : dayPick;
  const day = chosen && inWeek(chosen) ? chosen : inWeek(today) ? today : week;
  const step = (delta: number) => {
    const n = addDays(day, delta);
    const nextWeek = inWeek(n) ? undefined : weekStart(n);
    if (onDay) onDay(n, nextWeek);
    else { setDayPick(n); if (nextWeek) onWeek(nextWeek); }
  };
  const loading = data?.key !== key && failed !== key;
  const end = addDays(week, 7);
  const eps = data?.key === key ? data.cal.episodes.filter(e => e.air_date >= week && e.air_date < end && shown(e)) : [];
  // v322 (SPEC-fade-in): the phone list rises in on the view's first load only; paging and refetches crossfade
  const played = useRef(false);
  const motion: GlassMotion = reveal ? 'none' : played.current ? 'fade' : 'rise';
  useEffect(() => { if (!loading && failed !== key) played.current = true; });
  const settled = useRef(false);
  if (!loading) settled.current = true;

  return (
    <div data-testid="tv-calendar" style={{ fontFamily: FONT, width: '100%', containerType: 'inline-size', containerName: 'tvcal' }}>
      {/* v322 (TOKENS-C motion): phone keeps the day nav while loading; no placeholder cards (v301 skeletons retired) */}
      <DayHeader day={day} today={today} onStep={step} />
      <MaybeReveal reveal={reveal} ready={settled.current}>
      <div style={{ marginTop: 18 }}>
        {failed === key ? (
          <div role="alert" style={emptyCard}>{"Couldn't load calendar"}</div>
        ) : loading ? (
          // v325 (Taylor): no skeletons on phone or desktop. An empty, invisible reserve keeps the page's height
          // until the week arrives; the content then fades and rises in (MOTION.md §4 tokens), first load only.
          <div data-testid="tv-cal-loading-phone" aria-busy="true" style={{ minHeight: GLASS_CARD_MIN_H }} />
        ) : (
          <PhoneDay key={`${day}/${key}`} eps={eps} day={day} today={today} motion={motion} />
        )}
      </div>
      </MaybeReveal>
    </div>
  );
}

function MaybeReveal({ reveal, ready, children }: { reveal?: { id: string; landMs: number }; ready: boolean; children: React.ReactNode }) {
  if (!reveal) return <>{children}</>;
  return <ContentReveal id={reveal.id} landMs={reveal.landMs} ready={ready} testId="tv-cal-reveal">{children}</ContentReveal>;
}

/** A quiet re-ask changes nothing on screen unless an episode changed (no idle re-render). */
export function keepIfSame<T extends { key: string; cal: CalendarData }>(prev: T | null, key: string, cal: CalendarData): T | { key: string; cal: CalendarData } {
  if (prev && prev.key === key && JSON.stringify(prev.cal.episodes) === JSON.stringify(cal.episodes)) return prev;
  return { key, cal };
}

const epLine = (e: CalEpisode) => (e.title ? `${code(e.season, e.episode)} \u00b7 ${e.title}` : code(e.season, e.episode));
export const tvCalendarCss = `
@keyframes tvcRise{from{opacity:0;transform:translateY(var(--m-rise,6px))}to{opacity:1;transform:none}}
@keyframes tvcFade{from{opacity:0}to{opacity:1}}
.tvc-rise{animation:tvcRise var(--m-dur-standard) var(--m-ease-standard) both}
.tvc-fade{animation:tvcFade var(--m-dur-fast) var(--m-ease-standard) both}
@media (prefers-reduced-motion: reduce){.tvc-rise,.tvc-fade{animation:none!important}}
:root{--tv-state-downloaded:#22c55e;--tv-state-missing:#ef4444;--tv-state-unaired:#3b82f6}
.tvc-row:hover{background:rgba(255,255,255,.04)!important}
.tvc-glass:hover{background:rgba(255,255,255,.10)!important}
.tvc-card .tvc-bm{opacity:0;transition:opacity var(--m-dur-fast) var(--m-ease-standard)}
.tvc-card:hover .tvc-bm,.tvc-card:focus-within .tvc-bm,.tvc-bm:focus-visible{opacity:1}
.tvc-bm:hover{background:rgba(59,130,246,.35)!important}
@media (hover:none){.tvc-card .tvc-bm{opacity:1}}
@container tvcal (max-width: 999px){.tvc-card .tvc-bm{display:none!important}}
@container tvcal (min-width: 1000px){.tvc-card [data-testid=tv-card-show]{padding-left:28px;padding-right:28px}}
`;
const one: React.CSSProperties = { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' };
export const glassCard: React.CSSProperties = {
  borderRadius: 16, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', overflow: 'hidden',
};
const emptyCard: React.CSSProperties = {
  ...glassCard, height: 160, display: 'flex', alignItems: 'center', justifyContent: 'center',
  fontSize: 15, fontWeight: 500, color: W70, fontFamily: FONT,
};

/** v197 phone calendar header A (Taylor's pick): one day at a time, ‹ and ›, "Today" or the weekday bold and centered, the date under it.
 * v322 (TOKENS-C day nav): 44px #1e2025 circles with a 20px #c4c6d0 glyph, no border; 22px/700 white day, 13px/500 #adc7ff date. */
export function DayHeader({ day, today, onStep }: { day: Day; today: Day; onStep: (delta: number) => void }) {
  const dt = new Date(`${day}T12:00:00`);
  const big = day === today ? 'Today' : dt.toLocaleDateString('en-US', { weekday: 'long' });
  const small = dt.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
  const nav: React.CSSProperties = { width: 44, height: 44, flex: 'none', borderRadius: 22, display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer',
    background: '#1e2025', border: 'none', color: '#c4c6d0', padding: 0 };
  return (
    <div data-testid="tv-day-header" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
      <button type="button" className="lp-focus" data-testid="tv-day-prev" aria-label="Previous day" onClick={() => onStep(-1)} style={nav}><ChevronLeftIcon size={20} /></button>
      <div aria-live="polite" style={{ flex: 1, minWidth: 0, textAlign: 'center' }}>
        <div data-testid="tv-day-title" style={{ fontSize: 22, fontWeight: 700, color: '#fff', letterSpacing: '-0.2px', lineHeight: '28px' }}>{big}</div>
        <div data-testid="tv-day-date" style={{ fontSize: 13, fontWeight: 500, color: GLASS.accent, letterSpacing: '0.3px', lineHeight: '18px' }}>{small}</div>
      </div>
      <button type="button" className="lp-focus" data-testid="tv-day-next" aria-label="Next day" onClick={() => onStep(1)} style={nav}><ChevronIcon size={20} /></button>
    </div>
  );
}

/** v322 (Taylor's pick, option C minimal glass; TOKENS-C): the phone day list, one card per show and air time
 * listing every episode (no count, no expander). No title text; the date is in the day nav. */
export type GlassMotion = 'rise' | 'fade' | 'none';
export function PhoneDay({ eps, day, today, motion = 'fade' }: { eps: CalEpisode[]; day: Day; today: Day; motion?: GlassMotion }) {
  const list = sortDay(eps.filter(e => e.air_date === day));
  if (!list.length) return <><style>{glassCss}</style><div data-testid="tv-cal-empty" className={motion === 'none' ? undefined : 'tvg-fade'} style={{ ...emptyCard, minHeight: 240, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>No episodes</div></>;
  return (
    <div data-testid="tv-cal-phone" data-motion={motion} className={motion === 'fade' ? 'tvg-fade' : undefined}>
      <style>{glassCss}</style>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        {glassGroups(list).map((g, i) => <GlassCard key={g.key} eps={g.eps} today={today} index={i} rise={motion === 'rise'} />)}
      </div>
    </div>
  );
}

/** TOKENS-C (design/tv-calendar-premium/TOKENS-C.md). */
export const GLASS = {
  page: '#111318', fill: 'linear-gradient(180deg, #26282d 0%, #1d1f24 100%)', border: 'rgba(255,255,255,0.07)', radius: 24,
  glowOpacity: 0.18, glowBlur: 24, accent: '#adc7ff', ep: '#c4c6d0',
} as const;
/** One card's reserved height while loading (16 + 16 time + 8 + 28 show + 10 + 24 episode + 16, and the hairline). */
export const GLASS_CARD_MIN_H = 120;
export type GlassState = 'failed' | 'missing' | 'downloading' | 'upcoming' | 'downloaded' | 'unmonitored';
export const GLASS_DOT: Record<GlassState, string> = {
  downloaded: '#9ad5a0', missing: '#ffb870', upcoming: '#adc7ff', downloading: '#adc7ff', unmonitored: '#8e9099', failed: '#ffb4ab',
};
/** The dot's screen-reader label (no visible text). */
export const GLASS_WORD: Record<GlassState, string> = {
  downloaded: 'In Library', missing: 'Missing', upcoming: 'Upcoming', downloading: 'Downloading', unmonitored: 'Unmonitored', failed: 'Failed',
};
/** Worst first: TOKENS-C missing > downloading > upcoming > downloaded; failed ranks above missing, unmonitored last. */
export const GLASS_RANK: GlassState[] = ['failed', 'missing', 'downloading', 'upcoming', 'downloaded', 'unmonitored'];

export function glassState(e: CalEpisode, today: Day): GlassState {
  if (e.downloaded) return 'downloaded';
  if (e.monitored === false) return 'unmonitored';
  if (e.grab === 'failed') return 'failed';
  if (e.grab === 'downloading') return 'downloading';
  return episodeState(e, today) === 'missing' ? 'missing' : 'upcoming';
}
/** A group's state: the worst of its episodes. */
export function groupState(eps: CalEpisode[], today: Day): GlassState {
  const st = new Set(eps.map(e => glassState(e, today)));
  return GLASS_RANK.find(s => st.has(s)) ?? 'upcoming';
}

/** The airstamp to the minute (UTC), so '…:00Z' and '…:00.000Z' group together; untimed: the air date. */
const airMinute = (e: CalEpisode) => {
  const t = e.airstamp ? new Date(e.airstamp) : null;
  return t && !Number.isNaN(t.getTime()) ? t.toISOString().slice(0, 16) : `d${e.air_date}`;
};
/** Same series id and same air minute: one card. Cards keep the day order (air time, then title); episodes by season, episode. */
export function glassGroups(list: CalEpisode[]): { key: string; eps: CalEpisode[] }[] {
  const out: { key: string; eps: CalEpisode[] }[] = [];
  const at = new Map<string, CalEpisode[]>();
  for (const e of list) {
    const key = `${e.series_id || e.show}@${airMinute(e)}`;
    const g = at.get(key);
    if (g) g.push(e); else { const eps = [e]; at.set(key, eps); out.push({ key, eps }); }
  }
  for (const g of out) g.eps.sort((a, b) => a.season - b.season || a.episode - b.episode);
  return out;
}

/** The card's art: the TheTVDB banner, else the series poster, else the backdrop; null is a plain card. */
export function glassArt(e: Pick<CalEpisode, 'banner_url' | 'backdrop_path' | 'poster_path'>): string | null {
  return tvdbImg(e.banner_url) || (e.poster_path ? posterUrl(e.poster_path, 'w342') : null)
    || (e.backdrop_path ? backdropUrl(e.backdrop_path, 'w780') : null);
}

const glassCss = `
@keyframes tvgRise{from{opacity:0;transform:translateY(var(--m-rise,6px))}to{opacity:1;transform:none}}
@keyframes tvgFade{from{opacity:0}to{opacity:1}}
@keyframes tvgPulse{0%,100%{opacity:1}50%{opacity:.5}}
.tvg-rise{animation:tvgRise var(--m-dur-standard) var(--m-ease-standard) both}
.tvg-fade{animation:tvgFade var(--m-dur-fast) var(--m-ease-standard) both}
.tvg-pulse{animation:tvgPulse 1.6s ease-in-out infinite}
@media (prefers-reduced-motion: reduce){.tvg-rise,.tvg-fade,.tvg-pulse{animation:none!important}.tvg-art{transition:none!important}}
`;

/** The blurred art: opacity 0 → .18 once on load; an image already cached shows at once; a failed load stays a plain card. */
function GlassGlow({ src }: { src: string }) {
  const ref = useRef<HTMLImageElement>(null);
  const [on, setOn] = useState(false);
  const [now, setNow] = useState(false);
  useEffect(() => { if (ref.current?.complete && ref.current.naturalWidth) { setNow(true); setOn(true); } }, []);
  return (
    <img ref={ref} data-testid="tv-glass-art" className="tvg-art" src={src} alt="" aria-hidden="true" onLoad={() => setOn(true)} onError={() => setOn(false)}
      style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', objectPosition: 'center', filter: `blur(${GLASS.glowBlur}px)`,
        opacity: on ? GLASS.glowOpacity : 0, pointerEvents: 'none',
        transition: now ? 'none' : `opacity ${MOTION.dur.rowImage}ms ${MOTION.ease.contentFade}` }} />
  );
}

/** r2-A (TOKENS-r2-a): one episode row in the two-column block; a subgrid row so every code and every title
 * starts at the same x. The code never truncates; only the title is cut off.
 * The row is not its own control: the card link opens the series. */
function GlassRow({ e }: { e: CalEpisode }) {
  return (
    <div data-testid="tv-glass-ep" title={epLine(e)}
      style={{ display: 'grid', gridColumn: '1 / -1', gridTemplateColumns: 'subgrid',
        columnGap: 6, lineHeight: '24px', fontSize: 13, minWidth: 0 }}>
      <span data-testid="tv-glass-code" style={{ color: GLASS.accent, fontWeight: 600, whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>{code(e.season, e.episode)}</span>
      <span data-testid="tv-glass-ep-title" style={{ ...one, color: GLASS.ep, fontWeight: 400, minWidth: 0 }}>
        {e.title ? <><span style={{ color: '#8e9099' }}>{'\u00b7 '}</span>{e.title}</> : null}
      </span>
    </div>
  );
}

function GlassCard({ eps, today, index, rise }: { eps: CalEpisode[]; today: Day; index: number; rise: boolean }) {
  const e = eps[0]!;
  const merged = eps.length > 1;
  const st = groupState(eps, today);
  const openShow = useContext(OpenShowContext);
  const seriesId = e.series_id || 0;
  const href = seriesId ? seriesPath(seriesId) : undefined;
  const t = etParts(e.airstamp);
  const art = glassArt(e);
  const label = `${GLASS_WORD[st]}: ${e.show} ${eps.map(x => code(x.season, x.episode)).join(', ')}`;
  const delay = `min(calc(${index} * var(--m-stagger,30ms)), var(--m-stagger-max,240ms))`;
  const onClick = (ev: React.MouseEvent<HTMLAnchorElement>) => {
    if (!href || !plainClick(ev) || !openShow) return;
    ev.preventDefault();
    openShow(seriesId);
  };
  const card = {
    'data-testid': 'tv-agenda-row' as const,
    'data-glass': 'c' as const,
    'data-state': st,
    'data-art': art ? 'true' : 'false',
    'data-merged': merged ? 'true' : 'false',
    'aria-label': label,
    className: [rise ? 'tvg-rise' : '', href ? 'lp-focus' : ''].filter(Boolean).join(' ') || undefined,
    style: {
      cursor: href ? 'pointer' : undefined, position: 'relative' as const, overflow: 'hidden' as const, isolation: 'isolate' as const,
      borderRadius: GLASS.radius, backgroundImage: GLASS.fill, border: `1px solid ${GLASS.border}`,
      padding: '16px 18px', boxSizing: 'border-box' as const, textAlign: 'center' as const, animationDelay: rise ? delay : undefined,
      display: 'block' as const, width: '100%', maxWidth: '100%', minWidth: 0, minHeight: 44,
      textDecoration: 'none', color: 'inherit', WebkitTapHighlightColor: 'transparent', touchAction: 'manipulation' as const,
    },
  };
  const inner = (
    <>
      {art && <GlassGlow key={art} src={art} />}
      <span data-testid="tv-glass-dot" role="img" aria-label={GLASS_WORD[st]} className={st === 'downloading' ? 'tvg-pulse' : undefined}
        style={{ position: 'absolute', top: 16, right: 16, width: 9, height: 9, borderRadius: '50%',
          background: GLASS_DOT[st], boxShadow: '0 0 0 4px rgba(255,255,255,0.04)', zIndex: 1 }} />
      <div style={{ position: 'relative', minWidth: 0, maxWidth: '100%' }}>
        {t && (
          <div data-testid="tv-glass-time" style={{ fontSize: 12, fontWeight: 600, color: GLASS.accent, letterSpacing: '0.3px', lineHeight: '16px', marginBottom: 8 }}>
            {`${t[0]} ${t[1]}`}
          </div>
        )}
        <div data-testid="tv-card-show" title={e.show} style={{ ...one, fontSize: 22, fontWeight: 700, lineHeight: '28px', letterSpacing: '-0.2px', color: '#fff', padding: '0 22px' }}>{e.show}</div>
        <div data-testid="tv-glass-list" style={{ display: 'grid', gridTemplateColumns: 'auto minmax(0, auto)', columnGap: 6, width: 'fit-content', maxWidth: '100%',
          margin: '10px auto 0', textAlign: 'left' }}>
          {eps.map(x => <GlassRow key={x.episode_id} e={x} />)}
        </div>
      </div>
    </>
  );
  if (!href) return <div {...card}>{inner}</div>;
  return <a {...card} href={href} onClick={onClick}>{inner}</a>;
}

/** '8:00 PM' in ET (America/New_York) from an episode's UTC airstamp; '' when untimed. */
export function etTime(airstamp: string | null | undefined): string {
  if (!airstamp) return '';
  const d = new Date(airstamp);
  return isNaN(d.getTime()) ? '' : d.toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' });
}

/** U3: the ET air time split for the time column, ['9:00', 'PM']; null when untimed (the column stays, blank). */
export function etParts(airstamp: string | null | undefined): [string, string] | null {
  const t = etTime(airstamp).replace(/\u202f/g, ' ');
  const m = /^(\d{1,2}:\d{2})\s*([AP]M)$/.exec(t);
  return m ? [m[1]!, m[2]!] : null;
}
