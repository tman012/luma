/** v254 Settings > Automation > What you're missing: the Home rail of well-rated films the library doesn't have
 * (app/daily_missing). v384: the rail deals from the Missing movies list, whose rules (IMDb rating and votes, years,
 * languages) are that card's (WymListSettings); this card keeps how the rail deals: movies shown, don't repeat,
 * genres left out, require poster, and dismissed movies. Whether the rail shows, and where, is Settings > Home
 * screen's. Owner only; changes need the signed-in owner and save as they change. */
import { useCallback, useEffect, useState, type CSSProperties } from 'react';
import { FONT } from '@/components/start/StartUI';
import { Select, Toggle, SAVE_ERROR, glassBtn, tvEditCss } from '@/components/library/TvEdit';
import { Chip, Field, NumField, Poster, grCss, when, type ChipState } from './GenreRouletteSettings';
import {
  loadWym, loadWymStatus, normalizeStatus, restoreWym, saveWym,
  type WymSettings, type WymStatus, type WymView,
} from './whatsMissingApi';
import { FoldDetails, FoldTitle, onFoldBarClick } from './AutomationFold';

const W50 = 'rgba(255,255,255,0.5)';
const W70 = 'rgba(255,255,255,0.7)';
const W95 = 'rgba(255,255,255,0.95)';
const RED = '#fca5a5';
const panel: CSSProperties = { borderRadius: 16, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', boxSizing: 'border-box' };
const group: CSSProperties = { margin: '0 0 8px', fontSize: 11, fontWeight: 700, letterSpacing: '0.02em', color: '#a5b4fc' };
const tile: CSSProperties = { borderRadius: 12, background: 'rgba(255,255,255,0.05)', border: '1px solid rgba(255,255,255,0.06)', padding: '10px 12px', minWidth: 0 };
export const daysLabel = (n: number) => (n === 0 ? 'Off' : n === 1 ? '1 day' : `${n} days`);
export const count = (n: number) => n.toLocaleString('en-US');

export function Switch({ id, label, on, onChange }: { id: string; label: string; on: boolean; onChange: (v: boolean) => void }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, height: 40 }}>
      <span id={`${id}-label`} style={{ fontSize: 13, color: W95 }}>{label}</span>
      <Toggle id={id} on={on} onChange={onChange} />
    </div>
  );
}

function stateText(s: WymStatus): { text: string; color: string } {
  if (s.building) return { text: 'List rebuilding', color: '#60a5fa' };
  if (!s.on_home) return { text: 'Hidden', color: W50 };
  if (s.error) return { text: s.error, color: RED };
  return { text: 'Idle', color: '#4ade80' };
}

function StatusPanel({ status }: { status: WymStatus }) {
  const st = stateText(status);
  const tiles: [string, string][] = [
    ['Movies to pick from', count(status.pool_size)],
    ['List rebuilt', status.last_rebuilt ? when(new Date(status.last_rebuilt)) : '—'],
  ];
  return (
    <section aria-label="Status" data-testid="wym-status" style={{ ...panel, padding: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14, gap: 12 }}>
        <h3 style={{ margin: 0, fontSize: 16, fontWeight: 600, color: W95 }}>Status</h3>
        <span data-testid="wym-state" style={{ fontSize: 12, color: st.color, textAlign: 'right' }}>● {st.text}</span>
      </div>
      <div className="gr-f2" style={{ gap: 8 }}>
        {tiles.map(([k, v]) => (
          <div key={k} style={tile} data-testid="wym-tile">
            <div style={{ fontSize: 12, color: W70, marginBottom: 4 }}>{k}</div>
            <div style={{ fontSize: 15, color: W95, overflowWrap: 'anywhere' }}>{v}</div>
          </div>
        ))}
      </div>
    </section>
  );
}

function Dismissed({ items, onRestore, busy }: { items: WymView['dismissed']; onRestore: (id: number) => void; busy: number | null }) {
  return (
    <section aria-label="Dismissed movies" data-testid="wym-dismissed" style={{ ...panel, padding: '16px 16px 8px' }}>
      <h3 style={{ margin: '0 0 10px', fontSize: 16, fontWeight: 600, color: W95 }}>Dismissed movies</h3>
      <div role="list">
        {items.length === 0 && <div style={{ padding: '8px 0 12px', fontSize: 13, color: W50 }}>None</div>}
        {items.map(m => (
          <div role="listitem" key={m.tmdb_id} data-testid="wym-dismissed-row"
            style={{ display: 'flex', alignItems: 'center', gap: 10, minHeight: 48, borderTop: '1px solid rgba(255,255,255,0.06)', minWidth: 0 }}>
            <Poster path={m.poster_path} title={m.title} />
            <span style={{ flex: 1, minWidth: 0, fontSize: 13, color: W95, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {m.title || `TMDb ${m.tmdb_id}`}{m.year ? <span style={{ color: W50 }}> ({m.year})</span> : null}
            </span>
            <button type="button" className="tve-glass lp-focus" data-testid="wym-restore" disabled={busy === m.tmdb_id} onClick={() => onRestore(m.tmdb_id)}
              aria-label={`Restore ${m.title || m.tmdb_id}`} style={{ ...glassBtn, height: 32, padding: '0 14px', borderRadius: 16, fontSize: 13 }}>Restore</button>
          </div>
        ))}
      </div>
    </section>
  );
}

export function WhatsMissingSettings({ wide = true }: { wide?: boolean } = {}) {
  const [d, setD] = useState<WymView | null>(null);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState('');
  const [bad, setBad] = useState<Record<string, string>>({});
  const [restoring, setRestoring] = useState<number | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    void loadWym().then(r => { if (r.ok) setD(r.data); else setFailed(true); });
  }, []);
  const live = useCallback(() => {
    void loadWymStatus().then(r => { if (r.ok) setD(cur => (cur ? { ...cur, status: normalizeStatus(r.data?.status, cur.status) } : cur)); });
  }, []);
  const fast = !!d?.status.building;
  useEffect(() => {
    if (!d) return undefined;
    const t = window.setInterval(live, fast ? 3000 : 30000);
    return () => window.clearInterval(t);
  }, [!!d, fast, live]); // eslint-disable-line react-hooks/exhaustive-deps

  if (failed) return <div role="alert" style={{ ...panel, height: 120, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, color: W50 }}>{"Couldn't load"}</div>;
  if (!d) return <div aria-busy="true" style={{ ...panel, height: 120 }} />;
  const s = d.settings;

  const put = (patch: Partial<WymSettings>) => {
    const before = d;
    setD({ ...d, settings: { ...s, ...patch } });
    setError('');
    setBad(b => { const n = { ...b }; Object.keys(patch).forEach(k => delete n[k]); return n; });
    void saveWym(patch).then(r => {
      if (r.ok) { setD(cur => (cur ? { ...r.data, dismissed: cur.dismissed } : r.data)); return; }
      setD(before);
      if (r.errors) setBad(r.errors);
      setError(SAVE_ERROR);
    });
  };
  const restore = (id: number) => {
    setRestoring(id);
    void restoreWym(id).then(r => {
      setRestoring(null);
      if (r.ok) setD(cur => (cur ? { ...cur, dismissed: Array.isArray(r.data?.dismissed) ? r.data.dismissed : cur.dismissed } : cur));
      else setError("Couldn't restore");
    });
  };
  const genreState = (g: string): ChipState => (s.exclude_genres.includes(g) ? 'out' : 'on');
  const flipGenre = (g: string) => put({ exclude_genres: s.exclude_genres.includes(g) ? s.exclude_genres.filter(x => x !== g) : d.genres.filter(x => x === g || s.exclude_genres.includes(x)) });
  const sub = d.status.pool_size ? `Picks from ${count(d.status.pool_size)} movies in the Missing movies list` : '';

  return (
    <div data-testid="whats-missing" data-open={open ? 'true' : 'false'} style={{ display: 'flex', flexDirection: 'column', gap: 16, fontFamily: FONT, color: W95, padding: wide ? 0 : '8px 16px 24px' }}>
      <style>{tvEditCss}{grCss}</style>
      <section className="gr-head" aria-label="What you're missing" onClick={e => onFoldBarClick(e, () => setOpen(v => !v))} style={{ ...panel, display: 'flex', alignItems: 'center', gap: 16, padding: '12px 16px', minHeight: 64 }}>
        <FoldTitle id="wym-fold" controls="wym-details" open={open} onToggle={() => setOpen(v => !v)}>
          <h3 id="wym-fold-title" style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>What you&apos;re missing</h3>
          {sub && <span data-testid="wym-sub" style={{ fontSize: 12, color: W70 }}>{sub}</span>}
        </FoldTitle>
      </section>
      {error && <div role="alert" style={{ fontSize: 13, color: RED }}>{error}</div>}

      <FoldDetails id="wym-details" labelledBy="wym-fold-title" open={open}>
      <div className="gr-grid">
        <section aria-label="Settings" style={{ ...panel, padding: 16, display: 'flex', flexDirection: 'column', gap: 18 }}>
          <div>
            <h4 style={group}>Rail</h4>
            <p data-testid="wym-from-list" style={{ margin: '0 0 12px', fontSize: 13, color: W70, lineHeight: 1.5 }}>
              Picks a fresh set each morning from the Missing movies list. Its rules (IMDb rating, votes, years and languages) are in Missing movies list below.
            </p>
            <div className="gr-f2">
              <Field id="wym-movies" label="Movies shown"><NumField id="wym-movies" value={s.movies_shown} bad={!!bad.movies_shown} onCommit={v => put({ movies_shown: Math.max(d.movies_min, Math.min(d.movies_max, v)) })} /></Field>
              <Field id="wym-repeat" label="Don't repeat for"><Select id="wym-repeat" value={s.no_repeat_days} options={Array.from({ length: d.no_repeat_max + 1 }, (_, n) => ({ id: n, label: daysLabel(n) }))} onChange={v => put({ no_repeat_days: v })} /></Field>
            </div>
          </div>
          <div>
            <h4 style={group}>Genres to leave out</h4>
            <div role="group" aria-label="Genres" data-testid="wym-genres" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {d.genres.map(g => <Chip key={g} name={g} state={genreState(g)} onClick={() => flipGenre(g)} />)}
            </div>
          </div>
          <div>
            <h4 style={group}>Posters</h4>
            <div className="gr-f2">
              <Switch id="wym-poster" label="Require poster" on={s.require_poster} onChange={v => put({ require_poster: v })} />
            </div>
          </div>
        </section>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          <StatusPanel status={d.status} />
          <Dismissed items={d.dismissed} onRestore={restore} busy={restoring} />
        </div>
      </div>
      </FoldDetails>
    </div>
  );
}
