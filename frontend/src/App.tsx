import { Suspense, useEffect, useLayoutEffect } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router';
import { useVisualViewport } from '@/hooks/useVisualViewport';
import { LayoutModeProvider } from '@/contexts/LayoutModeContext';
import { AppModalHost } from '@/contexts/AppModalHost';
import { MinimalSearchHost } from '@/components/search/MinimalSearchHost';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { VoiceProvider } from '@/contexts/VoiceContext';
import { LoginPage } from '@/pages/LoginPage';
import { StartPage } from '@/pages/StartPage';
import { UnlockPage } from '@/pages/UnlockPage';
import { MinimalHomePage } from '@/pages/MinimalHomePage';
import { signalContentReady } from '@/components/start/StartupLoading';
import { SetupToast } from '@/components/start/SetupToast';
import { LibrariesRedirect, MinimalSettingsPage, fetchSettingsEarly } from '@/pages/settingsChunk';
import { getUrlBase } from '@/urlHelpers';
import { MINIMAL_ROUTES } from './minimalRoutes';

/** v385: Luma has one app: Get Started, sign-in, Home (with search and the detail popup) and Settings. */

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
    // The installed phone app is the minimal build. Its Home dismisses the splash
    // itself. Every other route, and the non-minimal app, is real UI on first paint.
    if (!home || (!loading && !authenticated)) signalContentReady();
  }, [pathname, loading, authenticated]);
  return null;
}

function LumaApp() {
  return (
    <BrowserRouter basename={routerBasename()}>
      <AuthProvider>
        {/* Main's movie/TV popup, display-only here (html.luma-minimal hides its actions). */}
        <LayoutModeProvider>
        <AppModalHost>
        <MinimalSearchHost />
        {/* Local voice (the orb, expanded mode): shown only when the server
            reports the on-server voice service; otherwise renders nothing. */}
        <VoiceProvider>
        {/* Settings arrives in its own file. The gate waits inside: opened straight at Settings, the splash stays
            until the page is there. */}
        <Suspense fallback={null}>
        <StartupSplashGate />
        <Routes>
          {/* MINIMAL_ROUTES is the one list of minimal pages (the top nav bar offers only destinations in it). */}
          <Route path={MINIMAL_ROUTES.home} element={<MinimalHomePage />} />
          <Route path={MINIMAL_ROUTES.login} element={<LoginPage />} />
          <Route path={MINIMAL_ROUTES.start} element={<StartPage />} />
          <Route path={MINIMAL_ROUTES.unlock} element={<UnlockPage />} />
          <Route path={MINIMAL_ROUTES.settings} element={<MinimalSettingsPage />} />
          <Route path={MINIMAL_ROUTES.settingsLibraries} element={<LibrariesRedirect />} />
          <Route path={MINIMAL_ROUTES.settingsSection} element={<MinimalSettingsPage />} />
          <Route path={MINIMAL_ROUTES.settingsSub} element={<MinimalSettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </Suspense>
        </VoiceProvider>
        </AppModalHost>
        </LayoutModeProvider>
        <SetupToast />
      </AuthProvider>
    </BrowserRouter>
  );
}

export default function App() {
  useVisualViewport();
  useEffect(fetchSettingsEarly, []);
  document.documentElement.classList.add('luma-minimal');
  return <LumaApp />;
}
