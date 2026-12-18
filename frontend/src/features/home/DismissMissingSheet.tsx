import { useCallback, useEffect, useState } from 'react';

/**
 * Light confirm sheet for permanently dismissing a What you're missing title (the original app (1b4ea74); v254 also on the
 * Luma's Home, which passes a Home card's title and year).
 */
export function DismissMissingSheet({
  item,
  onConfirm,
  onClose,
  ariaLabel = "Remove from what you're missing",
  kicker = "What you're missing",
  description,
  centered = false,
  confirmLabel = "Don't show again",
  confirmBackground = 'hsla(280, 70%, 42%, 0.95)',
}: {
  item: { title: string; year?: number | string | null };
  onConfirm: () => void;
  onClose: () => void;
  ariaLabel?: string;
  kicker?: string | null;
  description?: string;
  centered?: boolean;
  confirmLabel?: string;
  confirmBackground?: string;
}) {
  const [entered, setEntered] = useState(false);
  const [dismissing, setDismissing] = useState(false);

  useEffect(() => {
    const id = requestAnimationFrame(() => setEntered(true));
    return () => cancelAnimationFrame(id);
  }, []);

  const handleClose = useCallback(() => {
    setDismissing(true);
    window.setTimeout(onClose, 200);
  }, [onClose]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation();
        handleClose();
      }
    }
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [handleClose]);

  const translate = dismissing ? '100%' : entered ? '0%' : '100%';

  return (
    <div className="luma-fullscreen luma-bleed"
      role="dialog"
      aria-modal="true"
      aria-label={ariaLabel}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 80,
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'flex-end',
      }}
    >
      <button
        type="button"
        aria-label="Close"
        onClick={handleClose}
        style={{
          position: 'absolute',
          inset: 0,
          border: 'none',
          background: dismissing ? 'rgba(0,0,0,0)' : 'rgba(0,0,0,0.45)',
          transition: 'background 0.2s ease',
          cursor: 'pointer',
        }}
      />
      <div className="luma-bleed-panel"
        style={{
          position: 'relative',
          background: 'rgba(22, 18, 28, 0.98)',
          borderTopLeftRadius: 18,
          borderTopRightRadius: 18,
          border: '1px solid rgba(255,255,255,0.08)',
          borderBottom: 'none',
          padding: '10px 16px calc(16px + env(safe-area-inset-bottom, 0px))',
          transform: `translateY(${translate})`,
          transition: 'transform 0.22s cubic-bezier(0.22, 1, 0.36, 1)',
          boxShadow: '0 -12px 40px rgba(0,0,0,0.45)',
        }}
      >
        <div
          style={{
            width: 36,
            height: 4,
            borderRadius: 2,
            background: 'rgba(255,255,255,0.18)',
            margin: '0 auto 14px',
          }}
        />
        {kicker ? (
          <p style={{ margin: '0 0 4px', fontSize: 13, color: 'rgba(255,255,255,0.45)', textAlign: centered ? 'center' : undefined }}>
            {kicker}
          </p>
        ) : null}
        <p
          style={{
            margin: description ? '0 0 8px' : '0 0 18px',
            fontSize: centered ? 17 : 16,
            fontWeight: 600,
            color: 'rgba(255,255,255,0.94)',
            lineHeight: 1.3,
            textAlign: centered ? 'center' : undefined,
          }}
        >
          {item.title}
          {item.year ? (
            <span style={{ fontWeight: 500, color: 'rgba(255,255,255,0.45)' }}> ({item.year})</span>
          ) : null}
        </p>
        {description && (
          <p style={{ margin: '0 0 16px', fontSize: 14, color: 'rgba(255,255,255,0.45)' }}>
            {description}
          </p>
        )}
        <button
          type="button"
          onClick={() => {
            onConfirm();
          }}
          style={{
            width: '100%',
            border: 'none',
            borderRadius: 12,
            padding: '14px 16px',
            marginBottom: 8,
            background: confirmBackground,
            color: 'white',
            fontSize: 15,
            fontWeight: 600,
            cursor: 'pointer',
          }}
        >
          {confirmLabel}
        </button>
        <button
          type="button"
          onClick={handleClose}
          style={{
            width: '100%',
            border: '1px solid rgba(255,255,255,0.12)',
            borderRadius: 12,
            padding: '14px 16px',
            background: 'rgba(255,255,255,0.06)',
            color: 'rgba(255,255,255,0.82)',
            fontSize: 15,
            fontWeight: 500,
            cursor: 'pointer',
          }}
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
