/** v385: "Finish setting up" on Home for the owner of a new install. Each row is one thing Luma needs, with a tick
 * once it is done; tapping a row opens the Settings page (or connector sheet) that sets it up. Hide puts it away
 * for good (it comes back only while Plex or TMDB is missing). Data: GET /api/setup/checklist. */
import { useCallback, useEffect, useState, type CSSProperties } from 'react';
import { useNavigate } from 'react-router';
import { apiFetch } from '@/apiClient';
import { FONT } from '@/components/start/StartUI';
import { LUMA_BLUE } from '@/ui/lumaButton';

export interface ChecklistItem { id: string; label: string; detail: string; done: boolean; href: string; essential: boolean; optional: boolean }
export interface Checklist { items: ChecklistItem[]; done: number; total: number; essentials_done: boolean; show: boolean }

export function normalizeChecklist(raw: unknown): Checklist | null {
  const r = raw && typeof raw === 'object' ? raw as Record<string, unknown> : null;
  if (!r || !Array.isArray(r.items)) return null;
  const items = (r.items as Record<string, unknown>[])
    .filter(i => i && typeof i.id === 'string' && typeof i.label === 'string' && typeof i.href === 'string')
    .map(i => ({ id: String(i.id), label: String(i.label), detail: String(i.detail ?? ''), done: i.done === true,
      href: String(i.href), essential: i.essential === true, optional: i.optional === true }));
  const done = items.filter(i => i.done).length;
  return { items, done, total: items.length, essentials_done: items.every(i => !i.essential || i.done), show: r.show === true };
}

export async function loadChecklist(): Promise<Checklist | null> {
  try {
    const res = await apiFetch('/api/setup/checklist');
    if (!res.ok) return null;
    return normalizeChecklist(await res.json());
  } catch {
    return null;
  }
}

const card: CSSProperties = {
  boxSizing: 'border-box', width: '100%', maxWidth: 560, borderRadius: 20, padding: '20px 20px 8px', pointerEvents: 'auto',
  background: 'rgba(23,25,52,0.82)', border: '1px solid rgba(255,255,255,0.10)', backdropFilter: 'blur(24px)',
  WebkitBackdropFilter: 'blur(24px)', boxShadow: '0 24px 60px rgba(0,0,0,0.45)', fontFamily: FONT, color: 'rgba(255,255,255,0.95)',
};
const css = `
.luma-setup-row{transition:background 160ms ease}
.luma-setup-row:hover{background:rgba(255,255,255,.05)}
.luma-setup-row:active{background:rgba(255,255,255,.08)}
.luma-setup-row:focus-visible,.luma-setup-hide:focus-visible{outline:2px solid #60a5fa;outline-offset:-2px}
`;

function Mark({ done }: { done: boolean }) {
  return done ? (
    <span aria-hidden="true" style={{ width: 24, height: 24, flex: 'none', borderRadius: 12, background: LUMA_BLUE,
      display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
    </span>
  ) : (
    <span aria-hidden="true" style={{ width: 24, height: 24, flex: 'none', borderRadius: 12, boxSizing: 'border-box',
      border: '2px solid rgba(255,255,255,0.32)' }} />
  );
}

export function SetupChecklist({ owner }: { owner: boolean }) {
  const navigate = useNavigate();
  const [data, setData] = useState<Checklist | null>(null);
  const [hidden, setHidden] = useState(false);
  const load = useCallback(() => { if (owner) void loadChecklist().then(setData); }, [owner]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {                                     // a tab coming back from Settings shows the new ticks
    const onShow = () => { if (document.visibilityState === 'visible') load(); };
    document.addEventListener('visibilitychange', onShow);
    return () => document.removeEventListener('visibilitychange', onShow);
  }, [load]);
  if (!owner || !data || !data.show || hidden) return null;

  const hide = () => {
    setHidden(true);
    void apiFetch('/api/setup/checklist', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hidden: true }) }).catch(() => undefined);
  };
  const next = data.items.find(i => !i.done);
  return (
    <section aria-labelledby="luma-setup-title" data-testid="setup-checklist" style={card}>
      <style>{css}</style>
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12, marginBottom: 6 }}>
        <div style={{ minWidth: 0 }}>
          <h2 id="luma-setup-title" style={{ margin: 0, fontSize: 20, fontWeight: 700 }}>Finish setting up Luma</h2>
          <p data-testid="setup-progress" style={{ margin: '4px 0 0', fontSize: 13, color: 'rgba(255,255,255,0.65)' }}>
            {data.done} of {data.total} done.{next && !data.essentials_done ? ' Start with Plex and TMDB.' : ''}
          </p>
        </div>
        {data.essentials_done && (
          <button type="button" className="luma-setup-hide" data-testid="setup-hide" onClick={hide}
            style={{ flex: 'none', height: 32, padding: '0 12px', borderRadius: 16, border: 'none', background: 'rgba(255,255,255,0.08)',
              color: 'rgba(255,255,255,0.8)', fontFamily: FONT, fontSize: 13, cursor: 'pointer' }}>Hide</button>
        )}
      </div>
      <div role="list" style={{ margin: '8px -8px 0' }}>
        {data.items.map(i => (
          <button key={i.id} type="button" role="listitem" className="luma-setup-row" data-testid={`setup-${i.id}`} data-done={i.done ? 'true' : 'false'}
            onClick={() => navigate(i.href)}
            style={{ display: 'flex', alignItems: 'center', gap: 14, width: '100%', minHeight: 60, padding: '10px 8px', borderRadius: 12,
              border: 'none', background: 'none', color: 'inherit', textAlign: 'left', fontFamily: FONT, cursor: 'pointer' }}>
            <Mark done={i.done} />
            <span style={{ flex: 1, minWidth: 0 }}>
              <span style={{ display: 'block', fontSize: 15, fontWeight: 600, color: i.done ? 'rgba(255,255,255,0.6)' : 'rgba(255,255,255,0.95)' }}>
                {i.label}{i.optional && !i.done ? <span style={{ fontWeight: 400, color: 'rgba(255,255,255,0.5)' }}> (optional)</span> : null}
              </span>
              <span style={{ display: 'block', marginTop: 2, fontSize: 13, color: 'rgba(255,255,255,0.6)' }}>{i.detail}</span>
            </span>
            <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="rgba(255,255,255,0.45)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"><path d="M9 6l6 6-6 6" /></svg>
          </button>
        ))}
      </div>
    </section>
  );
}
