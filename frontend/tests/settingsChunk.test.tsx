/** Settings is fetched as its own file: a file that went away with an update reloads the page once, never in a loop. */
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { loadSettings } from '@/pages/settingsChunk';

const gone = () => Promise.reject(new TypeError('Failed to fetch dynamically imported module'));

describe('loading Settings', () => {
  beforeEach(() => sessionStorage.clear());

  it('hands over the page', async () => {
    const reload = vi.fn();
    const page = { SettingsPage: () => null, LibrariesRedirect: () => null };
    expect(await loadSettings(() => Promise.resolve(page as never), reload)).toBe(page);
    expect(reload).not.toHaveBeenCalled();
  });

  it('a missing file reloads the page once, then says so', async () => {
    const reload = vi.fn();
    void loadSettings(gone, reload);
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    const { SettingsPage } = await loadSettings(gone, reload);
    expect(reload).toHaveBeenCalledTimes(1);
    render(<SettingsPage />);
    expect(screen.getByRole('alert').textContent).toBe("Couldn't load settings");
  });
});
