"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiClient } from "@/lib/api-client";
import type { SearchOption } from "@/components/search-select";

export interface PickedNode { id: string; node_id: string; hostname: string | null; os_name: string | null }
interface PickAnswer { nodes: PickedNode[]; total: number; matched: number }

// the server answers 20 matches at a time (/nodes/pick), never the whole fleet
const PICK_LIMIT = 20;
const PICK_PAUSE_MS = 250;

/** Nodes for a SearchSelect with `onQuery`: the first 20 by name once `enabled`, then the matches of what is
 *  typed (hostname or node ID, filtered on the server), never /nodes with the whole fleet and its summaries.
 *  `key` is what an option's id holds: the node's UUID (default) or its agent node ID. `chosen` keeps the
 *  picked node listed while the search changes. `hits` is null while an answer is on its way; `total` is the
 *  number of all nodes. */
export function useNodePick(enabled: boolean, key: "id" | "node_id" = "id") {
  const [hits, setHits] = useState<{ options: SearchOption[]; more: number } | null>(null);
  const [total, setTotal] = useState<number | null>(null);
  const [chosen, setChosen] = useState<SearchOption | null>(null);
  const seq = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const load = useCallback((query: string) => {
    if (timer.current) clearTimeout(timer.current);
    const mine = ++seq.current;
    timer.current = setTimeout(() => {
      apiClient.get<PickAnswer>(`/nodes/pick?limit=${PICK_LIMIT}&q=${encodeURIComponent(query.trim())}`, { showErrorToast: false })
        .then((res) => {
          if (mine !== seq.current) return; // a newer search wins
          const option = (n: PickedNode): SearchOption => ({ id: n[key], label: n.hostname || n.node_id, hint: n.os_name ?? undefined });
          setHits(res ? { options: res.nodes.map(option), more: Math.max(0, res.matched - res.nodes.length) } : { options: [], more: 0 });
          if (res) setTotal(res.total);
        })
        .catch(() => { if (mine === seq.current) setHits({ options: [], more: 0 }); });
    }, query ? PICK_PAUSE_MS : 0);
  }, [key]);

  const search = useCallback((query: string) => { setHits(null); load(query); }, [load]);
  // drops a search on its way (closed dialog, unmounted page)
  const cancel = useCallback(() => { seq.current++; if (timer.current) clearTimeout(timer.current); }, []);

  useEffect(() => {
    if (enabled) load("");
    return cancel;
  }, [enabled, load, cancel]);

  const options = useMemo(() => {
    const found = hits?.options ?? [];
    return chosen && !found.some((o) => o.id === chosen.id) ? [chosen, ...found] : found;
  }, [hits, chosen]);
  /** for SearchSelect's onChange: remembers the picked option; an empty choice lists the first nodes again */
  const pick = useCallback((id: string | null) => {
    setChosen(id ? options.find((o) => o.id === id) ?? null : null);
    if (!id) search("");
  }, [options, search]);

  return { options, more: hits?.more, loading: hits === null, total, search, pick, reset: () => setChosen(null) };
}
