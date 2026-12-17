import type { Ratings } from '@/utils/modalParsers';
import { buildRatingItems, RATING_ICON_ASPECT } from '@/utils/ratingIcons';

const SIZE = { iconHeight: 20, fontSize: 14, gap: 24, itemGap: 5 } as const;

interface RatingsBarProps {
  ratings: Ratings;
  style?: React.CSSProperties;
}

export function RatingsBar({ ratings, style }: RatingsBarProps) {
  const items = buildRatingItems(ratings);
  if (items.length === 0) return null;

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: `${SIZE.gap}px`,
        minHeight: `${SIZE.iconHeight}px`,
        marginTop: '12px',
        flexWrap: 'wrap',
        ...style,
      }}
    >
      {items.map((item) => {
        // Fixed box per icon (width from the file's aspect), set before load.
        const h = Math.round(SIZE.iconHeight * (item.heightScale ?? 1));
        const w = Math.round(h * (RATING_ICON_ASPECT[item.icon] ?? 1));
        return (
        <div
          key={item.label}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: `${SIZE.itemGap}px`,
          }}
        >
          <img
            src={item.icon}
            alt={item.label}
            width={w}
            height={h}
            decoding="sync"
            style={{ height: `${h}px`, width: `${w}px`, display: 'block', flexShrink: 0 }}
          />
          <span
            style={{
              fontSize: `${SIZE.fontSize}px`,
              // The value line is exactly the icon height, so the bar is RATINGS_SLOT_SM tall (the reserved row).
              lineHeight: `${SIZE.iconHeight}px`,
              fontWeight: 600,
              color: '#fff',
            }}
          >
            {item.value}
          </span>
        </div>
        );
      })}
    </div>
  );
}

/** Height the bar takes (margin + icon row), reserved on the phone sheet
 *  while ratings are still loading so their arrival doesn't push content. */
export const RATINGS_SLOT_SM = 12 + SIZE.iconHeight;
