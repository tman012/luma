/**
 * LibraryBrowseSheet — mobile-first full-library browser opened from the Home "Libraries" pill.
 *
 * Uses the shared SimpleSheet shell (slide-up, grab-handle drag-to-dismiss, below-safe-area 20px
 * top radius, drops behind MovieDetailModal/TvDetailModal when a poster is tapped).
 *
 * Features:
 * - Centered library dropdown picker at the top
 * - Per-library live title filter + sort chips (Recently Added, A–Z, Newest, Top Rated)
 * - Native iOS-style vertical A–Z press-and-slide scrubber with floating letter bubble tracking finger Y
 * - Resilient poster tiles with automatic retry on transient proxy errors (never renders broken '?' icon)
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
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

interface LetterEntry {
  letter: string;
  offset: number;
  count: number;
}

interface BrowseResponse {
  section: BrowseSection;
  items: Card[];
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
  letters?: LetterEntry[];
}

const SORT_OPTIONS = [
  { id: 'addedAt:desc', label: 'Recently Added' },
  { id: 'titleSort:asc', label: 'A–Z' },
  { id: 'originallyAvailableAt:desc', label: 'Newest' },
  { id: 'rating:desc', label: 'Top Rated' },
] as const;

type SortId = (typeof SORT_OPTIONS)[number]['id'];

const ALPHABET = [
  '#', 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L',
  'M', 'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z',
] as const;

const PAGE_SIZE = 36;
const SECTION_STORAGE_KEY = 'luma_browse_section_id';
const MAX_POSTER_RETRIES = 2;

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

/** Resolve the closest populated LetterEntry for a requested alphabet character. */
function resolveLetterTarget(letter: string, entries: LetterEntry[]): LetterEntry | null {
  if (entries.length === 0) return null;
  const exact = entries.find(e => e.letter === letter);
  if (exact) return exact;
  const idx = ALPHABET.indexOf(letter as (typeof ALPHABET)[number]);
  if (idx < 0) return entries[0]!;
  for (let i = idx + 1; i < ALPHABET.length; i++) {
    const hit = entries.find(e => e.letter === ALPHABET[i]);
    if (hit) return hit;
  }
  for (let i = idx - 1; i >= 0; i--) {
    const hit = entries.find(e => e.letter === ALPHABET[i]);
    if (hit) return hit;
  }
  return entries[0]!;
}

/** Poster tile that retries transient load errors and never exposes Safari's broken '?' icon. */
function BrowsePoster({ src, title }: { src: string | null; title: string }) {
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<'loading' | 'loaded' | 'failed'>(src ? 'loading' : 'failed');
  const imgRef = useRef<HTMLImageElement>(null);
  const retryTimer = useRef<number | null>(null);

  useEffect(() => {
    setAttempt(0);
    setStatus(src ? 'loading' : 'failed');
    return () => {
      if (retryTimer.current != null) window.clearTimeout(retryTimer.current);
    };
  }, [src]);

  useEffect(() => {
    const el = imgRef.current;
    if (el && el.complete && el.naturalWidth > 0) {
      setStatus('loaded');
    }
  }, [src, attempt]);

  const effectiveSrc = useMemo(() => {
    if (!src) return null;
    if (attempt === 0) return src;
    const sep = src.includes('?') ? '&' : '?';
    return `${src}${sep}_r=${attempt}`;
  }, [src, attempt]);

  const handleError = () => {
    if (attempt < MAX_POSTER_RETRIES) {
      const next = attempt + 1;
      const delay = next === 1 ? 260 + Math.round(Math.random() * 220) : 800 + Math.round(Math.random() * 350);
      if (retryTimer.current != null) window.clearTimeout(retryTimer.current);
      retryTimer.current = window.setTimeout(() => {
        setAttempt(next);
      }, delay);
    } else {
      setStatus('failed');
    }
  };

  return (
    <div style={posterWrap}>
      {status === 'failed' || !effectiveSrc ? (
        <div style={posterFallback}>{title}</div>
      ) : (
        <img
          ref={imgRef}
          src={effectiveSrc}
          alt=""
          loading="lazy"
          decoding="async"
          draggable={false}
          onLoad={() => setStatus('loaded')}
          onError={handleError}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            display: 'block',
            opacity: status === 'loaded' ? 1 : 0,
            transition: 'opacity 180ms ease-out',
          }}
        />
      )}
    </div>
  );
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
  const [pickerOpen, setPickerOpen] = useState(false);

  const [sort, setSort] = useState<SortId>('addedAt:desc');
  const [queryInput, setQueryInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');

  const [baseOffset, setBaseOffset] = useState(0);
  const [activeLetter, setActiveLetter] = useState<string | null>(null);
  const [scrubState, setScrubState] = useState<{ letter: string; ratio: number } | null>(null);
  const [letters, setLetters] = useState<LetterEntry[]>([]);

  const [items, setItems] = useState<Card[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const scrollRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);
  const sliderRef = useRef<HTMLDivElement>(null);
  const scrubbingRef = useRef(false);
  const scrubLetterRef = useRef<string | null>(null);
  const holdJumpTimer = useRef<number | null>(null);
  const reqGen = useRef(0);

  const letterMap = useMemo(() => new Map(letters.map(l => [l.letter, l])), [letters]);
  const showAzSlider = sort === 'titleSort:asc' && !debouncedQuery && letters.length > 0;

  // Restore sheet visibility when the movie/TV detail modal closes
  useEffect(() => {
    if (!behindModal) return;
    const restore = () => setBehindModal(false);
    window.addEventListener('modal-closed', restore);
    return () => window.removeEventListener('modal-closed', restore);
  }, [behindModal]);

  // Close dropdown picker on outside tap or Escape
  useEffect(() => {
    if (!pickerOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setPickerOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setPickerOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    window.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [pickerOpen]);

  // Debounce title filter so typing doesn't spam Plex
  useEffect(() => {
    const trimmed = queryInput.trim();
    if (!trimmed) {
      setDebouncedQuery('');
      return;
    }
    const id = window.setTimeout(() => {
      setBaseOffset(0);
      setActiveLetter(null);
      setDebouncedQuery(trimmed);
    }, 240);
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

  // Fetch page starting at baseOffset whenever section, sort, query, or A–Z jump changes
  useEffect(() => {
    if (!sectionId) return;
    const gen = ++reqGen.current;
    let alive = true;
    setLoading(true);
    setError(null);
    if (scrollRef.current) scrollRef.current.scrollTop = 0;

    const wantIndex = sort === 'titleSort:asc' && !debouncedQuery && baseOffset === 0;
    const params = new URLSearchParams({
      sort,
      offset: String(baseOffset),
      limit: String(PAGE_SIZE),
    });
    if (debouncedQuery) params.set('q', debouncedQuery);
    if (wantIndex) params.set('include_index', '1');

    apiFetch(`/api/library/browse/${encodeURIComponent(sectionId)}?${params.toString()}`)
      .then(async (resp) => {
        if (!resp.ok) throw new Error("Couldn't load library");
        return (await resp.json()) as BrowseResponse;
      })
      .then((data) => {
        if (!alive || gen !== reqGen.current) return;
        setItems(Array.isArray(data.items) ? data.items : []);
        setHasMore(!!data.has_more);
        if (Array.isArray(data.letters)) {
          setLetters(data.letters);
          if (baseOffset === 0 && data.letters.length > 0) {
            setActiveLetter(data.letters[0]!.letter);
          }
        }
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
  }, [sectionId, sort, debouncedQuery, baseOffset, reloadTick]);

  // Load next page seamlessly from baseOffset + items.length
  const loadMore = useCallback(() => {
    if (!sectionId || loading || loadingMore || !hasMore) return;
    const gen = reqGen.current;
    const nextOffset = baseOffset + items.length;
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
        setHasMore(!!data.has_more && incoming.length > 0);
      })
      .catch(() => {
        // Keep current items; user can retry with Load more
      })
      .finally(() => {
        if (gen === reqGen.current) setLoadingMore(false);
      });
  }, [sectionId, loading, loadingMore, hasMore, baseOffset, items.length, sort, debouncedQuery]);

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
    setPickerOpen(false);
    if (id === sectionId) return;
    setSectionId(id);
    setQueryInput('');
    setDebouncedQuery('');
    setBaseOffset(0);
    setActiveLetter(null);
    setLetters([]);
    try { sessionStorage.setItem(SECTION_STORAGE_KEY, id); } catch { /* ignore */ }
  };

  const selectSort = (next: SortId) => {
    if (next === sort) return;
    setSort(next);
    setBaseOffset(0);
    setActiveLetter(null);
    if (next !== 'titleSort:asc') setLetters([]);
  };

  const jumpToLetter = useCallback((letter: string) => {
    const target = resolveLetterTarget(letter, letters);
    if (!target) return;
    setActiveLetter(target.letter);
    if (target.offset === baseOffset) {
      if (scrollRef.current) scrollRef.current.scrollTop = 0;
    } else {
      setBaseOffset(target.offset);
    }
  }, [letters, baseOffset]);

  // Map a vertical Y coordinate on the A–Z slider rail to { letter, ratio }
  const readSliderPos = useCallback((clientY: number): { letter: string; ratio: number } => {
    const el = sliderRef.current;
    if (!el) return { letter: ALPHABET[0], ratio: 0 };
    const rect = el.getBoundingClientRect();
    if (rect.height <= 0) return { letter: ALPHABET[0], ratio: 0 };
    const ratio = Math.max(0, Math.min(0.9999, (clientY - rect.top) / rect.height));
    return { letter: ALPHABET[Math.floor(ratio * ALPHABET.length)]!, ratio };
  }, []);

  const updateScrub = useCallback((clientY: number) => {
    const pos = readSliderPos(clientY);
    scrubLetterRef.current = pos.letter;
    setScrubState(pos);
    // Live-load if the user pauses briefly on a letter while holding their finger down
    if (holdJumpTimer.current != null) window.clearTimeout(holdJumpTimer.current);
    holdJumpTimer.current = window.setTimeout(() => {
      if (scrubbingRef.current && scrubLetterRef.current === pos.letter) {
        jumpToLetter(pos.letter);
      }
    }, 220);
  }, [readSliderPos, jumpToLetter]);

  const finishScrub = useCallback(() => {
    if (holdJumpTimer.current != null) {
      window.clearTimeout(holdJumpTimer.current);
      holdJumpTimer.current = null;
    }
    if (!scrubbingRef.current) return;
    scrubbingRef.current = false;
    const chosen = scrubLetterRef.current;
    scrubLetterRef.current = null;
    setScrubState(null);
    if (chosen) jumpToLetter(chosen);
  }, [jumpToLetter]);

  // Native non-passive touch listeners on the A–Z rail so iOS Safari never steals vertical
  // slide gestures for scrolling or sheet-dismissal while holding & sliding along A–Z.
  useEffect(() => {
    const el = sliderRef.current;
    if (!el || !showAzSlider) return;

    const onTouchStart = (e: TouchEvent) => {
      if (e.touches.length === 0) return;
      e.preventDefault();
      e.stopPropagation();
      scrubbingRef.current = true;
      updateScrub(e.touches[0]!.clientY);
    };
    const onTouchMove = (e: TouchEvent) => {
      if (!scrubbingRef.current || e.touches.length === 0) return;
      e.preventDefault();
      e.stopPropagation();
      updateScrub(e.touches[0]!.clientY);
    };
    const onTouchEnd = (e: TouchEvent) => {
      if (!scrubbingRef.current) return;
      e.preventDefault();
      e.stopPropagation();
      finishScrub();
    };
    const onTouchCancel = () => {
      if (holdJumpTimer.current != null) window.clearTimeout(holdJumpTimer.current);
      scrubbingRef.current = false;
      scrubLetterRef.current = null;
      setScrubState(null);
    };

    el.addEventListener('touchstart', onTouchStart, { passive: false });
    el.addEventListener('touchmove', onTouchMove, { passive: false });
    el.addEventListener('touchend', onTouchEnd, { passive: false });
    el.addEventListener('touchcancel', onTouchCancel);
    return () => {
      if (holdJumpTimer.current != null) window.clearTimeout(holdJumpTimer.current);
      el.removeEventListener('touchstart', onTouchStart);
      el.removeEventListener('touchmove', onTouchMove);
      el.removeEventListener('touchend', onTouchEnd);
      el.removeEventListener('touchcancel', onTouchCancel);
    };
  }, [showAzSlider, updateScrub, finishScrub]);

  const handleSliderPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'touch') return;
    e.preventDefault();
    e.stopPropagation();
    scrubbingRef.current = true;
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* ignore */ }
    updateScrub(e.clientY);
  };

  const handleSliderPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'touch' || !scrubbingRef.current) return;
    e.preventDefault();
    e.stopPropagation();
    updateScrub(e.clientY);
  };

  const handleSliderPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'touch' || !scrubbingRef.current) return;
    e.stopPropagation();
    finishScrub();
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
  const scrubLetter = scrubState?.letter ?? null;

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

      {/* Header: Centered library dropdown picker */}
      <div
        style={{
          flexShrink: 0,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: '0 16px 10px',
          position: 'relative',
          zIndex: 20,
        }}
      >
        <div ref={pickerRef} style={{ position: 'relative', display: 'inline-flex', justifyContent: 'center', maxWidth: '100%' }}>
          {sections.length > 0 ? (
            <>
              <button
                type="button"
                data-testid="library-picker-trigger"
                aria-haspopup="listbox"
                aria-expanded={pickerOpen}
                onClick={() => setPickerOpen(v => !v)}
                className="m-interactive"
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '8px 15px 8px 18px',
                  borderRadius: 999,
                  border: pickerOpen ? '1px solid rgba(168, 85, 247, 0.55)' : '1px solid rgba(255,255,255,0.14)',
                  background: pickerOpen ? 'rgba(147, 51, 234, 0.22)' : 'rgba(255,255,255,0.08)',
                  color: '#fff',
                  fontSize: 16,
                  fontWeight: 700,
                  cursor: 'pointer',
                  maxWidth: 'calc(100vw - 48px)',
                  minWidth: 0,
                  WebkitTapHighlightColor: 'transparent',
                }}
              >
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {activeSection?.title ?? 'Libraries'}
                </span>
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                  style={{
                    flexShrink: 0,
                    opacity: 0.78,
                    transform: pickerOpen ? 'rotate(180deg)' : 'rotate(0deg)',
                    transition: 'transform 160ms ease',
                  }}
                >
                  <polyline points="6 9 12 15 18 9" />
                </svg>
              </button>

              {pickerOpen && (
                <div
                  role="listbox"
                  aria-label="Select library"
                  data-testid="library-picker-menu"
                  style={{
                    position: 'absolute',
                    top: 'calc(100% + 6px)',
                    left: '50%',
                    transform: 'translateX(-50%)',
                    minWidth: 236,
                    maxWidth: 'min(310px, calc(100vw - 32px))',
                    maxHeight: '55dvh',
                    overflowY: 'auto',
                    background: 'rgba(17, 19, 28, 0.98)',
                    backdropFilter: 'blur(18px)',
                    WebkitBackdropFilter: 'blur(18px)',
                    border: '1px solid rgba(255,255,255,0.14)',
                    borderRadius: 14,
                    padding: 6,
                    boxShadow: '0 16px 40px rgba(0,0,0,0.55)',
                    zIndex: 30,
                  }}
                >
                  {sections.map((sec) => {
                    const active = sec.id === sectionId;
                    return (
                      <button
                        key={sec.id}
                        type="button"
                        role="option"
                        aria-selected={active}
                        data-testid={`library-option-${sec.id}`}
                        onClick={() => selectSection(sec.id)}
                        style={{
                          width: '100%',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 10,
                          padding: '10px 12px',
                          borderRadius: 10,
                          border: 'none',
                          background: active ? 'rgba(147, 51, 234, 0.25)' : 'transparent',
                          color: active ? '#fff' : 'rgba(255,255,255,0.84)',
                          fontSize: 14.5,
                          fontWeight: active ? 600 : 500,
                          textAlign: 'left',
                          cursor: 'pointer',
                          WebkitTapHighlightColor: 'transparent',
                        }}
                      >
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {sec.title}
                        </span>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                          <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.42)', fontWeight: 500 }}>
                            {sec.type === 'show' ? 'TV' : 'Movies'}
                          </span>
                          {active && (
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#c084fc" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                              <polyline points="20 6 9 17 4 12" />
                            </svg>
                          )}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </>
          ) : (
            <h2 style={{ margin: 0, fontSize: 18, fontWeight: 700, color: '#fff' }}>Libraries</h2>
          )}
        </div>
      </div>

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
                onClick={() => { setQueryInput(''); setDebouncedQuery(''); setBaseOffset(0); }}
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
                  onClick={() => selectSort(opt.id)}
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

      {/* Scrollable poster grid + right-edge A–Z slider in alphabetical view */}
      <div style={{ flex: 1, minHeight: 0, position: 'relative', display: 'flex' }}>
        <div
          ref={scrollRef}
          data-scroll-container
          className="luma-scroll-y"
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            padding: showAzSlider ? '4px 32px 16px 14px' : '4px 14px 16px',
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
                {items.map((card) => (
                  <button
                    key={card.key}
                    type="button"
                    aria-label={card.title}
                    data-testid={`library-card-${card.key}`}
                    onClick={(e) => openItem(card, e.currentTarget)}
                    className="luma-pressable m-interactive"
                    style={cardBtn}
                  >
                    <BrowsePoster src={img(card.poster)} title={card.title} />
                    <div style={titleLine}>{card.title}</div>
                    {card.subtitle && <div style={subLine}>{card.subtitle}</div>}
                  </button>
                ))}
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

        {/* Native iOS-style press-and-slide A–Z scrubber rail */}
        {showAzSlider && (
          <div
            ref={sliderRef}
            data-testid="library-az-slider"
            role="slider"
            aria-label="Jump to letter"
            aria-valuemin={0}
            aria-valuemax={ALPHABET.length - 1}
            aria-valuenow={Math.max(0, ALPHABET.indexOf((scrubLetter ?? activeLetter ?? '#') as (typeof ALPHABET)[number]))}
            aria-valuetext={scrubLetter ?? activeLetter ?? '#'}
            onPointerDown={handleSliderPointerDown}
            onPointerMove={handleSliderPointerMove}
            onPointerUp={handleSliderPointerUp}
            onPointerCancel={finishScrub}
            style={{
              position: 'absolute',
              top: 6,
              right: 0,
              bottom: 'calc(10px + env(safe-area-inset-bottom, 0px))',
              width: 30,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '4px 3px 4px 7px',
              borderRadius: 14,
              background: scrubLetter ? 'rgba(255,255,255,0.1)' : 'transparent',
              touchAction: 'none',
              userSelect: 'none',
              WebkitUserSelect: 'none',
              WebkitTouchCallout: 'none',
              cursor: 'ns-resize',
              zIndex: 10,
            }}
          >
            {ALPHABET.map((ch) => {
              const present = letterMap.has(ch);
              const isScrubbingThis = scrubLetter === ch;
              const isCurrent = (scrubLetter ?? activeLetter) === ch;
              return (
                <span
                  key={ch}
                  data-testid={`az-letter-${ch}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    jumpToLetter(ch);
                  }}
                  style={{
                    flex: 1,
                    width: '100%',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    fontSize: isScrubbingThis ? 15 : isCurrent ? 12 : 10.5,
                    fontWeight: isCurrent ? 800 : 600,
                    lineHeight: 1,
                    color: isCurrent ? '#c084fc' : present ? 'rgba(255,255,255,0.74)' : 'rgba(255,255,255,0.22)',
                    transform: isScrubbingThis ? 'scale(1.35) translateX(-4px)' : 'none',
                    transition: 'transform 70ms ease-out, color 80ms ease-out',
                    pointerEvents: 'auto',
                  }}
                >
                  {ch}
                </span>
              );
            })}
          </div>
        )}

        {/* Large floating letter indicator tracking finger position while sliding A–Z */}
        {scrubState && (
          <div
            data-testid="library-az-loupe"
            aria-hidden="true"
            style={{
              position: 'absolute',
              right: 44,
              top: `clamp(24px, calc(${(scrubState.ratio * 100).toFixed(1)}% - 34px), calc(100% - 92px))`,
              width: 68,
              height: 68,
              borderRadius: 18,
              background: 'rgba(17, 19, 28, 0.94)',
              backdropFilter: 'blur(16px)',
              WebkitBackdropFilter: 'blur(16px)',
              border: '1.5px solid rgba(192, 132, 252, 0.55)',
              boxShadow: '0 12px 32px rgba(0,0,0,0.6)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 36,
              fontWeight: 800,
              color: '#fff',
              pointerEvents: 'none',
              zIndex: 15,
            }}
          >
            {scrubState.letter}
          </div>
        )}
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
