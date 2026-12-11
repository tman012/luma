/**
 * LUMA_MINIMAL=1 builds: the server marks the app page with
 * window.__LUMA_MINIMAL__ so only Get Started, sign-in and the main
 * screen mount, and no disabled feature is ever requested.
 */
declare global {
  interface Window {
    __LUMA_MINIMAL__?: boolean;
  }
}

/** v385: Luma has one mode; kept so callers compile until they're simplified. */
export function isMinimal(): boolean {
  return true;
}
