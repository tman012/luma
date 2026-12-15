/** One show's page and its release search: the data and actions the phone page (TvSeriesDetail) and the computer page
 * (shows/ShowPage) share. Monitor switches write tv.db; turning one on searches what it monitors (useMonitorSearch). */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useMonitorSearch } from './TvMonitorSearch';
import {
  getDetail, grabRelease, interactiveSearch, searchOutcome, searchShow, setEpisodeMonitored, setEpisodesMonitored,
  setSeasonMonitored, setSeriesMonitored,
  type DetailView, type InteractiveResult, type Release, type SearchTarget,
} from './tvCalendarApi';

/** The busy key of a season or an episode being searched. */
export const targetKey = (t: SearchTarget) => ('season' in t ? `s${t.season}` : `e${t.episode_id}`);

export function useShowPage(seriesId: number, say: (msg: string) => void, onChanged?: () => void) {
  const [view, setView] = useState<DetailView | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const [onSearch, searchAsk] = useMonitorSearch(say);

  const load = useCallback(() => getDetail(seriesId).then(r => {
    if (!live.current) return;
    if (r.ok) { setView(r.data); setFailed(false); } else setFailed(true);
  }), [seriesId]);
  useEffect(() => { setView(null); void load(); }, [load]);

  const changed = () => { void load(); onChanged?.(); };
  const toggleBusy = (k: string, on: boolean) => setBusy(b => { const n = new Set(b); if (on) n.add(k); else n.delete(k); return n; });

  // monitor switches: the server answer wins
  const monitorShow = async (on: boolean) => {
    setView(v => (v ? { ...v, monitored: on } : v));
    let r: Awaited<ReturnType<typeof setSeriesMonitored>>;
    try { r = await setSeriesMonitored(seriesId, on); } catch { setView(v => (v ? { ...v, monitored: !on } : v)); say("Couldn't save"); return; }
    if (!r.ok) say(r.error); else onSearch(seriesId, null, r.data.search);
    changed();
  };
  const monitorSeason = async (n: number, on: boolean) => {
    setView(v => (v ? { ...v, seasons: v.seasons.map(s => (s.season === n ? { ...s, monitored: on } : s)),
      episodes: v.episodes.map(e => (e.season === n ? { ...e, monitored: on } : e)) } : v));
    const r = await setSeasonMonitored(seriesId, n, on);
    if (!r.ok) say(r.error); else onSearch(seriesId, n, r.data.search);
    changed();
  };
  const monitorEpisode = async (id: number, on: boolean) => {
    setView(v => (v ? { ...v, episodes: v.episodes.map(e => (e.id === id ? { ...e, monitored: on } : e)) } : v));
    const r = await setEpisodeMonitored(id, on);
    if (!r.ok) say(r.error); else onSearch(seriesId, null, r.data.search);
    changed();
  };
  /** Several episodes at once: saves only, never a search. True when saved. */
  const monitorEpisodes = async (ids: number[], on: boolean) => {
    const r = await setEpisodesMonitored(seriesId, ids, on);
    if (!r.ok) say(r.error); else changed();
    return r.ok;
  };
  const search = async (target: SearchTarget, label: string) => {
    const k = targetKey(target);
    if (busy.has(k)) return;
    toggleBusy(k, true);
    const r = await searchShow(seriesId, target);
    if (!live.current) return;
    toggleBusy(k, false);
    say(`${label}: ${searchOutcome(r)}`);
    changed();
  };
  return { view, failed, busy, changed, monitorShow, monitorSeason, monitorEpisode, monitorEpisodes, search, searchAsk: searchAsk as ReactNode };
}

export type GrabState = { busy?: boolean; done?: boolean; error?: string };
export const releaseKey = (r: Release) => `${r.tracker}|${r.title}|${r.size}`;

/** Interactive search: the releases for a season or an episode, and a grab's progress by releaseKey. */
export function useReleases(seriesId: number, target: SearchTarget, onGrabbed: () => void) {
  const [res, setRes] = useState<InteractiveResult | null>(null);
  const [error, setError] = useState('');
  const [grabs, setGrabs] = useState<Record<string, GrabState>>({});
  const key = JSON.stringify(target);
  useEffect(() => {
    let live = true;
    void interactiveSearch(seriesId, target).then(r => {
      if (!live) return;
      if (r.ok) { setRes(r.data); setError(r.data.error || ''); } else setError(r.error);
    });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seriesId, key]);
  const grab = async (r: Release, k: string) => {
    setGrabs(g => ({ ...g, [k]: { busy: true } }));
    const out = await grabRelease(seriesId, r);
    if (out.ok && out.data.ok && out.data.grabbed !== false) { setGrabs(g => ({ ...g, [k]: { done: true } })); onGrabbed(); return; }
    setGrabs(g => ({ ...g, [k]: { error: out.ok ? out.data.error || 'Not grabbed' : out.error } }));
  };
  return { res, error, grabs, grab };
}
