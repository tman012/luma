/** Settings > Automation > Latest auto-grab (Dec 16: prod's latest_auto_grab, native): new movies on the trackers
 * with many seeders, grabbed with a movie profile, when Plex doesn't have them. The server lists one page per tracker
 * per scan, through the tracker guard (app/automation/latest_grab.py). */
import { arr } from './automationStyles';
import { AutoGrabCard, type AutoGrabSpec } from './AutoGrabCard';

export const LATEST_GRAB: AutoGrabSpec = {
  prefix: 'lg', testid: 'latest-grab', title: 'Latest auto-grab', url: '/api/settings/automation/latest-grab',
  // app/automation/latest_grab.py LIMITS: 15 minutes at the shortest, gentle on the trackers
  limits: { min_seeders: [1, 5000], max_age_hours: [1, 168], scan_interval_minutes: [15, 240] },
  defaults: { enabled: false, min_seeders: 200, max_age_hours: 24, scan_interval_minutes: 15, profile_id: 0 },
  choice: { key: 'profile_id', label: 'Movie profile',
    options: d => [{ id: 0, label: 'Default profile' }, ...arr(d.profiles).map(x => ({ id: x.id, label: x.is_default ? `${x.name} (default)` : x.name }))] },
  owned: r => ['in Plex', r.skipped_in_plex ?? 0],
  none: 'No new releases with that many seeders',
};

export function LatestGrabSettings({ wide = true }: { wide?: boolean } = {}) {
  return <AutoGrabCard spec={LATEST_GRAB} wide={wide} />;
}
