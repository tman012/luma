/** The phone sheets' shared Cast & crew row. */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const openPerson = vi.fn();
vi.mock('@/contexts/ModalHostContext', () => ({ useModalHost: () => ({ openPerson }) }));
import { PhoneCastRow } from '@/components/media/PhoneCastRow';

const cast = [{ name: 'Amy Adams', character: 'Louise', tmdbPersonId: 9273 }, { name: 'Guest', role: 'Himself' }] as never;

describe('PhoneCastRow', () => {
  afterEach(() => { cleanup(); openPerson.mockReset(); });

  it('names each person with their part; a tap opens them, or searches when TMDb has no id', async () => {
    const search = vi.fn();
    await act(async () => { render(<PhoneCastRow cast={cast} ready onPersonSearch={search} />); });
    expect(await screen.findByText('Louise')).toBeTruthy();
    expect(screen.getByText('Himself')).toBeTruthy();
    fireEvent.click(screen.getByText('Amy Adams'));
    expect(openPerson).toHaveBeenCalledWith({ personId: 9273, personName: 'Amy Adams' });
    fireEvent.click(screen.getByText('Guest'));
    expect(search).toHaveBeenCalledWith('Guest', undefined);
  });

  it('draws nothing without a cast', () => {
    expect(render(<PhoneCastRow cast={[]} ready />).container.innerHTML).toBe('');
  });
});
