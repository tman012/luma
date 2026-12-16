import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { useEffect, useState } from 'react';
import { AutomationReveal, CardLoading, REVEAL_CAP_MS } from '@/components/automation/CardLoading';
import { AutoGrabCard, counts } from '@/components/automation/AutoGrabCard';
import { LATEST_GRAB } from '@/components/automation/LatestGrabSettings';
import { REMUX_4K } from '@/components/automation/Remux4kSettings';

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

/** A card that shows its placeholder until *after* ms. */
function Card({ after, label }: { after: number; label: string }) {
  const [ready, setReady] = useState(false);
  useEffect(() => { const t = setTimeout(() => setReady(true), after); return () => clearTimeout(t); }, [after]);
  return ready ? <div>{label}</div> : <CardLoading />;
}

describe('Settings > Automation shows its cards together (Dec 16: they trickled in and pushed each other down)', () => {
  it('stays transparent until the last card has loaded, then shows once', () => {
    vi.useFakeTimers();
    render(<AutomationReveal><Card after={100} label="one" /><Card after={900} label="two" /></AutomationReveal>);
    const page = screen.getByTestId('automation-page');
    expect(page.dataset.shown).toBe('false');
    expect(page.style.opacity).toBe('0');
    act(() => { vi.advanceTimersByTime(150); });
    expect(screen.getByText('one')).toBeTruthy();
    expect(page.dataset.shown).toBe('false');                    // one card is in, the page still waits
    act(() => { vi.advanceTimersByTime(800); });
    expect(page.dataset.shown).toBe('true');
    expect(page.style.opacity).toBe('1');
  });

  it('a slow card holds the page back only until the cap', () => {
    vi.useFakeTimers();
    render(<AutomationReveal><Card after={60_000} label="slow" /></AutomationReveal>);
    act(() => { vi.advanceTimersByTime(REVEAL_CAP_MS - 1); });
    expect(screen.getByTestId('automation-page').dataset.shown).toBe('false');
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.getByTestId('automation-page').dataset.shown).toBe('true');
  });

  it('a page whose cards need nothing shows at once', () => {
    render(<AutomationReveal><div>ready</div></AutomationReveal>);
    expect(screen.getByTestId('automation-page').dataset.shown).toBe('true');
  });
});

describe('Latest auto-grab card', () => {
  const view = {
    settings: { enabled: true, min_seeders: 200, max_age_hours: 24, scan_interval_minutes: 15, profile_id: 7 },
    profiles: [{ id: 4, name: 'HD-1080p', is_default: false }, { id: 7, name: 'TFlix', is_default: true }],
    status: { running: false, enabled: true, next_run: null, last_run: null, last_kind: null, last_result: null, grabbed_total: 0 },
    history: [], grabs: [],
  };

  it('loads its own routes and offers the movie profiles', async () => {
    const urls: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (u: string) => { urls.push(String(u)); return new Response(JSON.stringify(view), { status: 200, headers: { 'Content-Type': 'application/json' } }); }));
    render(<AutoGrabCard spec={LATEST_GRAB} />);
    await waitFor(() => expect(screen.getByTestId('latest-grab')).toBeTruthy());
    expect(urls[0]).toContain('/api/settings/automation/latest-grab');
    const select = document.getElementById('lg-choice') as HTMLElement;
    expect(select).toBeTruthy();
    expect(document.body.textContent).toContain('Latest auto-grab');
  });

  it('names what each job skips as owned in its last-run line', () => {
    const r = { checked: 120, candidates: 3, grabbed: 2, would_grab: 0, rejected: 0, dry: false, error: null };
    expect(counts({ ...r, skipped_in_plex: 4 }, LATEST_GRAB)).toBe('Checked 120, candidates 3, grabbed 2, in Plex 4');
    expect(counts({ ...r, skipped_in_4k: 1 }, REMUX_4K)).toBe('Checked 120, candidates 3, grabbed 2, already 4K 1');
  });
});
