/** v253 Settings > Automation > Anticipated (prod's anticipated watchlist, native): every few hours the top anticipated
 * shows (TV Add, tv.db) and movies (the movie watchlist) on Trakt are added. Same layout as Genre roulette. Owner only;
 * changes and Run now need the signed-in owner. Settings save as they change. */
import { useState } from 'react';
import { FONT } from '@/components/start/StartUI';
import { Select, Toggle, primaryBtn, tvEditCss } from '@/components/library/TvEdit';
import { ADD_MONITOR, type MonitorOption } from '@/components/library/tvCalendarApi';
import { Field, NumField, Stepper, grCss, when } from './GenreRouletteSettings';
import { loadAn, loadAnLive, runAn, saveAn, type AnGroup, type AnPatch, type AnSettings, type AnView, type Kind } from './anticipatedApi';
import { FoldDetails, FoldTitle, onFoldBarClick } from './AutomationFold';
import { W50, W70 } from '@/theme/tokens';
import { RED, W95, arr, isObj, panel, pill } from './automationStyles';
import { Languages, Rule, ScheduleSection, StatusPanel, normHistory, useTraktAdder } from './traktAdder';
import { CardLoading } from './CardLoading';

const css = '@media (max-width:599px){.an-rules{grid-template-columns:minmax(0,1fr)!important}}';
const NAMES: Record<Kind, string> = { shows: 'Shows', movies: 'Movies' };

function GroupSettings({ kind, g, d, put }: { kind: Kind; g: AnGroup; d: AnView; put: (p: Partial<AnGroup>) => void }) {
  const p = `an-${kind}`;
  const profs = kind === 'shows' ? d.profiles : d.movie_profiles;
  const profileId = g.profile_id ?? profs.find(x => x.default)?.id ?? profs[0]?.id ?? null;
  const pathId = g.path_id ?? d.libraries[0]?.id ?? null;
  return (
    <section aria-label={NAMES[kind]} data-testid={p} style={{ ...panel, padding: 16, display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <Toggle id={`${p}-enabled`} on={g.enabled} onChange={v => put({ enabled: v })} label={NAMES[kind]} />
        <h3 style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>{NAMES[kind]}</h3>
      </div>
      <div className="gr-f3">
        <Field id={`${p}-limit`} label={`${NAMES[kind]} per run`}><Stepper id={`${p}-limit`} value={g.limit} min={1} max={40} onChange={v => put({ limit: v })} /></Field>
        <Field id={`${p}-profile`} label="Quality profile"><Select id={`${p}-profile`} value={profileId} options={profs.map(x => ({ id: x.id, label: x.name }))} onChange={v => put({ profile_id: v })} /></Field>
        <Field id={`${p}-page`} label="List page"><NumField id={`${p}-page`} value={g.page} onCommit={v => put({ page: v })} /></Field>
        {kind === 'shows' && <>
          <Field id={`${p}-library`} label="Library"><Select id={`${p}-library`} value={pathId} options={d.libraries.map(x => ({ id: x.id, label: x.name }))} onChange={v => put({ path_id: v })} /></Field>
          <Field id={`${p}-monitor`} label="Monitor"><Select id={`${p}-monitor`} value={g.monitor ?? 'all'} options={ADD_MONITOR} onChange={v => put({ monitor: v as MonitorOption })} /></Field>
        </>}
      </div>
      <Languages p="an" all={d.languages} picked={g.languages} onChange={languages => put({ languages })} />
      <div className="gr-f2 an-rules" style={{ columnGap: 24, rowGap: 0 }}>
        <Rule id={`${p}-search`} label="Search when added" on={g.search_on_add} onChange={v => put({ search_on_add: v })} />
        <Rule id={`${p}-unknown`} label="Allow unknown language" on={g.allow_unknown_language} onChange={v => put({ allow_unknown_language: v })} />
        <Rule id={`${p}-plex`} label={`Skip ${kind} in Plex`} on={g.skip_plex} onChange={v => put({ skip_plex: v })} />
        <Rule id={`${p}-unreadable`} label={"Skip the run if Plex can't be read"} on={g.skip_if_plex_unreadable} onChange={v => put({ skip_if_plex_unreadable: v })} />
        {kind === 'shows' && <Rule id={`${p}-tvdb`} label="Skip shows without a TVDB ID" on={!!g.require_tvdb} onChange={v => put({ require_tvdb: v })} />}
        <Rule id={`${p}-readd`} label={`Don't re-add removed ${kind}`} on={g.no_readd} onChange={v => put({ no_readd: v })} />
      </div>
    </section>
  );
}

/** A view missing its settings, either group or its status is a failed load ("Couldn't load"), never a crash;
 * list fields that aren't arrays read as empty (like Genre roulette's normGr). */
export function normAn(v: unknown): AnView | null {
  if (!isObj(v) || !isObj(v.settings) || !isObj(v.status) || !isObj(v.settings.shows) || !isObj(v.settings.movies)) return null;
  const d = v as unknown as AnView;
  const g = (x: AnGroup): AnGroup => ({ ...x, languages: arr(x.languages) });
  return { ...d, profiles: arr(d.profiles), movie_profiles: arr(d.movie_profiles), libraries: arr(d.libraries),
    monitor: arr(d.monitor), languages: arr(d.languages), history: normHistory(d.history),
    settings: { ...d.settings, shows: g(d.settings.shows), movies: g(d.settings.movies) } };
}

const apply = (s: AnSettings, patch: AnPatch): AnSettings =>
  ({ ...s, ...patch, shows: { ...s.shows, ...patch.shows }, movies: { ...s.movies, ...patch.movies } });

export function AnticipatedSettings({ wide = true }: { wide?: boolean } = {}) {
  const { d, failed, error, put, run } = useTraktAdder({ load: loadAn, loadLive: loadAnLive, save: saveAn, start: runAn, norm: normAn, apply });
  const [open, setOpen] = useState(false);

  if (failed) return <div role="alert" style={{ ...panel, height: 120, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, color: W50 }}>{"Couldn't load"}</div>;
  if (!d) return <CardLoading />;
  const s = d.settings;
  const running = d.status.running;
  const sub = d.status.next_run && d.status.enabled ? `Next run ${when(new Date(d.status.next_run * 1000))}` : '';

  return (
    <div data-testid="anticipated" data-open={open ? 'true' : 'false'} style={{ display: 'flex', flexDirection: 'column', gap: 16, fontFamily: FONT, color: W95, padding: wide ? 0 : '8px 16px 24px' }}>
      <style>{tvEditCss}{grCss}{css}</style>
      <section className="gr-head" aria-label="Anticipated" onClick={e => onFoldBarClick(e, () => setOpen(v => !v))} style={{ ...panel, display: 'flex', alignItems: 'center', gap: 16, padding: '12px 16px', minHeight: 64 }}>
        <FoldTitle id="an-fold" controls="an-details" open={open} onToggle={() => setOpen(v => !v)}>
          <h3 id="an-fold-title" style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>Anticipated</h3>
          {sub && <span data-testid="an-sub" style={{ fontSize: 12, color: W70 }}>{sub}</span>}
        </FoldTitle>
        <div className="gr-actions" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button type="button" className="tve-primary lp-focus" data-testid="an-run" disabled={running} onClick={run}
            style={{ ...primaryBtn(!running), ...pill }}>{running ? 'Running' : 'Run now'}</button>
        </div>
      </section>
      {error && <div role="alert" style={{ fontSize: 13, color: RED }}>{error}</div>}
      <FoldDetails id="an-details" labelledBy="an-fold-title" open={open}>
      <div className="gr-grid gr-hgrid">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          <ScheduleSection p="an" s={s} put={put} />
          {(['shows', 'movies'] as Kind[]).map(k => (
            <GroupSettings key={k} kind={k} g={s[k]} d={d} put={p => put({ [k]: p })} />
          ))}
        </div>
        <StatusPanel p="an" status={d.status} history={d.history} error={d.status.last_result?.error}
          results={[['Shows', d.status.last_result?.shows ?? null], ['Movies', d.status.last_result?.movies ?? null]]} />
      </div>
      </FoldDetails>
    </div>
  );
}
