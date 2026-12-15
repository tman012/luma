/** Picking rows in a table on a computer: checkboxes, Shift for a range, and the bar that acts on what is picked. */
import { useRef, useState, type ReactNode } from 'react';
import { FONT } from '@/components/start/StartUI';
import { glassBtn } from '../TvEdit';

export type Picking = {
  picked: Set<number>;
  /** Pick or unpick one row; with *range*, every row from the last one clicked. */
  pick: (id: number, on: boolean, range?: boolean) => void;
  pickAll: (ids: number[], on: boolean) => void;
  clear: () => void;
};

/** *order*: the rows as shown, top to bottom. Rows a filter hides are not picked. */
export function usePicking(order: number[]): Picking {
  const [all, setAll] = useState<Set<number>>(new Set());
  const last = useRef<number | null>(null);
  const pickAll = (ids: number[], on: boolean) =>
    setAll(p => { const n = new Set(p); for (const i of ids) { if (on) n.add(i); else n.delete(i); } return n; });
  const pick = (id: number, on: boolean, range = false) => {
    const [a, b] = [last.current === null ? -1 : order.indexOf(last.current), order.indexOf(id)];
    last.current = id;
    pickAll(range && a >= 0 && b >= 0 ? order.slice(Math.min(a, b), Math.max(a, b) + 1) : [id], on);
  };
  return { picked: new Set(order.filter(i => all.has(i))), pick, pickAll, clear: () => { last.current = null; setAll(new Set()); } };
}

export const someOf = (picked: Set<number>, ids: number[]): boolean | 'mixed' => {
  const n = ids.filter(i => picked.has(i)).length;
  return n === 0 ? false : n === ids.length ? true : 'mixed';
};

export function Check({ state, label, testid, onChange }: {
  state: boolean | 'mixed'; label: string; testid: string; onChange: (on: boolean, range: boolean) => void;
}) {
  return (
    <button type="button" role="checkbox" aria-checked={state} aria-label={label} data-testid={testid} className="lp-focus shows-check"
      onClick={e => { e.stopPropagation(); onChange(state !== true, e.shiftKey); }}>
      {state === true && <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 6L9 17l-5-5" /></svg>}
      {state === 'mixed' && <span aria-hidden="true" style={{ width: 10, height: 2, borderRadius: 1, background: '#fff' }} />}
    </button>
  );
}

/** Over the bottom of the page while anything is picked. */
export function PickedBar({ count, onClear, children }: { count: number; onClear: () => void; children: ReactNode }) {
  if (!count) return null;
  return (
    <>
      <div style={{ height: 72 }} />
      <div role="region" aria-label="Selected" data-testid="shows-picked-bar" style={{
        position: 'fixed', bottom: 24, left: '50%', transform: 'translateX(-50%)', zIndex: 50, display: 'flex', alignItems: 'center', gap: 12,
        padding: '10px 12px 10px 20px', borderRadius: 16, fontFamily: FONT, background: 'rgb(38,31,68)',
        border: '1px solid rgba(255,255,255,0.14)', boxShadow: '0 16px 48px rgba(0,0,0,0.5)',
      }}>
        <span data-testid="shows-picked-count" style={{ fontSize: 14, fontWeight: 600, marginRight: 12 }}>{`${count} selected`}</span>
        {children}
        <button type="button" className="lp-focus tve-glass" data-testid="shows-picked-clear" onClick={onClear} style={glassBtn}>Clear</button>
      </div>
    </>
  );
}

export const showsCss = `
.shows-card{border-radius:16px;background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.08);overflow:hidden}
.shows-row{display:grid;align-items:center;column-gap:12px;padding:0 12px 0 16px;box-sizing:border-box;border-top:1px solid rgba(255,255,255,.06);
  font-size:14px;color:rgba(255,255,255,.7)}
.shows-card>.shows-row:first-child{border-top:none}
.shows-row:hover{background:rgba(255,255,255,.04)}
.shows-row[data-picked]{background:rgba(59,130,246,.12)}
.shows-row>*{min-width:0}
.shows-cut{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.shows-head{font-size:12px;font-weight:600;color:rgba(255,255,255,.5)}
.shows-head:hover{background:none}
.shows-text{padding:0;border:none;background:none;font:inherit;color:inherit;text-align:left;cursor:pointer;border-radius:4px}
.shows-text:hover{color:#fff}
.shows-title{font-weight:600;color:rgba(255,255,255,.95);max-width:100%}
.shows-title:hover{text-decoration:underline}
.shows-check{width:20px;height:20px;padding:0;flex:none;border-radius:6px;cursor:pointer;box-sizing:border-box;display:inline-flex;align-items:center;
  justify-content:center;background:rgba(21,16,42,.6);border:1.5px solid rgba(255,255,255,.5)}
.shows-check[aria-checked=true],.shows-check[aria-checked=mixed]{background:#3b82f6;border-color:#3b82f6}
.shows-bar{display:block;height:4px;border-radius:2px;background:rgba(255,255,255,.1);overflow:hidden}
.shows-bar>span{display:block;height:4px}
`;
