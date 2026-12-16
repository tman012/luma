/** One auto-grab automation's card (Settings > Automation): 4K Remux (Remux4kSettings) and Latest auto-grab
 * (LatestGrabSettings), same layout as Trending TV / Genre roulette. A switch, Preview and Run now in the bar; the
 * release settings and the status with what it grabbed in the fold; Preview lists every release the scan judged.
 * Owner only; changes, Run now and Preview need the signed-in owner. Settings save as they change. */
import { useCallback, useEffect, useRef, useState } from 'react';
import type React from 'react';
import { FONT } from '@/components/start/StartUI';
import { Modal, Select, Toggle, SAVE_ERROR, glassBtn, primaryBtn, tvEditCss } from '@/components/library/TvEdit';
import { Field, NumField, grCss, stamp, when } from './GenreRouletteSettings';
import { autoGrabApi, type AgGrab, type AgPreview, type AgResult, type AgSettings, type AgStatus, type AgView } from './autoGrabApi';
import { FoldDetails, FoldTitle, onFoldBarClick } from './AutomationFold';
import { W50, W70 } from '@/theme/tokens';
import { W95, RED, panel, group, tile, pill, arr, isObj } from './automationStyles';
import { CardLoading } from './CardLoading';

const GREEN = '#4ade80';

/** What makes one auto-grab card: its API, its words and its settings (4K Remux: a library; Latest: release filters). */
export interface AutoGrabSpec {
  /** id and test id prefix: 'fk' (4K Remux), 'lg' (Latest). */
  prefix: string;
  testid: string;
  title: string;
  url: string;
  /** The server's LIMITS for the three numbers. */
  limits: Record<NumKey, readonly [number, number]>;
  defaults: AgSettings;
  /** A select above the numbers: its setting, label and options from the view. */
  choice?: { key: string; label: string; options: (d: AgView) => { id: number; label: string }[] };
  /** More settings under the numbers (Latest's release filters); *put* saves a change. */
  extra?: (d: AgView, put: (patch: Partial<AgSettings>) => void) => React.ReactNode;
  /** The skipped-as-owned count of a run, as the last-run line names it ("already 4K", "in Plex"). */
  owned: (r: Partial<AgResult>) => [string, number] | null;
  /** The preview's line when the scan kept no release. */
  none: string;
}
type NumKey = 'min_seeders' | 'max_age_hours' | 'scan_interval_minutes';

/** "Checked 120, candidates 3, grabbed 2, already 4K 1, rejected 0" (prod's last-run line). */
export function counts(r: Partial<AgResult> | null | undefined, spec: Pick<AutoGrabSpec, 'owned'>): string {
  if (!r) return '—';
  if (r.error) return r.error;
  const parts = [`Checked ${r.checked ?? 0}`, `candidates ${r.candidates ?? 0}`, `${r.dry ? 'would grab' : 'grabbed'} ${(r.dry ? r.would_grab : r.grabbed) ?? 0}`];
  const owned = spec.owned(r);
  if (owned && owned[1]) parts.push(`${owned[0]} ${owned[1]}`);
  if (r.already_grabbed) parts.push(`already grabbed ${r.already_grabbed}`);
  if (r.rejected) parts.push(`rejected ${r.rejected}`);
  return parts.join(', ');
}

export function normView(v: unknown, defaults: AgSettings): AgView | null {
  if (!isObj(v) || !isObj(v.settings) || !isObj(v.status)) return null;
  const d = v as unknown as AgView;
  const known = Object.fromEntries(Object.entries(d.settings).filter(([, x]) => x !== undefined && x !== null));
  return { ...d, settings: { ...defaults, ...known } as AgSettings, history: arr(d.history).filter(isObj), grabs: arr(d.grabs).filter(isObj) };
}

function StatusPanel({ spec, status, grabs }: { spec: AutoGrabSpec; status: AgStatus; grabs: AgGrab[] }) {
  const p = spec.prefix;
  const r = status.last_result;
  const state = status.running ? { text: 'Running', color: '#60a5fa' } : status.enabled ? { text: 'Idle', color: GREEN } : { text: 'Off', color: W50 };
  const tiles: [string, string][] = [
    ['Last ran', status.last_run ? when(new Date(status.last_run * 1000)) : 'Never'],
    ['Next scan', status.next_run ? when(new Date(status.next_run * 1000)) : '—'],
  ];
  return (
    <section aria-label="Status" data-testid={`${p}-status`} className="gr-hpanel" style={{ ...panel, padding: '16px 16px 8px' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14 }}>
        <h3 style={{ margin: 0, fontSize: 16, fontWeight: 600, color: W95 }}>Status</h3>
        <span data-testid={`${p}-state`} style={{ fontSize: 12, color: state.color }}>● {state.text}</span>
      </div>
      <div className="gr-f2" style={{ gap: 8, marginBottom: 8 }}>
        {tiles.map(([k, v]) => (
          <div key={k} style={tile} data-testid={`${p}-tile`}>
            <div style={{ fontSize: 12, color: W70, marginBottom: 4 }}>{k}</div>
            <div style={{ fontSize: 15, color: W95, overflowWrap: 'anywhere' }}>{v}</div>
          </div>
        ))}
      </div>
      <div style={{ ...tile, marginBottom: 18 }} data-testid={`${p}-last`}>
        <div style={{ fontSize: 12, color: W70, marginBottom: 4 }}>Last run</div>
        <div style={{ fontSize: 14, color: r?.error ? RED : W95, overflowWrap: 'anywhere' }}>{counts(r, spec)}</div>
        {!!r?.grabbed_movies?.length && <div style={{ fontSize: 12, color: W50, marginTop: 4, overflowWrap: 'anywhere' }}>Grabbed: {r.grabbed_movies.join(', ')}</div>}
      </div>
      <h4 style={group}>Grabbed</h4>
      <div className="gr-hbox"><div role="list" data-testid={`${p}-history-list`} className="gr-hscroll">
        {grabs.length === 0 && <div style={{ padding: '12px 0', fontSize: 13, color: W50 }}>Nothing grabbed yet</div>}
        {grabs.map(g => (
          <div role="listitem" key={g.hash} data-testid={`${p}-history`} title={g.release}
            style={{ borderTop: '1px solid rgba(255,255,255,0.06)', minHeight: 44, display: 'flex', alignItems: 'center', gap: 10, padding: '0 4px', fontSize: 13 }}>
            <span style={{ flex: 1, minWidth: 0, color: W95, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{g.title}</span>
            {g.year && <span style={{ color: W50, fontSize: 12, flex: 'none' }}>{g.year}</span>}
            <span style={{ color: W70, fontSize: 12, flex: 'none' }}>{stamp(new Date(g.grabbed_at * 1000))}</span>
          </div>
        ))}
      </div></div>
    </section>
  );
}

function PreviewList({ spec, preview }: { spec: AutoGrabSpec; preview: AgPreview | null }) {
  const p = spec.prefix;
  const r = preview?.result;
  if (!r || preview?.running) return <div aria-busy="true" style={{ padding: '24px 0', fontSize: 14, color: W70 }}>Searching trackers…</div>;
  const rows = arr(r.releases);
  return (
    <div data-testid={`${p}-preview`} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ fontSize: 14, color: r.error ? RED : W95 }}>{counts(r, spec)}</div>
      {rows.length === 0 && <div style={{ fontSize: 13, color: W50 }}>{spec.none}</div>}
      <div role="list" style={{ maxHeight: 420, overflowY: 'auto' }}>
        {rows.map(x => {
          const good = x.decision === 'would_grab' || x.decision === 'grabbed';
          return (
            <div role="listitem" key={`${x.tracker}-${x.release}`} data-testid={`${p}-preview-row`} data-decision={x.decision ?? ''}
              style={{ borderTop: '1px solid rgba(255,255,255,0.06)', padding: '8px 0', display: 'flex', flexDirection: 'column', gap: 2 }}>
              <span style={{ fontSize: 13, color: W95, overflowWrap: 'anywhere' }}>{x.title ? `${x.title}${x.year ? ` (${x.year})` : ''}` : x.release}</span>
              <span style={{ fontSize: 12, color: W50, overflowWrap: 'anywhere' }}>{x.tracker} · {x.seeders} seeders{x.age_hours != null ? ` · ${x.age_hours} h old` : ''}</span>
              <span style={{ fontSize: 12, color: good ? GREEN : W70 }}>{x.reason}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function AutoGrabCard({ spec, wide = true }: { spec: AutoGrabSpec; wide?: boolean }) {
  const api = autoGrabApi(spec.url);
  const p = spec.prefix;
  const [d, setD] = useState<AgView | null>(null);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<AgPreview | null>(null);
  const [showPreview, setShowPreview] = useState(false);
  const busy = useRef(false);

  useEffect(() => { void api.load().then(r => { const v = r.ok ? normView(r.data, spec.defaults) : null; if (v) setD(v); else setFailed(true); }); }, []);
  const live = useCallback(() => {
    void api.live().then(r => {
      if (!r.ok || !isObj(r.data) || !isObj(r.data.status)) return;
      const { status, preview: pv } = r.data;
      setD(cur => (cur ? { ...cur, status } : cur));
      setPreview(isObj(pv) ? pv : null);
      if (isObj(status) && !status.running) void api.load().then(x => { const v = x.ok ? normView(x.data, spec.defaults) : null; if (v) setD(cur => (cur ? { ...cur, grabs: v.grabs, history: v.history } : v)); });
    });
  }, [api]);
  const fast = !!d?.status.running || !!preview?.running;
  useEffect(() => {
    if (!d) return undefined;
    const t = window.setInterval(live, fast ? 3000 : 30000);
    return () => window.clearInterval(t);
  }, [!!d, fast, live]); // eslint-disable-line react-hooks/exhaustive-deps

  if (failed) return <div role="alert" style={{ ...panel, height: 120, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, color: W50 }}>{"Couldn't load"}</div>;
  if (!d) return <CardLoading />;
  const s = d.settings;

  const put = (patch: Partial<AgSettings>) => {
    const before = d;
    setD({ ...d, settings: { ...s, ...patch } as AgSettings });
    setError('');
    void api.save(patch).then(r => {
      const v = r.ok ? normView(r.data, spec.defaults) : null;
      if (v) { setD(v); return; }
      setD(before);
      setError(SAVE_ERROR);
    });
  };
  const start = (kind: 'run' | 'preview') => {
    if (busy.current) return;
    busy.current = true;
    setError('');
    if (kind === 'preview') { setPreview({ running: true, at: null, result: null }); setShowPreview(true); }
    void (kind === 'run' ? api.run() : api.preview()).then(r => {
      busy.current = false;
      if (!r.ok && r.status !== 409) { setError("Couldn't start"); if (kind === 'preview') setShowPreview(false); }
      live();
    });
  };
  const running = d.status.running;
  const sub = d.status.next_run && d.status.enabled ? `Next scan ${when(new Date(d.status.next_run * 1000))}` : '';
  const choice = spec.choice;
  const num = (k: NumKey) => {
    const [lo, hi] = spec.limits[k];
    return <NumField id={`${p}-${k}`} value={Number(s[k])} grouped={k === 'min_seeders'} onCommit={v => (v >= lo && v <= hi ? put({ [k]: v }) : setError(`Must be ${lo} to ${hi}`))} />;
  };

  return (
    <div data-testid={spec.testid} data-open={open ? 'true' : 'false'} style={{ display: 'flex', flexDirection: 'column', gap: 16, fontFamily: FONT, color: W95, padding: wide ? 0 : '8px 16px 24px' }}>
      <style>{tvEditCss}{grCss}</style>
      <section className="gr-head" aria-label={spec.title} onClick={e => onFoldBarClick(e, () => setOpen(v => !v))} style={{ ...panel, display: 'flex', alignItems: 'center', gap: 16, padding: '12px 16px', minHeight: 64 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flex: 1, minWidth: 0 }}>
          <Toggle id={`${p}-enabled`} on={!!s.enabled} onChange={v => put({ enabled: v })} label={spec.title} />
          <FoldTitle id={`${p}-fold`} controls={`${p}-details`} open={open} onToggle={() => setOpen(v => !v)}>
            <h3 id={`${p}-fold-title`} style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>{spec.title}</h3>
            {sub && <span data-testid={`${p}-sub`} style={{ fontSize: 12, color: W70 }}>{sub}</span>}
          </FoldTitle>
        </div>
        <div className="gr-actions" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button type="button" className="tve-glass lp-focus" data-testid={`${p}-preview-btn`} disabled={running || !!preview?.running} onClick={() => start('preview')}
            style={{ ...glassBtn, ...pill, opacity: running || preview?.running ? 0.5 : 1 }}>Preview</button>
          <button type="button" className="tve-primary lp-focus" data-testid={`${p}-run`} disabled={running} onClick={() => start('run')}
            style={{ ...primaryBtn(!running), ...pill }}>{running ? 'Running' : 'Run now'}</button>
        </div>
      </section>
      {error && <div role="alert" style={{ fontSize: 13, color: RED }}>{error}</div>}
      <FoldDetails id={`${p}-details`} labelledBy={`${p}-fold-title`} open={open}>
      <div className="gr-grid gr-hgrid">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          <section aria-label="Releases" data-testid={`${p}-settings`} style={{ ...panel, padding: 16, display: 'flex', flexDirection: 'column', gap: 14 }}>
            {choice && <Field id={`${p}-choice`} label={choice.label}><Select id={`${p}-choice`} value={Number(s[choice.key] ?? 0)} options={choice.options(d)} onChange={v => put({ [choice.key]: Number(v) })} /></Field>}
            <div className="gr-f3">
              <Field id={`${p}-min_seeders`} label="Minimum seeders">{num('min_seeders')}</Field>
              <Field id={`${p}-max_age_hours`} label="Max age (hours)">{num('max_age_hours')}</Field>
              <Field id={`${p}-scan_interval_minutes`} label="Scan interval (minutes)">{num('scan_interval_minutes')}</Field>
            </div>
            {spec.extra?.(d, put)}
          </section>
        </div>
        <StatusPanel spec={spec} status={d.status} grabs={d.grabs} />
      </div>
      </FoldDetails>
      {showPreview && (
        <Modal title="Preview" testid={`${p}-preview-modal`} onClose={() => setShowPreview(false)}
          footer={<button type="button" className="tve-glass lp-focus" style={glassBtn} onClick={() => setShowPreview(false)}>Close</button>}>
          <PreviewList spec={spec} preview={preview} />
        </Modal>
      )}
    </div>
  );
}
