/** The page routes of a LUMA_MINIMAL build. MinimalApp (App.tsx) renders exactly these and sends every
 * other path Home, and the server (app/minimal.py) serves the app page only for them. Navigation that has
 * to land on a real page asks minimalRouteExists() instead of keeping its own list. */

export const MINIMAL_ROUTES = {
  home: '/',
  login: '/login',
  start: '/start',
  unlock: '/unlock',
  settings: '/settings',
  settingsLibraries: '/settings/libraries',
  settingsSection: '/settings/:section',
  settingsSub: '/settings/:section/*',
} as const;
