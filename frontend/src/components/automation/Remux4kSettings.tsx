/** v359 Settings > Automation > 4K & upgrades > 4K Remux auto-grab (prod's Upgrade4kAutoGrabCard, native: Luma's
 * own trackers and qBittorrent, no Radarr). */
import { arr } from './automationStyles';
import { AutoGrabCard, type AutoGrabSpec } from './AutoGrabCard';

export const REMUX_4K: AutoGrabSpec = {
  prefix: 'fk', testid: 'remux-4k', title: '4K Remux auto-grab', url: '/api/settings/automation/4k-remux',
  // app/automation/remux4k.py LIMITS
  limits: { min_seeders: [1, 5000], max_age_hours: [1, 168], scan_interval_minutes: [5, 120] },
  defaults: { enabled: false, min_seeders: 100, max_age_hours: 24, scan_interval_minutes: 15, plex_4k_section_id: 0 },
  choice: { key: 'plex_4k_section_id', label: '4K Plex library',
    options: d => [{ id: 0, label: 'Select your 4K library' }, ...arr(d.libraries).map(x => ({ id: x.id, label: x.title }))] },
  owned: r => ['already 4K', r.skipped_in_4k ?? 0],
  none: 'No 2160p remux releases found',
};

export function Remux4kSettings({ wide = true }: { wide?: boolean } = {}) {
  return <AutoGrabCard spec={REMUX_4K} wide={wide} />;
}
