/** Settings is about a quarter of the app and most visits never open it, so it is a file of its own. It is fetched
 *  quietly a few seconds after the start: opening Settings then waits for nothing, and a tab left open across an
 *  update already has its own version. */
import { lazy } from 'react';
import { LoadFailed } from '@/components/settings/LoadFailed';

type SettingsModule = typeof import('@/pages/LibrariesPage');
const EARLY_MS = 4000;
const RELOADED_KEY = 'luma-settings-reloaded-at';
/** One reload per this long: an update is fixed by the first, anything else would loop. */
const RELOAD_GAP_MS = 60_000;

const Failed = () => <LoadFailed />;

/** The file is gone once the server has a newer build, so load the page again, at the address being opened. */
export async function loadSettings(
  get: () => Promise<SettingsModule> = () => import('@/pages/LibrariesPage'),
  reload: () => void = () => window.location.reload(),
): Promise<Pick<SettingsModule, 'SettingsPage' | 'LibrariesRedirect'>> {
  try {
    return await get();
  } catch {
    if (Date.now() - Number(sessionStorage.getItem(RELOADED_KEY) || 0) < RELOAD_GAP_MS) {
      return { SettingsPage: Failed, LibrariesRedirect: Failed };
    }
    sessionStorage.setItem(RELOADED_KEY, String(Date.now()));
    reload();
    return new Promise(() => {});
  }
}

export const MinimalSettingsPage = lazy(() => loadSettings().then(m => ({ default: m.SettingsPage })));
export const LibrariesRedirect = lazy(() => loadSettings().then(m => ({ default: m.LibrariesRedirect })));

export function fetchSettingsEarly(): () => void {
  const t = setTimeout(() => { import('@/pages/LibrariesPage').catch(() => {}); }, EARLY_MS);
  return () => clearTimeout(t);
}
