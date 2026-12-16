/** Luma's page routes. App.tsx renders exactly these and sends every other path Home. */

export const ROUTES = {
  home: '/',
  login: '/login',
  start: '/start',
  unlock: '/unlock',
  settings: '/settings',
  settingsLibraries: '/settings/libraries',
  settingsSection: '/settings/:section',
  settingsSub: '/settings/:section/*',
} as const;
