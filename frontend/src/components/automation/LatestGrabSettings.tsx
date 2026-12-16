/** Settings > Automation > Latest auto-grab (Dec 16: prod's latest_auto_grab, native): new movies on the trackers
 * with many seeders, grabbed when Plex doesn't have them. The server lists one page per tracker per scan, through the
 * tracker guard (app/automation/latest_grab.py). The release filters choose what it grabs (the owner: "if the user
 * wants the latest hot 4K Remuxes they can just enable that. Or if they just want web-dl 1080p"); the defaults are the
 * original's standard rule. */
import { Toggle } from '@/components/library/TvEdit';
import { W50, W70 } from '@/theme/tokens';
import { group } from './automationStyles';
import { Chip, Field, NumField } from './GenreRouletteSettings';
import { AutoGrabCard, type AutoGrabSpec } from './AutoGrabCard';
import type { AgSettings, AgView } from './autoGrabApi';

// app/automation/latest_grab.py RESOLUTIONS, SOURCES and DEFAULTS
const RESOLUTIONS = ['720p', '1080p', '2160p'];
const SOURCES = ['WEB-DL', 'WEBRip', 'BluRay', 'Remux'];
type Filters = { resolutions: string[]; sources: string[]; x265: boolean; english_only: boolean };
const STANDARD: Filters = { resolutions: ['720p', '1080p'], sources: ['WEB-DL', 'WEBRip', 'BluRay'], x265: false, english_only: true };
/** One tap to the common choices; the chips below fine-tune. */
const PICKS: { id: string; label: string; f: Filters }[] = [
  { id: 'standard', label: 'Standard 720p/1080p', f: STANDARD },
  { id: 'web1080', label: '1080p WEB-DL', f: { resolutions: ['1080p'], sources: ['WEB-DL'], x265: false, english_only: true } },
  { id: 'remux4k', label: '4K Remux', f: { resolutions: ['2160p'], sources: ['Remux'], x265: true, english_only: true } },
];

const list = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []);
const same = (a: string[], b: string[]) => a.length === b.length && a.every(x => b.includes(x));

function ReleaseFilters({ d, put }: { d: AgView; put: (patch: Partial<AgSettings>) => void }) {
  const s = d.settings;
  const res = list(s.resolutions);
  const src = list(s.sources);
  const flip = (key: 'resolutions' | 'sources', all: string[], cur: string[], v: string) => {
    const next = cur.includes(v) ? cur.filter(x => x !== v) : [...cur, v];
    if (next.length) put({ [key]: all.filter(x => next.includes(x)) });      // at least one stays chosen
  };
  const picked = PICKS.find(k => same(k.f.resolutions, res) && same(k.f.sources, src) && k.f.x265 === !!s.x265 && k.f.english_only === !!s.english_only);
  return (
    <div data-testid="lg-filters" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div>
        <h4 style={group}>Quick picks</h4>
        <div role="group" aria-label="Quick picks" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {PICKS.map(k => <Chip key={k.id} name={k.label} state={picked?.id === k.id ? 'on' : 'off'} onClick={() => put({ ...k.f })} />)}
        </div>
      </div>
      <div>
        <h4 style={group}>Resolution</h4>
        <div role="group" aria-label="Resolution" data-testid="lg-resolutions" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {RESOLUTIONS.map(r => <Chip key={r} name={r} state={res.includes(r) ? 'on' : 'off'} onClick={() => flip('resolutions', RESOLUTIONS, res, r)} />)}
        </div>
        {res.includes('2160p') && d.has_4k_library === false && (
          <p data-testid="lg-needs-4k" style={{ margin: '8px 0 0', fontSize: 13, color: W70 }}>
            2160p needs the 4K Plex library, chosen in 4K Remux auto-grab, so Luma can tell which 4K movies you already have.
          </p>
        )}
      </div>
      <div>
        <h4 style={group}>Source</h4>
        <div role="group" aria-label="Source" data-testid="lg-sources" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {SOURCES.map(x => <Chip key={x} name={x} state={src.includes(x) ? 'on' : 'off'} onClick={() => flip('sources', SOURCES, src, x)} />)}
        </div>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, fontSize: 14 }}>
          <span>Allow x265 / HEVC<span style={{ display: 'block', fontSize: 12, color: W50 }}>Most 4K remuxes are HEVC</span></span>
          <Toggle id="lg-x265" on={!!s.x265} onChange={v => put({ x265: v })} label="Allow x265 / HEVC" />
        </label>
        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, fontSize: 14 }}>
          <span>English only<span style={{ display: 'block', fontSize: 12, color: W50 }}>Skips releases tagged with another language, MULTi or DUAL</span></span>
          <Toggle id="lg-english_only" on={!!s.english_only} onChange={v => put({ english_only: v })} label="English only" />
        </label>
      </div>
      <Field id="lg-max_size_gb" label="Largest release (GB, 0 for any size)">
        <NumField id="lg-max_size_gb" value={Number(s.max_size_gb ?? 0)} onCommit={v => put({ max_size_gb: Math.max(0, Math.min(500, v)) })} />
      </Field>
    </div>
  );
}

export const LATEST_GRAB: AutoGrabSpec = {
  prefix: 'lg', testid: 'latest-grab', title: 'Latest auto-grab', url: '/api/settings/automation/latest-grab',
  // app/automation/latest_grab.py LIMITS: 15 minutes at the shortest, gentle on the trackers
  limits: { min_seeders: [1, 5000], max_age_hours: [1, 168], scan_interval_minutes: [15, 240] },
  defaults: { enabled: false, min_seeders: 200, max_age_hours: 24, scan_interval_minutes: 15, ...STANDARD, max_size_gb: 0 },
  extra: (d, put) => <ReleaseFilters d={d} put={put} />,
  owned: r => ['in Plex', r.skipped_in_plex ?? 0],
  none: 'No new releases with that many seeders',
};

export function LatestGrabSettings({ wide = true }: { wide?: boolean } = {}) {
  return <AutoGrabCard spec={LATEST_GRAB} wide={wide} />;
}
