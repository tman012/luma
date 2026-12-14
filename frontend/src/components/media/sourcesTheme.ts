/** Sources surfaces shared by the phone, full-screen and desktop (Expanded)
 * Sources views, so every path draws the same navy theme. */
import type React from 'react';
/** Primary blue (#3b82f6) via the theme token. */
export const SRC_BLUE = 'var(--color-accent)';

/** Content that must sit above a dim or glow layer (text stays readable). */
export const srcAbove: React.CSSProperties = { position: 'relative', zIndex: 1 };

/** Empty, error and loading headings. */
export const SRC_HEADING_COLOR = 'rgba(255,255,255,0.7)';

/** Release rows: 4% white, 8% when expanded or hovered. */
export const SRC_ROW_BG = 'rgba(255,255,255,0.04)';

/** Cancel: glass with a 12% white border. */
export const srcCancelBtn: React.CSSProperties = {
  background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.12)', color: '#fff',
};

/** "1 source", "2 sources". */
export const sourcesCount = (n: number) => `${n} ${n === 1 ? 'source' : 'sources'}`;

/** One empty-state line everywhere (phone and desktop). */
export const NO_SOURCES = 'No sources';
