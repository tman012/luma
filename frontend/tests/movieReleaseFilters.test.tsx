import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MoviesSettings } from '@/components/movies/MoviesSettings';
import { DEFAULT_RELEASE_FILTERS } from '@/components/movies/movieSettingsApi';

const DATA = {
  monitoring: true,
  preferred_groups: [],
  trackers: [{ id: 1, name: 'BHD', enabled: true }],
  qualities: [{ id: '1080p-web', name: '1080p WEB' }],
  profiles: [{ id: 1, name: 'Any', items: [{ id: '1080p-web', allowed: true }], cutoff: '1080p-web', min_mb_per_min: null, max_mb_per_min: null, default: true }],
  picker_profiles: [],
  availability: 'released' as const,
  release_filters: { ...DEFAULT_RELEASE_FILTERS },
};

afterEach(() => vi.unstubAllGlobals());

describe('Settings > Movies Release filters', () => {
  it('renders release filter toggles and custom term lists and saves updates via PUT /api/settings/movies', async () => {
    const puts: Record<string, unknown>[] = [];
    let current = { ...DATA, release_filters: { ...DEFAULT_RELEASE_FILTERS } };
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes('/import')) {
        return new Response(JSON.stringify({ root: '/movies', naming: { rename: true, folder: '{Title}', standard: '{Title}' } }), { status: 200 });
      }
      if (init?.method === 'PUT') {
        const body = JSON.parse(String(init.body));
        puts.push(body);
        if (body.release_filters) {
          current = { ...current, release_filters: { ...current.release_filters, ...body.release_filters } };
        }
        return new Response(JSON.stringify(current), { status: 200 });
      }
      return new Response(JSON.stringify(current), { status: 200 });
    }));

    render(<MoviesSettings />);
    await waitFor(() => expect(screen.getByTestId('movie-release-filters')).toBeTruthy());

    // Default toggle states: hardcoded subs ON, Dolby Vision only OFF
    const hcToggle = screen.getByRole('switch', { name: 'Reject hardcoded subtitles' });
    const dvToggle = screen.getByRole('switch', { name: 'Reject Dolby Vision only' });
    expect(hcToggle.getAttribute('aria-checked')).toBe('true');
    expect(dvToggle.getAttribute('aria-checked')).toBe('false');

    // Toggle Dolby Vision only ON
    fireEvent.click(dvToggle);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toEqual({ release_filters: { reject_dv_only: true } });

    // Add a custom Must not contain term
    const blockedInput = screen.getByLabelText('Must not contain');
    fireEvent.change(blockedInput, { target: { value: 'YTS' } });
    fireEvent.keyDown(blockedInput, { key: 'Enter' });
    await waitFor(() => expect(puts).toHaveLength(2));
    expect(puts[1]).toEqual({ release_filters: { must_not_contain: ['YTS'] } });
    expect(screen.getByTestId('mv-rf-must-not-chip').textContent).toContain('YTS');

    // Remove the custom term
    fireEvent.click(screen.getByRole('button', { name: 'Remove YTS' }));
    await waitFor(() => expect(puts).toHaveLength(3));
    expect(puts[2]).toEqual({ release_filters: { must_not_contain: [] } });

    // Never name external tools in Settings > Movies UI
    expect(document.body.textContent || '').not.toMatch(/radarr/i);
  });
});
