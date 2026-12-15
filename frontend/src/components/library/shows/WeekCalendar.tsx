/** TV calendar on a computer (TV shows > Calendar): one week, Sunday first, seven columns of text cards with a
 * state edge (green in the library, red missing, blue not aired yet). A card opens the show's page; its bookmark
 * stops monitoring that episode. Unmonitored episodes are not listed. No pictures. Same data as the phone calendar. */
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { FONT } from '@/components/start/StartUI';
import { ChevronIcon, ChevronLeftIcon } from '@/components/nav/AppNav';
import { SURFACE_FADE } from '@/theme/motion';
import { W50, W70 } from '@/theme/tokens';
import { shown, useCalendarWeek } from '../TvCalendar';
import {
  STATE_HEX, STATE_WORD, addDays, airTime, code, episodeState, setEpisodeMonitored, sortDay, weekLabel, weekStart,
  type CalEpisode, type Day, type EpisodeState,
} from '../tvCalendarApi';

const W95 = 'rgba(255,255,255,0.95)';
const HideContext = createContext<((id: number, hidden: boolean) => void) | null>(null);
const OpenContext = createContext<((seriesId: number) => void) | null>(null);

export function WeekCalendar({ today, week, reload = 0, onWeek, onOpen, actions }: {
  today: Day; week: Day; reload?: number; onWeek: (start: Day) => void; onOpen: (seriesId: number) => void;
  /** The List | Calendar switch, at the right end of the toolbar. */
  actions?: ReactNode;
}) {
  const { key, data, failed } = useCalendarWeek(week, reload);
  const loading = data?.key !== key && failed !== key;
  const end = addDays(week, 7);
  const eps = data?.key === key ? data.cal.episodes.filter(e => e.air_date >= week && e.air_date < end && shown(e)) : [];
  return (
    <div data-testid="tv-calendar-desk" style={{ fontFamily: FONT, display: 'flex', flexDirection: 'column', gap: 16 }}>
      <style>{weekCalendarCss}</style>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <button type="button" aria-label="Previous week" data-testid="tv-cal-prev" className="lp-focus wc-btn" onClick={() => onWeek(addDays(week, -7))} style={iconBtn}>
          <ChevronLeftIcon size={18} />
        </button>
        <button type="button" aria-label="Next week" data-testid="tv-cal-next" className="lp-focus wc-btn" onClick={() => onWeek(addDays(week, 7))} style={iconBtn}>
          <ChevronIcon size={18} />
        </button>
        <span data-testid="tv-cal-label" aria-live="polite" style={{ fontSize: 16, fontWeight: 600, color: W95, margin: '0 8px', fontVariantNumeric: 'tabular-nums' }}>
          {weekLabel(week)}
        </span>
        {week !== weekStart(today) && (
          <button type="button" data-testid="tv-cal-today" className="lp-focus wc-btn" onClick={() => onWeek(weekStart(today))} style={pill}>Today</button>
        )}
        <span style={{ flex: 1 }} />
        {!loading && failed !== key && <Counts eps={eps} today={today} />}
        {actions}
      </div>
      {failed === key ? (
        <div role="alert" style={emptyCard}>{"Couldn't load calendar"}</div>
      ) : loading ? (
        <div data-testid="tv-cal-loading" aria-busy="true" style={{ minHeight: 280 }} />
      ) : !eps.length ? (
        <div data-testid="tv-cal-empty" style={emptyCard}>No episodes this week</div>
      ) : (
        <OpenContext.Provider value={onOpen}>
          <WeekGrid eps={eps} week={week} today={today} />
        </OpenContext.Provider>
      )}
    </div>
  );
}

export function weekCounts(eps: CalEpisode[], today: Day): Record<EpisodeState, number> {
  const out: Record<EpisodeState, number> = { downloaded: 0, missing: 0, unaired: 0 };
  for (const e of eps) out[episodeState(e, today)] += 1;
  return out;
}

function Counts({ eps, today }: { eps: CalEpisode[]; today: Day }) {
  const counts = weekCounts(eps, today);
  return (
    <div data-testid="tv-cal-counts" style={{ display: 'flex', alignItems: 'center', gap: 16, fontSize: 13, color: W70 }}>
      {(['downloaded', 'missing', 'unaired'] as const).map(s => (
        <span key={s} data-testid="tv-cal-count" data-state={s} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <i aria-hidden="true" style={{ width: 8, height: 8, borderRadius: '50%', background: STATE_HEX[s], display: 'inline-block' }} />
          {STATE_WORD[s]} <b style={{ color: W95, fontWeight: 600 }}>{counts[s]}</b>
        </span>
      ))}
    </div>
  );
}

const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const dayHeader = (d: Day) => {
  const [y = 1970, m = 1, dd = 1] = d.split('-').map(Number);
  return `${DOW[new Date(y, m - 1, dd).getDay()]} ${dd}`;
};

function WeekGrid({ eps: all, week, today }: { eps: CalEpisode[]; week: Day; today: Day }) {
  const days = Array.from({ length: 7 }, (_, i) => addDays(week, i));
  const [gone, setGone] = useState<Set<number>>(new Set());
  // a new answer from the server is the truth again for what it lists as unmonitored
  useEffect(() => { setGone(g => (g.size ? new Set([...g].filter(id => all.some(e => e.episode_id === id))) : g)); }, [all]);
  const hide = (id: number, hidden: boolean) => setGone(g => { const n = new Set(g); if (hidden) n.add(id); else n.delete(id); return n; });
  const eps = all.filter(e => !gone.has(e.episode_id));
  return (
    <HideContext.Provider value={hide}>
      <div data-testid="tv-cal-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(7, minmax(0, 1fr))', alignItems: 'start', gap: 8 }}>
        {days.map(d => {
          const isToday = d === today;
          return (
            <section key={d} data-testid="tv-grid-day" data-day={d} data-today={isToday ? 'true' : undefined}
              style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0, padding: 6, borderRadius: 10,
                ...(isToday ? { boxShadow: 'inset 0 0 0 1px rgba(59,130,246,.35)', background: 'rgba(59,130,246,.05)' } : null) }}>
              <h3 style={{ margin: 0, height: 28, display: 'flex', alignItems: 'center', justifyContent: 'center', borderRadius: 8,
                fontSize: 12, fontWeight: 600, background: isToday ? 'rgba(59,130,246,.22)' : 'rgba(255,255,255,0.04)', color: isToday ? '#60a5fa' : W50 }}>
                {isToday ? `${dayHeader(d)} · Today` : dayHeader(d)}
              </h3>
              {sortDay(eps.filter(e => e.air_date === d)).map(e => <Card key={e.episode_id} e={e} today={today} />)}
            </section>
          );
        })}
      </div>
    </HideContext.Provider>
  );
}

function Card({ e, today }: { e: CalEpisode; today: Day }) {
  const st = episodeState(e, today);
  const open = useContext(OpenContext);
  const hide = useContext(HideContext);
  const [mon, setMon] = useState(e.monitored !== false);
  useEffect(() => { setMon(e.monitored !== false); }, [e.monitored, e.episode_id]);
  const flip = (on: boolean) => {
    setMon(on);
    if (!on) hide?.(e.episode_id, true);
    void setEpisodeMonitored(e.episode_id, on).then(r => { if (!r.ok) { setMon(!on); if (!on) hide?.(e.episode_id, false); } });
  };
  const go = open && e.series_id ? () => open(e.series_id) : undefined;
  const air = airTime(e.airstamp);
  const line = e.title ? `${code(e.season, e.episode)} · ${e.title}` : code(e.season, e.episode);
  return (
    <div data-testid="tv-agenda-row" data-state={st} aria-label={`${STATE_WORD[st]}: ${e.show} ${code(e.season, e.episode)}`}
      role={go ? 'button' : undefined} tabIndex={go ? 0 : undefined} onClick={go}
      onKeyDown={go ? k => { if (k.key === 'Enter' || k.key === ' ') { k.preventDefault(); go(); } } : undefined}
      className="wc-card lp-focus"
      style={{ cursor: go ? 'pointer' : undefined, position: 'relative', borderRadius: 10, background: 'rgba(255,255,255,0.06)',
        border: '1px solid rgba(255,255,255,0.08)', overflow: 'hidden', padding: '8px 8px 8px 11px' }}>
      <span aria-hidden="true" data-testid="tv-stripe" style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: 3, background: STATE_HEX[st] }} />
      <button type="button" data-testid="tv-card-bookmark" className="wc-bm lp-focus" aria-pressed={mon}
        aria-label={`Monitored: ${e.show} ${code(e.season, e.episode)}`}
        onClick={k => { k.stopPropagation(); flip(!mon); }} onKeyDown={k => k.stopPropagation()}
        style={{ position: 'absolute', top: 4, right: 4, width: 24, height: 24, padding: 0, borderRadius: 6, display: 'inline-flex',
          alignItems: 'center', justifyContent: 'center', background: 'rgba(21,16,42,.72)', border: '1px solid rgba(255,255,255,0.12)', color: W95, cursor: 'pointer' }}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill={mon ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
          <path d="M6 3h12v18l-6-4.5L6 21z" />
        </svg>
      </button>
      <div style={{ opacity: mon ? 1 : 0.5, transition: SURFACE_FADE, display: 'flex', flexDirection: 'column', gap: 1, textAlign: 'center' }}>
        {air && <span data-testid="tv-air" style={{ fontSize: 12, lineHeight: '16px', color: W50, marginBottom: 4 }}>{air}</span>}
        <span data-testid="tv-card-show" title={e.show} style={{ ...two, padding: '0 22px', fontSize: 13, lineHeight: '17px', fontWeight: 600, color: W95 }}>{e.show}</span>
        <span data-testid="tv-card-title" title={line} style={{ ...one, fontSize: 12, color: W70 }}>{line}</span>
      </div>
    </div>
  );
}

const weekCalendarCss = `
.wc-btn:hover,.wc-card:hover{background:rgba(255,255,255,.10)!important}
.wc-card .wc-bm{opacity:0;transition:opacity var(--m-dur-fast) var(--m-ease-standard)}
.wc-card:hover .wc-bm,.wc-card:focus-within .wc-bm,.wc-bm:focus-visible{opacity:1}
.wc-bm:hover{background:rgba(59,130,246,.35)!important}
`;
const one: React.CSSProperties = { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' };
/** Show names wrap to two lines (the bookmark keeps the corners clear), then end in an ellipsis. */
const two: React.CSSProperties = { display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: 2, overflow: 'hidden', overflowWrap: 'anywhere' };
const emptyCard: React.CSSProperties = {
  borderRadius: 16, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', height: 160,
  display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, fontWeight: 500, color: W70,
};
const iconBtn: React.CSSProperties = {
  width: 36, height: 36, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', padding: 0,
  borderRadius: 10, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', color: W95, cursor: 'pointer',
};
const pill: React.CSSProperties = {
  height: 32, padding: '0 14px', borderRadius: 999, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)',
  color: W95, fontSize: 13, fontWeight: 600, fontFamily: FONT, cursor: 'pointer',
};
