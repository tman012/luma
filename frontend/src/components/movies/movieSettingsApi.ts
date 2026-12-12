/** v200 Settings > Movies: /api/settings/movies (movies.db; owner only). */
import { requestJson, jsonInit } from '@/services/requestJson';
import { SAVE_FAILED } from '@/utils/messages';

export interface MovieQuality { id: string; name: string }
export interface MovieProfile {
  id: number; name: string; items: { id: string; allowed: boolean }[]; cutoff: string | null;
  min_mb_per_min: number | null; max_mb_per_min: number | null; default: boolean;
}
export interface MovieTracker { id: number; name: string; enabled: boolean }
export interface MovieSettings {
  monitoring: boolean; preferred_groups: string[]; trackers: MovieTracker[]; profiles: MovieProfile[]; qualities: MovieQuality[];
  picker_profiles: number[];
  /** v256: when a movie may be grabbed or searched (minimum availability) */
  availability?: 'announced' | 'in_cinemas' | 'released';
}
export type R<T> = { ok: true; data: T } | { ok: false; error: string };

export const URL = '/api/settings/movies';

async function call<T>(url: string, init?: RequestInit): Promise<R<T>> {
  const { ok, data } = await requestJson<T>(url, init);
  return ok ? { ok: true, data } : { ok: false, error: SAVE_FAILED };
}

export const loadMovieSettings = () => call<MovieSettings>(URL);
export const saveMovieSettings = (body: Partial<Pick<MovieSettings, 'monitoring' | 'preferred_groups' | 'picker_profiles' | 'availability'>> & { trackers?: { id: number; enabled: boolean }[] }) =>
  call<MovieSettings>(URL, jsonInit('PUT', body));
export const saveMovieProfile = (p: Omit<MovieProfile, 'id'>, id?: number) =>
  call<MovieProfile>(id == null ? `${URL}/profiles` : `${URL}/profiles/${id}`, jsonInit(id == null ? 'POST' : 'PUT', p));
export const deleteMovieProfile = (id: number) => call<{ ok: boolean }>(`${URL}/profiles/${id}`, { method: 'DELETE' });
