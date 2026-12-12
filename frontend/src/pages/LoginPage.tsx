/**
 * LoginPage — sign-in on Luma's navy backdrop, matching Get Started's
 * Create account step: wordmark, 32px gap, heading, shared fields and the
 * blue primary button.
 * Password fields use type="password" for proper keyboard on mobile.
 */

import { useState, useRef, useEffect } from 'react';
import { StartShell, Logo, LogoGap, Title, primaryBtn, fieldInput, fieldLabel, FONT } from '@/components/start/StartUI';
import { useNavigate, useLocation } from 'react-router';
import { getUrlBase } from '@/urlHelpers';
import { useAuth } from '@/contexts/AuthContext';

export function LoginPage() {
  const { login, authenticated, loading, needsStart, pinUnlock } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  // Sent here by a "Sign in to …" button (an implicit LAN session, or a
  // session the server says expired while this tab still thinks it's signed
  // in): show the form instead of bouncing back. After signing in, go back.
  const signingIn = !!(location.state as { signIn?: boolean } | null)?.signIn;

  const [email, setEmail] = useState('');
  const [pin, setPin] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const emailRef = useRef<HTMLInputElement>(null);
  const pinRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!loading && authenticated && !signingIn) {
      const from = (location.state as any)?.from || nextFromQuery(location.search) || '/';
      navigate(from, { replace: true });
    }
  }, [authenticated, loading, navigate, location, signingIn]);

  // Fresh install → Start flow; single-account install → PIN keypad.
  useEffect(() => {
    if (loading || authenticated) return;
    if (needsStart) navigate('/start', { replace: true });
    else if (pinUnlock) navigate('/unlock', { replace: true });
  }, [needsStart, pinUnlock, authenticated, loading, navigate]);

  useEffect(() => {
    const timer = setTimeout(() => emailRef.current?.focus(), 100);
    return () => clearTimeout(timer);
  }, []);

  async function handleSignIn(e?: React.FormEvent) {
    e?.preventDefault();
    if (!email.trim() || !pin) return;
    setBusy(true); setError('');
    const result = await login(email.trim(), pin);
    if (result.success && signingIn) {
      navigate((location.state as { from?: string } | null)?.from || '/', { replace: true });
      return;
    }
    if (!result.success) { setError(result.error || INVALID_LOGIN); setPin(''); setBusy(false); setTimeout(() => pinRef.current?.focus(), 0); }
  }

  if (loading) {
    return <StartShell step="login"><div /></StartShell>;
  }

  return (
    <StartShell step="login">
      <div style={columnStyle}>
        <Logo />
        <LogoGap />
        <Title>Sign in</Title>
        <div style={formBlockStyle}>
          <form onSubmit={handleSignIn}>
            <label style={labelStyle} htmlFor="login-username">Email or username</label>
            <input
              id="login-username" name="username"
              ref={emailRef} style={inputStyle} type="text" value={email}
              onChange={(e) => { setEmail(e.target.value); setError(''); }}
              onFocus={(e) => { e.currentTarget.style.borderColor = 'rgba(255,255,255,0.3)'; }}
              onBlur={(e) => { e.currentTarget.style.borderColor = 'rgba(255,255,255,0.14)'; }}
              autoComplete="username" autoCapitalize="off" spellCheck={false} disabled={busy}
            />
            <label style={{ ...labelStyle, marginTop: 16 }} htmlFor="login-password">Password</label>
            <input
              id="login-password" name="password"
              ref={pinRef} style={inputStyle} type="password" value={pin}
              onChange={(e) => { setPin(e.target.value); setError(''); }}
              onFocus={(e) => { e.currentTarget.style.borderColor = 'rgba(255,255,255,0.3)'; }}
              onBlur={(e) => { e.currentTarget.style.borderColor = 'rgba(255,255,255,0.14)'; }}
              autoComplete="current-password" disabled={busy}
            />
            {error && <p style={errorStyle} role="alert">{error}</p>}
            <button type="submit" style={btnStyle(!email.trim() || !pin || busy)} disabled={busy || !email.trim() || !pin}>
              {busy ? 'Signing in…' : 'Sign in'}
            </button>
          </form>
        </div>
      </div>
    </StartShell>
  );
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const columnStyle: React.CSSProperties = {
  minHeight: 'calc(100% - var(--luma-bleed))', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
  padding: 'calc(env(safe-area-inset-top) + 32px) 24px calc(env(safe-area-inset-bottom) + 32px)', boxSizing: 'border-box',
  fontFamily: FONT,
};

const formBlockStyle: React.CSSProperties = { width: '100%', maxWidth: 360, marginTop: 28 };

const labelStyle: React.CSSProperties = fieldLabel;

const inputStyle: React.CSSProperties = { ...fieldInput, transition: 'border-color 0.15s' };

const primaryBtnStyle: React.CSSProperties = { ...primaryBtn, display: 'block', marginTop: 24, transition: 'background 0.15s, color 0.15s' };
// Disabled stays readable (about 7:1) instead of fading the blue button.
const DISABLED_BTN = { background: '#2b3658', color: '#c7cedb' } as const;
const btnStyle = (disabled: boolean): React.CSSProperties =>
  disabled ? { ...primaryBtnStyle, ...DISABLED_BTN, cursor: 'not-allowed' } : primaryBtnStyle;
const INVALID_LOGIN = 'Invalid email, username, or password';

const errorStyle: React.CSSProperties = {
  color: '#f87171',
  fontSize: 13,
  margin: '10px 0 0',
};

/** ?next= from the server's /login redirect: same-site paths only, URL base stripped. */
export function nextFromQuery(search: string): string | null {
  const next = new URLSearchParams(search).get('next');
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.includes('\\')) return null;
  const base = getUrlBase().replace(/\/+$/, '');
  const path = base && (next === base || next.startsWith(base + '/')) ? next.slice(base.length) || '/' : next;
  return path.startsWith('/login') ? '/' : path;
}
