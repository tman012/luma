import { describe, it, expect } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useOneReveal } from '@/hooks/useOneReveal';

type P = { owned: boolean; known: boolean; art: boolean };
const mount = (p: P) => renderHook(({ owned, known, art }: P) => useOneReveal('a', true, true, true, true, false, owned, known, art), { initialProps: p });

describe('v341b: one reveal and the button set', () => {
  it('ownership is decided before the reveal: the reveal waits for it (up to the backdrop deadline), then the set is frozen', () => {
    const h = mount({ owned: false, known: false, art: false });
    expect(h.result.current.revealed).toBe(false);          // a cold search open: ownership lookup still out
    h.rerender({ owned: true, known: true, art: false });
    expect(h.result.current).toEqual({ revealed: true, trailer: false, owned: true });
    h.rerender({ owned: false, known: true, art: true });
    expect(h.result.current.owned).toBe(true);              // frozen for the open: the Watch set never re-flows
    const g = mount({ owned: false, known: false, art: false });
    g.rerender({ owned: false, known: false, art: true });
    expect(g.result.current.revealed).toBe(false);          // the art deadline must not open an unknown action row
    g.rerender({ owned: false, known: true, art: true });
    expect(g.result.current).toEqual({ revealed: true, trailer: false, owned: false });
    g.rerender({ owned: true, known: true, art: true });
    expect(g.result.current.owned).toBe(false);
  });
});
