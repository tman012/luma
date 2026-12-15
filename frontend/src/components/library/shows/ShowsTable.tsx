/** TV shows on a computer: every library show in one table to search, filter, sort and edit, one show or many at once,
 * the way Sonarr's series list works (Luma's own code). No pictures. Saving never searches, except a bookmark turned on. */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { FONT } from '@/components/start/StartUI';
import { SAVE_FAILED } from '@/utils/messages';
import { EditSeriesModal, Modal, NEW_SEASONS, Row, SERIES_TYPES, Select, field, glassBtn, primaryBtn, tvEditCss } from '../TvEdit';
import { MonitorFlag, monitorFlagCss } from '../TvMonitorFlag';
import { useMonitorSearch } from '../TvMonitorSearch';
import { sortKey } from '../TvSeries';
import {
  MONITOR_OPTIONS, bulkEditShows, loadProfiles, setSeriesMonitored, type BulkChanges, type MonitorOption, type Profile, type SeriesType,
} from '../tvCalendarApi';
import { showLabel, type Show } from '../tvLibraryApi';
import { Check, PickedBar, showsCss, someOf, usePicking } from './picking';

const COLUMNS = '20px 28px minmax(180px, 2.4fr) minmax(90px, 1fr) minmax(110px, 1fr) minmax(80px, .7fr) minmax(110px, 1.2fr) minmax(120px, 1fr) 60px';
const missing = (s: Show) => Math.max(0, (s.aired ?? 0) - (s.have ?? 0));
const typeLabel = (t?: string | null) => SERIES_TYPES.find(o => o.id === t)?.label ?? '';

export const SHOW_FILTERS = [
  { id: 'all', label: 'All shows', keep: () => true },
  { id: 'monitored', label: 'Monitored', keep: (s: Show) => s.monitored },
  { id: 'unmonitored', label: 'Unmonitored', keep: (s: Show) => !s.monitored },
  { id: 'continuing', label: 'Continuing', keep: (s: Show) => !!s.continuing },
  { id: 'ended', label: 'Ended', keep: (s: Show) => !s.continuing },
  { id: 'missing', label: 'Missing episodes', keep: (s: Show) => missing(s) > 0 },
] as const;
type FilterId = typeof SHOW_FILTERS[number]['id'];

const SORTS = [
  { id: 'title', label: 'Title', by: (s: Show) => sortKey(s.title) },
  { id: 'status', label: 'Status', by: (s: Show) => s.status ?? '' },
  { id: 'profile', label: 'Quality profile', by: (s: Show, names: Map<number, string>) => names.get(s.profile_id ?? 0) ?? '' },
  { id: 'type', label: 'Type', by: (s: Show) => typeLabel(s.series_type) },
  { id: 'folder', label: 'Library', by: (s: Show) => s.path_name },
  { id: 'missing', label: 'Episodes', by: missing },
] as const;
type Sort = { id: typeof SORTS[number]['id']; down: boolean };

export function ShowsTable({ shows, say, onOpen, onChanged, actions }: {
  shows: Show[] | null; say: (msg: string) => void; onOpen: (s: Show) => void; onChanged: () => void;
  /** Add series and the like, at the end of the toolbar */
  actions?: ReactNode;
}) {
  const [text, setText] = useState('');
  const [filter, setFilter] = useState<FilterId>('all');
  const [sort, setSort] = useState<Sort>({ id: 'title', down: false });
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [editing, setEditing] = useState<Show | null>(null);
  const [bulk, setBulk] = useState(false);
  // a bookmark flips at once; the server's answer wins
  const [flips, setFlips] = useState<Record<number, boolean>>({});
  const [onSearch, searchAsk] = useMonitorSearch(say);
  useEffect(() => {
    let live = true;
    void loadProfiles().then(r => { if (!live) return; if (r.ok) setProfiles(r.data.profiles); else say("Couldn't load quality profiles"); });
    return () => { live = false; };
    // once, when the table opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => setFlips({}), [shows]);

  const names = useMemo(() => new Map(profiles.map(p => [p.id, p.name])), [profiles]);
  const rows = useMemo(() => {
    const q = sortKey(text);
    const keep = SHOW_FILTERS.find(f => f.id === filter)!.keep;
    const by = SORTS.find(c => c.id === sort.id)!.by;
    const cmp = (a: string | number, b: string | number) => (a < b ? -1 : a > b ? 1 : 0);
    return (shows ?? []).filter(s => keep(s) && (!q || sortKey(s.title).includes(q)))
      .sort((a, b) => (sort.down ? -1 : 1) * cmp(by(a, names), by(b, names)) || cmp(sortKey(a.title), sortKey(b.title)));
  }, [shows, text, filter, sort, names]);
  const ids = rows.map(s => s.id);
  const { picked, pick, pickAll, clear } = usePicking(ids);

  const flip = async (id: number, on: boolean) => {
    setFlips(f => ({ ...f, [id]: on }));
    const r = await setSeriesMonitored(id, on);
    if (!r.ok) { setFlips(f => ({ ...f, [id]: !on })); say(SAVE_FAILED); return; }
    onSearch(id, null, r.data.search);
    onChanged();
  };

  return (
    <div data-testid="shows" style={{ display: 'flex', flexDirection: 'column', gap: 16, fontFamily: FONT }}>
      <style>{tvEditCss + monitorFlagCss + showsCss}</style>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <input type="search" className="tve-in" data-testid="shows-search" aria-label="Find a show" placeholder="Find a show" value={text}
          onChange={e => setText(e.target.value)} style={{ ...field, width: 260, colorScheme: 'dark' }} />
        <div style={{ width: 190 }}>
          <span id="shows-filter-label" hidden>Filter</span>
          <Select id="shows-filter" value={filter} options={SHOW_FILTERS.map(({ id, label }) => ({ id, label }))} onChange={setFilter} />
        </div>
        <span data-testid="shows-count" style={{ flex: 1, fontSize: 13, color: 'rgba(255,255,255,0.5)' }}>
          {shows ? `${rows.length} ${rows.length === 1 ? 'show' : 'shows'}` : ''}
        </span>
        {actions}
      </div>

      {shows === null ? <div data-testid="shows-loading" aria-busy="true" className="shows-card" style={{ height: 480 }} /> : (
        <div role="table" aria-label="TV shows" className="shows-card">
          <div role="row" className="shows-row shows-head" style={{ gridTemplateColumns: COLUMNS, minHeight: 44 }}>
            <Check state={someOf(picked, ids)} label="Select all" testid="shows-check-all" onChange={on => pickAll(ids, on)} />
            <span />
            {SORTS.map(c => (
              <span key={c.id} role="columnheader" aria-sort={sort.id !== c.id ? undefined : sort.down ? 'descending' : 'ascending'}>
                <button type="button" className="lp-focus shows-text" data-testid={`shows-sort-${c.id}`}
                  onClick={() => setSort(s => (s.id === c.id ? { id: c.id, down: !s.down } : { id: c.id, down: c.id === 'missing' }))}>
                  {c.label}{sort.id === c.id && (sort.down ? ' ↓' : ' ↑')}
                </button>
              </span>
            ))}
            <span />
          </div>
          {rows.map(s => {
            const on = picked.has(s.id);
            const aired = s.aired ?? 0;
            const have = aired - missing(s);
            return (
              <div key={s.id} role="row" className="shows-row" data-testid="shows-row" data-show-id={s.id} data-picked={on || undefined}
                style={{ gridTemplateColumns: COLUMNS, minHeight: 48 }}>
                <Check state={on} label={s.title} testid="shows-check" onChange={(v, range) => pick(s.id, v, range)} />
                <MonitorFlag on={flips[s.id] ?? s.monitored} title={s.title} testid="shows-monitored" onChange={v => void flip(s.id, v)} />
                <span role="cell" style={{ display: 'flex' }}>
                  <button type="button" className="lp-focus shows-text shows-title shows-cut" data-testid="shows-open" title={showLabel(s)} onClick={() => onOpen(s)}>{showLabel(s)}</button>
                </span>
                <span role="cell" className="shows-cut">{s.continuing ? 'Continuing' : s.status || ''}</span>
                <span role="cell" className="shows-cut">{names.get(s.profile_id ?? 0) ?? ''}</span>
                <span role="cell" className="shows-cut">{typeLabel(s.series_type)}</span>
                <span role="cell" className="shows-cut" title={s.folder}>{s.path_name}</span>
                <span role="cell" style={{ display: 'flex', flexDirection: 'column', gap: 5, fontSize: 12 }}>
                  <span>{`${have} of ${aired}`}</span>
                  <span className="shows-bar"><span style={{ width: aired ? `${(have / aired) * 100}%` : 0,
                    background: have < aired ? '#ef4444' : s.continuing ? '#3b82f6' : '#22c55e' }} /></span>
                </span>
                <button type="button" className="lp-focus tve-glass" data-testid="shows-edit" aria-label={`Edit ${s.title}`} onClick={() => setEditing(s)}
                  style={{ ...glassBtn, height: 32, padding: '0 12px', fontSize: 13 }}>Edit</button>
              </div>
            );
          })}
          {!rows.length && <div data-testid="shows-empty" style={{ padding: 40, textAlign: 'center', fontSize: 15, color: 'rgba(255,255,255,0.5)' }}>No shows</div>}
        </div>
      )}

      <PickedBar count={picked.size} onClear={clear}>
        <button type="button" className="lp-focus tve-primary" data-testid="shows-bulk-edit" onClick={() => setBulk(true)} style={primaryBtn(true)}>Edit</button>
      </PickedBar>
      {bulk && (
        <BulkEdit ids={[...picked]} profiles={profiles} onClose={() => setBulk(false)}
          onSaved={n => { setBulk(false); clear(); say(`Saved ${n} ${n === 1 ? 'show' : 'shows'}`); onChanged(); }} />
      )}
      {editing && (
        <EditSeriesModal seriesId={editing.id} title={editing.title} onClose={() => setEditing(null)} onSaved={onChanged} onDeleted={onChanged} />
      )}
      {searchAsk}
    </div>
  );
}

// ---------------------------------------------------------------- several shows at once

const KEEP = { id: '' as const, label: 'No change' };
const YES_NO = [KEEP, { id: 'yes' as const, label: 'Yes' }, { id: 'no' as const, label: 'No' }];
type Draft = {
  monitored: '' | 'yes' | 'no'; monitor: '' | MonitorOption; newSeasons: '' | 'all' | 'none';
  profile: '' | number; type: '' | SeriesType; folder: '' | 'yes' | 'no';
};

/** Only what was changed. */
export const bulkChanges = (d: Draft): BulkChanges => ({
  ...(d.monitored && { monitored: d.monitored === 'yes' }), ...(d.monitor && { monitor: d.monitor }),
  ...(d.newSeasons && { monitor_new_seasons: d.newSeasons }), ...(d.profile !== '' && { profile_id: d.profile }),
  ...(d.type && { series_type: d.type }), ...(d.folder && { season_folder: d.folder === 'yes' }),
});

function BulkEdit({ ids, profiles, onClose, onSaved }: {
  ids: number[]; profiles: Profile[]; onClose: () => void; onSaved: (updated: number) => void;
}) {
  const [d, setD] = useState<Draft>({ monitored: '', monitor: '', newSeasons: '', profile: '', type: '', folder: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = <K extends keyof Draft>(k: K) => (v: Draft[K]) => setD(x => ({ ...x, [k]: v }));
  const changes = bulkChanges(d);
  const ready = Object.keys(changes).length > 0 && !busy;
  const count = `${ids.length} ${ids.length === 1 ? 'show' : 'shows'}`;
  const save = async () => {
    setBusy(true); setError('');
    const r = await bulkEditShows(ids, changes);
    setBusy(false);
    if (r.ok) onSaved(r.data.updated); else setError(SAVE_FAILED);
  };
  return (
    <Modal title={`Edit ${count}`} testid="shows-bulk" onClose={onClose} footer={(
      <>
        <span role="alert" style={{ flex: 1, fontSize: 13, color: '#ef4444' }}>{error}</span>
        <button type="button" className="lp-focus tve-glass" onClick={onClose} style={glassBtn}>Cancel</button>
        <button type="button" className="lp-focus tve-primary" data-testid="shows-bulk-save" disabled={!ready} onClick={() => void save()}
          style={primaryBtn(ready)}>{`Save ${count}`}</button>
      </>
    )}>
      <Row label="Monitored" id="bulk-monitored"><Select id="bulk-monitored" value={d.monitored} options={YES_NO} onChange={set('monitored')} /></Row>
      <Row label="Monitor episodes" id="bulk-monitor">
        <Select id="bulk-monitor" value={d.monitor} options={[KEEP, ...MONITOR_OPTIONS]} onChange={set('monitor')} />
      </Row>
      <Row label="Monitor new seasons" id="bulk-new-seasons">
        <Select id="bulk-new-seasons" value={d.newSeasons} options={[KEEP, ...NEW_SEASONS]} onChange={set('newSeasons')} />
      </Row>
      <Row label="Quality profile" id="bulk-profile">
        <Select<'' | number> id="bulk-profile" value={d.profile} options={[KEEP, ...profiles.map(p => ({ id: p.id, label: p.name }))]} onChange={set('profile')} />
      </Row>
      <Row label="Series type" id="bulk-type"><Select id="bulk-type" value={d.type} options={[KEEP, ...SERIES_TYPES]} onChange={set('type')} /></Row>
      <Row label="Season folders" id="bulk-folder"><Select id="bulk-folder" value={d.folder} options={YES_NO} onChange={set('folder')} /></Row>
    </Modal>
  );
}
