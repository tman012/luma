import { apiFetch } from '../apiClient';
/**
 * StartPage — first-run setup for a fresh install.
 *
 * Welcome (Continue with Plex) → (pick a server when there are several) →
 * Create account → (Access, full build only) → Home, with a one-time toast.
 * On the same network as Luma, Welcome also offers Skip: Create account
 * without Plex, which is connected later in Settings > Plex.
 * Only reachable while the install has no users (the backend refuses every
 * Plex step once an account exists) and never shown again once finished.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router';
import { assetUrl } from '@/urlHelpers';
import { markSetupJustFinished, NoticeToast, SIGNIN_EXPIRED } from '@/components/start/SetupToast';
import { useAuth } from '@/contexts/AuthContext';
import { openPlexPopup, plexAuthMode } from '@/utils/plexAuth';
import {
  StartShell, Center, Bottom, Title, ErrorLine, Status, Logo, LogoGap, PlexMark,
  accentBtn, plexBtn, linkBtn, list, row, fieldInput,
} from '@/components/start/StartUI';

type Step = 'loading' | 'welcome' | 'servers' | 'connecting' | 'password' | 'skip' | 'ready';
interface Server { machine_id: string; name: string }

async function api<T = Record<string, unknown>>(url: string, init?: RequestInit): Promise<{ ok: boolean; status: number; data: T }> {
  try {
    const res = await apiFetch(url, { credentials: 'same-origin', ...init });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data: data as T };
  } catch {
    return { ok: false, status: 0, data: { error: "Couldn't reach Luma" } as T };
  }
}

const sendJson = (url: string, body?: unknown, method = 'POST') =>
  api<{ error?: string; restart?: boolean; restarting?: boolean; auth_url?: string; server?: string }>(url, {
    method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}),
  });

export function StartPage() {
  const { refreshUser, authenticated, startInProgress, loading } = useAuth();
  const navigate = useNavigate();
  const [step, setStep] = useState<Step>('loading');
  const [error, setError] = useState('');
  const [authUrl, setAuthUrl] = useState('');
  // Luma restarted mid-setup (the Plex sign-in is gone): back to Welcome, with a toast.
  const [notice, setNotice] = useState(0);
  const clearNotice = useCallback(() => setNotice(0), []);
  const restartedMidSetup = () => { setStep('welcome'); setAuthUrl(''); setError(''); setNotice(n => n + 1); };
  const [servers, setServers] = useState<Server[]>([]);
  const [serverName, setServerName] = useState('');
  const finishRef = useRef<() => void>(() => {});
  const [busy, setBusy] = useState(false);
  const [canSkip, setCanSkip] = useState(false);
  const [closed, setClosed] = useState(false);
  const pollRef = useRef<number | null>(null);
  const popupRef = useRef<Window | null>(null);
  const pollFnRef = useRef<() => void>(() => {});

  // Best effort: the Plex pop-up has no return page, so the opener closes it.
  const closePopup = () => {
    try { popupRef.current?.close(); } catch { /* cross-origin or gone */ }
    popupRef.current = null;
  };

  const stopPolling = () => {
    if (pollRef.current !== null) window.clearTimeout(pollRef.current);
    pollRef.current = null;
  };

  // Resume where this browser left off (e.g. a reload mid-setup).
  useEffect(() => {
    let alive = true;
    api<{ needs_start: boolean; in_progress: boolean; server?: string; password_set?: boolean; step?: string; skip?: boolean; closed?: boolean }>('/api/start/status').then(({ data }) => {
      if (!alive) return;
      setCanSkip(!!data.skip);
      setClosed(!!data.closed);
      if (data.needs_start && data.step === 'plex') {
        // Back from Plex (same window): keep polling the PIN this browser started.
        setStep('welcome');
        setAuthUrl('pending');
        pollFnRef.current();
        return;
      }
      if (data.in_progress) {
        setServerName(data.server || '');
        if (!data.password_set) setStep('password');
        else setStep('ready');
      }
      else if (!data.needs_start) navigate('/', { replace: true });
      else setStep('welcome');
    });
    return () => { alive = false; stopPolling(); closePopup(); };
  }, [navigate]);

  const chooseServer = useCallback(async (s: Server, count: number) => {
    setError('');
    setServerName(s.name);
    setStep('connecting');
    const { ok, data } = await sendJson('/api/start/plex/server', { machine_id: s.machine_id });
    if (ok) { setStep('password'); return; }
    if (data.restart) { restartedMidSetup(); return; }
    setStep(count > 1 ? 'servers' : 'welcome');
    setAuthUrl('');
    setError(data.error || `Couldn't connect to ${s.name}`);
  }, []);

  const poll = useCallback(() => {
    stopPolling();
    const tick = async () => {
      const { ok, data } = await api<{ status?: string; servers?: Server[]; restart?: boolean }>('/api/start/plex/pin');
      if (!ok) {
        if (data.restart) { closePopup(); restartedMidSetup(); return; }
        pollRef.current = window.setTimeout(tick, 3000);
        return;
      }
      if (data.status === 'waiting') { pollRef.current = window.setTimeout(tick, 2000); return; }
      if (data.status === 'expired') { closePopup(); setError('Sign-in timed out. Try again.'); setAuthUrl(''); return; }
      closePopup();
      const found = data.servers || [];
      setServers(found);
      if (found.length === 0) { setError('No Plex servers found on this account.'); setAuthUrl(''); }
      else if (found.length === 1) chooseServer(found[0]!, 1);
      else setStep('servers');
    };
    pollRef.current = window.setTimeout(tick, 1500);
  }, [chooseServer]);

  pollFnRef.current = poll;

  const signInWithPlex = async () => {
    setError('');
    stopPolling();
    setBusy(true);
    // Open the pop-up inside the click so blockers allow it, then point it at Plex.
    const popup = openPlexPopup();
    const mode = plexAuthMode(popup);
    const { ok, data } = await sendJson('/api/start/plex/pin', { 'mode': mode });
    setBusy(false);
    if (!ok || !data.auth_url) {
      popup?.close();
      popupRef.current = null;
      setError(data.error || "Couldn't reach Plex. Try again.");
      return;
    }
    setAuthUrl(data.auth_url);
    if (popup) {
      popupRef.current = popup;
      popup.location.href = data.auth_url;
      poll();
    } else {
      // Blocked pop-up or installed app: go to Plex in this tab; Plex sends
      // the browser back to /start, which resumes polling.
      window.location.href = data.auth_url;
    }
  };

  const finish = async () => {
    setBusy(true);
    const { data } = await sendJson('/api/start/finish');
    if (data.restarting) {
      // Luma restarts to load the new setup; wait for it to come back.
      await new Promise(r => setTimeout(r, 1500));
      for (let i = 0; i < 40; i++) {
        if ((await api('/health')).ok) break;
        await new Promise(r => setTimeout(r, 750));
      }
    }
    await refreshUser();
    markSetupJustFinished();
    window.location.replace(assetUrl('/'));
  };
  finishRef.current = finish;

  if (!loading && authenticated && !startInProgress && step === 'welcome') {
    return <Navigate to="/" replace />;
  }

  return (
    <StartShell step={step}>
      {notice > 0 && <NoticeToast key={notice} text={SIGNIN_EXPIRED} onDone={clearNotice} />}
      {step === 'welcome' && (
        <Center key="welcome">
          <Logo />
          <p data-testid="start-intro" style={introText}>Your Plex library, search, downloads and the TVs in your house, in one place.</p>
          <Bottom>
            {closed ? (
              <ErrorLine text="Setup closed. Restart Luma to try again." />
            ) : <>
            {error && <ErrorLine text={error} />}
            {authUrl && !error ? (
              <>
                <Status text="Waiting for Plex…" />
                {authUrl !== 'pending' && <a href={authUrl} target="_blank" rel="noreferrer" style={linkBtn}>Open Plex again</a>}
                <button style={linkBtn} onClick={() => { stopPolling(); closePopup(); setAuthUrl(''); setError(''); }}>Cancel</button>
              </>
            ) : (
              <>
                <button className="luma-start-btn" style={plexBtn} onClick={signInWithPlex} disabled={busy}>
                  <PlexMark /> Continue with Plex
                </button>
                {canSkip && (
                  <button type="button" style={skipBtn} onClick={() => { setError(''); setStep('skip'); }} disabled={busy}>Skip</button>
                )}
                <p data-testid="start-needs" style={needsText}>
                  {canSkip ? "Luma works with a Plex Media Server. Skip to create an account now and connect Plex later."
                    : 'Luma works with a Plex Media Server. Sign in with the Plex account that owns it.'}
                </p>
              </>
            )}
            </>}
          </Bottom>
        </Center>
      )}

      {step === 'servers' && (
        <Center key="servers">
          <Title>Choose a server</Title>
          <div style={list}>
            {servers.map(s => (
              <button key={s.machine_id} className="luma-start-row" style={row} onClick={() => chooseServer(s, servers.length)}>
                <span>{s.name}</span>
                <span style={{ opacity: 0.4 }}>›</span>
              </button>
            ))}
          </div>
          <Bottom>{error && <ErrorLine text={error} />}</Bottom>
        </Center>
      )}

      {step === 'connecting' && (
        <Center key="connecting">
          <Title>{serverName || 'Plex'}</Title>
          <Bottom><Status text="Connecting…" /></Bottom>
        </Center>
      )}

      {step === 'password' && (
        <Center key="password">
          <AccountStep
            onSaved={() => setStep('ready')}
            onRestart={restartedMidSetup}
            locked={busy}
          />
        </Center>
      )}

      {step === 'skip' && (
        <Center key="skip">
          <AccountStep
            endpoint="/api/start/skip"
            onSaved={async () => { await refreshUser(); setStep('ready'); }}
            onRestart={() => setStep('welcome')}
            onBack={() => setStep('welcome')}
            locked={busy}
          />
        </Center>
      )}

      {step === 'ready' && (
        <Center key="ready">
          <Logo />
          <LogoGap />
          <Title>Luma is ready</Title>
          <p data-testid="start-ready-next" style={readyText}>
            Home has a short checklist for the rest: {serverName ? '' : 'Plex, '}a TMDB key, your library folders, qBittorrent,
            a tracker and the TVs in your house. Add them now or whenever you like.
          </p>
          <Bottom>
            <button type="button" className="luma-start-btn" style={accentBtn} onClick={() => void finish()} disabled={busy}>
              Open Home
            </button>
          </Bottom>
        </Center>
      )}

    </StartShell>
  );
}

/** Create account: the owner's username and password for /login. */
export function AccountStep({ onSaved, onRestart, onBack, locked = false, endpoint = '/api/start/account' }: {
  onSaved: () => void; onRestart: () => void; onBack?: () => void; locked?: boolean; endpoint?: string;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [show, setShow] = useState(false);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const busy = saving || locked;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setSaving(true);
    const { ok, data } = await sendJson(endpoint, { username, password });
    setSaving(false);
    if (ok) { onSaved(); return; }
    if (data.restart) { onRestart(); return; }
    setError(data.error || 'Something went wrong');
  };

  return (
    <form id="start-account" method="post" action="#" onSubmit={submit} style={pwForm}>
      <Logo />
      <LogoGap />
      <Title>Create account</Title>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, width: '100%', marginTop: 28 }}>
        <label style={pwLabel}>
          Username
          <input
            id="username" name="username" type="text" autoComplete="username" autoCapitalize="none"
            spellCheck={false} value={username} onChange={e => { setError(''); setUsername(e.target.value); }}
            style={pwInput} disabled={busy} maxLength={64} autoFocus
          />
        </label>
        <div style={pwLabel}>
          <label htmlFor="new-password">Password</label>
          <span style={{ position: 'relative', display: 'block' }}>
            <input
              id="new-password" name="new-password" type={show ? 'text' : 'password'} autoComplete="new-password"
              value={password} onChange={e => { setError(''); setPassword(e.target.value); }}
              style={{ ...pwInput, paddingRight: 72, width: '100%', boxSizing: 'border-box' }} disabled={busy} maxLength={256}
              aria-describedby="new-password-hint"
            />
            <button type="button" data-testid="start-show-password" onClick={() => setShow(v => !v)} aria-pressed={show}
              aria-label={show ? 'Hide password' : 'Show password'} style={showBtn}>{show ? 'Hide' : 'Show'}</button>
          </span>
          <span id="new-password-hint" style={{ fontSize: 12, fontWeight: 400, color: 'rgba(255,255,255,0.5)' }}>At least 8 characters. You'll use it to sign in to Luma.</span>
        </div>
      </div>
      <Bottom>
        {error && <ErrorLine text={error} />}
        <button type="submit" className="luma-start-btn" style={accentBtn} disabled={busy || !username.trim() || !password}>
          Create account
        </button>
        {onBack && <button type="button" style={skipBtn} onClick={onBack} disabled={busy}>Back</button>}
      </Bottom>
    </form>
  );
}

const introText: React.CSSProperties = {
  margin: '20px 0 0', maxWidth: 360, fontSize: 16, lineHeight: 1.5, textAlign: 'center', color: 'rgba(255,255,255,0.75)',
};
const needsText: React.CSSProperties = {
  margin: '4px 0 0', maxWidth: 340, fontSize: 13, lineHeight: 1.5, textAlign: 'center', color: 'rgba(255,255,255,0.5)',
};
const readyText: React.CSSProperties = {
  margin: '16px 0 0', maxWidth: 380, fontSize: 15, lineHeight: 1.55, textAlign: 'center', color: 'rgba(255,255,255,0.75)',
};
const showBtn: React.CSSProperties = {
  position: 'absolute', right: 6, top: '50%', transform: 'translateY(-50%)', height: 36, minWidth: 56, padding: '0 10px',
  borderRadius: 10, border: 'none', background: 'rgba(255,255,255,0.08)', color: 'rgba(255,255,255,0.8)', fontSize: 13,
  fontWeight: 500, cursor: 'pointer',
};

/** Quiet text button, 44 px tall (Skip, Back). */
const skipBtn: React.CSSProperties = {
  ...linkBtn, minHeight: 44, minWidth: 88, display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
};

const pwLabel: React.CSSProperties = {
  display: 'flex', flexDirection: 'column', gap: 6, width: '100%', fontSize: 13, fontWeight: 500,
  color: 'rgba(255,255,255,0.7)', textAlign: 'left',
};
const pwForm: React.CSSProperties = {
  display: 'flex', flexDirection: 'column', alignItems: 'center', width: '100%', maxWidth: 360,
};
const pwInput: React.CSSProperties = fieldInput;


