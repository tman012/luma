/** One JSON request to Luma that never throws: ok and the HTTP status (0 = Luma couldn't be reached), and the JSON
 * body ({} when the answer has none, {error: UNREACHABLE} when there was no answer). */
import { apiFetch } from '@/apiClient';
import { UNREACHABLE } from '@/utils/messages';

export interface JsonResult<T> { ok: boolean; status: number; data: T }

export async function requestJson<T>(url: string, init?: RequestInit): Promise<JsonResult<T>> {
  try {
    const res = await apiFetch(url, init);
    const body: unknown = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data: (body && typeof body === 'object' ? body : {}) as T };
  } catch {
    return { ok: false, status: 0, data: { error: UNREACHABLE } as T };
  }
}

/** The init for a request that sends JSON; leave *body* out to send none. */
export const jsonInit = (method: string, body?: unknown): RequestInit => ({
  method, headers: { 'Content-Type': 'application/json' }, ...(body === undefined ? {} : { body: JSON.stringify(body) }),
});

export const sendJson = <T>(url: string, method: string, body?: unknown) => requestJson<T>(url, jsonInit(method, body));
