/**
 * LibraryBrowseSheet — mobile-first full-library browser opened from the Home "Libraries" pill.
 *
 * Uses the shared SimpleSheet shell (slide-up, grab-handle drag-to-dismiss, below-safe-area 20px
 * top radius, drops behind MovieDetailModal/TvDetailModal when a poster is tapped).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { SimpleSheet } from '@/components/layout/SimpleSheet';
import { apiFetch } from '@/apiClient';
import { cardArt, cardColorsOf, cardIds, cardLogoOf } from '@/components/home/Rails';
import { img, type Card } from '@/components/home/homeApi';
import { useModalHost, type MediaSeed } from '@/contexts/ModalHostContext';
import { openWhenReady } from '@/services/modalPrefetch';
import { backdropUrl as tmdbBackdrop, finalBackdropUrl, logoImg } from '@/utils/image';

interface BrowseSection {
  id: string;
  title: string;
  type: 'movie' | 'show';
  enabled?: boolean;
}

interface BrowseResponse {
  section: BrowseSection;
  items: Card[];
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
}

const SORT_OPTIONS = [
  { id: 'addedAt:desc', label: 'Recently Added' },
  { id: 'titleSort:asc', label: 'A–Z' },
  { id: 'originallyAvailableAt:desc', label: 'Newest' },
  { id: 'rating:desc', label: 'Top Rated' },
] as const;

type SortId = (typeof SORT_OPTIONS)[number]['id'];

const PAGE_SIZE = 60;
const SECTION_STORAGE_KEY = 'luma_browse_section_id';

function buildBrowseSeed(c: Card): MediaSeed {
  const { ratingKey, tmdbId } = cardIds(c);
  const yearMatch = typeof c.year === 'number' && c.year > 0
    ? c.year
    : /^\d{4}$/.test(c.subtitle || '') ? Number(c.subtitle) : null;
  const heroArt = cardArt(c)[0]
    || (c.backdrop_path ? finalBackdropUrl(tmdbBackdrop(c.backdrop_path)) : null)
    || null;
  const logoUrl = c.clearlogo_url ? logoImg(c.clearlogo_url) : null;
  return {
    id: ratingKey ?? tmdbId ?? c.key,
    title: c.title,
    year: yearMatch,
    durationMs: c.duration_ms ?? null,
    genres: c.genres,
    contentRating: c.content_rating ?? null,
    network: c.network ?? null,
    seasonsCount: c.seasons_count ?? null,
    paletteColors: cardColorsOf(c, ratingKey) ?? null,
    clearLogoUrl: logoUrl,
    hasLogo: c.has_logo,
    heroArtworkUrl: heroArt,
    posterUrl: img(c.poster),
  };
}

export function LibraryBrowseSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  return <LibraryBrowseSheetBody onClose={onClose} />;
}

function LibraryBrowseSheetBody({ onClose }: { onClose: () => void }) {
  const modals = useModalHost();
  const [behindModal, setBehindModal] = useState(false);

  const [sections, setSections] = useState<BrowseSection[]>([]);
  const [sectionsLoading, setSectionsLoading] = useState(true);
  const [sectionsError, setSectionsError] = useState<string | null>(null);
  const [sectionId, setSectionId] = useState<string | null>(null);

  const [sort, setSort] = useState<SortId>('addedAt:desc');
  const [queryInput, setQueryInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');

  const [items, setItems] = useState<Card[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const scrollRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const reqGen = useRef(0);

  // Restore sheet visibility when the movie/TV detail modal closes
  useEffect(() => {
    if (!behindModal) return;
    const restore = () => setBehindModal(false);
    window.addEventListener('modal-closed', restore);
    return () => window.removeEventListener('modal-closed', restore);
  }, [behindModal]);

  // Debounce title filter so typing doesn't spam Plex
  useEffect(() => {
    const trimmed = queryInput.trim();
    if (!trimmed) {
      setDebouncedQuery('');
      return;
    }
    const id = window.setTimeout(() => setDebouncedQuery(trimmed), 240);
    return () => window.clearTimeout(id);
  }, [queryInput]);

  // Fetch Plex movie/show library sections
  const loadSections = useCallback(async () => {
    setSectionsLoading(true);
    setSectionsError(null);
    try {
      const resp = await apiFetch('/api/library/sections');
      if (!resp.ok) throw new Error("Couldn't load libraries");
      const data = (await resp.json()) as { sections?: BrowseSection[] };
      const list = Array.isArray(data.sections) ? data.sections : [];
      setSections(list);
      if (list.length > 0) {
        let saved: string | null = null;
        try { saved = sessionStorage.getItem(SECTION_STORAGE_KEY); } catch { /* ignore */ }
        const match = saved && list.some(s => s.id === saved) ? saved : list[0]!.id;
        setSectionId(prev => (prev && list.some(s => s.id === prev) ? prev : match));
      }
    } catch {
      setSectionsError("Couldn't reach Plex");
    } finally {
      setSectionsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSections();
  }, [loadSections]);

  // Fetch first page whenever section, sort, or query changes
  useEffect(() => {
    if (!sectionId) return;
    const gen = ++reqGen.current;
    let alive = true;
    setLoading(true);
    setError(null);
    if (scrollRef.current) scrollRef.current.scrollTop = 0;

    const params = new URLSearchParams({
      sort,
      offset: '0',
      limit: String(PAGE_SIZE),
    });
    if (debouncedQuery) params.set('q', debouncedQuery);

    apiFetch(`/api/library/browse/${encodeURIComponent(sectionId)}?${params.toString()}`)
      .then(async (resp) => {
        if (!resp.ok) throw new Error("Couldn't load library");
        return (await resp.json()) as BrowseResponse;
      })
      .then((data) => {
        if (!alive || gen !== reqGen.current) return;
        setItems(Array.isArray(data.items) ? data.items : []);
        setTotal(typeof data.total === 'number' ? data.total : 0);
        setHasMore(!!data.has_more);
      })
      .catch(() => {
        if (!alive || gen !== reqGen.current) return;
        setError("Couldn't load this library");
        setItems([]);
        setHasMore(false);
      })
      .finally(() => {
        if (alive && gen === reqGen.current) setLoading(false);
      });

    return () => { alive = false; };
  }, [sectionId, sort, debouncedQuery, reloadTick]);

  // Load next page
  const loadMore = useCallback(() => {
    if (!sectionId || loading || loadingMore || !hasMore) return;
    const gen = reqGen.current;
    const nextOffset = items.length;
    setLoadingMore(true);

    const params = new URLSearchParams({
      sort,
      offset: String(nextOffset),
      limit: String(PAGE_SIZE),
    });
    if (debouncedQuery) params.set('q', debouncedQuery);

    apiFetch(`/api/library/browse/${encodeURIComponent(sectionId)}?${params.toString()}`)
      .then(async (resp) => {
        if (!resp.ok) throw new Error('Failed');
        return (await resp.json()) as BrowseResponse;
      })
      .then((data) => {
        if (gen !== reqGen.current) return;
        const incoming = Array.isArray(data.items) ? data.items : [];
        setItems(prev => {
          const seen = new Set(prev.map(i => i.key));
          return [...prev, ...incoming.filter(i => !seen.has(i.key))];
        });
        if (typeof data.total === 'number') setTotal(data.total);
        setHasMore(!!data.has_more && incoming.length > 0);
      })
      .catch(() => {
        // Keep current items; user can retry with Load more
      })
      .finally(() => {
        if (gen === reqGen.current) setLoadingMore(false);
      });
  }, [sectionId, loading, loadingMore, hasMore, items.length, sort, debouncedQuery]);

  // Infinite scroll trigger near bottom
  useEffect(() => {
    const sentinel = sentinelRef.current;
    const root = scrollRef.current;
    if (!sentinel || !root || !hasMore || loading || loadingMore || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some(e => e.isIntersecting)) loadMore();
      },
      { root, rootMargin: '320px' },
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [hasMore, loading, loadingMore, loadMore]);

  const selectSection = (id: string) => {
    if (id === sectionId) return;
    setSectionId(id);
    setQueryInput('');
    setDebouncedQuery('');
    try { sessionStorage.setItem(SECTION_STORAGE_KEY, id); } catch { /* ignore */ }
  };

  const openItem = (card: Card, el: HTMLElement | null) => {
    const { kind, ratingKey, tmdbId } = cardIds(card);
    const seed = buildBrowseSeed(card);
    const keyNum = Number(card.key);
    const hint = card.tmdb_hint ? { tmdbId: card.tmdb_hint } : {};
    setBehindModal(true);
    void openWhenReady(
      kind,
      ratingKey,
      tmdbId,
      el,
      () => {
        if (card.type === 'movie') {
          modals.openMovie({ ratingKey: keyNum, ...hint, origin: 'browse', seed });
        } else {
          modals.openTv({ ratingKey: keyNum, ...hint, origin: 'browse', seed });
        }
      },
      undefined,
      cardArt(card),
      cardLogoOf(card, kind, tmdbId),
      cardColorsOf(card, ratingKey),
    );
  };

  const activeSection = sections.find(s => s.id === sectionId) ?? null;

  return (
    <SimpleSheet
      name="LibraryBrowseSheet"
      onClosed={onClose}
      behind={behindModal}
      rootClassName="luma-fullscreen luma-bleed"
      panelClassName="luma-bleed-panel"
      panelStyle={{
        height: 'calc(100% - env(safe-area-inset-top, 0px) - 6px)',
        display: 'flex',
        flexDirection: 'column',
        background: 'var(--color-luma-navy)',
        borderRadius: '20px 20px 0 0',
        overflow: 'hidden',
      }}
    >
      {/* Grab handle */}
      <div
        data-sheet-handle
        style={{ flexShrink: 0, display: 'flex', justifyContent: 'center', padding: '12px 0 8px', cursor: 'grab' }}
      >
        <div style={{ width: 40, height: 5, borderRadius: 3, background: 'rgba(255,255,255,0.3)' }} />
      </div>

      {/* Header */}
      <div
        style={{
          flexShrink: 0,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0 16px 10px',
          gap: 10,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, minWidth: 0 }}>
          <h2 style={{ margin: 0, fontSize: 19, fontWeight: 700, color: '#fff' }}>Libraries</h2>
          {!loading && activeSection && total > 0 && (
            <span data-testid="library-total" style={{ fontSize: 13, color: 'rgba(255,255,255,0.48)', fontWeight: 500 }}>
              {total.toLocaleString()} {total === 1 ? 'title' : 'titles'}
            </span>
          )}
        </div>
        <button
          type="button"
          aria-label="Close libraries"
          onClick={onClose}
          className="m-interactive"
          style={{
            width: 32,
            height: 32,
            borderRadius: '50%',
            border: '1px solid rgba(255,255,255,0.12)',
            background: 'rgba(255,255,255,0.08)',
            color: 'rgba(255,255,255,0.82)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            cursor: 'pointer',
            flexShrink: 0,
          }}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      </div>

      {/* Library section tabs */}
      {sections.length > 0 && (
        <div
          data-testid="library-tabs"
          className="luma-rail"
          style={{
            flexShrink: 0,
            display: 'flex',
            gap: 8,
            overflowX: 'auto',
            padding: '0 16px 10px',
            scrollbarWidth: 'none',
          }}
        >
          {sections.map((sec) => {
            const active = sec.id === sectionId;
            return (
              <button
                key={sec.id}
                type="button"
                data-testid={`library-tab-${sec.id}`}
                aria-pressed={active}
                onClick={() => selectSection(sec.id)}
                className="m-interactive"
                style={{
                  flexShrink: 0,
                  padding: '8px 14px',
                  borderRadius: 999,
                  border: active ? '1px solid rgba(168, 85, 247, 0.55)' : '1px solid rgba(255,255,255,0.1)',
                  background: active ? 'rgba(147, 51, 234, 0.28)' : 'rgba(255,255,255,0.06)',
                  color: active ? '#fff' : 'rgba(255,255,255,0.7)',
                  fontSize: 13,
                  fontWeight: active ? 600 : 500,
                  cursor: 'pointer',
                  whiteSpace: 'nowrap',
                  WebkitTapHighlightColor: 'transparent',
                }}
              >
                {sec.title}
              </button>
            );
          })}
        </div>
      )}

      {/* Filter input + Sort pills */}
      {activeSection && (
        <div style={{ flexShrink: 0, padding: '0 16px 10px', display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="rgba(255,255,255,0.42)"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              style={{ position: 'absolute', left: 12, pointerEvents: 'none' }}
            >
              <circle cx="11" cy="11" r="8" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
            </svg>
            <input
              type="search"
              data-testid="library-filter-input"
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              placeholder={`Filter ${activeSection.title}…`}
              aria-label={`Filter ${activeSection.title}`}
              style={{
                width: '100%',
                boxSizing: 'border-box',
                padding: '9px 34px 9px 35px',
                borderRadius: 12,
                border: '1px solid rgba(255,255,255,0.1)',
                background: 'rgba(255,255,255,0.06)',
                color: '#fff',
                fontSize: 14,
                outline: 'none',
              }}
            />
            {queryInput && (
              <button
                type="button"
                aria-label="Clear filter"
                onClick={() => { setQueryInput(''); setDebouncedQuery(''); }}
                style={{
                  position: 'absolute',
                  right: 8,
                  width: 24,
                  height: 24,
                  borderRadius: '50%',
                  border: 'none',
                  background: 'rgba(255,255,255,0.14)',
                  color: 'rgba(255,255,255,0.85)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  cursor: 'pointer',
                  fontSize: 13,
                }}
              >
                ×
              </button>
            )}
          </div>

          <div
            data-testid="library-sort-row"
            className="luma-rail"
            style={{ display: 'flex', gap: 6, overflowX: 'auto', scrollbarWidth: 'none' }}
          >
            {SORT_OPTIONS.map((opt) => {
              const active = sort === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  data-testid={`library-sort-${opt.id}`}
                  aria-pressed={active}
                  onClick={() => setSort(opt.id)}
                  className="m-interactive"
                  style={{
                    flexShrink: 0,
                    padding: '6px 11px',
                    borderRadius: 8,
                    border: active ? '1px solid rgba(255,255,255,0.28)' : '1px solid rgba(255,255,255,0.08)',
                    background: active ? 'rgba(255,255,255,0.16)' : 'rgba(255,255,255,0.04)',
                    color: active ? '#fff' : 'rgba(255,255,255,0.62)',
                    fontSize: 12,
                    fontWeight: active ? 600 : 500,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                    WebkitTapHighlightColor: 'transparent',
                  }}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Scrollable poster grid */}
      <div
        ref={scrollRef}
        data-scroll-container
        className="luma-scroll-y"
        style={{
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          padding: '4px 14px 16px',
          WebkitOverflowScrolling: 'touch',
          overscrollBehavior: 'contain',
          touchAction: 'pan-y',
        }}
      >
        {sectionsLoading ? (
          <div style={centerBox}>Loading libraries…</div>
        ) : sectionsError ? (
          <div style={centerBox}>
            <p style={{ margin: '0 0 12px', color: 'rgba(255,255,255,0.7)' }}>{sectionsError}</p>
            <button type="button" onClick={() => { void loadSections(); }} style={retryBtn}>Retry</button>
          </div>
        ) : sections.length === 0 ? (
          <div style={centerBox}>No Plex libraries found.</div>
        ) : loading ? (
          <div style={gridStyle} aria-busy="true" data-testid="library-skeleton">
            {Array.from({ length: 12 }).map((_, i) => (
              <div key={i}>
                <div style={{ aspectRatio: '2 / 3', borderRadius: 10, background: 'rgba(255,255,255,0.07)' }} />
                <div style={{ height: 12, marginTop: 6, width: '78%', borderRadius: 4, background: 'rgba(255,255,255,0.06)' }} />
              </div>
            ))}
          </div>
        ) : error ? (
          <div style={centerBox}>
            <p style={{ margin: '0 0 12px', color: 'rgba(255,255,255,0.7)' }}>{error}</p>
            <button type="button" onClick={() => setReloadTick(t => t + 1)} style={retryBtn}>Retry</button>
          </div>
        ) : items.length === 0 ? (
          <div style={centerBox}>
            {debouncedQuery
              ? `No titles matching "${debouncedQuery}" in ${activeSection?.title ?? 'this library'}.`
              : `${activeSection?.title ?? 'This library'} is empty.`}
          </div>
        ) : (
          <>
            <div style={gridStyle} data-testid="library-grid">
              {items.map((card) => {
                const src = img(card.poster);
                return (
                  <button
                    key={card.key}
                    type="button"
                    data-testid={`library-card-${card.key}`}
                    onClick={(e) => openItem(card, e.currentTarget)}
                    className="luma-pressable m-interactive"
                    style={cardBtn}
                  >
                    <div style={posterWrap}>
                      {src ? (
                        <img
                          src={src}
                          alt={card.title}
                          loading="lazy"
                          decoding="async"
                          draggable={false}
                          style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                        />
                      ) : (
                        <div style={posterFallback}>{card.title}</div>
                      )}
                    </div>
                    <div style={titleLine}>{card.title}</div>
                    {card.subtitle && <div style={subLine}>{card.subtitle}</div>}
                  </button>
                );
              })}
            </div>

            {hasMore && (
              <div ref={sentinelRef} style={{ display: 'flex', justifyContent: 'center', padding: '18px 0 6px' }}>
                <button
                  type="button"
                  data-testid="library-load-more"
                  disabled={loadingMore}
                  onClick={loadMore}
                  style={{
                    padding: '9px 20px',
                    borderRadius: 999,
                    border: '1px solid rgba(255,255,255,0.14)',
                    background: 'rgba(255,255,255,0.08)',
                    color: 'rgba(255,255,255,0.85)',
                    fontSize: 13,
                    fontWeight: 600,
                    cursor: loadingMore ? 'default' : 'pointer',
                    opacity: loadingMore ? 0.6 : 1,
                  }}
                >
                  {loadingMore ? 'Loading more…' : 'Load more'}
                </button>
              </div>
            )}
          </>
        )}
        <div style={{ height: 'env(safe-area-inset-bottom, 16px)' }} />
      </div>
    </SimpleSheet>
  );
}

const gridStyle: React.CSSProperties = {
  display: 'grid',
  gridTemplateColumns: 'repeat(auto-fill, minmax(104px, 1fr))',
  gap: '14px 10px',
};

const cardBtn: React.CSSProperties = {
  display: 'flex',
  flexDirection: 'column',
  padding: 0,
  margin: 0,
  border: 0,
  background: 'none',
  color: 'inherit',
  textAlign: 'left',
  cursor: 'pointer',
  minWidth: 0,
  WebkitTapHighlightColor: 'transparent',
  touchAction: 'manipulation',
  WebkitTouchCallout: 'none',
  userSelect: 'none',
};

const posterWrap: React.CSSProperties = {
  width: '100%',
  aspectRatio: '2 / 3',
  borderRadius: 10,
  overflow: 'hidden',
  background: 'rgba(255,255,255,0.07)',
  border: '1px solid rgba(255,255,255,0.07)',
  position: 'relative',
};

const posterFallback: React.CSSProperties = {
  width: '100%',
  height: '100%',
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  padding: 8,
  boxSizing: 'border-box',
  textAlign: 'center',
  fontSize: 12,
  fontWeight: 600,
  color: 'rgba(255,255,255,0.55)',
};

const titleLine: React.CSSProperties = {
  marginTop: 6,
  fontSize: 12.5,
  fontWeight: 500,
  color: 'rgba(255,255,255,0.92)',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  lineHeight: 1.25,
};

const subLine: React.CSSProperties = {
  marginTop: 2,
  fontSize: 11,
  color: 'rgba(255,255,255,0.48)',
  lineHeight: 1.2,
};

const centerBox: React.CSSProperties = {
  padding: '48px 16px',
  textAlign: 'center',
  color: 'rgba(255,255,255,0.55)',
  fontSize: 14,
};

const retryBtn: React.CSSProperties = {
  padding: '8px 18px',
  borderRadius: 999,
  border: '1px solid rgba(255,255,255,0.16)',
  background: 'rgba(255,255,255,0.1)',
  color: '#fff',
  fontSize: 13,
  fontWeight: 600,
  cursor: 'pointer',
};
