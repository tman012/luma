/** Dec 16 (the CI flake): trackersSettings' "Esc dismisses it" pressed Esc as soon as the dialog was in the page, and on
 *  a loaded runner the dialog's Esc listener wasn't attached yet (a passive effect runs after the dialog is shown), so
 *  the press was lost. A MutationObserver fires Esc the moment the dialog lands, before passive effects can run. */
import { cleanup, render, waitFor } from '@testing-library/react';
import { useEffect, useState } from 'react';
import { afterEach, expect, it } from 'vitest';
import { Modal } from '@/components/trackers/trackersUi';

afterEach(cleanup);

function Late({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState(false);
  useEffect(() => { const t = setTimeout(() => setOpen(true), 0); return () => clearTimeout(t); }, []);   // after act, as data does
  return open ? <Modal wide width={480} label="Add tracker" onClose={onClose}><p>x</p></Modal> : null;
}

it('Esc pressed the moment the dialog appears closes it', async () => {
  let closed = 0;
  const seen = new MutationObserver(() => {
    if (document.querySelector('[role="dialog"]')) {
      seen.disconnect();
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    }
  });
  seen.observe(document.body, { childList: true, subtree: true });
  render(<Late onClose={() => { closed += 1; }} />);
  await waitFor(() => expect(document.querySelector('[role="dialog"]')).not.toBeNull());
  expect(closed).toBe(1);
});
