/** One show on a computer: its settings at a glance, and its seasons and episodes to monitor (one, a range or a whole
 * season), search and pick a release for. The way Sonarr's series page works (Luma's own code), without pictures.
 * The phone's page is TvSeriesDetail; both run on useShowPage. */
import { useEffect, useState } from 'react';
import { FONT } from '@/components/start/StartUI';
import { EditSeriesModal, Modal, SERIES_TYPES, glassBtn, primaryBtn, tvEditCss } from '../TvEdit';
import { MonitorFlag, monitorFlagCss } from '../TvMonitorFlag';
import { DETAIL_STATE_COLOR, DETAIL_STATE_WORD, IconBtn, airET, bytes, code, detailCss, seasonName } from '../TvSeriesDetail';
import { releaseKey, targetKey, useReleases, useShowPage } from '../tvShowData';
import type { DetailEpisode, DetailView, SearchTarget } from '../tvCalendarApi';
import { showLabel } from '../tvLibraryApi';
import { Check, PickedBar, showsCss, someOf, usePicking } from './picking';

const W50 = 'rgba(255,255,255,0.5)';
const W95 = 'rgba(255,255,255,0.95)';
const EPISODES = '20px 28px 32px minmax(0, 1fr) 190px 150px 100px 80px';
const RELEASES = 'minmax(0, 1fr) 120px 80px 70px 100px 84px';

export function ShowPage({ seriesId, say, onBack, onChanged, backLabel = 'All shows' }: {
  seriesId: number; say: (msg: string) => void; onBack: () => void; onChanged: () => void; backLabel?: string;
}) {
  const show = useShowPage(seriesId, say, onChanged);
  const { view } = show;
  // null: only the newest season
  const [open, setOpen] = useState<Set<number> | null>(null);
  const [editing, setEditing] = useState(false);
  const [picker, setPicker] = useState<{ target: SearchTarget; title: string } | null>(null);
  useEffect(() => setOpen(null), [seriesId]);
  const opened = open ?? new Set(view ? [view.seasons.find(s => s.season > 0)?.season ?? view.seasons[0]?.season] : []);
  const episodes = (n: number) => (view?.episodes ?? []).filter(e => e.season === n).sort((a, b) => b.episode - a.episode);
  const picking = usePicking((view?.seasons ?? []).flatMap(s => episodes(s.season).map(e => e.id)));
  const mark = async (on: boolean) => { if (await show.monitorEpisodes([...picking.picked], on)) picking.clear(); };
  const toggle = (n: number) => setOpen(() => { const s = new Set(opened); if (s.has(n)) s.delete(n); else s.add(n); return s as Set<number>; });

  const searches = (target: SearchTarget, label: string) => (
    <span style={{ display: 'flex', justifyContent: 'flex-end' }}>
      <IconBtn kind="search" label={`Search ${label}`} testid="show-search" busy={show.busy.has(targetKey(target))} onClick={() => void show.search(target, label)} />
      <IconBtn kind="interactive" label={`Choose a release for ${label}`} testid="show-releases"
        onClick={() => setPicker({ target, title: `${view!.title} · ${label}` })} />
    </span>
  );

  return (
    <div data-testid="show-page" style={{ display: 'flex', flexDirection: 'column', gap: 16, fontFamily: FONT }}>
      <style>{tvEditCss + monitorFlagCss + detailCss + showsCss}</style>
      <button type="button" className="lp-focus shows-text" data-testid="show-back" onClick={onBack}
        style={{ alignSelf: 'flex-start', fontSize: 14, fontWeight: 600, color: '#60a5fa' }}>‹ {backLabel}</button>
      {show.failed ? <div role="alert" style={{ fontSize: 15 }}>{"Couldn't load"}</div>
        : !view ? <div aria-busy="true" className="shows-card" style={{ height: 320 }} /> : (
          <>
            <header style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <MonitorFlag on={view.monitored} title={view.title} testid="show-monitored" onChange={on => void show.monitorShow(on)} />
              <h3 data-testid="show-title" style={{ flex: 1, minWidth: 0, margin: 0, fontSize: 24, fontWeight: 600, color: W95, overflowWrap: 'anywhere' }}>{showLabel(view)}</h3>
              <button type="button" className="lp-focus tve-glass" data-testid="show-edit" onClick={() => setEditing(true)} style={glassBtn}>Edit</button>
            </header>
            <Facts view={view} />
            {view.seasons.map(s => {
              const list = episodes(s.season);
              const ids = list.map(e => e.id);
              const isOpen = opened.has(s.season);
              const label = seasonName(s.season);
              return (
                <section key={s.season} className="shows-card" data-testid="show-season" data-season={s.season}>
                  <div className="shows-row" style={{ gridTemplateColumns: '20px 28px minmax(0, 1fr) 80px', minHeight: 52 }}>
                    <Check state={ids.length > 0 && someOf(picking.picked, ids)} label={`Select ${label}`} testid="show-season-check" onChange={on => picking.pickAll(ids, on)} />
                    <MonitorFlag on={s.monitored} title={label} testid="show-season-monitored" onChange={on => void show.monitorSeason(s.season, on)} />
                    <button type="button" className="lp-focus shows-text" data-testid="show-season-toggle" aria-expanded={isOpen} onClick={() => toggle(s.season)}
                      style={{ display: 'flex', alignItems: 'baseline', gap: 12, height: 44, lineHeight: '44px' }}>
                      <span aria-hidden="true" style={{ width: 8, color: W50, transform: isOpen ? 'rotate(90deg)' : undefined }}>›</span>
                      <span style={{ fontSize: 16, fontWeight: 600, color: W95 }}>{label}</span>
                      <span data-testid="show-season-count" style={{ fontSize: 13, color: W50 }}>{[`${s.have} of ${s.total}`, s.size > 0 && bytes(s.size)].filter(Boolean).join(' · ')}</span>
                    </button>
                    {searches({ season: s.season }, label)}
                  </div>
                  {isOpen && list.map(e => (
                    <EpisodeRow key={e.id} e={e} picked={picking.picked.has(e.id)} onPick={(on, range) => picking.pick(e.id, on, range)}
                      onMonitor={on => void show.monitorEpisode(e.id, on)} searches={searches({ episode_id: e.id }, code(e.season, e.episode))} />
                  ))}
                </section>
              );
            })}
            <PickedBar count={picking.picked.size} onClear={picking.clear}>
              <button type="button" className="lp-focus tve-primary" data-testid="show-monitor-picked" onClick={() => void mark(true)} style={primaryBtn(true)}>Monitor</button>
              <button type="button" className="lp-focus tve-glass" data-testid="show-unmonitor-picked" onClick={() => void mark(false)} style={glassBtn}>Unmonitor</button>
            </PickedBar>
            {editing && (
              <EditSeriesModal seriesId={view.id} title={view.title} onClose={() => setEditing(false)} onSaved={show.changed}
                onDeleted={() => { onChanged(); onBack(); }} />
            )}
            {picker && <Releases seriesId={view.id} {...picker} onClose={() => setPicker(null)} onGrabbed={show.changed} />}
          </>
        )}
      {show.searchAsk}
    </div>
  );
}

function Facts({ view }: { view: DetailView }) {
  const facts: [string, string][] = [
    ['Status', view.status || ''], ['Network', view.network || ''], ['Quality profile', view.profile_name || 'None'],
    ['Type', SERIES_TYPES.find(t => t.id === view.series_type)?.label ?? ''], ['New seasons', view.monitor_new_seasons === 'all' ? 'Monitored' : 'Not monitored'],
    ['Episodes', `${view.have} of ${view.total}`], ['Size', bytes(view.size)], ['Path', view.path || ''],
  ];
  return (
    <dl data-testid="show-facts" style={{ margin: 0, display: 'flex', flexWrap: 'wrap', gap: '12px 32px' }}>
      {facts.filter(([, v]) => v).map(([k, v]) => (
        <div key={k} style={{ minWidth: 0 }}>
          <dt style={{ fontSize: 12, color: W50 }}>{k}</dt>
          <dd style={{ margin: '2px 0 0', fontSize: 14, fontWeight: 500, color: W95, overflowWrap: 'anywhere' }}>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function EpisodeRow({ e, picked, onPick, onMonitor, searches }: {
  e: DetailEpisode; picked: boolean; onPick: (on: boolean, range: boolean) => void; onMonitor: (on: boolean) => void; searches: React.ReactNode;
}) {
  const name = e.title || `Episode ${e.episode}`;
  return (
    <div className="shows-row" data-testid="show-episode" data-episode-id={e.id} data-picked={picked || undefined}
      style={{ gridTemplateColumns: EPISODES, minHeight: 44 }}>
      <Check state={picked} label={`${code(e.season, e.episode)} ${name}`} testid="show-episode-check" onChange={onPick} />
      <MonitorFlag on={e.monitored} title={name} testid="show-episode-monitored" onChange={onMonitor} />
      <span style={{ color: W50, fontVariantNumeric: 'tabular-nums' }}>{e.episode}</span>
      <span className="shows-cut" title={name} style={{ color: e.monitored ? W95 : W50 }}>{name}</span>
      <span className="shows-cut">{airET(e)}</span>
      <span className="shows-cut">{[e.quality, e.size ? bytes(e.size) : ''].filter(Boolean).join(' · ')}</span>
      <span className="shows-cut" style={{ color: DETAIL_STATE_COLOR[e.state] }}>{DETAIL_STATE_WORD[e.state]}</span>
      {searches}
    </div>
  );
}

/** Interactive search: every release found, why one was turned down, and Grab. */
function Releases({ seriesId, target, title, onClose, onGrabbed }: {
  seriesId: number; target: SearchTarget; title: string; onClose: () => void; onGrabbed: () => void;
}) {
  const { res, error, grabs, grab } = useReleases(seriesId, target, onGrabbed);
  const list = res?.releases ?? [];
  const note = (text: string) => <div role={error ? 'alert' : undefined} style={{ padding: 48, textAlign: 'center', fontSize: 15, color: W50 }}>{text}</div>;
  return (
    <Modal title={title} testid="show-release-list" width={1080} onClose={onClose} footer={(
      <>
        <span style={{ flex: 1, fontSize: 13, color: W50 }}>{res ? `${list.length} ${list.length === 1 ? 'release' : 'releases'}` : ''}</span>
        <button type="button" className="lp-focus tve-glass" onClick={onClose} style={glassBtn}>Close</button>
      </>
    )}>
      {error && !list.length ? note(error) : !res ? <div aria-busy="true">{note('Searching')}</div> : !list.length ? note('No releases') : (
        <div role="table" aria-label="Releases" className="shows-card">
          <div role="row" className="shows-row shows-head" style={{ gridTemplateColumns: RELEASES, minHeight: 36 }}>
            {['Release', 'Tracker', 'Size', 'Seeders', 'Quality'].map(h => <span key={h} role="columnheader">{h}</span>)}
            <span />
          </div>
          {list.map(r => {
            const k = releaseKey(r);
            const g = grabs[k] ?? {};
            const can = r.grabbable && !g.done && !g.busy;
            return (
              <div key={k} role="row" className="shows-row" data-testid="show-release" style={{ gridTemplateColumns: RELEASES, minHeight: 52, padding: '8px 12px 8px 16px', fontSize: 13 }}>
                <span role="cell" style={{ display: 'flex', flexDirection: 'column', gap: 2, overflowWrap: 'anywhere' }}>
                  <span style={{ color: W95 }}>{r.title}</span>
                  {r.rejections.length > 0 && <span style={{ fontSize: 12, color: r.grabbable ? '#f59e0b' : '#ef4444' }}>{r.rejections.join(' · ')}</span>}
                  {g.error && <span role="alert" style={{ fontSize: 12, color: '#ef4444' }}>{g.error}</span>}
                </span>
                <span role="cell" className="shows-cut">{r.tracker}</span>
                <span role="cell">{bytes(r.size)}</span>
                <span role="cell">{r.seeders}</span>
                <span role="cell" className="shows-cut">{r.quality_label || r.quality}</span>
                {res.grabs_allowed ? (
                  <button type="button" className="lp-focus tve-primary" data-testid="show-grab" aria-label={`Grab ${r.title}`} disabled={!can}
                    onClick={() => void grab(r, k)} style={{ ...primaryBtn(can), height: 32, padding: '0 12px', fontSize: 13 }}>{g.done ? 'Grabbed' : 'Grab'}</button>
                ) : <span />}
              </div>
            );
          })}
        </div>
      )}
    </Modal>
  );
}
