"use client";

import { useEffect, useRef } from "react";

/**
 * Loads again while work on the server runs (a scan, a sync) - and only then: no request at all while nothing runs.
 * The first load comes after `firstMs`, each next one waits 1.5 times longer, up to `maxMs`, so a long scan costs a
 * request every 30 s, not every 2 s. Nothing while the tab is hidden; when it is shown again, one load at once.
 */
export function usePollWhile(active: boolean, poll: () => Promise<unknown> | unknown, firstMs = 2000, maxMs = 30_000) {
  const pollRef = useRef(poll);
  useEffect(() => { pollRef.current = poll; });
  useEffect(() => {
    if (!active) return;
    let delay = firstMs;
    let timer: ReturnType<typeof setTimeout> | undefined;
    // one chain of timers at a time: a chain whose generation is old (stopped, hidden, shown again) ends
    let generation = 0;
    const schedule = (mine: number) => {
      if (mine !== generation || document.visibilityState !== "visible") return;
      timer = setTimeout(async () => {
        try { await pollRef.current(); } catch { /* the page shows a failed load itself */ }
        delay = Math.min(Math.round(delay * 1.5), maxMs);
        schedule(mine);
      }, delay);
    };
    const onVisible = () => {
      clearTimeout(timer);
      const mine = ++generation;
      if (document.visibilityState !== "visible") return;
      delay = firstMs;
      void Promise.resolve().then(() => pollRef.current()).catch(() => undefined).finally(() => schedule(mine));
    };
    schedule(generation);
    document.addEventListener("visibilitychange", onVisible);
    return () => { generation = -1; clearTimeout(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [active, firstMs, maxMs]);
}

/**
 * Calls `onEnd(item)` for each item that was running when seen before and is not running now - the end of a scan
 * started here, in another tab or by another user, while this page is open. Items seen for the first time do not
 * count (no toast for scans that ended before the page opened).
 */
export function useRunEnds<T>(items: T[] | null | undefined, key: (item: T) => string, running: (item: T) => boolean,
  onEnd: (item: T) => void) {
  const seen = useRef<Set<string> | null>(null);
  const onEndRef = useRef(onEnd);
  useEffect(() => { onEndRef.current = onEnd; });
  useEffect(() => {
    if (!items) return;
    const now = new Set(items.filter(running).map(key));
    if (seen.current) {
      for (const item of items) if (seen.current.has(key(item)) && !now.has(key(item))) onEndRef.current(item);
    }
    seen.current = now;
    // key and running are pure picks of the item; the list is what changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items]);
}
