/** Phone detail sheet row layout constants shared by Movie and TV CompactLayouts. */
import type { CSSProperties } from 'react';
import { tapShell } from '@/services/modalPrefetch';

/** Meta line: year • runtime • genres • content rating pill. */
export const META_ROW: CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  gap: '10px',
  marginTop: '8px',
  flexWrap: 'nowrap',
  fontSize: '14px',
};

/** Primary pill (Watch / Add to Watchlist / In Watchlist). Layout only; each variant adds its colors. */
export const PILL: CSSProperties = {
  width: 'calc(100% - 32px)',
  margin: '20px 16px 0',
  padding: '14px 20px',
  borderRadius: '50px',
  border: 'none',
  fontSize: '16px',
  fontWeight: 600,
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  gap: '10px',
};

/** Known at tap time: the ratings row has a source (Plex, for a title opened by its rating key). */
export function ratingsExpectedAtTap(plexRatings: boolean): boolean {
  return plexRatings && !!tapShell()?.plex;
}

/** Action button box: the circle's slot is the largest circle and the label line is fixed height. */
export const ACTION_CIRCLE_SLOT = '50px';
export const ACTION_LABEL_LINE = 'calc(11px * 1.15)';

/** Overview: wrapper and clamped text (3 lines of 16px at 1.6). */
export const OVERVIEW_WRAP: CSSProperties = { padding: '0 16px', marginBottom: '24px', textAlign: 'left' };
export const OVERVIEW_LINES = 3;
export const OVERVIEW_TEXT: CSSProperties = { fontSize: '16px', lineHeight: 1.6, margin: 0 };
export const OVERVIEW_CLAMP: CSSProperties = {
  display: '-webkit-box',
  WebkitLineClamp: OVERVIEW_LINES,
  WebkitBoxOrient: 'vertical',
  overflow: 'hidden',
};
