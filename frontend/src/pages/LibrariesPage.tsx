/** Settings (/settings/<section>), docs/design/settings-page-spec.md and docs/design/mobile-settings-spec.md (row behavior).
 * On a computer this is the whole app: a full page with the logo and the avatar over the background, a left section
 * list and the section on the right. A new install's "Finish setting up" card leads the first section.
 * Phone: a full-screen sheet (X close, section list); a section pushes in with a back chevron.
 * Home screen is the Libraries list (drag to reorder, switch on/off, instant save). */
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from 'react-router';
import { useAuth } from '@/contexts/AuthContext';
import { FONT, GlowLayer, LOGO_SRC, NAVY_BG, glowPage } from '@/components/start/StartUI';
import { assetUrl } from '@/urlHelpers';
import { LUMA_BLUE } from '@/ui/lumaButton';
import {
  DEFAULT_RAIL_SORT, RAIL_SORT_OPTIONS, fetchHomePills, fetchLibraries, move, railSortLabel,
  saveHomePills, saveLibraries, type HomePill, type Library, type RailSort,
} from '@/components/home/homeApi';
import { homePage } from '@/pages/HomePage';
import { useBodyScroll } from '@/hooks/useBodyScroll';
import { useDesktop } from '@/hooks/useDesktop';
import { SetupChecklist } from '@/components/home/SetupChecklist';
import { ChevronIcon, ChevronLeftIcon, GripIcon, XIcon } from '@/components/nav/AppNav';
import { UserMenu } from '@/components/nav/UserMenu';
import { NoticeToast } from '@/components/start/SetupToast';
import { usePlexOwner } from '@/components/home/PlexSettings';
import { ConnectorsSettings, type ConnectorId } from '@/components/home/ConnectorsSettings';
import { NotificationsSettings } from '@/components/home/NotificationsSettings';
import { TrackersSettings, useTrackersAccess } from '@/components/trackers/TrackersSettings';
import { LibraryPathsSettings } from '@/components/library/LibraryPathsSettings';
import { SectionTrackersList } from '@/components/settings/SectionTrackersList';
import { TvLibrarySettings } from '@/components/library/TvLibrarySettings';
import { TV_SETTINGS_PATH, TV_SETTINGS_VIEWS } from '@/components/library/tvSettingsRoutes';
import { MoviesSettings } from '@/components/movies/MoviesSettings';
import { AutomationPage } from '@/components/automation/AutomationPage';
import { RoomsSettings } from '@/components/rooms/RoomsSettings';
import { SAVE_FAILED } from '@/utils/messages';

export const SETTINGS_SECTIONS = [
  { slug: 'home-screen', label: 'iOS/Android' },
  { slug: 'rooms', label: 'Rooms' },   // v224: owner only (Option A)
  { slug: 'connectors', label: 'Connectors' },   // owner only
  { slug: 'notifications', label: 'Notifications' },   // v280: owner only, Web Push (prod Services)
  { slug: 'trackers', label: 'Trackers' },   // owner with a session only
  { slug: 'library-paths', label: 'Library paths' },   // owner only
  { slug: 'movies', label: 'Movies' },   // v200: owner only
  { slug: 'tv', label: 'TV' },   // owner only
  { slug: 'automation', label: 'Automation' },   // v252: owner only (Genre Roulette)
] as const;
const DEFAULT_SECTION = SETTINGS_SECTIONS[0].slug;
export { SAVE_FAILED };

/** /settings/libraries is now /settings/home-screen. */
export function LibrariesRedirect() {
  return <Navigate to={`/settings/${DEFAULT_SECTION}`} replace />;
}

/** v385: /settings/connectors#tmdb (the setup checklist's links) opens that connector's sheet. */
const CONNECTOR_IDS: readonly ConnectorId[] = ['plex', 'qbittorrent', 'homeassistant', 'tmdb', 'omdb', 'tvdb', 'trakt'];
export function connectorFromHash(hash: string): ConnectorId | undefined {
  const id = hash.replace(/^#/, '') as ConnectorId;
  return CONNECTOR_IDS.includes(id) ? id : undefined;
}

export function SettingsPage() {
  const { authenticated, loading, user, implicit, logout } = useAuth();
  const { section, '*': sub } = useParams();
  const wide = useDesktop();
  const navigate = useNavigate();
  const { hash } = useLocation();
  const [query] = useSearchParams();
  const [busy, setBusy] = useState(false);
  const owner = usePlexOwner(!!user?.is_admin);
  // Trackers: the API serves only the owner signed in with a session (never the implicit LAN owner).
  const trackersOk = useTrackersAccess(!!user?.is_admin && !implicit && authenticated);
  useBodyScroll();
  if (loading) return null;
  if (!authenticated) return <Navigate to="/login" replace />;
  // Premium pass: Plex lives under Connectors (Plex sign-in still returns to /settings/plex).
  if (section === 'plex') return <Navigate to="/settings/connectors#plex" replace />;
  const known = SETTINGS_SECTIONS.find(s => s.slug === section);
  // v327 (Taylor 10:42): Settings > TV is one page (TV_SETTINGS_PATH); /settings/tv stays the TV views
  // (Series | Calendar | Import) that Home > Calendar opens. Old Libraries/Options deep links land on Settings > TV.
  if (known?.slug === 'tv') {
    const v = query.get('view');
    if (!sub && v && (TV_SETTINGS_VIEWS as readonly string[]).includes(v)) return <Navigate to={TV_SETTINGS_PATH} replace />;
    if (sub && sub !== 'settings') return <Navigate to={TV_SETTINGS_PATH} replace />;
  }
  const tvSettings = known?.slug === 'tv' && sub === 'settings';
  const tvViews = known?.slug === 'tv' && !tvSettings;
  const sectionHref = (slug: string) => (slug === 'tv' ? TV_SETTINGS_PATH : `/settings/${slug}`);
  if (section && !known) return <Navigate to={`/settings/${DEFAULT_SECTION}`} replace />;
  const ownerOnly = (slug: string) => slug === 'connectors' || slug === 'notifications' || slug === 'library-paths' || slug === 'tv' || slug === 'movies' || slug === 'rooms' || slug === 'automation';
  if (known && ownerOnly(known.slug) && owner === false) return <Navigate to={`/settings/${DEFAULT_SECTION}`} replace />;
  if (known?.slug === 'trackers' && trackersOk === false) return <Navigate to={`/settings/${DEFAULT_SECTION}`} replace />;
  const admin = !!user?.is_admin;
  // /settings/tv is the calendar and the series on a phone; on a computer, the shows to edit (List | Calendar), with a place of their own.
  const title = known && (wide && tvViews ? 'TV shows' : known.label);
  const sections = SETTINGS_SECTIONS.filter(s => (s.slug === 'trackers' ? trackersOk : !ownerOnly(s.slug) || owner));
  const content = (slug: string) => slug === 'connectors'
      ? (owner ? <ConnectorsSettings initial={connectorFromHash(hash)} onInitialClosed={() => navigate('/settings/connectors', { replace: true })} /> : null)
      : slug === 'notifications'
        ? (owner ? <NotificationsSettings /> : null)
      : slug === 'trackers'
        ? (trackersOk ? <TrackersSettings wide={wide} onExit={() => navigate('/settings')} /> : null)
        : slug === 'library-paths'
          ? (owner ? <LibraryPathsSettings wide={wide} /> : null)
          : slug === 'movies'
            ? (owner ? <MoviesSettings wide={wide} /> : null)
          : slug === 'automation'
            ? (owner ? <AutomationPage wide={wide} /> : null)
          : slug === 'rooms'
            ? (owner ? <RoomsSettings wide={wide} onExit={() => navigate('/settings')} /> : null)
          : slug === 'tv'
            ? (owner ? <TvLibrarySettings wide={wide} mode={tvSettings ? 'settings' : 'views'} options={<SectionTrackersList section="tv" label="Trackers" wide={wide} />} /> : null)
            : wide
              ? <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}><div style={deskCard}><LibrariesEditor /></div><HomeButtonsEditor card /></div>
              : <><LibrariesEditor /><HomeButtonsEditor /></>;
  // Trackers and Rooms draw their own title row (desktop) and header (phone: Plus, pushed pages).
  const ownChrome = known?.slug === 'trackers' || known?.slug === 'rooms';

  if (wide) {
    if (!known) return <Navigate to={`/settings/${DEFAULT_SECTION}`} replace />;
    const signOut = async () => { setBusy(true); await logout(); navigate('/login', { replace: true }); };
    return (
      <div style={settingsPage} data-step="settings" data-layout="desktop">
        <GlowLayer />
        <style>{css}</style>
        <header style={deskHeader}>
          <Link to="/settings" aria-label="Settings home" style={{ display: 'inline-flex', borderRadius: 12 }} className="luma-focus">
            <img src={assetUrl(LOGO_SRC)} alt="Luma" data-testid="settings-logo" style={{ height: 64, width: 'auto' }} draggable={false} />
          </Link>
          {!implicit
            ? <UserMenu name={user?.name || ''} admin={admin} busy={busy} onSignOut={signOut} size={48} />
            : <span style={{ width: 48 }} />}
        </header>
        <div style={deskPage}>
          <nav aria-label="Settings" data-testid="settings-nav" style={{ width: NAV_W, flex: 'none' }}>
            <h1 style={navHeading}>Settings</h1>
            <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
              {sections.flatMap(s => [
                ...(s.slug === 'tv' ? [{ label: 'TV shows', to: '/settings/tv' }] : []), { label: s.label, to: sectionHref(s.slug) },
              ]).map(s => {
                const on = s.label === title;
                return (
                  <li key={s.to}>
                    <Link to={s.to} className="luma-section-item" aria-current={on ? 'page' : undefined}
                      style={{ ...navItem, ...(on ? navItemOn : null) }}>
                      {on && <span style={bar} aria-hidden="true" />}
                      {s.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </nav>
          <main data-testid="settings-main" style={{ flex: 1, minWidth: 0, maxWidth: known.slug === 'rooms' || tvViews ? undefined : known.slug === 'automation' ? 1120 : 720 }}>
            {!ownChrome && <h2 style={deskTitle}>{title}</h2>}
            {known.slug === DEFAULT_SECTION && <div style={setup}><SetupChecklist owner={admin && !implicit} /></div>}
            {content(known.slug)}
          </main>
        </div>
      </div>
    );
  }

  // Phone: the Settings sheet; /settings lists the sections, a section pushes in.
  // v276 (Taylor): match Home's full-bleed bottom — in-flow minHeight 100dvh + document
  // scroll (useBodyScroll). Fixed overflow-y:auto sheets clip at the iOS home indicator
  // (see useBodyScroll.ts); v266 luma-fullscreen height mocks passed, real phone did not.
  return (
    <div style={sheetPage} data-step="settings" data-layout="phone">
      <style>{css}</style>
      <div role="dialog" aria-modal="true" aria-label="Settings" data-testid="settings-sheet" className="luma-sheet" style={sheet}>
        {!known ? (
          <div key="list" data-scroll-content style={{ paddingBottom: SHEET_SCROLL_PAD }}>
            <SheetHeader title="Settings" onClose={() => navigate('/')} />
            <ul style={{ listStyle: 'none', margin: '16px 0 0', padding: 0 }} data-testid="settings-list">
              {sections.map((s, i) => (
                <li key={s.slug}>
                  <Link to={sectionHref(s.slug)} className="luma-sheet-row" style={sheetRow}>
                    <span style={{ flex: 1 }}>{s.label}</span>
                    <span style={{ display: 'inline-flex', color: 'rgba(255,255,255,0.3)' }}><ChevronIcon size={18} /></span>
                    {i < sections.length - 1 && <span style={divider} aria-hidden="true" />}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <div key={known.slug} className="luma-push" data-testid="settings-section">
            {!ownChrome && <SheetHeader title={known.label} onBack={tvViews ? undefined : () => navigate('/settings')} onClose={() => navigate('/')} />}
            <div data-scroll-content style={{ paddingBottom: SHEET_SCROLL_PAD }}>{content(known.slug)}</div>
          </div>
        )}
      </div>
    </div>
  );
}

/** 56px sheet header: a circular X (or back chevron) left, centered title.
 * Swipe down on the header closes the sheet. */
function SheetHeader({ title, onBack, onClose }: { title: string; onBack?: () => void; onClose: () => void }) {
  const startY = useRef<number | null>(null);
  return (
    <header style={sheetHeader}
      onPointerDown={e => { startY.current = e.clientY; }}
      onPointerUp={e => { if (startY.current !== null && e.clientY - startY.current > 80) onClose(); startY.current = null; }}>
      <button type="button" aria-label={onBack ? 'Back' : 'Close'} onClick={onBack || onClose} style={circleHit} className="luma-focus">
        <span style={circle}>{onBack ? <ChevronLeftIcon size={18} /> : <XIcon size={18} />}</span>
      </button>
      <h1 style={sheetTitle}>{title}</h1>
    </header>
  );
}

const ROW_H = 56;

export function LibrariesEditor() {
  const [libs, setLibs] = useState<Library[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [toast, setToast] = useState(0);
  const [drag, setDrag] = useState<{ id: string; from: number; startY: number; dy: number } | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState('');
  const [sortingId, setSortingId] = useState<string | null>(null);
  const seq = useRef(0);
  const handles = useRef(new Map<string, HTMLButtonElement>());
  const refocus = useRef<string | null>(null);

  useEffect(() => {
    fetchLibraries().then(setLibs).catch(() => setLoadFailed(true));
  }, []);
  useEffect(() => {
    if (refocus.current) { handles.current.get(refocus.current)?.focus(); refocus.current = null; }
  });
  useEffect(() => {
    if (!sortingId) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setSortingId(null); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [sortingId]);

  const commit = (next: Library[]) => {
    const before = libs;
    setLibs(next);
    const n = ++seq.current;
    saveLibraries(next)
      .then(saved => { if (n === seq.current) setLibs(saved); })
      .catch(() => { if (n === seq.current) { setLibs(before); setToast(t => t + 1); } });
  };

  const startRename = (l: Library) => {
    setSortingId(null);
    setEditingId(l.id);
    setDraftTitle(l.title);
  };

  const cancelRename = () => {
    setEditingId(null);
    setDraftTitle('');
  };

  const saveRename = (l: Library) => {
    if (!libs) return;
    const trimmed = draftTitle.trim().slice(0, 60);
    const defTitle = l.default_title ?? l.title;
    const nextCustom = trimmed && trimmed !== defTitle ? trimmed : undefined;
    const nextTitle = nextCustom ?? defTitle;
    setEditingId(null);
    setDraftTitle('');
    if (nextTitle === l.title && nextCustom === l.custom_title) return;
    commit(
      libs.map(x => (
        x.id === l.id
          ? { ...x, title: nextTitle, default_title: defTitle, custom_title: nextCustom }
          : x
      )),
    );
  };

  const saveSort = (l: Library, nextSort: RailSort) => {
    if (!libs) return;
    setSortingId(null);
    const clean = nextSort === DEFAULT_RAIL_SORT ? undefined : nextSort;
    if (clean === l.sort) return;
    commit(libs.map(x => (x.id === l.id ? { ...x, sort: clean } : x)));
  };

  const sortingLib = libs?.find(l => l.id === sortingId) ?? null;

  const target = (d: NonNullable<typeof drag>, count: number) =>
    Math.max(0, Math.min(count - 1, d.from + Math.round(d.dy / ROW_H)));

  const shiftFor = (i: number, count: number) => {
    if (!drag) return 0;
    const t = target(drag, count);
    if (drag.from < t && i > drag.from && i <= t) return -ROW_H;
    if (drag.from > t && i >= t && i < drag.from) return ROW_H;
    return 0;
  };

  return (
    <section data-testid="home-screen-section">
      {toast > 0 && <NoticeToast key={toast} text={SAVE_FAILED} onDone={() => setToast(0)} />}
      <h2 style={groupHeader}>Libraries</h2>
      <p style={groupHint}>Drag to reorder · Tap icons to sort or rename</p>
      {libs === null ? (
        loadFailed ? (
          <div style={emptyRow} role="alert"><span style={muted}>{"Couldn't load libraries"}</span></div>
        ) : (
          <div data-testid="libraries-skeleton">
            {[0, 1, 2].map(i => <div key={i} aria-hidden="true" style={{ height: ROW_H, margin: '0 20px 1px', borderRadius: 8 }} />)}
          </div>
        )
      ) : libs.length === 0 ? (
        <div data-testid="libraries-empty" style={emptyRow}><span style={muted}>No libraries</span></div>
      ) : (
        <ul style={{ listStyle: 'none', margin: 0, padding: 0, position: 'relative' }} data-testid="libraries">
          {libs.map((l, i) => {
            const lifted = drag?.id === l.id;
            const y = lifted ? drag!.dy : shiftFor(i, libs.length);
            return (
              <li key={l.id} data-testid="library-row" data-lifted={lifted ? 'true' : undefined}
                style={{
                  ...row,
                  transform: `translateY(${y}px)${lifted ? ' scale(1.02)' : ''}`,
                  transition: lifted ? 'none' : 'transform 150ms',
                  ...(lifted ? liftedRow : null),
                }}>
                <button
                  type="button" aria-label={`Reorder ${l.title}`} style={handle}
                  ref={el => { if (el) handles.current.set(l.id, el); else handles.current.delete(l.id); }}
                  onPointerDown={e => {
                    e.currentTarget.setPointerCapture?.(e.pointerId);
                    setDrag({ id: l.id, from: i, startY: e.clientY, dy: 0 });
                    try { navigator.vibrate?.(10); } catch { /* unsupported */ }
                  }}
                  onPointerMove={e => { if (drag?.id === l.id) setDrag({ ...drag, dy: e.clientY - drag.startY }); }}
                  onPointerUp={() => {
                    if (drag?.id !== l.id) return;
                    const t = target(drag, libs.length);
                    setDrag(null);
                    if (t !== drag.from) commit(move(libs, drag.from, t));
                  }}
                  onPointerCancel={() => setDrag(null)}
                  onKeyDown={e => {
                    const to = e.key === 'ArrowUp' ? i - 1 : e.key === 'ArrowDown' ? i + 1 : null;
                    if (to === null) return;
                    e.preventDefault();
                    if (to < 0 || to >= libs.length) return;
                    refocus.current = l.id;
                    commit(move(libs, i, to));
                  }}
                >
                  <GripIcon />
                </button>
                {i < libs.length - 1 && !lifted && <span style={divider} aria-hidden="true" />}
                <div style={rowBody}>
                  {editingId === l.id ? (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flex: 1, minWidth: 0 }}>
                      <input
                        type="text"
                        autoFocus
                        maxLength={60}
                        aria-label={`Rail name for ${l.default_title ?? l.title}`}
                        data-testid={`rename-rail-input-${l.id}`}
                        value={draftTitle}
                        placeholder={l.default_title ?? l.title}
                        onChange={e => setDraftTitle(e.target.value)}
                        onKeyDown={e => {
                          if (e.key === 'Enter') { e.preventDefault(); saveRename(l); }
                          else if (e.key === 'Escape') { e.preventDefault(); cancelRename(); }
                        }}
                        style={renameInput}
                      />
                      <button
                        type="button"
                        aria-label="Save rail name"
                        data-testid={`rename-rail-save-${l.id}`}
                        onClick={() => saveRename(l)}
                        style={renameActionBtn(true)}
                      >
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                      </button>
                      <button
                        type="button"
                        aria-label="Cancel rename"
                        data-testid={`rename-rail-cancel-${l.id}`}
                        onClick={cancelRename}
                        style={renameActionBtn(false)}
                      >
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                          <line x1="18" y1="6" x2="6" y2="18" />
                          <line x1="6" y1="6" x2="18" y2="18" />
                        </svg>
                      </button>
                    </div>
                  ) : (
                    <>
                      {(() => {
                        const isPlex = !l.source || l.source === 'plex';
                        const sortLabel = isPlex ? railSortLabel(l.sort) : null;
                        const defaultHint = l.custom_title && l.default_title && l.custom_title !== l.default_title
                          ? `Default: ${l.default_title}`
                          : null;
                        return (
                          <>
                            <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
                              <span style={{ ...libName, color: l.enabled ? 'rgba(255,255,255,0.95)' : 'rgba(255,255,255,0.5)' }}>
                                {l.title}
                              </span>
                              {(sortLabel || defaultHint) && (
                                <span style={{
                                  fontSize: 11.5,
                                  color: sortLabel ? 'rgba(96,165,250,0.88)' : 'rgba(255,255,255,0.42)',
                                  fontFamily: FONT,
                                  overflow: 'hidden',
                                  textOverflow: 'ellipsis',
                                  whiteSpace: 'nowrap',
                                }}>
                                  {sortLabel && defaultHint ? `${sortLabel} · ${defaultHint}` : (sortLabel ?? defaultHint)}
                                </span>
                              )}
                            </div>
                            <div style={{ display: 'inline-flex', alignItems: 'center', flex: 'none' }}>
                              {isPlex && (
                                <button
                                  type="button"
                                  aria-label={`Sort ${l.title}`}
                                  title={`Sort ${l.title}`}
                                  data-testid={`sort-rail-${l.id}`}
                                  onClick={() => { setEditingId(null); setSortingId(l.id); }}
                                  style={{ ...renameIconBtn, color: sortLabel ? '#60a5fa' : 'rgba(255,255,255,0.45)' }}
                                >
                                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                    <path d="M3 8l4-4 4 4" />
                                    <path d="M7 4v16" />
                                    <path d="M21 16l-4 4-4-4" />
                                    <path d="M17 20V4" />
                                  </svg>
                                </button>
                              )}
                              <button
                                type="button"
                                aria-label={`Rename ${l.title}`}
                                title={`Rename ${l.title}`}
                                data-testid={`rename-rail-${l.id}`}
                                onClick={() => startRename(l)}
                                style={renameIconBtn}
                              >
                                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                  <path d="M12 20h9" />
                                  <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
                                </svg>
                              </button>
                            </div>
                            <button
                              type="button" role="switch" aria-checked={l.enabled} aria-label={l.title}
                              onClick={() => commit(libs.map(x => (x.id === l.id ? { ...x, enabled: !x.enabled } : x)))}
                              style={switchHit}
                            >
                              <span data-track style={{ ...track, background: l.enabled ? LUMA_BLUE : 'rgba(255,255,255,0.18)' }}>
                                <span style={{ ...knob, transform: l.enabled ? 'translateX(20px)' : 'none' }} />
                              </span>
                            </button>
                          </>
                        );
                      })()}
                    </>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {sortingLib && createPortal(
        <div
          data-testid="rail-sort-backdrop"
          onClick={() => setSortingId(null)}
          style={sortBackdrop}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`Sort ${sortingLib.title}`}
            data-testid="rail-sort-dialog"
            onClick={e => e.stopPropagation()}
            style={sortDialog}
          >
            <div style={sortDialogHeader}>
              <h3 style={sortDialogTitle}>Sort {sortingLib.title}</h3>
              <button
                type="button"
                aria-label="Close sort picker"
                onClick={() => setSortingId(null)}
                style={sortCloseBtn}
              >
                <XIcon size={16} />
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2, padding: '4px 8px 12px' }}>
              {RAIL_SORT_OPTIONS.map(opt => {
                const current = sortingLib.sort ?? DEFAULT_RAIL_SORT;
                const active = current === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={active}
                    data-testid={`sort-option-${opt.id}`}
                    onClick={() => saveSort(sortingLib, opt.id)}
                    style={sortOptionBtn(active)}
                  >
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                      <span>{opt.label}</span>
                      {'hint' in opt && (
                        <span style={sortDefaultTag}>{opt.hint}</span>
                      )}
                    </span>
                    {active && (
                      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#60a5fa" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        </div>,
        document.body,
      )}
    </section>
  );
}

export function HomeButtonsEditor({ card = false }: { card?: boolean } = {}) {
  const [pills, setPills] = useState<HomePill[] | null>(null);
  const [toast, setToast] = useState(0);
  const [drag, setDrag] = useState<{ id: string; from: number; startY: number; dy: number } | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState('');
  const seq = useRef(0);
  const handles = useRef(new Map<string, HTMLButtonElement>());
  const refocus = useRef<string | null>(null);

  useEffect(() => {
    let alive = true;
    void fetchHomePills().then(p => { if (alive && p) setPills(p); }).catch(() => {});
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    if (refocus.current) { handles.current.get(refocus.current)?.focus(); refocus.current = null; }
  });

  if (!pills || pills.length === 0) return null;

  const commit = (next: HomePill[]) => {
    const before = pills;
    setPills(next);
    const n = ++seq.current;
    saveHomePills(next)
      .then(saved => { if (n === seq.current) setPills(saved); })
      .catch(() => { if (n === seq.current) { setPills(before); setToast(t => t + 1); } });
  };

  const saveRename = (p: HomePill) => {
    const trimmed = draftTitle.trim().slice(0, 40);
    const defTitle = p.default_title ?? p.title;
    const nextCustom = trimmed && trimmed !== defTitle ? trimmed : undefined;
    const nextTitle = nextCustom ?? defTitle;
    setEditingId(null);
    setDraftTitle('');
    if (nextTitle === p.title && nextCustom === p.custom_title) return;
    commit(pills.map(x => (x.id === p.id ? { ...x, title: nextTitle, default_title: defTitle, custom_title: nextCustom } : x)));
  };

  const target = (d: NonNullable<typeof drag>, count: number) =>
    Math.max(0, Math.min(count - 1, d.from + Math.round(d.dy / ROW_H)));
  const shiftFor = (i: number, count: number) => {
    if (!drag) return 0;
    const t = target(drag, count);
    if (drag.from < t && i > drag.from && i <= t) return -ROW_H;
    if (drag.from > t && i >= t && i < drag.from) return ROW_H;
    return 0;
  };

  const body = (
    <section data-testid="home-buttons-section" style={card ? undefined : { marginTop: 12 }}>
      {toast > 0 && <NoticeToast key={toast} text={SAVE_FAILED} onDone={() => setToast(0)} />}
      <h2 style={groupHeader}>Home buttons</h2>
      <p style={groupHint}>Drag to reorder · Tap pencil to rename</p>
      <ul style={{ listStyle: 'none', margin: 0, padding: 0, position: 'relative' }} data-testid="home-buttons-list">
        {pills.map((p, i) => {
          const lifted = drag?.id === p.id;
          const y = lifted ? drag!.dy : shiftFor(i, pills.length);
          const defaultHint = p.custom_title && p.default_title && p.custom_title !== p.default_title ? `Default: ${p.default_title}` : null;
          return (
            <li
              key={p.id}
              data-testid="pill-row"
              data-lifted={lifted ? 'true' : undefined}
              style={{
                ...row,
                transform: `translateY(${y}px)${lifted ? ' scale(1.02)' : ''}`,
                transition: lifted ? 'none' : 'transform 150ms',
                ...(lifted ? liftedRow : null),
              }}
            >
              <button
                type="button"
                aria-label={`Reorder ${p.title} button`}
                style={handle}
                ref={el => { if (el) handles.current.set(p.id, el); else handles.current.delete(p.id); }}
                onPointerDown={e => {
                  e.currentTarget.setPointerCapture?.(e.pointerId);
                  setDrag({ id: p.id, from: i, startY: e.clientY, dy: 0 });
                  try { navigator.vibrate?.(10); } catch { /* unsupported */ }
                }}
                onPointerMove={e => { if (drag?.id === p.id) setDrag({ ...drag, dy: e.clientY - drag.startY }); }}
                onPointerUp={() => {
                  if (drag?.id !== p.id) return;
                  const t = target(drag, pills.length);
                  setDrag(null);
                  if (t !== drag.from) commit(move(pills, drag.from, t));
                }}
                onPointerCancel={() => setDrag(null)}
                onKeyDown={e => {
                  const to = e.key === 'ArrowUp' ? i - 1 : e.key === 'ArrowDown' ? i + 1 : null;
                  if (to === null) return;
                  e.preventDefault();
                  if (to < 0 || to >= pills.length) return;
                  refocus.current = p.id;
                  commit(move(pills, i, to));
                }}
              >
                <GripIcon />
              </button>
              {i < pills.length - 1 && !lifted && <span style={divider} aria-hidden="true" />}
              <div style={rowBody}>
                {editingId === p.id ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flex: 1, minWidth: 0 }}>
                    <input
                      type="text"
                      autoFocus
                      maxLength={40}
                      aria-label={`Button name for ${p.default_title ?? p.title}`}
                      data-testid={`rename-pill-input-${p.id}`}
                      value={draftTitle}
                      placeholder={p.default_title ?? p.title}
                      onChange={e => setDraftTitle(e.target.value)}
                      onKeyDown={e => {
                        if (e.key === 'Enter') { e.preventDefault(); saveRename(p); }
                        else if (e.key === 'Escape') { e.preventDefault(); setEditingId(null); setDraftTitle(''); }
                      }}
                      style={renameInput}
                    />
                    <button
                      type="button"
                      aria-label="Save button name"
                      data-testid={`rename-pill-save-${p.id}`}
                      onClick={() => saveRename(p)}
                      style={renameActionBtn(true)}
                    >
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    </button>
                    <button
                      type="button"
                      aria-label="Cancel rename"
                      data-testid={`rename-pill-cancel-${p.id}`}
                      onClick={() => { setEditingId(null); setDraftTitle(''); }}
                      style={renameActionBtn(false)}
                    >
                      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                        <line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" />
                      </svg>
                    </button>
                  </div>
                ) : (
                  <>
                    <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
                      <span style={{ ...libName, color: p.enabled ? 'rgba(255,255,255,0.95)' : 'rgba(255,255,255,0.5)' }}>
                        {p.title}
                      </span>
                      {defaultHint && (
                        <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.42)', fontFamily: FONT, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {defaultHint}
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      aria-label={`Rename ${p.title} button`}
                      title={`Rename ${p.title}`}
                      data-testid={`rename-pill-${p.id}`}
                      onClick={() => { setEditingId(p.id); setDraftTitle(p.title); }}
                      style={renameIconBtn}
                    >
                      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M12 20h9" />
                        <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
                      </svg>
                    </button>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={p.enabled}
                      aria-label={`${p.title} button`}
                      data-testid={`toggle-pill-${p.id}`}
                      onClick={() => commit(pills.map(x => (x.id === p.id ? { ...x, enabled: !x.enabled } : x)))}
                      style={switchHit}
                    >
                      <span data-track style={{ ...track, background: p.enabled ? LUMA_BLUE : 'rgba(255,255,255,0.18)' }}>
                        <span style={{ ...knob, transform: p.enabled ? 'translateX(20px)' : 'none' }} />
                      </span>
                    </button>
                  </>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );

  return card ? <div style={deskCard}>{body}</div> : body;
}

const css = `
.luma-section-item:hover{background:rgba(255,255,255,.06)}
.luma-section-item[aria-current="page"]:hover{background:rgba(59,130,246,.14)}
.luma-sheet-row:active{background:rgba(255,255,255,.06)}
.luma-section-item:focus-visible,.luma-sheet-row:focus-visible,.luma-focus:focus-visible{outline:2px solid #60a5fa;outline-offset:-2px}
.luma-sheet{animation:luma-sheet-up 300ms cubic-bezier(.2,.8,.2,1)}
.luma-push{animation:luma-push-in 260ms cubic-bezier(.2,.8,.2,1)}
@keyframes luma-sheet-up{from{transform:translateY(100%)}to{transform:none}}
@keyframes luma-push-in{from{transform:translateX(100%)}to{transform:none}}
@keyframes luma-fade-in{from{opacity:0}to{opacity:1}}
@media (prefers-reduced-motion: reduce){.luma-sheet,.luma-push{animation:luma-fade-in 200ms}}
`;
/** Desktop Settings (Designer): the 'Settings' heading and the nav column sit
 * directly under the Luma logo, on its left edge and HEADING_GAP below its
 * bottom; the content column follows at the same nav-to-content gap and takes
 * the freed width (TV uses all of it). */
export const LOGO_LEFT = 44;
export const HEADING_GAP = 16;
export const NAV_W = 220;
export const NAV_GAP = 40;
/** Home screen's list in a card, as the other sections. */
const deskCard: React.CSSProperties = {
  borderRadius: 16, background: 'rgba(255,255,255,0.06)', border: '1px solid rgba(255,255,255,0.08)', overflow: 'hidden',
};
/** The setup card, with room under it only while it is there. */
const setup: React.CSSProperties = { display: 'grid', marginBottom: 24 };
const deskHeader: React.CSSProperties = {
  display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: `20px 60px 0 ${LOGO_LEFT}px`,
  position: 'relative', zIndex: 40,
};
const deskPage: React.CSSProperties = {
  display: 'flex', gap: NAV_GAP, padding: `${HEADING_GAP}px 60px 32px ${LOGO_LEFT}px`, boxSizing: 'border-box',
};
const navHeading: React.CSSProperties = {
  margin: '0 0 20px', fontSize: 24, fontWeight: 600, fontFamily: FONT, color: 'rgba(255,255,255,0.95)',
};
const navItem: React.CSSProperties = {
  position: 'relative', display: 'flex', alignItems: 'center', height: 40, padding: '0 12px', borderRadius: 10,
  fontSize: 15, fontWeight: 500, fontFamily: FONT, color: 'rgba(255,255,255,0.7)', textDecoration: 'none',
};
const navItemOn: React.CSSProperties = { background: 'rgba(59,130,246,0.14)', color: 'rgba(255,255,255,0.95)' };
const bar: React.CSSProperties = {
  position: 'absolute', left: 0, top: 8, bottom: 8, width: 3, borderRadius: 2, background: LUMA_BLUE,
};
const deskTitle: React.CSSProperties = {
  margin: '0 0 8px', fontSize: 20, fontWeight: 600, fontFamily: FONT, color: 'rgba(255,255,255,0.95)', lineHeight: '40px',
};
/** v276 (Taylor): copy Home's phone shell (HomePage `page`) — in-flow minHeight
 * 100dvh, flat luma navy, document scroll. Do not use position:fixed or overflowY:auto
 * on the page/sheet (iOS clips fixed overflow at the home indicator → dark band).
 * Do not spread homePage (backgroundAttachment:fixed seam). SHEET_SCROLL_PAD stays in
 * scroll content only; never on the wrapper. */
const sheetPage: React.CSSProperties = {
  minHeight: 'calc(100dvh + var(--luma-screen-gap, 0px))',
  position: 'relative',
  background: 'var(--color-luma-navy)',
  color: '#fff',
  fontFamily: FONT,
  WebkitFontSmoothing: 'antialiased',
};
/** Bottom padding of the sheet's scroll content: the reach past the edge, the home indicator inset, and 24px. */
export const SHEET_SCROLL_PAD = 'calc(var(--luma-end-pad) + 24px)';
const sheet: React.CSSProperties = {
  // In-flow under the status bar; background runs to the page bottom (Home match).
  marginTop: 'calc(env(safe-area-inset-top) + 8px)',
  minHeight: 'calc(100dvh - env(safe-area-inset-top) - 8px + var(--luma-screen-gap, 0px))',
  // App navy token (#15102a = --color-luma-navy) + white 4% + the StartUI navy glow at top.
  backgroundColor: 'var(--color-luma-navy)',
  backgroundImage: `linear-gradient(rgba(255,255,255,0.04), rgba(255,255,255,0.04)), ${NAVY_BG}`,
  borderRadius: '20px 20px 0 0',
  fontFamily: FONT, color: '#fff',
};
const sheetHeader: React.CSSProperties = {
  position: 'relative', height: 56, display: 'flex', alignItems: 'center', padding: '0 12px', touchAction: 'pan-x',
};
const circleHit: React.CSSProperties = {
  width: 44, height: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', padding: 0,
  border: 'none', background: 'none', cursor: 'pointer', borderRadius: 22, position: 'relative', zIndex: 1, color: 'rgba(255,255,255,0.9)',
};
const circle: React.CSSProperties = {
  width: 36, height: 36, borderRadius: 18, background: 'rgba(255,255,255,0.10)',
  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
};
const sheetTitle: React.CSSProperties = {
  position: 'absolute', left: 64, right: 64, margin: 0, textAlign: 'center', fontSize: 17, fontWeight: 600,
  fontFamily: FONT, color: 'rgba(255,255,255,0.95)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
};
const sheetRow: React.CSSProperties = {
  position: 'relative', display: 'flex', alignItems: 'center', height: 56, padding: '0 20px', boxSizing: 'border-box',
  fontSize: 17, fontWeight: 400, fontFamily: FONT, color: 'rgba(255,255,255,0.95)', textDecoration: 'none',
};
const divider: React.CSSProperties = {
  position: 'absolute', left: 20, right: 20, bottom: 0, height: 1, background: 'rgba(255,255,255,0.08)',
};
const groupHeader: React.CSSProperties = {
  margin: 0, padding: '24px 20px 4px', fontSize: 20, fontWeight: 700, fontFamily: FONT, color: 'rgba(255,255,255,0.95)',
};
const groupHint: React.CSSProperties = {
  margin: 0, padding: '0 20px 10px', fontSize: 13, fontWeight: 400, fontFamily: FONT, color: 'rgba(255,255,255,0.48)',
};
const libName: React.CSSProperties = {
  flex: 1, minWidth: 0, fontSize: 17, fontWeight: 400, fontFamily: FONT,
  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', textAlign: 'left',
};
const emptyRow: React.CSSProperties = { height: ROW_H, display: 'flex', alignItems: 'center', padding: '0 20px' };
const muted: React.CSSProperties = { color: 'rgba(255,255,255,0.5)', fontSize: 17, fontFamily: FONT };
const row: React.CSSProperties = {
  position: 'relative', display: 'flex', alignItems: 'center', height: ROW_H, padding: '0 20px 0 8px',
  boxSizing: 'border-box', background: 'transparent', touchAction: 'pan-y',
};
const liftedRow: React.CSSProperties = {
  background: 'rgba(59,130,246,0.14)', boxShadow: '0 8px 24px rgba(0,0,0,0.4)', zIndex: 2, borderRadius: 12,
};
const rowBody: React.CSSProperties = {
  flex: 1, minWidth: 0, height: '100%', display: 'flex', alignItems: 'center', gap: 8,
};
const handle: React.CSSProperties = {
  width: 44, height: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flex: 'none',
  border: 'none', background: 'none', color: 'rgba(255,255,255,0.4)', cursor: 'grab', padding: 0,
  touchAction: 'none', borderRadius: 10,
};
const switchHit: React.CSSProperties = {
  width: 59, height: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'flex-end',
  border: 'none', background: 'none', cursor: 'pointer', padding: 0, flex: 'none',
};
const track: React.CSSProperties = {
  position: 'relative', display: 'block', width: 51, height: 31, borderRadius: 16, transition: 'background .2s',
};
const knob: React.CSSProperties = {
  position: 'absolute', top: 2, left: 2, width: 27, height: 27, borderRadius: 14, background: '#fff',
  transition: 'transform .2s', boxShadow: '0 1px 3px rgba(0,0,0,0.3)',
};
const renameIconBtn: React.CSSProperties = {
  width: 44, height: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flex: 'none',
  border: 'none', background: 'none', color: 'rgba(255,255,255,0.45)', cursor: 'pointer', padding: 0,
  borderRadius: 10, WebkitTapHighlightColor: 'transparent',
};
const renameInput: React.CSSProperties = {
  flex: 1, minWidth: 0, height: 36, padding: '0 10px', borderRadius: 10,
  border: '1px solid rgba(59,130,246,0.65)', background: 'rgba(255,255,255,0.08)',
  color: 'rgba(255,255,255,0.95)', fontSize: 16, fontFamily: FONT, outline: 'none', boxSizing: 'border-box',
};
const renameActionBtn = (primary: boolean): React.CSSProperties => ({
  width: 36, height: 36, borderRadius: 10, border: primary ? 'none' : '1px solid rgba(255,255,255,0.14)',
  background: primary ? LUMA_BLUE : 'rgba(255,255,255,0.08)', color: '#fff',
  display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flex: 'none', cursor: 'pointer', padding: 0,
});
const sortBackdrop: React.CSSProperties = {
  position: 'fixed', inset: 0, zIndex: 10020, background: 'rgba(5,4,14,0.68)',
  backdropFilter: 'blur(8px)', WebkitBackdropFilter: 'blur(8px)',
  display: 'flex', alignItems: 'center', justifyContent: 'center',
  padding: '16px 16px max(16px, env(safe-area-inset-bottom))',
};
const sortDialog: React.CSSProperties = {
  width: '100%', maxWidth: 360, maxHeight: '85dvh', overflowY: 'auto',
  borderRadius: 20, background: 'linear-gradient(180deg, #1b1734 0%, #141028 100%)',
  border: '1px solid rgba(255,255,255,0.12)', boxShadow: '0 24px 64px rgba(0,0,0,0.6)',
  color: '#fff', fontFamily: FONT,
};
const sortDialogHeader: React.CSSProperties = {
  display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12,
  padding: '16px 16px 10px 20px', borderBottom: '1px solid rgba(255,255,255,0.08)',
};
const sortDialogTitle: React.CSSProperties = {
  margin: 0, fontSize: 16, fontWeight: 600, fontFamily: FONT, color: 'rgba(255,255,255,0.95)',
  overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
};
const sortCloseBtn: React.CSSProperties = {
  width: 32, height: 32, borderRadius: 16, border: 'none', background: 'rgba(255,255,255,0.10)',
  color: 'rgba(255,255,255,0.85)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
  cursor: 'pointer', flex: 'none', padding: 0, WebkitTapHighlightColor: 'transparent',
};
const sortOptionBtn = (active: boolean): React.CSSProperties => ({
  width: '100%', minHeight: 46, padding: '0 14px', borderRadius: 12, border: 'none',
  background: active ? 'rgba(59,130,246,0.16)' : 'transparent',
  color: active ? '#fff' : 'rgba(255,255,255,0.84)',
  display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12,
  fontSize: 15, fontWeight: active ? 600 : 400, fontFamily: FONT, cursor: 'pointer',
  textAlign: 'left', WebkitTapHighlightColor: 'transparent',
});
const sortDefaultTag: React.CSSProperties = {
  fontSize: 11, fontWeight: 600, color: 'rgba(255,255,255,0.5)',
  background: 'rgba(255,255,255,0.08)', borderRadius: 999, padding: '2px 7px',
};

/** Desktop settings: flat navy under one fixed glow layer (no seam on long
 * sections such as Library paths and TV). */
export const settingsPage: React.CSSProperties = { ...homePage, backgroundAttachment: undefined, ...glowPage };
