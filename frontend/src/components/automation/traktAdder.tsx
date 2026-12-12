/** What Anticipated and Trending TV share: both add titles from a Trakt list every few hours. Their load / save / run
 * cycle, the schedule and status panels, and the rule and language choices. Test ids start with *p* ('an', 'ttv'). */
import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { FONT } from '@/components/start/StartUI';
import { SAVE_ERROR, Select, Toggle } from '@/components/library/TvEdit';
import { W50, W70 } from '@/theme/tokens';
import { Field, LANGUAGES, stamp, when } from './GenreRouletteSettings';
import type { R } from './genreRouletteApi';
import { W95, arr, group, isObj, panel, tile } from './automationStyles';

export interface TraktCounts { checked: number; added: number; skipped: Record<string, number>; errors: string[]; error: string | null }
export interface TraktStatus { running: boolean; enabled: boolean; next_run: number | null; last_run: number | null; last_kind: string | null }
export interface TraktEntry { id: number; tmdb_id: number; tvdb_id: number | null; title: string; year: number | null; added_at: number }
export interface TraktOption { id: number; name: string; default?: boolean }
/** The schedule, the same for both. */
export interface TraktSchedule { interval_hours: number; when_busy: 'skip' | 'retry'; history_kept: 50 | 200 | 500 }

const HOURS = Array.from({ length: 24 }, (_, i) => ({ id: i + 1, label: i ? `${i + 1} hours` : '1 hour' }));
const BUSY = [{ id: 'skip' as const, label: 'Skip this run' }, { id: 'retry' as const, label: 'Retry in 15 min' }];
const KEPT = [50, 200, 500].map(n => ({ id: n, label: String(n) }));
const SKIPPED: Record<string, string> = {
  existing: 'already added', plex: 'in Plex', language: 'language', no_tvdb: 'no TVDB ID', no_tmdb: 'no TMDB ID',
  removed: 'removed before', grabbed: 'already grabbed', seasons: 'not 1 season',
};

/** "Added 3 of 20" or the group's error. */
export const counts = (c: TraktCounts | null) => (!c ? '—' : c.error ? c.error : `Added ${c.added} of ${c.checked}`);
/** "in Plex 4, language 2" */
export const skips = (c: TraktCounts | null) =>
  (!c ? '' : Object.entries(c.skipped && typeof c.skipped === 'object' ? c.skipped : {}).filter(([, n]) => n > 0).map(([k, n]) => `${SKIPPED[k] || k} ${n}`).join(', '));

export const normHistory = <E,>(h: E[] | null | undefined): E[] => arr(h).filter(isObj) as E[];

function Lang({ p, code, on, onClick }: { p: string; code: string; on: boolean; onClick: () => void }) {
  const s: CSSProperties = on
    ? { background: 'rgba(110,134,180,0.38)', borderColor: 'rgba(140,165,215,0.45)', color: W95 }
    : { background: 'none', borderColor: 'rgba(255,255,255,0.14)', color: W95 };
  return (
    <button type="button" className="gr-chip lp-focus" data-testid={`${p}-lang`} data-code={code} aria-pressed={on} onClick={onClick}
      style={{ height: 32, padding: '0 10px', borderRadius: 6, border: '1px solid', fontSize: 13, fontFamily: FONT, cursor: 'pointer', ...s }}>
      {on ? '✓ ' : null}{LANGUAGES[code] || code}
    </button>
  );
}

/** The original languages to add; tapping one adds or removes it. */
export function Languages({ p, all, picked, onChange }: { p: string; all: string[]; picked: string[]; onChange: (languages: string[]) => void }) {
  return (
    <div>
      <h4 style={group}>Original languages</h4>
      <div role="group" aria-label="Original languages" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        {all.map(c => <Lang key={c} p={p} code={c} on={picked.includes(c)}
          onClick={() => onChange(picked.includes(c) ? picked.filter(x => x !== c) : [...picked, c])} />)}
      </div>
    </div>
  );
}

export function Rule({ id, label, on, onChange }: { id: string; label: string; on: boolean; onChange: (v: boolean) => void }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, minHeight: 40 }}>
      <span id={`${id}-label`} style={{ fontSize: 13, color: W95 }}>{label}</span>
      <Toggle id={id} on={on} onChange={onChange} />
    </div>
  );
}

export function ScheduleSection({ p, s, put }: { p: string; s: TraktSchedule; put: (patch: Partial<TraktSchedule>) => void }) {
  return (
    <section aria-label="Schedule" style={{ ...panel, padding: 16 }}>
      <div className="gr-f3">
        <Field id={`${p}-every`} label="Check every"><Select id={`${p}-every`} value={s.interval_hours} options={HOURS} onChange={v => put({ interval_hours: v })} /></Field>
        <Field id={`${p}-busy`} label="When Trakt is busy"><Select id={`${p}-busy`} value={s.when_busy} options={BUSY} onChange={v => put({ when_busy: v })} /></Field>
        <Field id={`${p}-kept`} label="History kept"><Select id={`${p}-kept`} value={s.history_kept} options={KEPT} onChange={v => put({ history_kept: v as 50 | 200 | 500 })} /></Field>
      </div>
    </section>
  );
}

/** *results*: one tile per list, [name, its counts]; *error*: the whole run failed. */
export function StatusPanel({ p, status, results, error, history }: {
  p: string; status: TraktStatus; results: [string, TraktCounts | null][]; error?: string | null; history: TraktEntry[];
}) {
  const state = status.running ? { text: 'Running', color: '#60a5fa' } : status.enabled ? { text: 'Idle', color: '#4ade80' } : { text: 'Off', color: W50 };
  const tiles: [string, string, string][] = [
    ['Last ran', status.last_run ? when(new Date(status.last_run * 1000)) : '—', ''],
    ['Next run', status.next_run ? when(new Date(status.next_run * 1000)) : '—', ''],
    ...results.map(([name, c]): [string, string, string] => [name, error || counts(c), error ? '' : skips(c)]),
  ];
  return (
    <section aria-label="Status" data-testid={`${p}-status`} className="gr-hpanel" style={{ ...panel, padding: '16px 16px 8px' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14 }}>
        <h3 style={{ margin: 0, fontSize: 16, fontWeight: 600, color: W95 }}>Status</h3>
        <span data-testid={`${p}-state`} style={{ fontSize: 12, color: state.color }}>● {state.text}</span>
      </div>
      <div className="gr-f2" style={{ gap: 8, marginBottom: 18 }}>
        {tiles.map(([k, v, sub]) => (
          <div key={k} style={tile} data-testid={`${p}-tile`}>
            <div style={{ fontSize: 12, color: W70, marginBottom: 4 }}>{k}</div>
            <div style={{ fontSize: 15, color: W95, overflowWrap: 'anywhere' }}>{v}</div>
            {sub && <div data-testid={`${p}-skips`} style={{ fontSize: 12, color: W50, marginTop: 4, overflowWrap: 'anywhere' }}>Skipped: {sub}</div>}
          </div>
        ))}
      </div>
      <h4 style={group}>History</h4>
      <div className="gr-hbox"><div role="list" data-testid={`${p}-history-list`} className="gr-hscroll">
        {history.length === 0 && <div style={{ padding: '12px 0', fontSize: 13, color: W50 }}>Nothing added yet</div>}
        {history.map(h => (
          <div role="listitem" key={h.id} data-testid={`${p}-history`} style={{ borderTop: '1px solid rgba(255,255,255,0.06)', minHeight: 44, display: 'flex', alignItems: 'center', gap: 10, padding: '0 4px', fontSize: 13 }}>
            <span style={{ flex: 1, minWidth: 0, color: W95, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{h.title}</span>
            {h.year && <span style={{ color: W50, fontSize: 12, flex: 'none' }}>{h.year}</span>}
            <span style={{ color: W70, fontSize: 12, flex: 'none' }}>{stamp(new Date(h.added_at * 1000))}</span>
          </div>
        ))}
      </div></div>
    </section>
  );
}

/** The settings as loaded, saved as they change (undone when a save fails) and kept fresh: every 3 s during a run, else
 * every 30 s. *norm* returns null for a reply that can't be shown. */
export function useTraktAdder<S, P, E extends TraktEntry, V extends { settings: S; status: TraktStatus; history: E[] }>({ load, loadLive, save, start, norm, apply }: {
  load: () => Promise<R<V>>; loadLive: () => Promise<R<{ status: V['status']; history: E[] }>>;
  save: (patch: P) => Promise<R<V>>; start: () => Promise<R<unknown>>;
  norm: (v: unknown) => V | null; apply: (s: S, patch: P) => S;
}) {
  const [d, setD] = useState<V | null>(null);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState('');
  const busy = useRef(false);

  useEffect(() => { void load().then(r => { const v = r.ok ? norm(r.data) : null; if (v) setD(v); else setFailed(true); }); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const live = useCallback(() => {
    void loadLive().then(r => {
      if (!r.ok || !isObj(r.data) || !isObj(r.data.status)) return;
      const { status, history } = r.data;
      setD(cur => (cur ? { ...cur, status, history: normHistory(history) } : cur));
    });
  }, [loadLive]);
  const fast = !!d?.status.running;
  useEffect(() => {
    if (!d) return undefined;
    const t = window.setInterval(live, fast ? 3000 : 30000);
    return () => window.clearInterval(t);
  }, [!!d, fast, live]); // eslint-disable-line react-hooks/exhaustive-deps

  const put = (patch: P) => {
    if (!d) return;
    const before = d;
    setD({ ...d, settings: apply(d.settings, patch) });
    setError('');
    void save(patch).then(r => {
      const v = r.ok ? norm(r.data) : null;
      if (v) { setD(v); return; }
      setD(before);
      setError(SAVE_ERROR);
    });
  };
  const run = () => {
    if (busy.current) return;
    busy.current = true;
    setError('');
    void start().then(r => {
      busy.current = false;
      if (!r.ok && r.status !== 409) setError("Couldn't start");
      live();
    });
  };
  return { d, failed, error, put, run };
}
