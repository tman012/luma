/** v253 Settings > Automation > Anticipated: /api/settings/automation/anticipated (automation.db; owner only). */
import { jsonInit } from '@/services/requestJson';
import { call } from './genreRouletteApi';
import type { TraktCounts, TraktEntry, TraktOption, TraktSchedule, TraktStatus } from './traktAdder';
import type { MonitorOption } from '@/components/library/tvCalendarApi';

export type Kind = 'shows' | 'movies';
export interface AnGroup {
  enabled: boolean; limit: number; profile_id: number | null; search_on_add: boolean; languages: string[];
  allow_unknown_language: boolean; skip_plex: boolean; skip_if_plex_unreadable: boolean; no_readd: boolean; page: number;
  path_id?: string | null; monitor?: MonitorOption; require_tvdb?: boolean;
}
export interface AnSettings extends TraktSchedule { shows: AnGroup; movies: AnGroup }
export interface AnResult { shows: TraktCounts | null; movies: TraktCounts | null; error: string | null }
export interface AnStatus extends TraktStatus { last_result: AnResult | null }
export interface AnEntry extends TraktEntry { kind: Kind }
export interface AnView {
  settings: AnSettings; profiles: TraktOption[]; movie_profiles: TraktOption[]; libraries: { id: string; name: string }[];
  monitor: string[]; languages: string[]; status: AnStatus; history: AnEntry[];
}
export type AnPatch = Partial<Omit<AnSettings, Kind>> & { shows?: Partial<AnGroup>; movies?: Partial<AnGroup> };

export const AN_URL = '/api/settings/automation/anticipated';
export const loadAn = () => call<AnView>(AN_URL);
export const saveAn = (patch: AnPatch) => call<AnView>(AN_URL, jsonInit('PUT', patch));
export const loadAnLive = () => call<{ status: AnStatus; history: AnEntry[] }>(`${AN_URL}/status`);
export const runAn = () => call<{ ok: boolean }>(`${AN_URL}/run`, { method: 'POST' });
