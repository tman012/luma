/** An auto-grab automation's routes (automation.db; owner only): 4K Remux (/api/settings/automation/4k-remux) and
 *  Latest auto-grab (/api/settings/automation/latest-grab) answer the same shapes. */
import { jsonInit } from '@/services/requestJson';
import { call } from './genreRouletteApi';

/** enabled, min_seeders, max_age_hours, scan_interval_minutes, and the job's own: 4K Remux's plex_4k_section_id;
 *  Latest's release filters (resolutions, sources, x265, english_only, max_size_gb). */
export type AgSettings = { enabled: boolean; min_seeders: number; max_age_hours: number; scan_interval_minutes: number } & Record<string, number | boolean | string[]>;
export interface AgRelease {
  release: string; tracker: string | null; seeders: number; size: number | null; age_hours: number | null;
  decision: string | null; reason: string | null; tmdb_id?: number; title?: string; year?: number | null;
}
export interface AgResult {
  checked: number; candidates: number; grabbed: number; would_grab: number; grabbed_movies: string[];
  skipped_in_4k?: number; skipped_in_plex?: number; already_grabbed?: number; rejected: number; rejected_details: { title: string; reason: string }[];
  trackers: { name: string; status: string; results: number }[]; releases?: AgRelease[]; error: string | null; dry: boolean;
}
export interface AgStatus {
  running: boolean; enabled: boolean; next_run: number | null; last_run: number | null; last_kind: string | null;
  last_result: AgResult | null; grabbed_total: number;
}
export interface AgRun extends Partial<AgResult> { id: number; started_at: number; finished_at: number | null; kind: string; status: string }
export interface AgGrab { hash: string; tmdb_id: number; title: string; year: number | null; release: string; tracker: string | null; seeders: number | null; grabbed_at: number }
export interface AgPreview { running: boolean; at: number | null; result: AgResult | null }
export interface AgView {
  settings: AgSettings; status: AgStatus; history: AgRun[]; grabs: AgGrab[];
  /** 4K Remux: the Plex movie libraries. */
  libraries?: { id: number; title: string }[];
  /** Latest auto-grab: whether 4K Remux has its 4K Plex library (a 2160p pick needs it). */
  has_4k_library?: boolean;
}
export interface AgLive { status: AgStatus; history: AgRun[]; preview: AgPreview }

export function autoGrabApi(url: string) {
  return {
    load: () => call<AgView>(url),
    save: (patch: Partial<AgSettings>) => call<AgView>(url, jsonInit('PUT', patch)),
    live: () => call<AgLive>(`${url}/status`),
    run: () => call<{ ok: boolean }>(`${url}/run`, { method: 'POST' }),
    preview: () => call<{ ok: boolean }>(`${url}/preview`, { method: 'POST' }),
  };
}
