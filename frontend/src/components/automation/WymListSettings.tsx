/** v382 Settings > Automation > Missing movies list: the rules for the full list of well-rated movies the library
 * doesn't have (app/automation/wym_full, built from IMDb's datasets). Genre Roulette picks from it and SmartHome
 * shows it. Settings save as they change; rating, votes, year and documentaries rebuild the list in the background,
 * languages apply at once. Owner only. */
import { useCallback, useEffect, useState, type CSSProperties } from 'react';
import { FONT } from '@/components/start/StartUI';
import { SAVE_ERROR, glassBtn, tvEditCss } from '@/components/library/TvEdit';
import { Chip, Field, NumField, grCss, when } from './GenreRouletteSettings';
import { Switch, count } from './WhatsMissingSettings';
import { loadWymList, refreshWymList, saveWymList, type WymListSettings as S, type WymListView } from './whatsMissingApi';
import { FoldDetails, FoldTitle, onFoldBarClick } from './AutomationFold';

const W50 = 'rgba(255,255,255,0.5)';
const W70 = 'rgba(255,255,255,0.7)';
const W95 = 'rgba(255,255,255,0.95)';
const RED = '#fca5a5';
const panel: CSSProperties = { borderRadius: 16, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', boxSizing: 'border-box' };
const group: CSSProperties = { margin: '0 0 8px', fontSize: 11, fontWeight: 700, letterSpacing: '0.02em', color: '#a5b4fc' };
const pill: CSSProperties = { borderRadius: 20, height: 40, padding: '0 20px' };

export function listSub(v: WymListView): string {
  const st = v.status;
  if (st.building) return 'Rebuilding';
  return [st.size != null ? `${count(st.size)} movies` : null, st.built_at_iso ? `Rebuilt ${when(new Date(st.built_at_iso))}` : null]
    .filter(Boolean).join(' · ');
}

export function WymListSettings({ wide = true }: { wide?: boolean } = {}) {
  const [d, setD] = useState<WymListView | null>(null);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState('');
  const [bad, setBad] = useState<Record<string, string>>({});
  const [open, setOpen] = useState(false);

  const load = useCallback(() => { void loadWymList().then(r => { if (r.ok) setD(r.data); else setFailed(cur => cur || !d); }); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(load, [load]);
  const fast = !!d && (d.status.building || d.status.pending);
  useEffect(() => {
    if (!d) return undefined;
    const t = window.setInterval(load, fast ? 4000 : 60000);
    return () => window.clearInterval(t);
  }, [!!d, fast, load]); // eslint-disable-line react-hooks/exhaustive-deps

  if (failed && !d) return <div role="alert" style={{ ...panel, height: 120, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, color: W50 }}>{"Couldn't load"}</div>;
  if (!d) return <div aria-busy="true" style={{ ...panel, height: 120 }} />;
  const s = d.settings;
  const L = d.limits;

  const put = (patch: Partial<S>) => {
    const before = d;
    setD({ ...d, settings: { ...s, ...patch } });
    setError('');
    setBad(b => { const n = { ...b }; Object.keys(patch).forEach(k => delete n[k]); return n; });
    void saveWymList(patch).then(r => {
      if (r.ok) { setD(r.data); return; }
      setD(before);
      if (r.errors) setBad(r.errors);
      setError(SAVE_ERROR);
    });
  };
  const refresh = () => {
    setError('');
    void refreshWymList().then(r => { if (!r.ok && r.status !== 409) setError("Couldn't start"); load(); });
  };
  const flipLang = (id: string) => {
    const on = !s.languages.includes(id);
    if (!on && s.languages.length === 1) return;          // at least one
    put({ languages: d.languages.map(l => l.id).filter(x => (x === id ? on : s.languages.includes(x))) });
  };
  const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
  const building = d.status.building;
  const sub = listSub(d);

  return (
    <div data-testid="wym-list" data-open={open ? 'true' : 'false'} style={{ display: 'flex', flexDirection: 'column', gap: 16, fontFamily: FONT, color: W95, padding: wide ? 0 : '8px 16px 24px' }}>
      <style>{tvEditCss}{grCss}</style>
      <section className="gr-head" aria-label="Missing movies list" onClick={e => onFoldBarClick(e, () => setOpen(v => !v))} style={{ ...panel, display: 'flex', alignItems: 'center', gap: 16, padding: '12px 16px', minHeight: 64 }}>
        <FoldTitle id="wyml-fold" controls="wyml-details" open={open} onToggle={() => setOpen(v => !v)}>
          <h3 id="wyml-fold-title" style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>Missing movies list</h3>
          {sub && <span data-testid="wyml-sub" style={{ fontSize: 12, color: W70 }}>{sub}</span>}
        </FoldTitle>
        <div className="gr-actions" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button type="button" className="tve-glass lp-focus" data-testid="wyml-refresh" disabled={building} onClick={refresh}
            style={{ ...glassBtn, ...pill, opacity: building ? 0.5 : 1 }}>{building ? 'Rebuilding' : 'Refresh now'}</button>
        </div>
      </section>
      {error && <div role="alert" style={{ fontSize: 13, color: RED }}>{error}</div>}
      {d.status.error && !building && <div role="alert" data-testid="wyml-error" style={{ fontSize: 13, color: RED }}>{d.status.error}</div>}

      <FoldDetails id="wyml-details" labelledBy="wyml-fold-title" open={open}>
        <section aria-label="Settings" style={{ ...panel, padding: 16, display: 'flex', flexDirection: 'column', gap: 18 }}>
          <p style={{ margin: 0, fontSize: 13, lineHeight: 1.5, color: W70 }}>
            Every movie that clears these rules and isn&apos;t in the library. Ratings and votes are IMDb&apos;s, refreshed daily.
            Genre Roulette picks from this list and SmartHome shows it.
            {d.status.pending && !building ? ' The new rules apply after the next rebuild.' : ''}
          </p>
          <div>
            <h4 style={group}>Quality</h4>
            <div className="gr-f3">
              <Field id="wyml-rating" label="Minimum IMDb rating"><NumField id="wyml-rating" value={s.min_rating} decimals={1} step={0.1} bad={!!bad.min_rating} onCommit={v => put({ min_rating: clamp(v, L.rating_min, L.rating_max) })} /></Field>
              <Field id="wyml-votes" label="Minimum IMDb votes"><NumField id="wyml-votes" value={s.min_votes} grouped bad={!!bad.min_votes} onCommit={v => put({ min_votes: clamp(v, L.votes_min, L.votes_max) })} /></Field>
              <Field id="wyml-year" label="Earliest year"><NumField id="wyml-year" value={s.year_from} bad={!!bad.year_from} onCommit={v => put({ year_from: clamp(v, L.year_min, new Date().getFullYear()) })} /></Field>
            </div>
          </div>
          <div>
            <h4 style={group}>Original languages</h4>
            <div role="group" aria-label="Original languages" data-testid="wyml-languages" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {d.languages.map(l => <Chip key={l.id} name={l.label} state={s.languages.includes(l.id) ? 'on' : 'off'} onClick={() => flipLang(l.id)} />)}
            </div>
          </div>
          <div>
            <h4 style={group}>Content</h4>
            <div className="gr-f2">
              <Switch id="wyml-anime" label="Include anime" on={s.anime} onChange={v => put({ anime: v })} />
              <Switch id="wyml-docs" label="Include documentaries" on={s.documentaries} onChange={v => put({ documentaries: v })} />
            </div>
          </div>
        </section>
      </FoldDetails>
    </div>
  );
}
