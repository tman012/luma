import type { CSSProperties, SyntheticEvent } from 'react';

/** Keep badge taps from reaching the row/card underneath. */
const stop = (e: SyntheticEvent) => e.stopPropagation();
const guard = {
  onTouchStart: stop, onTouchEnd: stop, onPointerDown: stop, onPointerUp: stop, onMouseDown: stop,
};

/** On artwork: glass .10 (v158b Designer), blurred so it reads over any still or poster. */
const OVERLAY: CSSProperties = {
  background: 'rgba(255,255,255,0.10)', border: '1px solid rgba(255,255,255,0.08)',
  backdropFilter: 'blur(12px)', WebkitBackdropFilter: 'blur(12px)',
};

function badgeStyle(size: number, extra?: CSSProperties): CSSProperties {
  return {
    position: 'relative', flexShrink: 0, width: size, height: size, borderRadius: '50%',
    display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 0, margin: 0,
    background: 'rgba(255,255,255,0.12)', border: '1px solid rgba(255,255,255,0.14)',
    color: '#fff', cursor: 'pointer', WebkitTapHighlightColor: 'transparent',
    ...extra,
  };
}

/** Sources badge (same download-arrow icon as the Sources buttons). */
export function SourcesBadge({ onOpen, size = 36, overlay = false }: { onOpen: () => void; size?: number; overlay?: boolean }) {
  const icon = Math.round(size * 0.44);
  return (
    <button
      type="button"
      data-sources-badge
      aria-label="Sources"
      {...guard}
      onClick={(e) => { e.stopPropagation(); onOpen(); }}
      style={badgeStyle(size, overlay ? OVERLAY : undefined)}
    >
      <svg width={icon} height={icon} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
        <polyline points="7 10 12 15 17 10" />
        <line x1="12" y1="15" x2="12" y2="3" />
      </svg>
    </button>
  );
}
