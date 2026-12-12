import { useState, useEffect, useMemo, useCallback } from 'react';
import { NEUTRAL_GLASS } from '../chipGlass';
import { PhoneSourcesSheet } from '../PhoneSourcesSheet';
import { srcAbove, srcCancelBtn, srcPrimaryBtn, SRC_HEADING_COLOR, NO_SOURCES, sourcesCount } from '../sourcesTheme';
import { TrackerStatusNotice } from '../sourcesTrackerStatus';
import { createPortal } from 'react-dom';
import { useLayoutMode } from '@/contexts/LayoutModeContext';
import { useTvSourcesData, type TvProcessedRelease } from './useTvSourcesData';
import { sourcesTargetLabel } from './seasonLabels';
import { buildScopeOptions, filterByScope } from './tvSourcesUtils';
import { ManualMatchPicker } from '@/components/media/ManualMatchPicker';
import { grabToLibrary } from '@/services/allSourcesApi';
import { popupGrab } from '@/components/library/tvCalendarApi';
import { START_GLOW } from '@/components/start/StartUI';
import {
  SegmentRow,
  buildQualityGroups,
  grabDisabledReason,
  IndexerQueryOverride,
  type MediaGrabContext,
  sourceTypeLabel,
} from '@/components/media/sourcesShared';
import {
  releaseKey,
  displayResolution,
  pinRecommendedFirst,
  pickBestInGroup,
  isSameRelease,
} from '@/components/media/releaseRecommend';
import type { SourcesTarget } from './types';

/** What a download from here is for: the season, or one episode of it. */
const grabTargetOf = (target: SourcesTarget) => ({
  season: target.season,
  episode: target.type === 'episode' && typeof target.episode === 'number' ? target.episode : null,
});

// ---------------------------------------------------------------------------
// Expanded-mode sub-components
// ---------------------------------------------------------------------------

function BackButton({ onClick, large }: { onClick: () => void; large?: boolean }) {
  const iconSz = large ? 36 : 30;
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        position: 'absolute', top: '16px', left: '12px', zIndex: 10,
        background: 'transparent', border: 'none', padding: '8px',
        color: 'white', cursor: 'pointer',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        transition: 'opacity var(--m-dur-hover) var(--m-ease-standard)',
      }}
      onMouseEnter={(e) => { e.currentTarget.style.opacity = '0.7'; }}
      onMouseLeave={(e) => { e.currentTarget.style.opacity = '1'; }}
      aria-label="Back"
    >
      <svg width={iconSz} height={iconSz} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
        <polyline points="15 18 9 12 15 6" />
      </svg>
    </button>
  );
}

function SourcesScreen({ children, zIndex, onBack, headerText, large }: {
  children: React.ReactNode;
  zIndex: number;
  onBack: () => void;
  headerText?: string;
  large?: boolean;
}) {
  return (
    <div className="luma-fullscreen luma-bleed luma-bleed-flat"
      style={{
        position: 'fixed', inset: 0, backgroundColor: 'var(--color-kiosk-black)', backgroundImage: START_GLOW, zIndex,
        display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
        padding: '40px clamp(20px, 5vw, 60px)',
      }}
    >
      <BackButton onClick={onBack} large={large} />
      {headerText && (
        <div style={{ position: 'absolute', top: '28px', left: '80px', right: '80px', display: 'flex', justifyContent: 'center', pointerEvents: 'none' }}>
          <h3 data-sources-title style={{ margin: 0, textAlign: 'center', fontSize: '22px', fontWeight: 700, color: 'rgba(255,255,255,0.9)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: '100%' }}>
            {headerText}
          </h3>
        </div>
      )}
      {children}
    </div>
  );
}

// ---------------------------------------------------------------------------
// ExpandedTvSourcesView — 4-level drill-down (quality → type → list → confirm)
// ---------------------------------------------------------------------------

function ExpandedTvSourcesView({
  target,
  tmdbId,
  title,
  year,
  onClose,
  onGrabbed,
  isTablet,
  indexerQuery,
  seedQuery = null,
  onIndexerQueryApply,
  onIndexerQueryClear,
  targetName = null,
}: TvSourcesViewProps & { isTablet: boolean }) {
  // All results are fetched up front (rejected + indexer rows included). We show
  // everything, segmented by resolution → type and sorted by seeders within each
  // segment — no filtering, no toggle.
  const { loading, error, releases, trackers, retry } = useTvSourcesData({
    target, tmdbId, title, year, indexerQuery,
  });

  const grabContext: MediaGrabContext = { tmdbId, title: title ?? '', year: year ?? null };

  const [selectedScope, setSelectedScope] = useState<string | null>(null);
  const [selectedQuality, setSelectedQuality] = useState<string | null>(null);
  const [selectedSourceType, setSelectedSourceType] = useState<string | null>(null);
  const [seeingAll, setSeeingAll] = useState(false);
  const [confirmTarget, setConfirmTarget] = useState<TvProcessedRelease | null>(null);

  // Season / episode scope segmentation. Only season browses offer a choice;
  // when there's a single scope it's applied implicitly (no extra screen).
  const availableScopes = useMemo(
    () => (target.type === 'season' ? buildScopeOptions(releases) : []),
    [releases, target.type],
  );
  const scopedReleases = useMemo(
    () => (target.type === 'season' ? filterByScope(releases, selectedScope) : releases),
    [releases, selectedScope, target.type],
  );
  const showScopeStep = target.type === 'season' && availableScopes.length > 1 && !selectedScope;
  const [confirmLoading, setConfirmLoading] = useState(false);
  const [grabError, setGrabError] = useState<string | null>(null);
  const [matchPickerFor, setMatchPickerFor] = useState<TvProcessedRelease | null>(null);

  const targetLabel = sourcesTargetLabel(target, targetName);
  const headerText = loading ? `Searching for ${targetLabel}` : targetLabel;

  // Escape key navigation
  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation();
        if (confirmTarget) setConfirmTarget(null);
        else if (seeingAll) setSeeingAll(false);
        else if (selectedSourceType) { setSelectedSourceType(null); setSeeingAll(false); }
        else if (selectedQuality) { setSelectedQuality(null); setSeeingAll(false); }
        else if (selectedScope && availableScopes.length > 1) setSelectedScope(null);
        else onClose();
      }
    }
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [onClose, confirmTarget, seeingAll, selectedSourceType, selectedQuality, selectedScope, availableScopes]);

  // Grab-to-library with an explicit identity (used directly, or after the picker).
  const runLibraryGrab = useCallback(async (
    release: TvProcessedRelease,
    identity: { tmdbId?: number; title: string; year: number | null },
  ) => {
    setConfirmLoading(true);
    setGrabError(null);
    // v300: TV grabToLibrary → /api/settings/tv/grab (tv_grab / luma-tv), never movie add.
    const result = await grabToLibrary({
      downloadUrl: release.downloadUrl ?? '',
      torrentName: release.title,
      tmdbId: identity.tmdbId,
      mediaType: 'tv',
      title: identity.title,
      year: identity.year,
      ...grabTargetOf(target),
    });
    setConfirmLoading(false);
    if (result.success) {
      setConfirmTarget(null);
      setMatchPickerFor(null);
      onGrabbed();
      return;
    }
    setGrabError(result.error || 'Failed to add download');
  }, [onGrabbed, target]);

  const handleConfirmDownload = useCallback(async () => {
    if (!confirmTarget) return;
    const disabled = grabDisabledReason(confirmTarget);
    if (disabled) { setGrabError(disabled); return; }

    // No confident identity → confirm the match first.
    if (!tmdbId) {
      setMatchPickerFor(confirmTarget);
      return;
    }
    if (!confirmTarget.downloadUrl) {
      setGrabError('This release has no download link');
      return;
    }
    // v158c (PM): grabs go through Luma's own path (the TV category).
    setConfirmLoading(true);
    setGrabError(null);
    const r = await popupGrab({
      tmdb_id: tmdbId, ...grabTargetOf(target),
      download_url: confirmTarget.downloadUrl, title: confirmTarget.title,
      indexer: confirmTarget.indexer, quality: confirmTarget.quality, size: confirmTarget.size,
    });
    setConfirmLoading(false);
    if (!r.ok) {
      setGrabError(r.error);
      return;
    }
    setConfirmTarget(null);
    onGrabbed();
  }, [confirmTarget, onGrabbed, tmdbId, target]);

  const qualityGroups = buildQualityGroups(scopedReleases);
  const selectedGroup = selectedQuality ? qualityGroups.find((g) => g.quality === selectedQuality) : null;
  const selectedReleases = selectedGroup && selectedSourceType
    ? selectedGroup.sourceTypes.find((st) => st.type === selectedSourceType)?.items ?? []
    : [];

  return (
    <>
      {/* Level 1: Scope (season/episode) or quality selection */}
      <SourcesScreen
        zIndex={10001}
        onBack={() => {
          if (target.type === 'season' && selectedScope && availableScopes.length > 1) setSelectedScope(null);
          else onClose();
        }}
        headerText={headerText}
        large={isTablet}
      >
        <div style={{ position: 'absolute', top: isTablet ? '88px' : '72px', left: 0, right: 0, zIndex: 2 }}>
          <IndexerQueryOverride
            mediaTitle={title ?? ''}
            defaultQuery={seedQuery}
            appliedQuery={indexerQuery}
            onApply={onIndexerQueryApply}
            onClear={onIndexerQueryClear}
            disabled={loading}
          />
        </div>
        {loading && (
          <div data-sources-state="loading" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '20px', color: SRC_HEADING_COLOR, fontSize: '22px', ...srcAbove }}>
            <div style={{ width: '40px', height: '40px', border: '3px solid rgba(255,255,255,0.15)', borderTopColor: 'rgba(255,255,255,0.7)', borderRadius: '50%', animation: 'tvSourcesSpin 0.8s linear infinite' }} />
            Searching for sources…
          </div>
        )}
        {!loading && error && (
          <div data-sources-state="error" style={{ color: SRC_HEADING_COLOR, fontSize: '22px', ...srcAbove }}>
            Failed to load sources
          </div>
        )}
        {/* Scope rows — pick Full season vs an individual episode first. */}
        {!loading && !error && showScopeStep && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', width: '100%', maxWidth: '560px' }}>
            {availableScopes.map((s) => (
              <SegmentRow
                key={s.key}
                label={s.label}
                count={s.count}
                onClick={() => setSelectedScope(s.key)}
              />
            ))}
          </div>
        )}
        {!loading && !error && !showScopeStep && scopedReleases.length === 0 && (trackers.length > 0
          ? <TrackerStatusNotice trackers={trackers} onRetry={retry} fontSize={22} />
          : <div data-sources-state="empty" style={{ color: SRC_HEADING_COLOR, fontSize: '22px', ...srcAbove }}>{NO_SOURCES}</div>
        )}
        {!loading && !error && !showScopeStep && qualityGroups.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', width: '100%', maxWidth: '560px' }}>
            {qualityGroups.map((group) => (
              <SegmentRow
                key={group.quality}
                label={displayResolution(group.quality)}
                count={group.totalCount}
                onClick={() => { setSelectedQuality(group.quality); setSelectedSourceType(null); setSeeingAll(false); }}
              />
            ))}
          </div>
        )}
        <style>{`
          @keyframes tvSourcesSpin { to { transform: rotate(360deg); } }
          @media (hover: hover) {
            [data-source-tile]:hover { background: rgba(255,255,255,0.08) !important; border-color: rgba(255,255,255,0.25) !important; }
            [data-source-row]:hover { background: rgba(255,255,255,0.08) !important; border-color: rgba(255,255,255,0.25) !important; }
          }
        `}</style>
      </SourcesScreen>

      {/* Level 2: Source type pills with inline recommended expand */}
      {selectedQuality && selectedGroup && !seeingAll && (
        <SourcesScreen zIndex={10002} onBack={() => { setSelectedQuality(null); setSelectedSourceType(null); setSeeingAll(false); }} headerText={`${displayResolution(selectedQuality)} · ${headerText}`} large={isTablet}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', width: '100%', maxWidth: '560px' }}>
            {selectedGroup.sourceTypes.map((st) => {
              const open = selectedSourceType === st.type;
              const recommended = open ? pickBestInGroup(st.items) : null;
              const ageDays = recommended && recommended.age != null ? Math.round(recommended.age) : null;
              return (
                <div key={st.type}>
                  <SegmentRow
                    label={sourceTypeLabel(st.type)}
                    count={st.items.length}
                    releases={st.items}
                    onClick={() => setSelectedSourceType(prev => prev === st.type ? null : st.type)}
                  />
                  {open && recommended && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginTop: '8px' }}>
                      <p style={{ fontSize: '14px', fontWeight: 500, color: 'rgba(255,255,255,0.4)', textAlign: 'center', margin: 0 }}>Recommended</p>
                      <div
                        onClick={() => { setConfirmTarget(recommended); setGrabError(null); }}
                        style={{
                          display: 'flex', flexDirection: 'column', gap: '10px',
                          padding: '18px 22px',
                          background: recommended.rejected ? '#2a2520' : 'rgba(255,255,255,0.04)',
                          border: '2px solid rgba(74, 222, 128, 0.45)',
                          borderLeft: '3px solid #4ade80',
                          borderRadius: '16px',
                          cursor: 'pointer', minHeight: '72px',
                        }}
                        data-source-row
                      >
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', alignItems: 'center' }}>
                          <span style={{
                            display: 'inline-block', padding: '4px 12px', borderRadius: '10px', fontSize: '13px', fontWeight: 700,
                            background: NEUTRAL_GLASS.bg, color: NEUTRAL_GLASS.fg,
                            border: `1px solid ${NEUTRAL_GLASS.border}`,
                          }}>
                            {recommended.indexer}
                          </span>
                        </div>
                        <span style={{ fontSize: '14px', fontWeight: 500, color: '#fff', wordBreak: 'break-word', lineHeight: 1.4 }}>
                          {recommended.title}
                        </span>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', fontSize: '15px' }}>
                          <span style={{ color: '#fff', fontWeight: 600 }}>{recommended.sizeGb ? `${recommended.sizeGb} GB` : '—'}</span>
                          <span style={{ color: 'rgba(255,255,255,0.7)', textAlign: 'center' }}>{ageDays != null ? `${ageDays}d ago` : '—'}</span>
                          <span style={{ color: '#4ade80', textAlign: 'right', fontWeight: 600 }}>{recommended.seeders} seeders</span>
                        </div>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'flex-end', padding: '0 4px' }}>
                        {st.items.length > 1 ? (
                          <button
                            type="button"
                            onClick={() => setSeeingAll(true)}
                            style={{
                              display: 'inline-flex', alignItems: 'center', gap: '4px',
                              padding: 0, border: 'none', background: 'transparent',
                              color: 'rgba(255,255,255,0.4)', fontSize: '13px', fontWeight: 600, cursor: 'pointer',
                            }}
                          >
                            See all {st.items.length}
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                              <polyline points="9 18 15 12 9 6" />
                            </svg>
                          </button>
                        ) : (
                          <span style={{ fontSize: '13px', color: 'rgba(255,255,255,0.35)' }}>{sourcesCount(st.items.length)}</span>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </SourcesScreen>
      )}

      {/* Level 4: See-all for one source type */}
      {selectedQuality && selectedSourceType && seeingAll && (() => {
        const recommended = pickBestInGroup(selectedReleases);
        const rows = pinRecommendedFirst(
          [...selectedReleases].sort((a, b) => b.seeders - a.seeders),
          recommended,
        );
        return (
          <SourcesScreen zIndex={10004} onBack={() => setSeeingAll(false)} headerText={`${displayResolution(selectedQuality)} · ${sourceTypeLabel(selectedSourceType)}`}>
            <div data-scroll-container className="luma-scroll-y" style={{ flex: 1, overflowY: 'auto', WebkitOverflowScrolling: 'touch', overscrollBehavior: 'contain', touchAction: 'pan-y', width: '100%', maxWidth: '900px', paddingTop: '40px' }}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                {rows.map((release) => {
                  const ageDays = release.age != null ? Math.round(release.age) : null;
                  const isRec = !!recommended && isSameRelease(release, recommended);
                  return (
                    <div
                      key={releaseKey(release)}
                      onClick={() => { setConfirmTarget(release); setGrabError(null); }}
                      style={{
                        display: 'flex', flexDirection: 'column', gap: '10px',
                        padding: '18px 22px',
                        background: release.rejected ? '#2a2520' : 'rgba(255,255,255,0.04)',
                        border: `2px solid ${isRec ? 'rgba(74, 222, 128, 0.45)' : (release.rejected ? 'rgba(245, 158, 11, 0.25)' : 'rgba(255, 255, 255, 0.15)')}`,
                        borderLeft: `3px solid ${isRec ? '#4ade80' : (release.rejected ? 'rgba(245, 158, 11, 0.5)' : 'rgba(255,255,255,0.15)')}`,
                        borderRadius: '16px',
                        cursor: 'pointer', minHeight: '72px',
                        outline: 'none', WebkitTapHighlightColor: 'transparent',
                      }}
                      data-source-row
                    >
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', alignItems: 'center' }}>
                          <span style={{
                            display: 'inline-block', padding: '4px 12px', borderRadius: '10px', fontSize: '13px', fontWeight: 700,
                            background: NEUTRAL_GLASS.bg, color: NEUTRAL_GLASS.fg,
                            border: `1px solid ${NEUTRAL_GLASS.border}`,
                          }}>
                            {release.indexer}
                          </span>
                        </div>
                        <span style={{ fontSize: '14px', fontWeight: 500, color: '#fff', wordBreak: 'break-word', lineHeight: 1.4 }}>
                          {release.title}
                        </span>
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', fontSize: '15px', paddingLeft: '2px' }}>
                        <span style={{ color: '#fff', fontWeight: 600, textAlign: 'left' }}>
                          {release.sizeGb ? `${release.sizeGb} GB` : '\u2014'}
                        </span>
                        <span style={{ color: 'rgba(255,255,255,0.7)', textAlign: 'center' }}>
                          {ageDays != null ? `${ageDays}d ago` : '\u2014'}
                        </span>
                        <span style={{ color: '#4ade80', textAlign: 'right', fontWeight: 600 }}>
                          {release.seeders} seeders
                        </span>
                      </div>
                      {release.rejected && release.rejectionReasons && release.rejectionReasons.length > 0 && (
                        <div style={{ fontSize: '11px', color: '#f59e0b', opacity: 0.85, lineHeight: 1.4 }}>
                          {release.rejectionReasons.join(' \u2022 ')}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </SourcesScreen>
        );
      })()}

      {/* Level 5: Confirm download */}
      {confirmTarget && (() => {
        const disabledReason = grabDisabledReason(confirmTarget);
        return (
        <SourcesScreen zIndex={10005} onBack={() => setConfirmTarget(null)}>
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap', justifyContent: 'center', marginBottom: '16px' }}>
            <span style={{
              display: 'inline-block', padding: '6px 18px', borderRadius: '12px', fontSize: '15px', fontWeight: 700,
              background: NEUTRAL_GLASS.bg, color: NEUTRAL_GLASS.fg,
              border: `1px solid ${NEUTRAL_GLASS.border}`,
            }}>
              {confirmTarget.indexer}
            </span>
          </div>
          <div style={{ background: 'linear-gradient(rgba(255,255,255,0.06), rgba(255,255,255,0.06)), #111318', borderRadius: '20px', padding: '36px', width: '520px', maxWidth: '90%', border: '1px solid rgba(255,255,255,0.08)' }}>
            <p style={{ margin: '0 0 16px', fontSize: '15px', fontWeight: 500, color: '#fff', lineHeight: 1.5, wordBreak: 'break-word', textAlign: 'center' }}>
              {confirmTarget.title}
            </p>
            {disabledReason && (
              <div style={{
                background: 'rgba(148,163,184,0.12)', border: '1px solid rgba(148,163,184,0.3)',
                borderRadius: '12px', padding: '12px 16px', marginBottom: '16px',
                fontSize: '13px', color: '#cbd5e1', lineHeight: 1.5, textAlign: 'center',
              }}>
                {disabledReason}
              </div>
            )}
            <div style={{ display: 'flex', gap: '20px', fontSize: '15px', justifyContent: 'center', flexWrap: 'wrap', marginBottom: grabError ? '16px' : '28px' }}>
              <span style={{ color: 'rgba(255,255,255,0.7)', fontWeight: 600 }}>
                {confirmTarget.sizeGb ? `${confirmTarget.sizeGb} GB` : '\u2014'}
              </span>
              <span style={{ color: 'rgba(255,255,255,0.55)' }}>
                {confirmTarget.seeders} seeders
              </span>
            </div>
            {grabError && (
              <div style={{
                background: 'rgba(239, 68, 68, 0.15)', border: '1px solid rgba(239, 68, 68, 0.3)',
                borderRadius: '12px', padding: '12px 16px', marginBottom: '16px',
                fontSize: '13px', color: '#fca5a5', lineHeight: 1.5, textAlign: 'center',
              }}>
                {grabError}
              </div>
            )}
            <div style={{ display: 'flex', gap: '16px', justifyContent: 'center' }}>
              <button
                type="button" onClick={() => setConfirmTarget(null)} disabled={confirmLoading}
                style={{
                  padding: '16px 36px', borderRadius: '50px',
                  ...srcCancelBtn,
                  color: '#fff', fontSize: '18px', fontWeight: 600, minHeight: '56px',
                  cursor: confirmLoading ? 'default' : 'pointer', transition: 'background var(--m-dur-hover) var(--m-ease-standard), border-color var(--m-dur-hover) var(--m-ease-standard)',
                }}
              >
                Cancel
              </button>
              <button
                type="button" onClick={handleConfirmDownload} disabled={confirmLoading || !!disabledReason}
                style={{
                  padding: '16px 40px', borderRadius: '50px',
                  ...srcPrimaryBtn,
                  color: '#fff', fontSize: '18px', fontWeight: 600, minHeight: '56px',
                  cursor: (confirmLoading || disabledReason) ? 'default' : 'pointer', transition: 'background var(--m-dur-hover) var(--m-ease-standard), border-color var(--m-dur-hover) var(--m-ease-standard)',
                  opacity: (confirmLoading || disabledReason) ? 0.5 : 1,
                }}
              >
                {confirmLoading ? 'Sending…' : 'Download'}
              </button>
            </div>
          </div>
        </SourcesScreen>
        );
      })()}

      {/* Manual match picker \u2014 blocks grab until an identity is confirmed */}
      {matchPickerFor && (
        <div style={{ position: 'relative', zIndex: 10100 }}>
        <ManualMatchPicker
          initialQuery={grabContext.title || matchPickerFor.title}
          mediaType="tv"
          onCancel={() => setMatchPickerFor(null)}
          onSelect={(m) => runLibraryGrab(matchPickerFor, { tmdbId: m.tmdb_id, title: m.title, year: m.year })}
        />
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// CompactTvSourcesView — the phone sheet
// ---------------------------------------------------------------------------

const SEASON_SCOPES = { options: buildScopeOptions, filter: filterByScope };

function CompactTvSourcesView({
  target, tmdbId, title, year, onClose, onGrabbed, indexerQuery, seedQuery, onIndexerQueryApply, onIndexerQueryClear,
  targetName = null,
}: TvSourcesViewProps) {
  const { loading, error, releases, trackers, retry } = useTvSourcesData({
    target, tmdbId, title, year, indexerQuery,
  });
  const grabTarget = useMemo(() => grabTargetOf(target), [target]);
  const label = sourcesTargetLabel(target, targetName);
  return (
    <PhoneSourcesSheet
      mediaType="tv"
      releases={releases}
      loading={loading}
      error={error}
      trackers={trackers}
      onRetry={retry}
      grabContext={{ tmdbId, title: title ?? '', year: year ?? null }}
      grabTarget={grabTarget}
      heading={loading ? `Searching for ${label}` : label}
      scopes={target.type === 'season' ? SEASON_SCOPES : undefined}
      zIndex={10020}
      indexerQuery={indexerQuery}
      seedQuery={seedQuery}
      onIndexerQueryApply={onIndexerQueryApply}
      onIndexerQueryClear={onIndexerQueryClear}
      onClose={onClose}
      onGrabbed={onGrabbed}
    />
  );
}

// ---------------------------------------------------------------------------
// TvSourcesPanel — unified entry point, switches on layout mode
// ---------------------------------------------------------------------------

interface TvSourcesPanelProps {
  target: SourcesTarget;
  tmdbId?: number;
  /** Show title — feeds the ungated indexer sweep + grab-to-library identity. */
  title?: string;
  /** Show first-air year. */
  year?: number | null;
  onClose: () => void;
  onGrabbed: () => void;
  /** Original app-search query — default plain-text override draft. */
  seedQuery?: string | null;
  /** Episode or season name for the sheet title. */
  targetName?: string | null;
}

interface TvSourcesViewProps extends TvSourcesPanelProps {
  /** Plain-text indexer override (owned by TvSourcesPanel). */
  indexerQuery: string | null;
  onIndexerQueryApply: (query: string) => void;
  onIndexerQueryClear: () => void;
}

export function TvSourcesPanel(props: TvSourcesPanelProps) {
  const { mode, isTablet } = useLayoutMode();
  // Plain-text override for indexer/Prowlarr only — never replaces modal identity.
  // seedQuery only prefills the Override draft; do NOT auto-apply as indexerQuery
  // (same Search vs Home segmentation fix as movie SourcesPanel).
  const [indexerQuery, setIndexerQuery] = useState<string | null>(null);
  const overrideProps = {
    indexerQuery,
    onIndexerQueryApply: setIndexerQuery,
    onIndexerQueryClear: () => setIndexerQuery(null),
  };

  // Portal to body so Sources always layers above whichever sheet/grid opened it.
  if (mode === 'compact') {
    return createPortal(<CompactTvSourcesView {...props} {...overrideProps} />, document.body);
  }

  // Portal so it layers above the season/episode grids (fixed overlays on body).
  return createPortal(<ExpandedTvSourcesView {...props} {...overrideProps} isTablet={isTablet} />, document.body);
}
