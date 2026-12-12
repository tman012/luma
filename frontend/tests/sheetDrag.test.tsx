/** Bottom sheets: drag the handle down to close; an interrupted touch puts the sheet back. */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useSheetDrag } from '@/hooks/useSheetDrag';

afterEach(cleanup);

function Sheet(props: Parameters<typeof useSheetDrag>[0]) {
  const { dragOffset, dragHandlers } = useSheetDrag(props);
  return <div data-testid="sheet" data-offset={dragOffset} {...dragHandlers}><div data-testid="handle" data-sheet-handle /><p data-testid="body" /></div>;
}
const at = (y: number) => ({ touches: [{ clientY: y }] });
const offset = () => screen.getByTestId('sheet').getAttribute('data-offset');
function drag(id: string, by: number) {
  const el = screen.getByTestId(id);
  fireEvent.touchStart(el, at(100));
  fireEvent.touchMove(el, at(100 + by));
  return el;
}

describe('useSheetDrag', () => {
  it('follows the finger and closes past the threshold', () => {
    const onDismiss = vi.fn();
    render(<Sheet onDismiss={onDismiss} threshold={90} />);
    const el = drag('handle', 91);
    expect(offset()).toBe('91');
    fireEvent.touchEnd(el, { touches: [] });
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('a short drag goes back', () => {
    const onDismiss = vi.fn();
    render(<Sheet onDismiss={onDismiss} threshold={90} />);
    fireEvent.touchEnd(drag('handle', 60), { touches: [] });
    expect([offset(), onDismiss.mock.calls.length]).toEqual(['0', 0]);
  });

  it('an interrupted drag goes back and stays open, however far it was', () => {
    const onDismiss = vi.fn();
    render(<Sheet onDismiss={onDismiss} />);
    const el = drag('handle', 300);
    fireEvent.touchCancel(el, { touches: [] });
    fireEvent.touchEnd(el, { touches: [] });
    expect([offset(), onDismiss.mock.calls.length]).toEqual(['0', 0]);
  });

  it('the list inside scrolls: it never drags the sheet', () => {
    render(<Sheet onDismiss={vi.fn()} />);
    drag('body', 200);
    expect(offset()).toBe('0');
  });

  it('does not drag while closing is not allowed', () => {
    render(<Sheet onDismiss={vi.fn()} canDismiss={false} />);
    drag('handle', 200);
    expect(offset()).toBe('0');
  });
});
