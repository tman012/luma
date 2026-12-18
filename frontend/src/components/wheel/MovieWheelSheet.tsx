/**
 * MovieWheelSheet — Popcorn Cinema Movie Wheel sheet for mobile Home.
 *
 * Uses Luma's SimpleSheet shell (below top safe area, 20px rounded top corners, grab-handle dismiss).
 * Flow:
 *   1. Choose Movies: Library selector dropdown (no Christmas default) + Genre, Year, Actor
 *      (single-row search, tap-outside keyboard dismiss), IMDb Rating, Unwatched only -> Go to Wheel
 *   2. Cinema Wheel: Back arrow + full spinning wheel (marquee bulbs, flicking pointer,
 *      Web Audio ticks + chime, haptics, confetti burst, Tonight's Movie reveal -> MovieDetailModal)
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { SimpleSheet } from '@/components/layout/SimpleSheet';
import { apiFetch } from '@/apiClient';
import { apiUrl } from '@/urlHelpers';
import { img } from '@/components/home/homeApi';
import { useModalHost, type MediaSeed } from '@/contexts/ModalHostContext';
import type { UltraBlurColors } from '@/utils/modalParsers';

interface WheelLibrary { id: string; title: string }
interface GenreCount { name: string; n: number }
interface DecadeCount { decade: number; n: number }
interface ActorHit { key: string; name: string; photo: string }

interface WheelMovie {
  rk: string;
  title: string;
  year: number | null;
  poster: string | null;
  cr: string;
  rating?: number | null;
  genres?: string[];
  duration_ms?: number;
  art_path?: string;
  ultrablur?: UltraBlurColors;
}

interface WheelOptions {
  libraries: WheelLibrary[];
  section_id: string;
  library: string;
  total: number;
  genres: GenreCount[];
  decades: DecadeCount[];
}

interface WheelDeal {
  section_id: string;
  library: string;
  total: number;
  movies: WheelMovie[];
}

interface WheelFilters {
  sectionId: string;
  libraryTitle: string;
  genre: string;
  decade: string;
  actor: string;
  actorName: string;
  minRating: string;
  unwatched: boolean;
}

type Step = 'choose' | 'wheel';
type FilterDrill = null | 'genre' | 'decade' | 'actor' | 'rating';

const EMPTY_FILTERS: WheelFilters = {
  sectionId: '', libraryTitle: '', genre: '', decade: '', actor: '', actorName: '', minRating: '', unwatched: false,
};

const RATING_OPTIONS = [
  { id: '', label: 'Any rating' },
  { id: '6', label: '6+ ★' },
  { id: '7', label: '7+ ★' },
  { id: '7.5', label: '7.5+ ★' },
  { id: '8', label: '8+ ★' },
] as const;

const WHEEL_R = 228;
const SLICE_COLORS = ['red', 'dark'] as const;

function pt(deg: number, r: number): [number, number] {
  const a = (deg * Math.PI) / 180;
  return [+(r * Math.sin(a)).toFixed(2), +(-r * Math.cos(a)).toFixed(2)];
}

function shortTitle(t: string): string {
  return String(t || '')
    .replace(/^(National Lampoon's|Dr\. Seuss'|Disney's)\s+/i, '')
    .replace(/:\s.*$/, '')
    .replace(/\s+\(\d{4}\)$/, '')
    .trim();
}

function withWidth(url: string | null | undefined, w: number): string {
  if (!url) return '';
  const u = img(url) || '';
  if (!u) return '';
  if (/[?&]w=\d+/.test(u)) return u.replace(/([?&]w=)\d+/, `$1${w}`);
  return `${u}${u.includes('?') ? '&' : '?'}w=${w}`;
}

function splitLabel(t: string, n: number, pr: number): { lines: string[]; fontSize: number; x1: number } {
  const x1 = WHEEL_R - pr * 2 - 14;
  const room = x1 - 66;
  const lineMax = Math.max(9, 2 * WHEEL_R * Math.sin(Math.PI / Math.max(1, n)) * 0.5);
  let lines = [t];
  if (t.length > 13 && t.includes(' ')) {
    const words = t.split(' ');
    let best: { sc: number; l: string[] } | null = null;
    for (let k = 1; k < words.length; k++) {
      const a = words.slice(0, k).join(' ');
      const b = words.slice(k).join(' ');
      const sc = Math.max(a.length, b.length);
      if (!best || sc < best.sc) best = { sc, l: [a, b] };
    }
    if (best) lines = best.l;
  }
  const longest = Math.max(1, ...lines.map(l => l.length));
  const cap = lines.length > 1 ? Math.min(15, lineMax / 2.1) : Math.min(19, lineMax);
  const fontSize = Math.max(9, Math.min(cap, room / (longest * 0.56)));
  return { lines, fontSize, x1 };
}

function makeSeed(m: WheelMovie): MediaSeed {
  const heroUrl = m.art_path ? apiUrl(`/api/img/plex?url=${encodeURIComponent(m.art_path)}&w=1280`) : null;
  return {
    id: Number(m.rk),
    title: m.title,
    year: m.year,
    durationMs: m.duration_ms ?? null,
    genres: m.genres,
    contentRating: m.cr || null,
    paletteColors: m.ultrablur ?? null,
    heroArtworkUrl: heroUrl,
    posterUrl: withWidth(m.poster, 342) || null,
  };
}

let sharedAc: AudioContext | null = null;
function getAudio(): AudioContext | null {
  try {
    const Ctor = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    if (!sharedAc) sharedAc = new Ctor();
    if (sharedAc.state === 'suspended') void sharedAc.resume();
    return sharedAc;
  } catch {
    return null;
  }
}

function playTick() {
  const a = getAudio();
  if (!a) return;
  try {
    const o = a.createOscillator();
    const g = a.createGain();
    o.type = 'square';
    o.frequency.value = 1700;
    g.gain.setValueAtTime(0.032, a.currentTime);
    g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + 0.03);
    o.connect(g).connect(a.destination);
    o.start();
    o.stop(a.currentTime + 0.035);
  } catch { /* ignore */ }
}

function playChime() {
  const a = getAudio();
  if (!a) return;
  try {
    [523.25, 659.25, 783.99, 1046.5, 1318.5, 1568].forEach((f, i) => {
      const t = a.currentTime + i * 0.085;
      const o = a.createOscillator();
      const g = a.createGain();
      o.type = 'triangle';
      o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.085, t + 0.015);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.9);
      o.connect(g).connect(a.destination);
      o.start(t);
      o.stop(t + 1);
    });
  } catch { /* ignore */ }
}

function buildDealQuery(f: WheelFilters): string {
  const q = new URLSearchParams();
  if (f.sectionId) q.set('section_id', f.sectionId);
  if (f.genre) q.set('genre', f.genre);
  if (f.decade) q.set('decade', f.decade);
  if (f.actor) q.set('actor', f.actor);
  if (f.minRating) q.set('min_rating', f.minRating);
  if (f.unwatched) q.set('unwatched', '1');
  return q.toString();
}

export function MovieWheelSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  return <MovieWheelSheetBody onClose={onClose} />;
}

function MovieWheelSheetBody({ onClose }: { onClose: () => void }) {
  const modals = useModalHost();
  const [behindModal, setBehindModal] = useState(false);
  const [step, setStep] = useState<Step>('choose');
  const [drill, setDrill] = useState<FilterDrill>(null);
  const [libMenuOpen, setLibMenuOpen] = useState(false);
  const [libraries, setLibraries] = useState<WheelLibrary[]>([]);
  const [loadingLibs, setLoadingLibs] = useState(true);
  const [loadingPool, setLoadingPool] = useState(false);
  const [error, setError] = useState('');
  const [filters, setFilters] = useState<WheelFilters>(EMPTY_FILTERS);
  const [options, setOptions] = useState<WheelOptions | null>(null);
  const [deal, setDeal] = useState<WheelDeal | null>(null);
  const [actorQuery, setActorQuery] = useState('');
  const [actorHits, setActorHits] = useState<ActorHit[]>([]);
  const [actorSearching, setActorSearching] = useState(false);
  const [spinning, setSpinning] = useState(false);
  const [pick, setPick] = useState<WheelMovie | null>(null);
  const [splashOpen, setSplashOpen] = useState(false);
  const [dealKey, setDealKey] = useState(0);

  const rotRef = useRef(0);
  const rotGroupRef = useRef<SVGGElement | null>(null);
  const ptrRef = useRef<SVGSVGElement | null>(null);
  const wheelBoxRef = useRef<HTMLDivElement | null>(null);
  const confettiRef = useRef<HTMLCanvasElement | null>(null);
  const libDropRef = useRef<HTMLDivElement | null>(null);
  const actorSearchBoxRef = useRef<HTMLLabelElement | null>(null);
  const actorInputRef = useRef<HTMLInputElement | null>(null);
  const rafRef = useRef<number>(0);
  const confettiRafRef = useRef<number>(0);
  const splashTimerRef = useRef<number>(0);
  const dealSeq = useRef(0);
  const actorSeq = useRef(0);

  // Restore sheet visibility when MovieDetailModal closes
  useEffect(() => {
    if (!behindModal) return;
    const restore = () => setBehindModal(false);
    window.addEventListener('modal-closed', restore);
    return () => window.removeEventListener('modal-closed', restore);
  }, [behindModal]);

  // Close library dropdown on outside tap
  useEffect(() => {
    if (!libMenuOpen) return;
    const onDown = (e: PointerEvent) => {
      if (libDropRef.current && !libDropRef.current.contains(e.target as Node)) setLibMenuOpen(false);
    };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [libMenuOpen]);

  // Cleanup timers & RAF on unmount
  useEffect(() => () => {
    cancelAnimationFrame(rafRef.current);
    cancelAnimationFrame(confettiRafRef.current);
    window.clearTimeout(splashTimerRef.current);
  }, []);

  // Load movie libraries on mount (do not auto-select any library)
  useEffect(() => {
    let alive = true;
    void apiFetch('/api/movie-wheel/libraries')
      .then(async r => {
        const d = await r.json().catch(() => ({}));
        if (!alive) return;
        if (!r.ok) { setError(d.error || "Couldn't load Plex libraries"); return; }
        setLibraries(Array.isArray(d.libraries) ? d.libraries : []);
      })
      .catch(() => { if (alive) setError("Couldn't reach Plex"); })
      .finally(() => { if (alive) setLoadingLibs(false); });
    return () => { alive = false; };
  }, []);

  const fetchDeal = useCallback(async (nextFilters: WheelFilters, fetchOpts: boolean) => {
    if (!nextFilters.sectionId) return false;
    const my = ++dealSeq.current;
    setLoadingPool(true);
    setError('');
    try {
      const dealReq = apiFetch(`/api/movie-wheel/deal?${buildDealQuery(nextFilters)}`).then(async r => ({ ok: r.ok, d: await r.json().catch(() => ({})) }));
      const optsReq = fetchOpts
        ? apiFetch(`/api/movie-wheel/options?section_id=${encodeURIComponent(nextFilters.sectionId)}`).then(async r => ({ ok: r.ok, d: await r.json().catch(() => ({})) }))
        : Promise.resolve(null);
      const [dealRes, optsRes] = await Promise.all([dealReq, optsReq]);
      if (my !== dealSeq.current) return false;
      if (optsRes && optsRes.ok && optsRes.d?.ok) setOptions(optsRes.d as WheelOptions);
      if (!dealRes.ok || !dealRes.d?.ok) {
        setError(dealRes.d?.error || "Couldn't load movies from Plex");
        return false;
      }
      setDeal(dealRes.d as WheelDeal);
      setPick(null);
      setSplashOpen(false);
      setDealKey(k => k + 1);
      return true;
    } catch {
      if (my === dealSeq.current) setError("Couldn't reach Plex");
      return false;
    } finally {
      if (my === dealSeq.current) setLoadingPool(false);
    }
  }, []);

  const selectLibrary = useCallback(async (lib: WheelLibrary) => {
    setLibMenuOpen(false);
    const next: WheelFilters = { ...EMPTY_FILTERS, sectionId: lib.id, libraryTitle: lib.title };
    setFilters(next);
    setOptions(null);
    setDeal(null);
    setDrill(null);
    setActorQuery('');
    setActorHits([]);
    await fetchDeal(next, true);
  }, [fetchDeal]);

  const updateFilter = useCallback(async (patch: Partial<WheelFilters>) => {
    const next: WheelFilters = { ...filters, ...patch };
    setFilters(next);
    setDrill(null);
    await fetchDeal(next, false);
  }, [filters, fetchDeal]);

  // Debounced actor search
  useEffect(() => {
    if (drill !== 'actor' || !filters.sectionId) return;
    const q = actorQuery.trim();
    if (q.length < 2) { setActorHits([]); setActorSearching(false); return; }
    setActorSearching(true);
    const my = ++actorSeq.current;
    const t = window.setTimeout(() => {
      void apiFetch(`/api/movie-wheel/actors?section_id=${encodeURIComponent(filters.sectionId)}&q=${encodeURIComponent(q)}`)
        .then(async r => (r.ok ? r.json() : { actors: [] }))
        .then(d => { if (my === actorSeq.current) setActorHits(Array.isArray(d?.actors) ? d.actors : []); })
        .catch(() => { if (my === actorSeq.current) setActorHits([]); })
        .finally(() => { if (my === actorSeq.current) setActorSearching(false); });
    }, 220);
    return () => window.clearTimeout(t);
  }, [drill, actorQuery, filters.sectionId]);

  const blurActorKeyboardIfOutside = useCallback((target: EventTarget | null) => {
    if (drill !== 'actor') return;
    const box = actorSearchBoxRef.current;
    if (box && target instanceof Node && box.contains(target)) return;
    actorInputRef.current?.blur();
  }, [drill]);

  const launchConfetti = useCallback(() => {
    const cv = confettiRef.current;
    if (!cv) return;
    const ctx = cv.getContext('2d');
    if (!ctx) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = cv.clientWidth || window.innerWidth;
    const h = cv.clientHeight || window.innerHeight;
    cv.width = w * dpr;
    cv.height = h * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const box = wheelBoxRef.current?.getBoundingClientRect();
    const cvRect = cv.getBoundingClientRect();
    const ox = box ? box.left - cvRect.left + box.width / 2 : w / 2;
    const oy = box ? box.top - cvRect.top + box.height * 0.45 : h * 0.45;
    const cols = ['#E8323E', '#F6D27A', '#FFFFFF', '#FFE7A3', '#C8202C', '#3FE08A'];
    const parts = Array.from({ length: 140 }, () => {
      const a = Math.random() * Math.PI * 2;
      const v = 4 + Math.random() * 9;
      return {
        x: ox, y: oy, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 6,
        r: Math.random() * Math.PI, vr: (Math.random() - 0.5) * 0.4,
        s: 5 + Math.random() * 6, c: cols[(Math.random() * cols.length) | 0]!,
        star: Math.random() < 0.2,
      };
    });
    const t0 = performance.now();
    cancelAnimationFrame(confettiRafRef.current);
    const frame = (now: number) => {
      const t = now - t0;
      ctx.clearRect(0, 0, w, h);
      for (const p of parts) {
        p.vy += 0.28; p.vx *= 0.985; p.vy *= 0.985;
        p.x += p.vx; p.y += p.vy; p.r += p.vr;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.r);
        ctx.globalAlpha = Math.max(0, 1 - t / 3500);
        ctx.fillStyle = p.c;
        if (p.star) {
          ctx.beginPath();
          for (let k = 0; k < 10; k++) {
            const rr = k % 2 ? p.s * 0.45 : p.s;
            const aa = (k * Math.PI) / 5;
            ctx.lineTo(Math.cos(aa) * rr, Math.sin(aa) * rr);
          }
          ctx.fill();
        } else {
          ctx.fillRect(-p.s / 2, -p.s / 4, p.s, p.s / 2);
        }
        ctx.restore();
      }
      if (t < 3600) confettiRafRef.current = requestAnimationFrame(frame);
      else ctx.clearRect(0, 0, w, h);
    };
    confettiRafRef.current = requestAnimationFrame(frame);
  }, []);

  const slices = useMemo(() => deal?.movies ?? [], [deal]);

  const setRotation = (deg: number) => {
    rotRef.current = deg;
    if (rotGroupRef.current) rotGroupRef.current.style.transform = `rotate(${deg.toFixed(3)}deg)`;
  };

  useEffect(() => {
    if (step === 'wheel' && rotGroupRef.current) {
      rotGroupRef.current.style.transform = `rotate(${rotRef.current.toFixed(3)}deg)`;
    }
  }, [step, dealKey]);

  const doSpin = useCallback(() => {
    if (spinning || slices.length === 0) return;
    getAudio();
    const candidates = slices.filter(m => !pick || m.rk !== pick.rk);
    const pool = candidates.length ? candidates : slices;
    const chosen = pool[Math.floor(Math.random() * pool.length)]!;
    const idx = Math.max(0, slices.findIndex(m => m.rk === chosen.rk));
    const n = slices.length;
    const seg = 360 / n;
    const jitter = (Math.random() - 0.5) * seg * 0.58;
    const base = rotRef.current;
    const reduced = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    const turns = reduced ? 1 : 6 + Math.floor(Math.random() * 2);
    const target = base + ((((-idx * seg + jitter - base) % 360) + 360) % 360) + 360 * turns;
    const dur = reduced ? 850 : 6200 + Math.random() * 800;

    setSplashOpen(false);
    setSpinning(true);
    window.clearTimeout(splashTimerRef.current);

    const t0 = performance.now();
    let lastBucket = Math.floor((base + seg / 2) / seg);
    const ease = (p: number) => 1 - Math.pow(1 - p, 4.2);

    const frame = (now: number) => {
      const p = Math.min(1, (now - t0) / dur);
      const angle = base + (target - base) * ease(p);
      setRotation(angle);
      const bucket = Math.floor((angle + seg / 2) / seg);
      if (bucket !== lastBucket) {
        lastBucket = bucket;
        playTick();
        try { navigator.vibrate?.(6); } catch { /* unsupported */ }
        const ptr = ptrRef.current;
        if (ptr) {
          ptr.classList.remove('pw-flick');
          void ptr.getBoundingClientRect();
          ptr.classList.add('pw-flick');
        }
      }
      if (p < 1) {
        rafRef.current = requestAnimationFrame(frame);
      } else {
        setSpinning(false);
        setPick(chosen);
        playChime();
        try { navigator.vibrate?.([18, 55, 28]); } catch { /* unsupported */ }
        if (!reduced) launchConfetti();
        splashTimerRef.current = window.setTimeout(() => setSplashOpen(true), reduced ? 150 : 650);
      }
    };
    rafRef.current = requestAnimationFrame(frame);
  }, [spinning, slices, pick, launchConfetti]);

  const openPickedMovie = useCallback((m: WheelMovie) => {
    setSplashOpen(false);
    setBehindModal(true);
    modals.openMovie({ ratingKey: Number(m.rk), origin: 'continue_watching', seed: makeSeed(m) });
  }, [modals]);

  const filterSummary = useMemo(() => {
    const parts: string[] = [];
    if (filters.libraryTitle) parts.push(filters.libraryTitle);
    if (filters.genre) parts.push(filters.genre);
    if (filters.decade) parts.push(`${filters.decade}s`);
    if (filters.actorName) parts.push(filters.actorName);
    if (filters.minRating) parts.push(`${filters.minRating}+ ★`);
    if (filters.unwatched) parts.push('Unwatched');
    return parts.join(' · ');
  }, [filters]);

  const ratingLabel = filters.minRating ? `${filters.minRating}+ ★` : 'Any rating';
  const n = Math.max(1, slices.length);
  const seg = 360 / n;
  const pr = Math.max(11, Math.min(24, 200 * Math.sin(Math.PI / n) * 0.62));
  const guardSpin = useCallback(() => spinning, [spinning]);

  return (
    <SimpleSheet
      name="MovieWheelSheet"
      onClosed={onClose}
      behind={behindModal}
      guard={guardSpin}
      rootClassName="luma-fullscreen luma-bleed"
      panelClassName="luma-bleed-panel"
      panelStyle={{
        height: 'calc(100% - env(safe-area-inset-top, 0px) - 6px)',
        display: 'flex',
        flexDirection: 'column',
        background: '#0D0709',
        borderRadius: '20px 20px 0 0',
        overflow: 'hidden',
        position: 'relative',
      }}
    >
      <div
        data-testid="movie-wheel-sheet"
        className={`pw-sheet${spinning ? ' pw-spinning' : ''}`}
        onPointerDown={e => blurActorKeyboardIfOutside(e.target)}
      >
        <style>{wheelCss}</style>
        <div className="pw-bg" aria-hidden="true" />

        {/* Grab handle for native sheet swipe-to-dismiss */}
        <div data-sheet-handle className="pw-handle">
          <div className="pw-handle-bar" />
        </div>

        {/* Marquee cinema lights cleanly above header */}
        <div className="pw-lights" aria-hidden="true">
          {Array.from({ length: 16 }, (_, i) => <i key={i} />)}
        </div>

        {/* Header sitting cleanly below the lights */}
        <header className="pw-top">
          <div className="pw-top-slot">
            {(step === 'wheel' || drill !== null) && (
              <button
                type="button"
                className="pw-circle"
                aria-label="Back"
                data-testid="wheel-back"
                disabled={spinning}
                onClick={() => {
                  if (drill) { actorInputRef.current?.blur(); setDrill(null); }
                  else { setSplashOpen(false); setStep('choose'); }
                }}
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M15 6l-6 6 6 6" />
                </svg>
              </button>
            )}
          </div>

          <div className="pw-title-wrap">
            <h1 className="pw-title">Popcorn</h1>
            {step === 'wheel' && filterSummary && <span className="pw-sub">{filterSummary}</span>}
          </div>

          <div className="pw-top-slot" />
        </header>

        {/* STEP 1: Choose Movies (with Library dropdown selector) */}
        {step === 'choose' && (
          <div className="pw-panel" data-testid="wheel-step-choose">
            {!drill ? (
              <>
                {/* Library selector dropdown */}
                <div className="pw-lib-drop" ref={libDropRef}>
                  <button
                    type="button"
                    className="pw-lib-trigger"
                    aria-haspopup="listbox"
                    aria-expanded={libMenuOpen}
                    data-testid="wheel-library-dropdown"
                    disabled={loadingLibs}
                    onClick={() => setLibMenuOpen(o => !o)}
                  >
                    <span className={filters.libraryTitle ? 'pw-lib-val' : 'pw-lib-placeholder'}>
                      {loadingLibs ? 'Loading libraries…' : (filters.libraryTitle || 'Select a library')}
                    </span>
                    <svg
                      width="17"
                      height="17"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="#F6D27A"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      style={{ transform: libMenuOpen ? 'rotate(180deg)' : 'none', transition: 'transform 160ms' }}
                    >
                      <polyline points="6 9 12 15 18 9" />
                    </svg>
                  </button>

                  {libMenuOpen && (
                    <div role="listbox" aria-label="Movie libraries" className="pw-lib-menu" data-testid="wheel-library-menu">
                      {libraries.length === 0 ? (
                        <div className="pw-lib-empty">No movie libraries found</div>
                      ) : (
                        libraries.map(lib => {
                          const on = filters.sectionId === lib.id;
                          return (
                            <button
                              key={lib.id}
                              type="button"
                              role="option"
                              aria-selected={on}
                              data-testid={`wheel-lib-${lib.id}`}
                              className={`pw-lib-opt${on ? ' on' : ''}`}
                              onClick={() => void selectLibrary(lib)}
                            >
                              <span>{lib.title}</span>
                              {on && (
                                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#F6D27A" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                                  <polyline points="20 6 9 17 4 12" />
                                </svg>
                              )}
                            </button>
                          );
                        })
                      )}
                    </div>
                  )}
                </div>

                {error && <p className="pw-err" role="alert">{error}</p>}

                {filters.sectionId && (
                  <>
                    <div className="pw-frows">
                      <FilterRow label="Genre" value={filters.genre || 'Any genre'} active={!!filters.genre} testId="wheel-filter-genre" onClick={() => setDrill('genre')} />
                      <FilterRow label="Year" value={filters.decade ? `${filters.decade}s` : 'Any year'} active={!!filters.decade} testId="wheel-filter-decade" onClick={() => setDrill('decade')} />
                      <div className={`pw-frow-wrap${filters.actor ? ' set' : ''}`}>
                        <button
                          type="button"
                          className={`pw-frow${filters.actor ? ' set' : ''}`}
                          style={{ flex: 1, borderBottom: 0 }}
                          data-testid="wheel-filter-actor"
                          onClick={() => setDrill('actor')}
                        >
                          <span>Actor</span>
                          <b>{filters.actorName || 'Search'}</b>
                          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ opacity: 0.5, flexShrink: 0 }}>
                            <path d="m9 6 6 6-6 6" />
                          </svg>
                        </button>
                        {filters.actor && (
                          <button
                            type="button"
                            className="pw-clear-x"
                            aria-label="Clear actor"
                            data-testid="wheel-clear-actor"
                            onClick={() => void updateFilter({ actor: '', actorName: '' })}
                          >
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                              <path d="M18 6 6 18M6 6l12 12" />
                            </svg>
                          </button>
                        )}
                      </div>
                      <FilterRow label="IMDb Rating" value={ratingLabel} active={!!filters.minRating} testId="wheel-filter-rating" onClick={() => setDrill('rating')} />
                      <button
                        type="button"
                        className={`pw-frow${filters.unwatched ? ' set' : ''}`}
                        data-testid="wheel-filter-unwatched"
                        aria-pressed={filters.unwatched}
                        onClick={() => void updateFilter({ unwatched: !filters.unwatched })}
                      >
                        <span>Only unwatched movies</span>
                        <i className={`pw-sw${filters.unwatched ? ' on' : ''}`} />
                      </button>
                    </div>

                    {!loadingPool && deal && slices.length === 0 && (
                      <p className="pw-hint">No movies match these filters.</p>
                    )}

                    <button
                      type="button"
                      className="pw-cta-spin"
                      data-testid="wheel-go-spin"
                      disabled={loadingPool || slices.length === 0}
                      onClick={() => {
                        getAudio();
                        rotRef.current = -Math.random() * 360;
                        setStep('wheel');
                      }}
                    >
                      {loadingPool ? 'Loading…' : 'Go to Wheel'}
                    </button>
                  </>
                )}
              </>
            ) : (
              <div className="pw-drill" data-testid={`wheel-drill-${drill}`}>
                <h2 className="pw-drill-title">
                  {drill === 'genre' ? 'Genre' : drill === 'decade' ? 'Year' : drill === 'actor' ? 'Actor' : 'IMDb Rating'}
                </h2>

                {drill === 'genre' && (
                  <div className="pw-chips">
                    <button type="button" className={`pw-chip${!filters.genre ? ' on' : ''}`} onClick={() => void updateFilter({ genre: '' })}>Any genre</button>
                    {(options?.genres ?? []).map(g => (
                      <button
                        key={g.name}
                        type="button"
                        className={`pw-chip${filters.genre === g.name ? ' on' : ''}`}
                        onClick={() => void updateFilter({ genre: g.name })}
                      >
                        {g.name}<i>{g.n}</i>
                      </button>
                    ))}
                  </div>
                )}

                {drill === 'decade' && (
                  <div className="pw-chips">
                    <button type="button" className={`pw-chip${!filters.decade ? ' on' : ''}`} onClick={() => void updateFilter({ decade: '' })}>Any year</button>
                    {(options?.decades ?? []).map(d => (
                      <button
                        key={d.decade}
                        type="button"
                        className={`pw-chip${filters.decade === String(d.decade) ? ' on' : ''}`}
                        onClick={() => void updateFilter({ decade: String(d.decade) })}
                      >
                        {d.decade}s<i>{d.n}</i>
                      </button>
                    ))}
                  </div>
                )}

                {drill === 'rating' && (
                  <div className="pw-chips col">
                    {RATING_OPTIONS.map(r => (
                      <button
                        key={r.id || 'any'}
                        type="button"
                        data-testid={`wheel-rating-${r.id || 'any'}`}
                        className={`pw-chip${filters.minRating === r.id ? ' on' : ''}`}
                        onClick={() => void updateFilter({ minRating: r.id })}
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>
                )}

                {drill === 'actor' && (
                  <>
                    <label className="pw-search" ref={actorSearchBoxRef}>
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ opacity: 0.6 }}>
                        <circle cx="11" cy="11" r="6.5" /><path d="m20 20-4.2-4.2" />
                      </svg>
                      <input
                        ref={actorInputRef}
                        type="search"
                        autoFocus
                        maxLength={60}
                        placeholder="Search actors in this library…"
                        data-testid="wheel-actor-input"
                        value={actorQuery}
                        onChange={e => setActorQuery(e.target.value)}
                      />
                    </label>
                    <div className="pw-actors" data-testid="wheel-actor-list">
                      {actorSearching && <p className="pw-hint">Searching…</p>}
                      {!actorSearching && actorQuery.trim().length >= 2 && actorHits.length === 0 && (
                        <p className="pw-hint">No actors found</p>
                      )}
                      {actorHits.map(a => (
                        <button
                          key={a.key}
                          type="button"
                          className="pw-actor"
                          data-testid={`wheel-actor-${a.key}`}
                          onClick={() => {
                            actorInputRef.current?.blur();
                            void updateFilter({ actor: a.key, actorName: a.name });
                          }}
                        >
                          <span
                            className="pw-actor-img"
                            style={a.photo ? { backgroundImage: `url("${a.photo}")` } : undefined}
                          >
                            {!a.photo && a.name.slice(0, 1).toUpperCase()}
                          </span>
                          <b>{a.name}</b>
                        </button>
                      ))}
                    </div>
                  </>
                )}
              </div>
            )}
          </div>
        )}

        {/* STEP 2: Cinema Wheel Stage (clean — back arrow only, no shuffle, no choose movies, no count) */}
        {step === 'wheel' && (
          <div className="pw-stage" data-testid="wheel-step-wheel">
            <div className="pw-wheelbox" ref={wheelBoxRef}>
              <svg key={dealKey} className="pw-svg pw-dealt" viewBox="-260 -260 520 520" aria-hidden="true">
                <defs>
                  <clipPath id="pw-poster-clip"><circle r={pr.toFixed(1)} /></clipPath>
                  <radialGradient id="pw-hub-grad" cx="40%" cy="35%" r="70%">
                    <stop offset="0" stopColor="#FFF4C7" />
                    <stop offset="0.45" stopColor="#E9BE57" />
                    <stop offset="1" stopColor="#9C6C1C" />
                  </radialGradient>
                  <radialGradient id="pw-sheen" cx="50%" cy="50%" r="50%">
                    <stop offset="0.55" stopColor="#fff" stopOpacity="0" />
                    <stop offset="1" stopColor="#000" stopOpacity="0.32" />
                  </radialGradient>
                </defs>
                <circle r={WHEEL_R + 26} className="pw-rim" />
                <circle r={WHEEL_R + 4} className="pw-rim2" />
                {Array.from({ length: 30 }, (_, i) => {
                  const [cx, cy] = pt(i * 12, WHEEL_R + 15);
                  return <circle key={i} className={`pw-bulb ${i % 2 ? 'b' : 'a'}`} cx={cx} cy={cy} r="5.2" />;
                })}
                <g className="pw-rot" ref={rotGroupRef}>
                  {slices.map((m, i) => {
                    const a0 = i * seg - seg / 2;
                    const a1 = a0 + seg;
                    const [ax, ay] = pt(a0, WHEEL_R);
                    const [bx, by] = pt(a1, WHEEL_R);
                    const col = n % 2 === 1 && i === n - 1 ? 'gold' : SLICE_COLORS[i % 2]!;
                    const title = shortTitle(m.title);
                    const lbl = splitLabel(title, n, pr);
                    const p = withWidth(m.poster, 150);
                    return (
                      <g key={m.rk}>
                        {n === 1 ? (
                          <circle r={WHEEL_R} className={`pw-sl ${col}`} />
                        ) : (
                          <path className={`pw-sl ${col}`} d={`M0 0L${ax} ${ay}A${WHEEL_R} ${WHEEL_R} 0 0 1 ${bx} ${by}Z`} />
                        )}
                        <g transform={`rotate(${(i * seg - 90).toFixed(3)})`}>
                          <text
                            className={`pw-st ${col}`}
                            x={lbl.x1.toFixed(1)}
                            y="0"
                            dy="0.35em"
                            textAnchor="end"
                            style={{ fontSize: `${lbl.fontSize.toFixed(1)}px` }}
                          >
                            {lbl.lines.length > 1
                              ? lbl.lines.map((line, j) => (
                                  <tspan key={j} x={lbl.x1.toFixed(1)} dy={j ? '1.08em' : '-0.2em'}>{line}</tspan>
                                ))
                              : lbl.lines[0]}
                          </text>
                          {p && (
                            <g transform={`translate(${(WHEEL_R - pr - 7).toFixed(1)} 0) rotate(90)`}>
                              <circle r={(pr + 2).toFixed(1)} className="pw-pring" />
                              <image
                                href={p}
                                x={-pr}
                                y={-pr * 1.5}
                                width={pr * 2}
                                height={pr * 3}
                                preserveAspectRatio="xMidYMid slice"
                                clipPath="url(#pw-poster-clip)"
                              />
                            </g>
                          )}
                        </g>
                      </g>
                    );
                  })}
                  <circle r={WHEEL_R} fill="url(#pw-sheen)" pointerEvents="none" />
                </g>
                <circle r={WHEEL_R} className="pw-edge" />
              </svg>

              {/* Top pointer */}
              <svg ref={ptrRef} className="pw-ptr" viewBox="0 0 60 80" aria-hidden="true">
                <defs>
                  <linearGradient id="pw-cane" x1="0" x2="1" y1="0" y2="1">
                    <stop offset="0" stopColor="#fff" />
                    <stop offset="1" stopColor="#E9E3D6" />
                  </linearGradient>
                </defs>
                <path d="M30 76 L8 22 A24 24 0 1 1 52 22 Z" fill="#C8202C" stroke="#F6D27A" strokeWidth="3.5" strokeLinejoin="round" />
                <circle cx="30" cy="25" r="10" fill="url(#pw-cane)" stroke="#F6D27A" strokeWidth="2.5" />
              </svg>

              {/* Gold SPIN Hub */}
              <button
                type="button"
                className="pw-hub"
                data-testid="wheel-spin-hub"
                aria-label="Spin the wheel"
                disabled={spinning || slices.length === 0}
                onClick={doSpin}
              >
                <svg viewBox="-60 -60 120 120" aria-hidden="true">
                  <circle r="56" fill="url(#pw-hub-grad)" stroke="#FFF1C4" strokeWidth="3" />
                  <circle r="45" fill="none" stroke="#7C5212" strokeOpacity="0.35" strokeWidth="2" />
                </svg>
                <span>SPIN</span>
              </button>
            </div>
          </div>
        )}

        {/* Tonight's Movie Splash Reveal */}
        {splashOpen && pick && (
          <div className="pw-splash" data-testid="wheel-splash" onClick={() => setSplashOpen(false)}>
            <div className="pw-splash-in" onClick={e => e.stopPropagation()}>
              {pick.poster && (
                <span className="pw-splash-poster" onClick={() => openPickedMovie(pick)}>
                  <img src={withWidth(pick.poster, 500)} alt="" draggable={false} />
                </span>
              )}
              <span className="pw-kick">Tonight&apos;s movie</span>
              <b className="pw-splash-title">{pick.title}</b>
              {(pick.year || pick.rating) && (
                <span className="pw-splash-meta">
                  {[pick.year ? String(pick.year) : '', pick.rating ? `★ ${pick.rating.toFixed(1)}` : ''].filter(Boolean).join(' · ')}
                </span>
              )}
              <div className="pw-splash-acts">
                <button type="button" className="pw-dbtn pri" data-testid="wheel-splash-open" onClick={() => openPickedMovie(pick)}>
                  View Movie
                </button>
                <button type="button" className="pw-dbtn" data-testid="wheel-splash-again" onClick={doSpin}>
                  Spin Again
                </button>
              </div>
            </div>
          </div>
        )}

        <canvas ref={confettiRef} className="pw-confetti" aria-hidden="true" />
      </div>
    </SimpleSheet>
  );
}

function FilterRow({ label, value, active, testId, onClick }: {
  label: string; value: string; active: boolean; testId: string; onClick: () => void;
}) {
  return (
    <button type="button" className={`pw-frow${active ? ' set' : ''}`} data-testid={testId} onClick={onClick}>
      <span>{label}</span>
      <b>{value}</b>
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ opacity: 0.5, flexShrink: 0 }}>
        <path d="m9 6 6 6-6 6" />
      </svg>
    </button>
  );
}

const wheelCss = `
.pw-sheet{position:relative;flex:1;min-height:0;display:flex;flex-direction:column;color:#FFF6E4;font-family:-apple-system,BlinkMacSystemFont,'SF Pro Display',system-ui,sans-serif;overflow:hidden;-webkit-tap-highlight-color:transparent;touch-action:manipulation}
.pw-bg{position:absolute;inset:0;background:radial-gradient(ellipse 46% 48% at 24% 0%,rgba(255,226,160,.15),transparent 70%),radial-gradient(ellipse 46% 48% at 78% 0%,rgba(255,226,160,.12),transparent 70%),radial-gradient(ellipse 90% 55% at 50% 105%,rgba(158,27,38,.45),transparent 70%),linear-gradient(180deg,#17080B 0%,#0D0709 60%,#1A060A 100%)}
.pw-handle{position:relative;z-index:5;flex-shrink:0;display:flex;justify-content:center;padding:12px 0 8px;cursor:grab}
.pw-handle-bar{width:40px;height:5px;border-radius:3px;background:rgba(255,246,228,.28)}
.pw-lights{position:relative;z-index:2;flex-shrink:0;height:18px;display:flex;justify-content:space-around;align-items:center;padding:0 10px;pointer-events:none;opacity:.88}
.pw-lights i{width:7px;height:7px;border-radius:50%;background:#FFE3A0;box-shadow:0 0 9px #FFC960;animation:pw-twinkle 1.6s ease-in-out infinite alternate}
.pw-lights i:nth-child(odd){animation-delay:-.8s}
.pw-spinning .pw-lights i{animation-duration:.3s}
@keyframes pw-twinkle{from{opacity:1}to{opacity:.3}}

.pw-top{position:relative;z-index:5;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px 8px;flex-shrink:0}
.pw-top-slot{width:42px;height:42px;display:flex;align-items:center;justify-content:center;flex:none}
.pw-circle{width:40px;height:40px;border-radius:50%;border:1px solid rgba(255,246,228,.22);background:rgba(12,6,8,.58);color:#FFF6E4;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;flex:none;padding:0}
.pw-circle:active:not(:disabled){transform:scale(.94)}
.pw-circle:disabled{opacity:.4}
.pw-title-wrap{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;text-align:center}
.pw-title{margin:0;font-family:Georgia,'Times New Roman',serif;font-style:italic;font-size:30px;font-weight:700;line-height:1.08;background:linear-gradient(180deg,#FFF5CF 0%,#F6D27A 52%,#C99434 100%);-webkit-background-clip:text;background-clip:text;color:transparent}
.pw-sub{font-size:12px;color:rgba(255,246,228,.62);max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:4px}

.pw-panel{position:relative;z-index:4;flex:1;min-height:0;overflow-y:auto;overscroll-behavior-y:contain;width:100%;max-width:460px;margin:0 auto;padding:12px 18px max(24px,calc(env(safe-area-inset-bottom,0px) + 18px));box-sizing:border-box;display:flex;flex-direction:column;gap:16px}
.pw-kick{align-self:center;font-size:12px;font-weight:800;letter-spacing:.2em;text-transform:uppercase;color:#F6D27A}
.pw-err{margin:0;text-align:center;font-size:13.5px;color:#FF8F96}
.pw-hint{margin:4px 0;text-align:center;font-size:13.5px;color:rgba(255,246,228,.62)}

.pw-lib-drop{position:relative;z-index:10;width:100%}
.pw-lib-trigger{width:100%;height:50px;padding:0 16px;border-radius:14px;border:1.5px solid rgba(246,210,122,.42);background:rgba(12,8,10,.62);color:#FFF6E4;display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:16px;font-weight:600;font-family:inherit;cursor:pointer}
.pw-lib-val{color:#FFF6E4;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pw-lib-placeholder{color:rgba(255,246,228,.58);font-weight:500}
.pw-lib-menu{position:absolute;top:calc(100% + 6px);left:0;right:0;max-height:280px;overflow-y:auto;border-radius:16px;background:linear-gradient(180deg,#231115 0%,#150A0D 100%);border:1px solid rgba(246,210,122,.32);box-shadow:0 16px 40px rgba(0,0,0,.65);padding:6px;display:flex;flex-direction:column;gap:2px}
.pw-lib-opt{width:100%;min-height:44px;padding:0 14px;border-radius:10px;border:0;background:transparent;color:rgba(255,246,228,.88);display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:15px;font-weight:500;font-family:inherit;cursor:pointer;text-align:left}
.pw-lib-opt.on{background:rgba(233,190,87,.18);color:#FFE7A3;font-weight:600}
.pw-lib-empty{padding:14px;text-align:center;font-size:14px;color:rgba(255,246,228,.6)}

.pw-frows{display:flex;flex-direction:column;border-radius:18px;overflow:hidden;border:1px solid rgba(255,246,228,.14);background:rgba(12,8,10,.52)}
.pw-frow-wrap{display:flex;align-items:center;border-bottom:1px solid rgba(255,246,228,.08)}
.pw-frow{display:flex;align-items:center;gap:10px;min-height:54px;padding:0 16px;border:0;border-bottom:1px solid rgba(255,246,228,.08);background:none;color:#FFF6E4;text-align:left;cursor:pointer;font-family:inherit}
.pw-frow:last-child{border-bottom:0}
.pw-frow:active{background:rgba(255,246,228,.06)}
.pw-frow>span{flex:1;font-size:15px;color:rgba(255,246,228,.74)}
.pw-frow>b{max-width:56%;font-size:15px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pw-frow.set>b{color:#F6D27A}
.pw-clear-x{width:38px;height:44px;border:0;background:none;color:rgba(255,246,228,.55);display:inline-flex;align-items:center;justify-content:center;cursor:pointer;padding:0;flex:none;margin-right:4px}
.pw-sw{flex:none;position:relative;width:46px;height:27px;border-radius:999px;background:rgba(255,246,228,.22);transition:background .2s}
.pw-sw::after{content:'';position:absolute;top:2.5px;left:2.5px;width:22px;height:22px;border-radius:50%;background:#fff;transition:transform .2s}
.pw-sw.on{background:#E9BE57}
.pw-sw.on::after{transform:translateX(19px)}

.pw-cta-spin{position:relative;align-self:center;width:100%;max-width:300px;height:54px;margin-top:4px;border-radius:999px;border:2px solid #F6D27A;background:linear-gradient(180deg,#E5343F 0%,#A61925 100%);color:#FFF6E4;font-size:18px;font-weight:800;letter-spacing:.02em;cursor:pointer;box-shadow:0 8px 24px rgba(184,30,43,.45),inset 0 1px 0 rgba(255,255,255,.28)}
.pw-cta-spin:disabled{opacity:.42;cursor:default}
.pw-cta-spin:active:not(:disabled){transform:scale(.97)}

.pw-drill{display:flex;flex-direction:column;gap:14px;flex:1;min-height:0}
.pw-drill-title{margin:0;font-size:20px;font-weight:700;color:#FFF6E4;text-align:center}
.pw-chips{display:flex;flex-wrap:wrap;gap:8px;overflow-y:auto;align-content:flex-start}
.pw-chips.col{flex-direction:column;flex-wrap:nowrap}
.pw-chip{display:inline-flex;align-items:center;gap:7px;min-height:44px;padding:0 16px;border-radius:999px;border:1.5px solid rgba(255,246,228,.2);background:rgba(12,8,10,.5);color:#FFF6E4;font-size:15px;font-weight:600;cursor:pointer;font-family:inherit}
.pw-chip i{font-style:normal;font-size:12px;opacity:.55}
.pw-chip.on{border-color:#F6D27A;background:rgba(233,190,87,.22);color:#FFE7A3}

.pw-search{display:flex;align-items:center;gap:10px;height:48px;padding:0 16px;border-radius:999px;border:1.5px solid rgba(255,246,228,.28);background:rgba(12,8,10,.6);flex-shrink:0}
.pw-search input{flex:1;min-width:0;border:0;outline:0;background:none;color:#FFF6E4;font-size:16px;font-family:inherit}
.pw-actors{display:flex;flex-direction:column;gap:8px;overflow-y:auto;padding-bottom:8px}
.pw-actor{display:flex;align-items:center;gap:12px;width:100%;height:56px;padding:0 14px;border-radius:14px;background:rgba(12,8,10,.55);border:1px solid rgba(255,246,228,.14);color:#FFF6E4;text-align:left;cursor:pointer;font-family:inherit;flex:none}
.pw-actor-img{flex:none;width:38px;height:38px;border-radius:50%;background:#2A2226 center/cover;display:inline-flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;color:#F6D27A}
.pw-actor b{font-size:15px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

.pw-stage{position:relative;z-index:4;flex:1;min-height:0;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:8px 16px max(28px,calc(env(safe-area-inset-bottom,0px) + 20px))}
.pw-wheelbox{position:relative;width:min(90vw,430px,62dvh);height:min(90vw,430px,62dvh);flex-shrink:0}
.pw-svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.pw-rot{will-change:transform;transform-origin:0 0}
.pw-dealt .pw-rot{animation:pw-deal .45s ease-out}
@keyframes pw-deal{from{opacity:.25}to{opacity:1}}
.pw-rim{fill:#2A0A0F;stroke:#F6D27A;stroke-width:5}
.pw-rim2{fill:none;stroke:#F6D27A;stroke-width:3}
.pw-edge{fill:none;stroke:rgba(255,241,196,.85);stroke-width:2.5;pointer-events:none}
.pw-sl{stroke:rgba(255,238,190,.75);stroke-width:1.6}
.pw-sl.red{fill:#8E1822}
.pw-sl.dark{fill:#18161B}
.pw-sl.gold{fill:#D8A842}
.pw-st{font-weight:800;letter-spacing:.01em;fill:#FFF6E2;paint-order:stroke;stroke:rgba(0,0,0,.3);stroke-width:2px}
.pw-st.dark{fill:#F6D27A}
.pw-st.gold{fill:#4A1208;stroke:rgba(255,255,255,.2)}
.pw-pring{fill:#FFF1C4}
.pw-bulb{fill:#FFF0B8}
.pw-bulb.a{animation:pw-bulb 1.1s steps(1) infinite}
.pw-bulb.b{animation:pw-bulb 1.1s steps(1) infinite -.55s}
.pw-spinning .pw-bulb.a,.pw-spinning .pw-bulb.b{animation-duration:.22s}
@keyframes pw-bulb{0%{fill:#FFF0B8}50%{fill:#7A5A2A}}

.pw-ptr{position:absolute;left:50%;top:-5%;width:11%;height:14.5%;margin-left:-5.5%;transform-origin:50% 30%;z-index:3;pointer-events:none}
.pw-ptr.pw-flick{animation:pw-flick .16s ease-out}
@keyframes pw-flick{0%{transform:rotate(-22deg)}100%{transform:rotate(0)}}

.pw-hub{position:absolute;left:50%;top:50%;width:22%;height:22%;transform:translate(-50%,-50%);border-radius:50%;border:0;background:none;padding:0;cursor:pointer;z-index:2;display:grid;place-items:center;transition:transform .16s ease}
.pw-hub svg{position:absolute;inset:0;width:100%;height:100%}
.pw-hub span{position:relative;font-size:clamp(14px,4vw,20px);font-weight:900;letter-spacing:.08em;color:#6A1A0C}
.pw-hub:active:not(:disabled){transform:translate(-50%,-50%) scale(.93)}
.pw-spinning .pw-hub span{opacity:.55}
.pw-hub::after{content:'';position:absolute;inset:0;border-radius:50%;border:2.5px solid #FFF1C4;opacity:0;pointer-events:none}
.pw-sheet:not(.pw-spinning) .pw-hub::after{animation:pw-ring 2.2s ease-out infinite}
@keyframes pw-ring{0%{transform:scale(1);opacity:.85}100%{transform:scale(1.26);opacity:0}}

.pw-dbtn{display:inline-flex;align-items:center;justify-content:center;gap:8px;height:46px;padding:0 22px;border-radius:999px;background:rgba(10,8,10,.65);border:1.5px solid rgba(246,210,122,.55);color:#F6D27A;font-size:15px;font-weight:700;cursor:pointer;white-space:nowrap;font-family:inherit;transition:transform .14s}
.pw-dbtn.pri{background:linear-gradient(180deg,#FFE7A3,#E9BE57);color:#4A1208;border-color:transparent;box-shadow:0 4px 14px rgba(0,0,0,.35)}
.pw-dbtn:active:not(:disabled){transform:scale(.96)}

.pw-splash{position:absolute;inset:0;z-index:10;display:flex;align-items:center;justify-content:center;padding:24px;background:radial-gradient(ellipse 65% 70% at 50% 50%,rgba(12,6,8,.76),rgba(6,4,6,.94));animation:pw-in .24s ease-out}
@keyframes pw-in{from{opacity:0}to{opacity:1}}
.pw-splash-in{display:flex;flex-direction:column;align-items:center;text-align:center;gap:10px;max-width:340px;width:100%;animation:pw-pop .42s cubic-bezier(.2,1.3,.4,1)}
@keyframes pw-pop{from{opacity:0;transform:scale(.82)}to{opacity:1;transform:none}}
.pw-splash-poster{display:block;width:190px;aspect-ratio:2/3;border-radius:16px;overflow:hidden;border:3px solid #F6D27A;box-shadow:0 12px 36px rgba(0,0,0,.65);margin-bottom:6px;cursor:pointer}
.pw-splash-poster img{width:100%;height:100%;object-fit:cover;display:block}
.pw-splash-title{font-family:Georgia,'Times New Roman',serif;font-size:28px;line-height:1.08;color:#FFF6E4}
.pw-splash-meta{font-size:14px;color:rgba(255,246,228,.75)}
.pw-splash-acts{display:flex;gap:10px;margin-top:8px}

.pw-confetti{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:12}
@media (prefers-reduced-motion:reduce){.pw-lights i,.pw-bulb,.pw-hub::after{animation:none!important}}
`;
