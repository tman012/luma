/**
 * LibraryBrowseSheet — mobile-first full-library browser opened from the Home "Libraries" pill.
 *
 * Uses the shared SimpleSheet shell (slide-up, grab-handle drag-to-dismiss, below-safe-area 20px
 * top radius, drops behind MovieDetailModal/TvDetailModal when a poster is tapped).
 *
 * Features:
 * - Centered library dropdown picker with generous breathing room
 * - Per-library live title filter + sort chips (Recently Added, A–Z, Newest, Top Rated)
 * - Combinable multi-select Genre, Year/Decade, and Rating filters
 * - Bidirectional scrollable A–Z view with press-and-slide scrubber (scroll UP or DOWN freely)
 * - Resilient poster tiles with automatic retry on transient proxy errors
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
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

interface GenreOption {
  id: string;
  title: string;
}

interface FiltersPayload {
  genres: GenreOption[];
  years: number[];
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
  { id: 'audienceRating:desc', label: 'Top Rated' },
] as const;

type SortId = (typeof SORT_OPTIONS)[number]['id'];
type OpenPopover = 'library' | 'genre' | 'year' | 'rating' | null;

const RATING_OPTIONS = [
  { id: '', label: 'Any rating' },
  { id: '6', label: '6+ ★' },
  { id: '7', label: '7+ ★' },
  { id: '8', label: '8+ ★' },
] as const;

const ALPHABET = [
  '#', 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L',
  'M', 'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z',
] as const;

const PAGE_SIZE = 36;
const JUMP_LEAD = 12; // 4 rows preloaded above jumped letter so scrolling UP works immediately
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

function letterForIndex(index: number, entries: LetterEntry[]): string | null {
  if (entries.length === 0) return null;
  let current = entries[0]!.letter;
  for (const e of entries) {
    if (e.offset <= index) current = e.letter;
    else break;
  }
  return current;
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

function Chevron({ open, size = 13 }: { open: boolean; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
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
        transform: open ? 'rotate(180deg)' : 'rotate(0deg)',
        transition: 'transform 160ms ease',
      }}
    >
      <polyline points="6 9 12 15 18 9" />
    </svg>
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
  const [openPopover, setOpenPopover] = useState<OpenPopover>(null);

  // Per-section filter options (genres & years)
  const [filtersBySection, setFiltersBySection] = useState<Record<string, FiltersPayload>>({});
  const [selectedGenres, setSelectedGenres] = useState<string[]>([]);
  const [selectedYears, setSelectedYears] = useState<string[]>([]);
  const [selectedDecades, setSelectedDecades] = useState<string[]>([]);
  const [minRating, setMinRating] = useState<string>('');

  const [sort, setSort] = useState<SortId>('addedAt:desc');
  const [queryInput, setQueryInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');

  // Bidirectional window [startOffset .. startOffset + items.length)
  const [jumpTarget, setJumpTarget] = useState<{ offset: number; seq: number }>({ offset: 0, seq: 0 });
  const [startOffset, setStartOffset] = useState(0);
  const [activeLetter, setActiveLetter] = useState<string | null>(null);
  const [scrubState, setScrubState] = useState<{ letter: string; ratio: number } | null>(null);
  const [letters, setLetters] = useState<LetterEntry[]>([]);

  const [items, setItems] = useState<Card[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadingPrev, setLoadingPrev] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const scrollRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const topControlsRef = useRef<HTMLDivElement>(null);
  const sliderRef = useRef<HTMLDivElement>(null);
  const scrubbingRef = useRef(false);
  const scrubLetterRef = useRef<string | null>(null);
  const holdJumpTimer = useRef<number | null>(null);
  const pendingScrollToIndex = useRef<number | null>(null);
  const prependAnchor = useRef<{ scrollHeight: number; scrollTop: number } | null>(null);
  const reqGen = useRef(0);
  const jumpSeqRef = useRef(0);

  const hasActiveFilters =
    selectedGenres.length > 0 || selectedYears.length > 0 || selectedDecades.length > 0 || !!minRating;
  const letterMap = useMemo(() => new Map(letters.map(l => [l.letter, l])), [letters]);
  const showAzSlider = sort === 'titleSort:asc' && !debouncedQuery && !hasActiveFilters && letters.length > 0;

  const sectionFilters = sectionId ? filtersBySection[sectionId] : undefined;
  const availableGenres = sectionFilters?.genres ?? [];
  const availableYears = useMemo(() => {
    const maxY = new Date().getFullYear() + 5;
    return (sectionFilters?.years ?? []).filter(y => y >= 1880 && y <= maxY);
  }, [sectionFilters?.years]);
  const availableDecades = useMemo(() => {
    const set = new Set<number>();
    for (const y of availableYears) set.add(Math.floor(y / 10) * 10);
    return Array.from(set).sort((a, b) => b - a);
  }, [availableYears]);

  // Build browse query params shared by initial load, loadMore, and loadPrev
  const buildParams = useCallback(
    (offset: number, limit: number, includeIndex: boolean) => {
      const params = new URLSearchParams({
        sort,
        offset: String(offset),
        limit: String(limit),
      });
      if (debouncedQuery) params.set('q', debouncedQuery);
      if (selectedGenres.length > 0) params.set('genre', selectedGenres.join(','));
      if (selectedYears.length > 0) params.set('year', selectedYears.join(','));
      if (selectedDecades.length > 0) params.set('decade', selectedDecades.join(','));
      if (minRating) params.set('min_rating', minRating);
      if (includeIndex) params.set('include_index', '1');
      return params;
    },
    [sort, debouncedQuery, selectedGenres, selectedYears, selectedDecades, minRating],
  );

  // Restore sheet visibility when the movie/TV detail modal closes
  useEffect(() => {
    if (!behindModal) return;
    const restore = () => setBehindModal(false);
    window.addEventListener('modal-closed', restore);
    return () => window.removeEventListener('modal-closed', restore);
  }, [behindModal]);

  // Close any open dropdown popover on outside tap or Escape
  useEffect(() => {
    if (!openPopover) return;
    const onPointerDown = (e: PointerEvent) => {
      if (topControlsRef.current && !topControlsRef.current.contains(e.target as Node)) {
        setOpenPopover(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setOpenPopover(null);
      }
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    window.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [openPopover]);

  // Debounce title filter so typing doesn't spam Plex
  useEffect(() => {
    const trimmed = queryInput.trim();
    if (!trimmed) {
      setDebouncedQuery('');
      return;
    }
    const id = window.setTimeout(() => {
      setJumpTarget({ offset: 0, seq: ++jumpSeqRef.current });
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

  // Fetch genres & years for the active section (cached per section)
  useEffect(() => {
    if (!sectionId || filtersBySection[sectionId]) return;
    let alive = true;
    apiFetch(`/api/library/filters/${encodeURIComponent(sectionId)}`)
      .then(async (resp) => (resp.ok ? ((await resp.json()) as FiltersPayload) : null))
      .then((data) => {
        if (!alive || !data) return;
        setFiltersBySection(prev => ({
          ...prev,
          [sectionId]: {
            genres: Array.isArray(data.genres) ? data.genres : [],
            years: Array.isArray(data.years) ? data.years : [],
          },
        }));
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [sectionId, filtersBySection]);

  // Initial / jump fetch whenever section, sort, filters, query, or A–Z jump changes
  useEffect(() => {
    if (!sectionId) return;
    const gen = ++reqGen.current;
    let alive = true;
    setLoading(true);
    setError(null);

    const target = jumpTarget.offset;
    const lead = target > 0 ? Math.min(JUMP_LEAD, target) : 0;
    const fetchOffset = target - lead;
    const fetchLimit = PAGE_SIZE + lead;
    const wantIndex = sort === 'titleSort:asc' && !debouncedQuery && !hasActiveFilters && target === 0;
    const params = buildParams(fetchOffset, fetchLimit, wantIndex);

    apiFetch(`/api/library/browse/${encodeURIComponent(sectionId)}?${params.toString()}`)
      .then(async (resp) => {
        if (!resp.ok) throw new Error("Couldn't load library");
        return (await resp.json()) as BrowseResponse;
      })
      .then((data) => {
        if (!alive || gen !== reqGen.current) return;
        const incoming = Array.isArray(data.items) ? data.items : [];
        setStartOffset(fetchOffset);
        setItems(incoming);
        setHasMore(!!data.has_more);
        pendingScrollToIndex.current = target > 0 ? target : 0;
        if (Array.isArray(data.letters)) {
          setLetters(data.letters);
          if (target === 0 && data.letters.length > 0) {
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
  }, [sectionId, sort, debouncedQuery, hasActiveFilters, buildParams, jumpTarget, reloadTick]);

  // After initial jump or upward prepend, align scroll position cleanly before paint
  useLayoutEffect(() => {
    const scroller = scrollRef.current;
    if (!scroller || loading) return;

    if (prependAnchor.current) {
      const { scrollHeight: prevH, scrollTop: prevTop } = prependAnchor.current;
      prependAnchor.current = null;
      const delta = scroller.scrollHeight - prevH;
      if (delta > 0) scroller.scrollTop = prevTop + delta;
      return;
    }

    if (pendingScrollToIndex.current != null) {
      const targetIdx = pendingScrollToIndex.current;
      pendingScrollToIndex.current = null;
      if (targetIdx <= 0) {
        scroller.scrollTop = 0;
      } else {
        const el = scroller.querySelector<HTMLElement>(`[data-browse-index="${targetIdx}"]`);
        if (el) scroller.scrollTop = Math.max(0, el.offsetTop - 8);
      }
    }
  }, [items, startOffset, loading]);

  // Load next page downward
  const loadMore = useCallback(() => {
    if (!sectionId || loading || loadingMore || !hasMore) return;
    const gen = reqGen.current;
    const nextOffset = startOffset + items.length;
    setLoadingMore(true);

    const params = buildParams(nextOffset, PAGE_SIZE, false);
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
      .catch(() => {})
      .finally(() => {
        if (gen === reqGen.current) setLoadingMore(false);
      });
  }, [sectionId, loading, loadingMore, hasMore, startOffset, items.length, buildParams]);

  // Load previous page upward (when jumped to a later letter like M and scrolling UP to L/K/J)
  const loadPrev = useCallback(() => {
    if (!sectionId || loading || loadingPrev || startOffset <= 0) return;
    const gen = reqGen.current;
    const prevStart = Math.max(0, startOffset - PAGE_SIZE);
    const prevLimit = startOffset - prevStart;
    if (prevLimit <= 0) return;
    setLoadingPrev(true);

    const params = buildParams(prevStart, prevLimit, false);
    apiFetch(`/api/library/browse/${encodeURIComponent(sectionId)}?${params.toString()}`)
      .then(async (resp) => {
        if (!resp.ok) throw new Error('Failed');
        return (await resp.json()) as BrowseResponse;
      })
      .then((data) => {
        if (gen !== reqGen.current) return;
        const incoming = Array.isArray(data.items) ? data.items : [];
        if (incoming.length === 0) return;
        const scroller = scrollRef.current;
        if (scroller) {
          prependAnchor.current = { scrollHeight: scroller.scrollHeight, scrollTop: scroller.scrollTop };
        }
        setStartOffset(prevStart);
        setItems(prev => {
          const existing = new Set(prev.map(i => i.key));
          const unique = incoming.filter(i => !existing.has(i.key));
          return [...unique, ...prev];
        });
      })
      .catch(() => {})
      .finally(() => {
        if (gen === reqGen.current) setLoadingPrev(false);
      });
  }, [sectionId, loading, loadingPrev, startOffset, buildParams]);

  // Scroll listener: trigger upward prepend near top + keep activeLetter synced while scrolling
  const handleScroll = useCallback(() => {
    const scroller = scrollRef.current;
    if (!scroller) return;
    if (startOffset > 0 && scroller.scrollTop < 360 && !loading && !loadingPrev) {
      loadPrev();
    }
    if (showAzSlider && !scrubbingRef.current && items.length > 0 && scroller.scrollHeight > 0) {
      const approxRatio = Math.max(0, Math.min(0.9999, scroller.scrollTop / scroller.scrollHeight));
      const approxIdx = startOffset + Math.floor(approxRatio * items.length);
      const ch = letterForIndex(approxIdx, letters);
      if (ch) setActiveLetter(ch);
    }
  }, [startOffset, loading, loadingPrev, loadPrev, showAzSlider, items.length, letters]);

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

  const resetWindow = useCallback(() => {
    setJumpTarget({ offset: 0, seq: ++jumpSeqRef.current });
    setActiveLetter(null);
  }, []);

  const selectSection = (id: string) => {
    setOpenPopover(null);
    if (id === sectionId) return;
    setSectionId(id);
    setQueryInput('');
    setDebouncedQuery('');
    setSelectedGenres([]);
    setSelectedYears([]);
    setSelectedDecades([]);
    setMinRating('');
    setLetters([]);
    resetWindow();
    try { sessionStorage.setItem(SECTION_STORAGE_KEY, id); } catch { /* ignore */ }
  };

  const selectSort = (next: SortId) => {
    if (next === sort) return;
    setSort(next);
    if (next !== 'titleSort:asc') setLetters([]);
    resetWindow();
  };

  const toggleGenre = (id: string) => {
    setSelectedGenres(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]));
    resetWindow();
  };

  const toggleYear = (y: string) => {
    setSelectedYears(prev => (prev.includes(y) ? prev.filter(x => x !== y) : [...prev, y]));
    resetWindow();
  };

  const toggleDecade = (d: string) => {
    setSelectedDecades(prev => (prev.includes(d) ? prev.filter(x => x !== d) : [...prev, d]));
    resetWindow();
  };

  const clearAllFilters = () => {
    setSelectedGenres([]);
    setSelectedYears([]);
    setSelectedDecades([]);
    setMinRating('');
    setOpenPopover(null);
    resetWindow();
  };

  const jumpToLetter = useCallback((letter: string) => {
    const target = resolveLetterTarget(letter, letters);
    if (!target) return;
    setActiveLetter(target.letter);
    // If the target index is already mounted in the current window, scroll right to it immediately!
    const scroller = scrollRef.current;
    if (scroller && target.offset >= startOffset && target.offset < startOffset + items.length) {
      const el = scroller.querySelector<HTMLElement>(`[data-browse-index="${target.offset}"]`);
      if (el) {
        scroller.scrollTop = Math.max(0, el.offsetTop - 8);
        return;
      }
    }
    setJumpTarget({ offset: target.offset, seq: ++jumpSeqRef.current });
  }, [letters, startOffset, items.length]);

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

  // Non-passive touch listeners so iOS Safari never steals vertical slides on the A–Z rail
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

  const genreLabel = useMemo(() => {
    if (selectedGenres.length === 0) return 'Genre';
    const first = availableGenres.find(g => g.id === selectedGenres[0])?.title ?? 'Genre';
    return selectedGenres.length === 1 ? first : `${first} +${selectedGenres.length - 1}`;
  }, [selectedGenres, availableGenres]);

  const yearLabel = useMemo(() => {
    const all = [...selectedDecades.map(d => `${d}s`), ...selectedYears];
    if (all.length === 0) return 'Year';
    return all.length === 1 ? all[0]! : `${all[0]} +${all.length - 1}`;
  }, [selectedDecades, selectedYears]);

  const ratingLabel = minRating ? `${minRating}+ ★` : 'Rating';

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
      {/* Grab handle with generous space above Library dropdown */}
      <div
        data-sheet-handle
        style={{ flexShrink: 0, display: 'flex', justifyContent: 'center', padding: '12px 0 20px', cursor: 'grab' }}
      >
        <div style={{ width: 40, height: 5, borderRadius: 3, background: 'rgba(255,255,255,0.3)' }} />
      </div>

      {/* Top Controls container (dropdown picker + search + sort + multi-select filters) */}
      <div ref={topControlsRef} style={{ flexShrink: 0, position: 'relative', zIndex: 25 }}>
        {/* Centered Library dropdown picker */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: '0 18px 18px',
          }}
        >
          <div style={{ position: 'relative', display: 'inline-flex', justifyContent: 'center', maxWidth: '100%' }}>
            {sections.length > 0 ? (
              <>
                <button
                  type="button"
                  data-testid="library-picker-trigger"
                  aria-haspopup="listbox"
                  aria-expanded={openPopover === 'library'}
                  onClick={() => setOpenPopover(p => (p === 'library' ? null : 'library'))}
                  className="m-interactive"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '9px 16px 9px 20px',
                    borderRadius: 999,
                    border: openPopover === 'library' ? '1px solid rgba(168, 85, 247, 0.55)' : '1px solid rgba(255,255,255,0.14)',
                    background: openPopover === 'library' ? 'rgba(147, 51, 234, 0.22)' : 'rgba(255,255,255,0.08)',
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
                  <Chevron open={openPopover === 'library'} size={15} />
                </button>

                {openPopover === 'library' && (
                  <div
                    role="listbox"
                    aria-label="Select library"
                    data-testid="library-picker-menu"
                    style={centeredPopover}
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
                          style={popoverOption(active)}
                        >
                          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {sec.title}
                          </span>
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                            <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.42)', fontWeight: 500 }}>
                              {sec.type === 'show' ? 'TV' : 'Movies'}
                            </span>
                            {active && <CheckIcon />}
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

        {/* Search input + Sort row + Multi-select Filter row with breathable vertical spacing */}
        {activeSection && (
          <div style={{ padding: '0 18px 16px', display: 'flex', flexDirection: 'column', gap: 14 }}>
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
                style={{ position: 'absolute', left: 13, pointerEvents: 'none' }}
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
                  padding: '10px 36px 10px 37px',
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
                  onClick={() => { setQueryInput(''); setDebouncedQuery(''); resetWindow(); }}
                  style={{
                    position: 'absolute',
                    right: 9,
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

            {/* Sort pills */}
            <div
              data-testid="library-sort-row"
              className="luma-rail"
              style={{ display: 'flex', gap: 8, overflowX: 'auto', scrollbarWidth: 'none' }}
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
                    style={chipStyle(active, false)}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>

            {/* Multi-select Filter pills (Genre, Year/Decade, Rating) */}
            <div
              data-testid="library-filters-row"
              className="luma-rail"
              style={{ display: 'flex', gap: 8, overflowX: 'auto', scrollbarWidth: 'none', alignItems: 'center' }}
            >
              <button
                type="button"
                data-testid="library-filter-genre-trigger"
                aria-haspopup="listbox"
                aria-expanded={openPopover === 'genre'}
                onClick={() => setOpenPopover(p => (p === 'genre' ? null : 'genre'))}
                className="m-interactive"
                style={chipStyle(selectedGenres.length > 0 || openPopover === 'genre', selectedGenres.length > 0)}
              >
                <span>{genreLabel}</span>
                <Chevron open={openPopover === 'genre'} size={12} />
              </button>

              <button
                type="button"
                data-testid="library-filter-year-trigger"
                aria-haspopup="listbox"
                aria-expanded={openPopover === 'year'}
                onClick={() => setOpenPopover(p => (p === 'year' ? null : 'year'))}
                className="m-interactive"
                style={chipStyle(
                  selectedYears.length > 0 || selectedDecades.length > 0 || openPopover === 'year',
                  selectedYears.length > 0 || selectedDecades.length > 0,
                )}
              >
                <span>{yearLabel}</span>
                <Chevron open={openPopover === 'year'} size={12} />
              </button>

              <button
                type="button"
                data-testid="library-filter-rating-trigger"
                aria-haspopup="listbox"
                aria-expanded={openPopover === 'rating'}
                onClick={() => setOpenPopover(p => (p === 'rating' ? null : 'rating'))}
                className="m-interactive"
                style={chipStyle(!!minRating || openPopover === 'rating', !!minRating)}
              >
                <span>{ratingLabel}</span>
                <Chevron open={openPopover === 'rating'} size={12} />
              </button>

              {hasActiveFilters && (
                <button
                  type="button"
                  data-testid="library-filter-clear"
                  onClick={clearAllFilters}
                  className="m-interactive"
                  style={{
                    flexShrink: 0,
                    padding: '6px 10px',
                    borderRadius: 999,
                    border: 'none',
                    background: 'transparent',
                    color: '#c084fc',
                    fontSize: 12.5,
                    fontWeight: 600,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  Clear
                </button>
              )}
            </div>
          </div>
        )}

        {/* Filter Popover panels (anchored cleanly below the filter row) */}
        {openPopover === 'genre' && (
          <div role="listbox" aria-label="Select genres" aria-multiselectable="true" data-testid="library-genre-menu" style={filterSheetPanel}>
            <div style={popoverHeader}>
              <span>Genres{selectedGenres.length > 0 ? ` (${selectedGenres.length})` : ''}</span>
              {selectedGenres.length > 0 && (
                <button type="button" onClick={() => { setSelectedGenres([]); resetWindow(); }} style={popoverClearBtn}>
                  Clear
                </button>
              )}
            </div>
            {availableGenres.length === 0 ? (
              <div style={{ padding: '14px 12px', fontSize: 13, color: 'rgba(255,255,255,0.5)' }}>No genres available</div>
            ) : (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, padding: '4px 6px 8px' }}>
                {availableGenres.map((g) => {
                  const active = selectedGenres.includes(g.id);
                  return (
                    <button
                      key={g.id}
                      type="button"
                      role="option"
                      aria-selected={active}
                      data-testid={`genre-option-${g.id}`}
                      onClick={() => toggleGenre(g.id)}
                      style={multiChip(active)}
                    >
                      {g.title}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {openPopover === 'year' && (
          <div role="listbox" aria-label="Select years or decades" aria-multiselectable="true" data-testid="library-year-menu" style={filterSheetPanel}>
            <div style={popoverHeader}>
              <span>Year &amp; Decade</span>
              {(selectedYears.length > 0 || selectedDecades.length > 0) && (
                <button
                  type="button"
                  onClick={() => { setSelectedYears([]); setSelectedDecades([]); resetWindow(); }}
                  style={popoverClearBtn}
                >
                  Clear
                </button>
              )}
            </div>
            {availableDecades.length > 0 && (
              <>
                <div style={subSectionLabel}>Decades</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 7, padding: '2px 6px 10px' }}>
                  {availableDecades.map((dec) => {
                    const key = String(dec);
                    const active = selectedDecades.includes(key);
                    return (
                      <button
                        key={key}
                        type="button"
                        role="option"
                        aria-selected={active}
                        data-testid={`decade-option-${key}`}
                        onClick={() => toggleDecade(key)}
                        style={multiChip(active)}
                      >
                        {dec}s
                      </button>
                    );
                  })}
                </div>
              </>
            )}
            {availableYears.length > 0 && (
              <>
                <div style={subSectionLabel}>Years</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 7, padding: '2px 6px 8px' }}>
                  {availableYears.map((yr) => {
                    const key = String(yr);
                    const active = selectedYears.includes(key);
                    return (
                      <button
                        key={key}
                        type="button"
                        role="option"
                        aria-selected={active}
                        data-testid={`year-option-${key}`}
                        onClick={() => toggleYear(key)}
                        style={multiChip(active)}
                      >
                        {yr}
                      </button>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        )}

        {openPopover === 'rating' && (
          <div role="listbox" aria-label="Minimum rating" data-testid="library-rating-menu" style={filterSheetPanel}>
            <div style={popoverHeader}><span>Minimum Rating</span></div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, padding: '4px 6px 8px' }}>
              {RATING_OPTIONS.map((opt) => {
                const active = minRating === opt.id;
                return (
                  <button
                    key={opt.id || 'any'}
                    type="button"
                    role="option"
                    aria-selected={active}
                    data-testid={`rating-option-${opt.id || 'any'}`}
                    onClick={() => {
                      setMinRating(opt.id);
                      setOpenPopover(null);
                      resetWindow();
                    }}
                    style={multiChip(active)}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Scrollable poster grid + right-edge A–Z slider in unfiltered alphabetical view */}
      <div style={{ flex: 1, minHeight: 0, position: 'relative', display: 'flex' }}>
        <div
          ref={scrollRef}
          onScroll={handleScroll}
          data-scroll-container
          className="luma-scroll-y"
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            padding: showAzSlider ? '6px 34px 20px 16px' : '6px 16px 20px',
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
              {debouncedQuery || hasActiveFilters
                ? `No matching titles in ${activeSection?.title ?? 'this library'}.`
                : `${activeSection?.title ?? 'This library'} is empty.`}
            </div>
          ) : (
            <>
              <div style={gridStyle} data-testid="library-grid">
                {items.map((card, i) => (
                  <button
                    key={card.key}
                    type="button"
                    aria-label={card.title}
                    data-browse-index={startOffset + i}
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

function CheckIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#c084fc" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polyline points="20 6 9 17 4 12" />
    </svg>
  );
}

const chipStyle = (active: boolean, accent: boolean): React.CSSProperties => ({
  flexShrink: 0,
  display: 'inline-flex',
  alignItems: 'center',
  gap: 5,
  padding: '7px 12px',
  borderRadius: 999,
  border: accent
    ? '1px solid rgba(168, 85, 247, 0.55)'
    : active
      ? '1px solid rgba(255,255,255,0.28)'
      : '1px solid rgba(255,255,255,0.09)',
  background: accent
    ? 'rgba(147, 51, 234, 0.24)'
    : active
      ? 'rgba(255,255,255,0.16)'
      : 'rgba(255,255,255,0.05)',
  color: active || accent ? '#fff' : 'rgba(255,255,255,0.68)',
  fontSize: 12.5,
  fontWeight: active || accent ? 600 : 500,
  cursor: 'pointer',
  whiteSpace: 'nowrap',
  WebkitTapHighlightColor: 'transparent',
});

const multiChip = (active: boolean): React.CSSProperties => ({
  padding: '7px 12px',
  borderRadius: 10,
  border: active ? '1px solid rgba(168, 85, 247, 0.6)' : '1px solid rgba(255,255,255,0.1)',
  background: active ? 'rgba(147, 51, 234, 0.28)' : 'rgba(255,255,255,0.06)',
  color: active ? '#fff' : 'rgba(255,255,255,0.8)',
  fontSize: 13,
  fontWeight: active ? 600 : 500,
  cursor: 'pointer',
  WebkitTapHighlightColor: 'transparent',
});

const centeredPopover: React.CSSProperties = {
  position: 'absolute',
  top: 'calc(100% + 8px)',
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
  zIndex: 35,
};

const filterSheetPanel: React.CSSProperties = {
  position: 'absolute',
  left: 16,
  right: 16,
  top: 'calc(100% - 6px)',
  maxHeight: '52dvh',
  overflowY: 'auto',
  background: 'rgba(17, 19, 28, 0.98)',
  backdropFilter: 'blur(18px)',
  WebkitBackdropFilter: 'blur(18px)',
  border: '1px solid rgba(255,255,255,0.14)',
  borderRadius: 16,
  padding: '10px 10px 12px',
  boxShadow: '0 18px 44px rgba(0,0,0,0.6)',
  zIndex: 35,
};

const popoverHeader: React.CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  padding: '2px 8px 8px',
  fontSize: 13,
  fontWeight: 600,
  color: 'rgba(255,255,255,0.75)',
};

const popoverClearBtn: React.CSSProperties = {
  border: 'none',
  background: 'none',
  color: '#c084fc',
  fontSize: 12.5,
  fontWeight: 600,
  cursor: 'pointer',
  padding: '2px 4px',
};

const subSectionLabel: React.CSSProperties = {
  padding: '4px 8px 6px',
  fontSize: 11.5,
  fontWeight: 600,
  textTransform: 'uppercase',
  letterSpacing: '0.04em',
  color: 'rgba(255,255,255,0.42)',
};

const popoverOption = (active: boolean): React.CSSProperties => ({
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
});

const gridStyle: React.CSSProperties = {
  display: 'grid',
  gridTemplateColumns: 'repeat(auto-fill, minmax(104px, 1fr))',
  gap: '16px 12px',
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
  marginTop: 7,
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
