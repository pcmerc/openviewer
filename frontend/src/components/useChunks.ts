import { useCallback, useEffect, useRef, useState } from "react";
import { api, type WindowData } from "../api";

export interface ChunkParams {
  montage: string;
  lff: number | null;
  hff: number | null;
  notch: number | null;
  chunk: number; // seconds per chunk
  maxPoints: number;
  rev?: number; // bump to refetch when a saved montage's definition changes
  ar?: boolean; // artifact reduction
}

interface Entry {
  data?: WindowData;
  loading?: boolean;
  error?: boolean;
  fetchedAt: number;
}

const MAX_ENTRIES = 40;

/**
 * Fetches and caches fixed-size time chunks of filtered, montaged waveform data.
 * Chunk k covers [k*chunk, (k+1)*chunk). Partial chunks at the end of a live
 * recording are re-fetched after a few seconds.
 */
export function useChunks(studyId: string, p: ChunkParams) {
  const cache = useRef(new Map<string, Entry>());
  const [version, setVersion] = useState(0);
  const keyBase = `${p.montage}|${p.lff}|${p.hff}|${p.notch}|${p.chunk}|${p.maxPoints}|${p.rev ?? 0}|${p.ar ? 1 : 0}`;

  useEffect(() => {
    cache.current.clear();
    setVersion((v) => v + 1);
  }, [keyBase, studyId]);

  const get = useCallback(
    (k: number): WindowData | undefined => {
      if (k < 0) return undefined;
      const key = `${keyBase}|${k}`;
      const c = cache.current;
      let e = c.get(key);
      const expected = Math.round(p.chunk * (e?.data?.sampling_rate ?? 0));
      const partial = e?.data && e.data.n_samples < expected;
      const stale = partial && Date.now() - e!.fetchedAt > 5000;
      if (!e || (stale && !e.loading) || (e.error && Date.now() - e.fetchedAt > 5000)) {
        e = { ...(e ?? {}), loading: true, error: false, fetchedAt: Date.now() };
        c.set(key, e);
        api
          .window(studyId, { start: k * p.chunk, duration: p.chunk, montage: p.montage, lff: p.lff, hff: p.hff, notch: p.notch, max_points: p.maxPoints, ar: p.ar || undefined })
          .then((d) => {
            c.set(key, { data: d, fetchedAt: Date.now() });
            if (c.size > MAX_ENTRIES) c.delete(c.keys().next().value!);
            setVersion((v) => v + 1);
          })
          .catch(() => {
            c.set(key, { error: true, fetchedAt: Date.now() });
            setVersion((v) => v + 1);
          });
      }
      return e.data;
    },
    [keyBase, studyId, p.chunk, p.montage, p.lff, p.hff, p.notch, p.maxPoints, p.ar],
  );

  const isLoading = useCallback(
    (k: number) => !!cache.current.get(`${keyBase}|${k}`)?.loading,
    [keyBase],
  );

  return { get, isLoading, version };
}
