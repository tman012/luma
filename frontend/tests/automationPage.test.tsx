import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
  const settings = { enabled: true, min_seeders: 200, max_age_hours: 24, scan_interval_minutes: 15,
    resolutions: ['720p', '1080p'], sources: ['WEB-DL', 'WEBRip', 'BluRay'], x265: false, english_only: true, max_size_gb: 0 };
  const view = (s: Record<string, unknown> = {}, has4k = true) => ({
    settings: { ...settings, ...s }, has_4k_library: has4k,
    status: { running: false, enabled: true, next_run: null, last_run: null, last_kind: null, last_result: null, grabbed_total: 0 },
    history: [], grabs: [],
  });
  /** fetch answers *first* on load and echoes each PUT back as the saved settings; the PUT bodies are kept. */
  function serve(first: ReturnType<typeof view>) {
    const puts: Record<string, unknown>[] = [];
    let cur = first;
    vi.stubGlobal('fetch', vi.fn(async (u: string, init?: RequestInit) => {
      if (init?.method === 'PUT') { const b = JSON.parse(String(init.body)); puts.push(b); cur = { ...cur, settings: { ...cur.settings, ...b } }; }
      return new Response(JSON.stringify(String(u).endsWith('/status') ? { status: cur.status, history: [], preview: null } : cur), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }));
    return puts;
  }
  const chip = (group: string, name: string) => screen.getByRole('group', { name: group }).querySelector(`[aria-label^="${name}"]`) as HTMLElement;

  it('shows the release filters, the original standard rule chosen', async () => {
    serve(view());
    render(<AutoGrabCard spec={LATEST_GRAB} />);
    await waitFor(() => expect(screen.getByTestId('lg-filters')).toBeTruthy());
    fireEvent.click(document.getElementById('lg-fold') as HTMLElement);     // the settings are in the fold
    expect(chip('Resolution', '1080p').dataset.state).toBe('on');
    expect(chip('Resolution', '2160p').dataset.state).toBe('off');
    expect(chip('Source', 'Remux').dataset.state).toBe('off');
    expect(chip('Quick picks', 'Standard 720p/1080p').dataset.state).toBe('on');
    expect(document.getElementById('lg-choice')).toBeNull();              // no movie profile any more
  });

  it('the 4K Remux pick saves 2160p remuxes with HEVC allowed', async () => {
    const puts = serve(view());
    render(<AutoGrabCard spec={LATEST_GRAB} />);
    await waitFor(() => expect(screen.getByTestId('lg-filters')).toBeTruthy());
    fireEvent.click(document.getElementById('lg-fold') as HTMLElement);     // the settings are in the fold
    fireEvent.click(chip('Quick picks', '4K Remux'));
    await waitFor(() => expect(puts).toContainEqual({ resolutions: ['2160p'], sources: ['Remux'], x265: true, english_only: true }));
    await waitFor(() => expect(chip('Quick picks', '4K Remux').dataset.state).toBe('on'));
  });

  it('a chip adds or removes one choice, never the last one', async () => {
    const puts = serve(view({ resolutions: ['1080p'] }));
    render(<AutoGrabCard spec={LATEST_GRAB} />);
    await waitFor(() => expect(screen.getByTestId('lg-filters')).toBeTruthy());
    fireEvent.click(document.getElementById('lg-fold') as HTMLElement);     // the settings are in the fold
    fireEvent.click(chip('Resolution', '1080p'));
    fireEvent.click(chip('Source', 'Remux'));
    await waitFor(() => expect(puts).toEqual([{ sources: ['WEB-DL', 'WEBRip', 'BluRay', 'Remux'] }]));
  });

  it('says 2160p needs the 4K library when it is not chosen', async () => {
    serve(view({ resolutions: ['2160p'] }, false));
    render(<AutoGrabCard spec={LATEST_GRAB} />);
    await waitFor(() => expect(screen.getByTestId('lg-needs-4k')).toBeTruthy());
  });

  it('names what each job skips as owned in its last-run line', () => {
    const r = { checked: 120, candidates: 3, grabbed: 2, would_grab: 0, rejected: 0, dry: false, error: null };
    expect(counts({ ...r, skipped_in_plex: 4 }, LATEST_GRAB)).toBe('Checked 120, candidates 3, grabbed 2, in Plex 4');
    expect(counts({ ...r, skipped_in_4k: 1 }, REMUX_4K)).toBe('Checked 120, candidates 3, grabbed 2, already 4K 1');
    // Dec 16: a run after the grabs says it saw them again (it read "candidates 0, grabbed 0" as if nothing happened)
    expect(counts({ ...r, candidates: 0, grabbed: 0, already_grabbed: 2 }, LATEST_GRAB)).toBe('Checked 120, candidates 0, grabbed 0, already grabbed 2');
  });
});
