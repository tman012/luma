/** v279 Settings > Automation > Trending TV: /api/settings/automation/trending-tv (automation.db; owner only). */
import { jsonInit } from '@/services/requestJson';
import { call } from './genreRouletteApi';
import type { TraktCounts, TraktEntry, TraktOption, TraktSchedule, TraktStatus } from './traktAdder';
import type { MonitorOption } from '@/components/library/tvCalendarApi';

export interface TtvSettings extends TraktSchedule {
  enabled: boolean; limit: number; profile_id: number | null; search_on_add: boolean; languages: string[];
  allow_unknown_language: boolean; skip_plex: boolean; skip_if_plex_unreadable: boolean; no_readd: boolean;
  page: number; path_id: string | null; monitor: MonitorOption; require_tvdb: boolean; one_season_only: boolean;
}
export interface TtvStatus extends TraktStatus { last_result: TraktCounts | null }
export interface TtvView {
  settings: TtvSettings; profiles: TraktOption[]; libraries: { id: string; name: string }[];
  monitor: string[]; languages: string[]; status: TtvStatus; history: TraktEntry[];
}
export type TtvPatch = Partial<TtvSettings>;

export const TTV_URL = '/api/settings/automation/trending-tv';
export const loadTtv = () => call<TtvView>(TTV_URL);
export const saveTtv = (patch: TtvPatch) => call<TtvView>(TTV_URL, jsonInit('PUT', patch));
export const loadTtvLive = () => call<{ status: TtvStatus; history: TraktEntry[] }>(`${TTV_URL}/status`);
export const runTtv = () => call<{ ok: boolean }>(`${TTV_URL}/run`, { method: 'POST' });
