/** v279 Settings > Automation > Trending TV (prod's trending TV watchlist, native): every few hours Trakt's
 * trending shows are added through TV Add (tv.db). Same layout as Anticipated / Genre roulette. Owner only;
 * changes and Run now need the signed-in owner. Settings save as they change. */
import { useState } from 'react';
import { FONT } from '@/components/start/StartUI';
import { Select, Toggle, primaryBtn, tvEditCss } from '@/components/library/TvEdit';
import { ADD_MONITOR, type MonitorOption } from '@/components/library/tvCalendarApi';
import { Field, NumField, Stepper, grCss, when } from './GenreRouletteSettings';
import { loadTtv, loadTtvLive, runTtv, saveTtv, type TtvPatch, type TtvSettings, type TtvView } from './trendingTvApi';
import { FoldDetails, FoldTitle, onFoldBarClick } from './AutomationFold';
import { W50, W70 } from '@/theme/tokens';
import { RED, W95, arr, isObj, panel, pill } from './automationStyles';
import { Languages, Rule, ScheduleSection, StatusPanel, normHistory, useTraktAdder } from './traktAdder';
import { CardLoading } from './CardLoading';

const css = '@media (max-width:599px){.ttv-rules{grid-template-columns:minmax(0,1fr)!important}}';

/** The server's defaults (app/automation/ttv.py defaults()); a field missing from a reply falls back to these. */
export const TTV_DEFAULTS: TtvSettings = {
  enabled: false, limit: 10, profile_id: null, search_on_add: true, languages: ['en'], allow_unknown_language: true,
  skip_plex: true, skip_if_plex_unreadable: true, no_readd: true, page: 1, path_id: null, monitor: 'all', require_tvdb: true,
  one_season_only: true, interval_hours: 2, when_busy: 'skip', history_kept: 200,
};
const known = (o: Record<string, unknown>) => Object.fromEntries(Object.entries(o).filter(([k, x]) => x !== undefined && (x !== null || k === 'profile_id' || k === 'path_id')));

export function normTtv(v: unknown): TtvView | null {
  if (!isObj(v) || !isObj(v.settings) || !isObj(v.status)) return null;
  const d = v as unknown as TtvView;
  const settings = { ...TTV_DEFAULTS, ...known(d.settings as unknown as Record<string, unknown>) } as TtvSettings;
  return { ...d, profiles: arr(d.profiles), libraries: arr(d.libraries), monitor: arr(d.monitor),
    languages: arr(d.languages), history: normHistory(d.history),
    settings: { ...settings, languages: arr(settings.languages) } };
}

const apply = (s: TtvSettings, patch: TtvPatch): TtvSettings => ({ ...s, ...patch });

export function TrendingTvSettings({ wide = true }: { wide?: boolean } = {}) {
  const { d, failed, error, put, run } = useTraktAdder({ load: loadTtv, loadLive: loadTtvLive, save: saveTtv, start: runTtv, norm: normTtv, apply });
  const [open, setOpen] = useState(false);

  if (failed) return <div role="alert" style={{ ...panel, height: 120, display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15, color: W50 }}>{"Couldn't load"}</div>;
  if (!d) return <CardLoading />;
  const s = d.settings;
  const running = d.status.running;
  const sub = d.status.next_run && d.status.enabled ? `Next run ${when(new Date(d.status.next_run * 1000))}` : '';
  const profileId = s.profile_id ?? d.profiles.find(x => x.default)?.id ?? d.profiles[0]?.id ?? null;
  const pathId = s.path_id ?? d.libraries[0]?.id ?? null;

  return (
    <div data-testid="trending-tv" data-open={open ? 'true' : 'false'} style={{ display: 'flex', flexDirection: 'column', gap: 16, fontFamily: FONT, color: W95, padding: wide ? 0 : '8px 16px 24px' }}>
      <style>{tvEditCss}{grCss}{css}</style>
      <section className="gr-head" aria-label="Trending TV" onClick={e => onFoldBarClick(e, () => setOpen(v => !v))} style={{ ...panel, display: 'flex', alignItems: 'center', gap: 16, padding: '12px 16px', minHeight: 64 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flex: 1, minWidth: 0 }}>
          <Toggle id="ttv-enabled" on={s.enabled} onChange={v => put({ enabled: v })} label="Trending TV" />
          <FoldTitle id="ttv-fold" controls="ttv-details" open={open} onToggle={() => setOpen(v => !v)}>
            <h3 id="ttv-fold-title" style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>Trending TV</h3>
            {sub && <span data-testid="ttv-sub" style={{ fontSize: 12, color: W70 }}>{sub}</span>}
          </FoldTitle>
        </div>
        <div className="gr-actions" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button type="button" className="tve-primary lp-focus" data-testid="ttv-run" disabled={running} onClick={run}
            style={{ ...primaryBtn(!running), ...pill }}>{running ? 'Running' : 'Run now'}</button>
        </div>
      </section>
      {error && <div role="alert" style={{ fontSize: 13, color: RED }}>{error}</div>}
      <FoldDetails id="ttv-details" labelledBy="ttv-fold-title" open={open}>
      <div className="gr-grid gr-hgrid">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          <ScheduleSection p="ttv" s={s} put={put} />
          <section aria-label="Shows" data-testid="ttv-shows" style={{ ...panel, padding: 16, display: 'flex', flexDirection: 'column', gap: 18 }}>
            <div className="gr-f3">
              <Field id="ttv-limit" label="Shows per run"><Stepper id="ttv-limit" value={s.limit} min={1} max={40} onChange={v => put({ limit: v })} /></Field>
              <Field id="ttv-profile" label="Quality profile"><Select id="ttv-profile" value={profileId} options={d.profiles.map(x => ({ id: x.id, label: x.name }))} onChange={v => put({ profile_id: v })} /></Field>
              <Field id="ttv-page" label="List page"><NumField id="ttv-page" value={s.page} onCommit={v => put({ page: v })} /></Field>
              <Field id="ttv-library" label="Library"><Select id="ttv-library" value={pathId} options={d.libraries.map(x => ({ id: x.id, label: x.name }))} onChange={v => put({ path_id: v })} /></Field>
              <Field id="ttv-monitor" label="Monitor"><Select id="ttv-monitor" value={s.monitor ?? 'all'} options={ADD_MONITOR} onChange={v => put({ monitor: v as MonitorOption })} /></Field>
            </div>
            <Languages p="ttv" all={d.languages} picked={s.languages} onChange={languages => put({ languages })} />
            <div className="gr-f2 ttv-rules" style={{ columnGap: 24, rowGap: 0 }}>
              <Rule id="ttv-search" label="Search when added" on={s.search_on_add} onChange={v => put({ search_on_add: v })} />
              <Rule id="ttv-one-season" label="One season only" on={s.one_season_only} onChange={v => put({ one_season_only: v })} />
              <Rule id="ttv-unknown" label="Allow unknown language" on={s.allow_unknown_language} onChange={v => put({ allow_unknown_language: v })} />
              <Rule id="ttv-plex" label="Skip shows in Plex" on={s.skip_plex} onChange={v => put({ skip_plex: v })} />
              <Rule id="ttv-unreadable" label={"Skip the run if Plex can't be read"} on={s.skip_if_plex_unreadable} onChange={v => put({ skip_if_plex_unreadable: v })} />
              <Rule id="ttv-tvdb" label="Skip shows without a TVDB ID" on={s.require_tvdb} onChange={v => put({ require_tvdb: v })} />
              <Rule id="ttv-readd" label="Don't re-add removed shows" on={s.no_readd} onChange={v => put({ no_readd: v })} />
            </div>
          </section>
        </div>
        <StatusPanel p="ttv" status={d.status} history={d.history} error={d.status.last_result?.error}
          results={[['Shows', d.status.last_result]]} />
      </div>
      </FoldDetails>
    </div>
  );
}
