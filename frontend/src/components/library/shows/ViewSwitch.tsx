/** TV shows on a computer: List | Calendar, as Sonarr's view buttons. Sits in the toolbar of both views. */
import { segBtn, segOn, segment } from '../LibraryPathsSettings';

export type ShowsView = 'list' | 'calendar';

export function ViewSwitch({ value, onPick }: { value: ShowsView; onPick: (v: ShowsView) => void }) {
  return (
    <div role="group" aria-label="View" style={{ ...segment, flex: 'none' }}>
      {(['list', 'calendar'] as const).map(v => (
        <button key={v} type="button" aria-pressed={v === value} className="lp-focus" data-testid={`shows-view-${v}`}
          onClick={() => onPick(v)} style={{ ...segBtn, height: 32, padding: '0 14px', fontSize: 14, ...(v === value ? segOn : null) }}>
          {v === 'list' ? 'List' : 'Calendar'}
        </button>
      ))}
    </div>
  );
}
