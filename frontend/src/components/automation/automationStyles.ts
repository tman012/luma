/** The Settings > Automation screens' shared styles. */
import type { CSSProperties } from 'react';

export const W95 = 'rgba(255,255,255,0.95)';
export const RED = '#fca5a5';
export const panel: CSSProperties = { borderRadius: 16, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', boxSizing: 'border-box' };
export const group: CSSProperties = { margin: '0 0 8px', fontSize: 11, fontWeight: 700, letterSpacing: '0.02em', color: '#a5b4fc' };
export const tile: CSSProperties = { borderRadius: 12, background: 'rgba(255,255,255,0.05)', border: '1px solid rgba(255,255,255,0.06)', padding: '10px 12px', minWidth: 0 };
export const pill: CSSProperties = { borderRadius: 20, height: 40, padding: '0 20px' };

/** A reply's list, or [] when it isn't one. */
export const arr = <T,>(x: T[] | null | undefined): T[] => (Array.isArray(x) ? x : []);
export const isObj = (x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object' && !Array.isArray(x);
