"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ApiResponse } from "@/lib/api-client";

/**
 * The answer of a load, again whenever `load` changes (keep it in a useCallback). While it loads again the old data
 * stays; the newest request wins; `error` is the server's reason. `reload` tells whether it worked (RefreshButton).
 */
export function useAnswer<T>(load: () => Promise<ApiResponse<T> | null>) {
  const [state, setState] = useState<{ data: T | null; error: string | null; loading: boolean }>({ data: null, error: null, loading: true });
  const newest = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++newest.current;
    setState((s) => ({ ...s, loading: true }));
    const answer = await load();
    if (mine !== newest.current || !answer) return false;
    setState((s) => (answer.ok ? { data: answer.data, error: null, loading: false } : { ...s, error: answer.error, loading: false }));
    return answer.ok;
  }, [load]);
  useEffect(() => {
    const timer = setTimeout(() => void reload(), 0);
    return () => { clearTimeout(timer); newest.current++; };
  }, [reload]);
  return { ...state, reload };
}
