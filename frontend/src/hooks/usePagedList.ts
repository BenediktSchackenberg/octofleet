"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { PAGE_SIZE } from "@/components/list-pager";

const PAUSE_MS = 250;

/** One page of a list that is searched, filtered and sorted on the server (`limit`, `offset`, `total` in the answer).
 *  `params` without a value are left out; a change goes back to the first page, typing waits a moment, and only the
 *  answer to the newest request counts. `refreshMs`: asks again for the page that is shown. */
export function usePagedList<A extends { total: number }>(path: string | null, params: Record<string, string | null | undefined>, refreshMs?: number | null) {
  const query = new URLSearchParams(Object.entries(params).flatMap(([key, value]) => (value?.trim() ? [[key, value.trim()]] : []))).toString();
  const [at, setAt] = useState({ query, page: 0 });
  const page = at.query === query ? at.page : 0;
  const setPage = useCallback((next: number) => setAt({ query, page: next }), [query]);
  const [answer, setAnswer] = useState<A | null>(null);
  const [failed, setFailed] = useState(false);
  const seq = useRef(0);

  const reload = useCallback(async () => {
    if (!path) return;
    const mine = ++seq.current;
    const res = await apiClient.get<A>(`${path}?${query}${query ? "&" : ""}limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`, { showErrorToast: false });
    if (mine !== seq.current) return;
    setFailed(!res);
    if (!res) return;
    // the last page became empty (deleted rows): the one before
    if (page > 0 && page * PAGE_SIZE >= res.total) { setAt({ query, page: Math.max(0, Math.ceil(res.total / PAGE_SIZE) - 1) }); return; }
    setAnswer(res);
  }, [path, query, page]);

  const first = useRef(true);
  useEffect(() => {
    const timer = setTimeout(() => { void reload(); }, first.current ? 0 : PAUSE_MS);
    first.current = false;
    return () => { clearTimeout(timer); };
  }, [reload]);
  useEffect(() => () => { seq.current++; }, []);
  useEffect(() => {
    if (!refreshMs) return;
    const timer = setInterval(() => { void reload(); }, refreshMs);
    return () => clearInterval(timer);
  }, [refreshMs, reload]);

  return { answer, total: answer?.total ?? 0, page, setPage, reload, loading: !answer && !failed, failed };
}
