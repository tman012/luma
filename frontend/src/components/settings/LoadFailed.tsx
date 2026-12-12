import { FONT } from '@/components/start/StartUI';

/** A settings section whose values couldn't be read (never a blank space). */
export function LoadFailed({ text = "Couldn't load settings" }: { text?: string }) {
  return (
    <div role="alert" data-testid="load-failed" style={{
      minHeight: 120, padding: 16, boxSizing: 'border-box', display: 'flex', alignItems: 'center', justifyContent: 'center',
      textAlign: 'center', fontFamily: FONT, fontSize: 15, color: 'rgba(255,255,255,0.7)',
    }}>{text}</div>
  );
}
