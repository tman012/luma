/** The desktop search fields' shared search: typing waits DEBOUNCE_MS, a retype cancels the search before it, and the
 * skeleton shows only once an answer is slow. */
import { useCallback, useRef, useState } from 'react';
import { performSearch, type SearchResults } from '@/services/searchApi';

export const MIN_QUERY = 2;
export const DEBOUNCE_MS = 300;
export const SKELETON_DELAY_MS = 150;

/** onDone runs with each finished search, in the same update as the results. */
export function useTitleSearch(onDone?: (r: SearchResults) => void) {
  const [query, setQuery] = useState('');
  const [res, setRes] = useState<SearchResults | null>(null);
  const [phase, setPhase] = useState<'idle' | 'loading' | 'done' | 'error'>('idle');
  const [skeleton, setSkeleton] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const debRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const skelRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastQ = useRef('');
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;

  const run = useCallback(async (q: string) => {
    abortRef.current?.abort();
    if (skelRef.current) clearTimeout(skelRef.current);
    lastQ.current = q;
    if (q.length < MIN_QUERY) { setPhase('idle'); setRes(null); setSkeleton(false); return; }
    const ctl = new AbortController();
    abortRef.current = ctl;
    setPhase('loading');
    setSkeleton(false);
    skelRef.current = setTimeout(() => setSkeleton(true), SKELETON_DELAY_MS);
    try {
      const r = await performSearch(q, ctl.signal);
      if (ctl.signal.aborted) return;
      setRes(r); onDoneRef.current?.(r); setPhase(r.failed ? 'error' : 'done');
    } catch (e) {
      if ((e as { name?: string })?.name === 'AbortError' || ctl.signal.aborted) return;
      setPhase('error');
    } finally {
      if (skelRef.current) clearTimeout(skelRef.current);
      if (!ctl.signal.aborted) setSkeleton(false);
    }
  }, []);

  const type = useCallback((v: string) => {
    setQuery(v);
    if (debRef.current) clearTimeout(debRef.current);
    debRef.current = setTimeout(() => void run(v.trim()), DEBOUNCE_MS);
  }, [run]);
  const retry = useCallback(() => void run(lastQ.current), [run]);
  /** Cancels the search on its way; what is on screen stays. */
  const stop = useCallback(() => {
    abortRef.current?.abort();
    if (debRef.current) clearTimeout(debRef.current);
  }, []);
  const reset = useCallback(() => { setQuery(''); setRes(null); setPhase('idle'); lastQ.current = ''; }, []);

  return { query, res, phase, skeleton, lastQ, type, retry, stop, reset };
}
