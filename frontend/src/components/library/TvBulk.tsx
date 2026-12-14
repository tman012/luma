/** v181 (Taylor): the Sonarr-style bulk editor (Luma's own code; Sonarr is a behavior reference only).
 * Series list view: a checkbox per show, select all and a selected count; a bottom action bar applies
 * Monitored, Monitor, Monitor new seasons, Quality profile, Series type and Season folder to the selected
 * shows (no root folder or path, no delete), with a confirmation when more than one show is selected.
 * The show sheet: per-episode checkboxes, select all, per-season select, monitor or unmonitor selected.
 * Everything writes tv.db only; nothing here ever searches or grabs. Sentence case, no helper text, 12px floor. */
import { useEffect, useState } from 'react';
import { EditSeriesModal, Modal, footBtn, glassBtn, primaryBtn } from './TvEdit';
import {
  getSeries, setEpisodesMonitored, 
  type SeriesView,
} from './tvCalendarApi';
import { monitorFlagCss } from './TvMonitorFlag';
import { SAVE_FAILED } from '@/utils/messages';
import { W50, W70 } from '@/theme/tokens';

const W95 = 'rgba(255,255,255,0.95)';
const ACCENT = '#3b82f6';
const RED = '#ef4444';
const LINE = '1px solid rgba(255,255,255,0.06)';

export const bulkCss = `
.tvb-row:hover{background:rgba(255,255,255,.04)}
.tvb-title:hover{color:#fff!important;text-decoration:underline}
`;

/** A 20px checkbox (true, false or mixed), the Series grid's check. */
export function Check({ state, onChange, label, testid }: {
  state: boolean | 'mixed'; onChange: (on: boolean) => void; label: string; testid?: string;
}) {
  const on = state === true;
  const mixed = state === 'mixed';
  return (
    <button type="button" role="checkbox" aria-checked={mixed ? 'mixed' : on} aria-label={label} data-testid={testid}
      className="lp-focus" onClick={e => { e.stopPropagation(); onChange(!on); }}
      style={{ width: 20, height: 20, padding: 0, flex: 'none', borderRadius: 6, cursor: 'pointer', boxSizing: 'border-box',
        display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
        background: on || mixed ? ACCENT : 'rgba(21,16,42,.6)', border: on || mixed ? 'none' : '1.5px solid rgba(255,255,255,0.6)' }}>
      {on && <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 6L9 17l-5-5" /></svg>}
      {mixed && <span aria-hidden="true" style={{ width: 10, height: 2, borderRadius: 1, background: '#fff' }} />}
    </button>
  );
}

const allState = (n: number, total: number): boolean | 'mixed' => (n === 0 ? false : n === total ? true : 'mixed');

// ---------------------------------------------------------------- the show sheet + episode select

type Ep = SeriesView['episodes'][number];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** "Oct 3, 2024" from a 'YYYY-MM-DD' air date (a calendar date: no zone shift); '' when unknown. */
export function airText(d?: string | null): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d || '');
  return m ? `${MONTHS[Number(m[2]) - 1]} ${Number(m[3])}, ${m[1]}` : '';
}
export const seasonName = (n: number) => (n === 0 ? 'Specials' : `Season ${n}`);
/** Seasons newest first, specials last. */
export const seasonOrder = (eps: Ep[]) =>
  [...new Set(eps.map(e => e.season))].sort((a, b) => (a === 0 ? 1 : b === 0 ? -1 : b - a));

export function ShowSheet({ seriesId, title, onClose, onChanged }: {
  seriesId: number; title: string; onClose: () => void; onChanged?: () => void;
}) {
  const [view, setView] = useState<SeriesView | null>(null);
  const [failed, setFailed] = useState(false);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  useEffect(() => {
    let live = true;
    void getSeries(seriesId).then(r => { if (!live) return; if (r.ok) setView(r.data); else setFailed(true); });
    return () => { live = false; };
  }, [seriesId]);
  const eps = view?.episodes ?? [];
  const pick = (ids: number[], on: boolean) => setPicked(p => { const n = new Set(p); ids.forEach(i => (on ? n.add(i) : n.delete(i))); return n; });
  const mark = async (on: boolean) => {
    if (!picked.size || busy) return;
    setBusy(true); setError('');
    const r = await setEpisodesMonitored(seriesId, [...picked], on);
    setBusy(false);
    if (!r.ok) { setError(SAVE_FAILED); return; }
    setView(r.data); setPicked(new Set()); onChanged?.();
  };
  const actions = (
    <button type="button" className="lp-focus tve-glass" data-testid="tv-sheet-edit" onClick={() => setEditing(true)} style={{ ...glassBtn, height: 36 }}>Edit</button>
  );
  const footer = (
    <>
      <Check state={allState(picked.size, eps.length)} label="Select all" testid="tv-ep-select-all"
        onChange={on => setPicked(on ? new Set(eps.map(e => e.id)) : new Set())} />
      <span data-testid="tv-ep-count" style={{ fontSize: 14, fontWeight: 600, color: W95 }}>{`${picked.size} selected`}</span>
      {error && <span role="alert" style={{ fontSize: 13, color: RED }}>{error}</span>}
      <span style={{ flex: 1 }} />
      <button type="button" className="lp-focus tve-glass" data-testid="tv-ep-unmonitor" disabled={!picked.size || busy} onClick={() => void mark(false)}
        style={{ ...glassBtn, opacity: picked.size && !busy ? 1 : 0.4, cursor: picked.size ? 'pointer' : 'default' }}>Unmonitor</button>
      <button type="button" className="lp-focus tve-primary" data-testid="tv-ep-monitor" disabled={!picked.size || busy} onClick={() => void mark(true)}
        style={primaryBtn(!!picked.size && !busy)}>Monitor</button>
    </>
  );
  return (
    <>
      <Modal title={title} testid="tv-show-sheet" width={760} onClose={onClose} actions={actions} footer={footer}>
        <style>{bulkCss + monitorFlagCss}</style>
        {failed ? (
          <div role="alert" style={{ fontSize: 14, color: W70 }}>{"Couldn't load"}</div>
        ) : !view ? (
          <div aria-busy="true" style={{ height: 240 }} />
        ) : !eps.length ? (
          <div data-testid="tv-ep-empty" style={{ fontSize: 14, color: W70 }}>No episodes</div>
        ) : seasonOrder(eps).map(n => {
          const list = eps.filter(e => e.season === n);
          const on = list.filter(e => picked.has(e.id)).length;
          const mon = list.filter(e => e.monitored).length;
          return (
            <section key={n} data-testid="tv-ep-season" data-season={n} style={{ borderRadius: 12, border: LINE, overflow: 'hidden' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, minHeight: 44, padding: '0 12px', background: 'rgba(255,255,255,0.04)' }}>
                <Check state={allState(on, list.length)} label={`Select ${seasonName(n)}`} testid="tv-ep-season-check"
                  onChange={v => pick(list.map(e => e.id), v)} />
                <span style={{ fontSize: 14, fontWeight: 600, color: W95, flex: 1 }}>{seasonName(n)}</span>
                <span data-testid="tv-ep-season-monitored" style={{ fontSize: 12, color: W50 }}>{`${mon} of ${list.length} monitored`}</span>
              </div>
              {list.map(e => {
                const sel = picked.has(e.id);
                return (
                  <div key={e.id} className="tvb-row" data-testid="tv-ep-row" data-episode-id={e.id} data-monitored={e.monitored || undefined}
                    onClick={() => pick([e.id], !sel)}
                    style={{ display: 'grid', gridTemplateColumns: '20px 40px minmax(0, 1fr) 110px 96px', alignItems: 'center', columnGap: 12,
                      minHeight: 44, padding: '0 12px', borderTop: LINE, cursor: 'pointer', background: sel ? 'rgba(59,130,246,0.10)' : undefined,
                      boxShadow: e.monitored ? `inset 4px 0 0 ${ACCENT}` : undefined }}>
                    <Check state={sel} label={`${seasonName(n)} episode ${e.episode}`} testid="tv-ep-check" onChange={v => pick([e.id], v)} />
                    <span style={{ fontSize: 13, color: W50, fontVariantNumeric: 'tabular-nums' }}>{e.episode}</span>
                    <span style={{ fontSize: 14, color: W95, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{e.title || `Episode ${e.episode}`}</span>
                    <span style={{ fontSize: 13, color: W70 }}>{airText(e.air_date)}</span>
                    <span style={{ fontSize: 12, color: e.monitored ? W95 : W50, textAlign: 'right' }}>{e.monitored ? 'Monitored' : 'Unmonitored'}</span>
                  </div>
                );
              })}
            </section>
          );
        })}
      </Modal>
      {editing && (
        <EditSeriesModal seriesId={seriesId} title={title} onClose={() => setEditing(false)}
          onSaved={v => { setView(v); onChanged?.(); }} onDeleted={() => { onChanged?.(); onClose(); }} />
      )}
    </>
  );
}
export { footBtn };
