import { Suspense, useEffect, useLayoutEffect } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router';
import { useDesktop } from '@/hooks/useDesktop';
import { useVisualViewport } from '@/hooks/useVisualViewport';
import { AppModalHost } from '@/contexts/AppModalHost';
import { SearchHost } from '@/components/search/SearchHost';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { LoginPage } from '@/pages/LoginPage';
import { StartPage } from '@/pages/StartPage';
import { UnlockPage } from '@/pages/UnlockPage';
import { HomePage } from '@/pages/HomePage';
import { signalContentReady } from '@/components/start/StartupLoading';
import { SetupToast } from '@/components/start/SetupToast';
import { LibrariesRedirect, SettingsPage, fetchSettingsEarly } from '@/pages/settingsChunk';
import { getUrlBase } from '@/urlHelpers';
import { ROUTES } from './routes';

/** v385: Luma has one app: Get Started, sign-in, Home (with search and the detail popup) and Settings.
 * On a computer (useDesktop) there is no Home, search or popup: it opens at Settings. */

export function routerBasename(): string | undefined {
  const base = getUrlBase().replace(/\/+$/, '');
  return base || undefined;
}

/** Sign-in and every route other than Home are real UI: drop the document splash.
 *  Home dismisses it itself once rows or a truthful error are on screen. */
function StartupSplashGate() {
  const { pathname } = useLocation();
  const { loading, authenticated } = useAuth();
  useLayoutEffect(() => {
    const home = pathname === '/' || pathname === '';
    // On the phone, Home dismisses the splash itself. Every other route is real UI
    // on first paint.
    if (!home || (!loading && !authenticated)) signalContentReady();
  }, [pathname, loading, authenticated]);
  return null;
}

function LumaRoutes() {
  const desktop = useDesktop();
  const routes = (
    // Settings arrives in its own file. The gate waits inside: opened straight at Settings, the splash stays
    // until the page is there.
    <Suspense fallback={null}>
      <StartupSplashGate />
      <Routes>
        {/* ROUTES is the one list of pages. */}
        <Route path={ROUTES.home} element={desktop ? <Navigate to={ROUTES.settings} replace /> : <HomePage />} />
        <Route path={ROUTES.login} element={<LoginPage />} />
        <Route path={ROUTES.start} element={<StartPage />} />
        <Route path={ROUTES.unlock} element={<UnlockPage />} />
        <Route path={ROUTES.settings} element={<SettingsPage />} />
        <Route path={ROUTES.settingsLibraries} element={<LibrariesRedirect />} />
        <Route path={ROUTES.settingsSection} element={<SettingsPage />} />
        <Route path={ROUTES.settingsSub} element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
  if (desktop) return routes;
  return (
    <AppModalHost>
      <SearchHost />
      {routes}
    </AppModalHost>
  );
}

function LumaApp() {
  return (
    <BrowserRouter basename={routerBasename()}>
      <AuthProvider>
        <LumaRoutes />
        <SetupToast />
      </AuthProvider>
    </BrowserRouter>
  );
}

export default function App() {
  useVisualViewport();
  useEffect(fetchSettingsEarly, []);
  return <LumaApp />;
}
