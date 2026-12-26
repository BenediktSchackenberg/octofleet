"use client";

import { useState } from "react";

/** Every parameter of the tabs' lists; the page removes them when another tab opens */
const FILTERS = ["q", "status", "category", "tag", "page", "dashboard"] as const;
type Filter = (typeof FILTERS)[number];
type Values = Partial<Record<Filter, string>>;

function write(values: Values) {
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(values)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
}

export const clearUrlFilters = () => write(Object.fromEntries(FILTERS.map((f) => [f, ""])));

/** The filters of a list, kept in the URL. A tab is only drawn in the browser, so the URL can be read at once. */
export function useUrlFilters() {
  const [values, setValues] = useState<Values>(() => {
    const q = new URLSearchParams(window.location.search);
    return Object.fromEntries(FILTERS.flatMap((f) => (q.get(f) ? [[f, q.get(f)]] : [])));
  });
  /** Another filter starts again on the first page */
  const set = (change: Values) => {
    const next = { page: "", ...change };
    write(next);
    setValues((v) => ({ ...v, ...next }));
  };
  const page = Math.max(0, Math.trunc(Number(values.page) || 1) - 1);
  return { values, set, page, setPage: (p: number) => set({ page: p > 0 ? String(p + 1) : "" }) };
}
