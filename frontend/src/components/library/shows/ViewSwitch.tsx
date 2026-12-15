/** TV shows on a computer: List | Calendar, as Sonarr's view buttons. Sits in the toolbar of both views. */
import { FONT } from '@/components/start/StartUI';

export type ShowsView = 'list' | 'calendar';
const VIEWS: { id: ShowsView; label: string; icon: React.ReactNode }[] = [
  { id: 'list', label: 'List', icon: <path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" /> },
  { id: 'calendar', label: 'Calendar', icon: <><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></> },
];

export function ViewSwitch({ value, onPick }: { value: ShowsView; onPick: (v: ShowsView) => void }) {
  return (
    <div role="group" aria-label="View" data-testid="shows-view" style={wrap}>
      {VIEWS.map(v => {
        const on = v.id === value;
        return (
          <button key={v.id} type="button" aria-pressed={on} className="lp-focus" data-testid={`shows-view-${v.id}`}
            onClick={() => { if (!on) onPick(v.id); }} style={{ ...btn, ...(on ? btnOn : null) }}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
              strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{v.icon}</svg>
            {v.label}
          </button>
        );
      })}
    </div>
  );
}

const wrap: React.CSSProperties = {
  display: 'inline-flex', flex: 'none', height: 40, padding: 3, boxSizing: 'border-box', borderRadius: 10,
  background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)',
};
const btn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 6, padding: '0 12px', border: 'none', borderRadius: 7, background: 'none',
  color: 'rgba(255,255,255,0.7)', fontSize: 14, fontWeight: 500, fontFamily: FONT, cursor: 'pointer',
};
const btnOn: React.CSSProperties = { background: '#3b82f6', color: '#fff', fontWeight: 600 };
