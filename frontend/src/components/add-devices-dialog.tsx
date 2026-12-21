"use client";
import { apiClient } from "@/lib/api-client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { SearchInput } from "@/components/ui/search-input";
import { ListPager } from "@/components/list-pager";
import { useRouter } from "next/navigation";
import { useI18n } from "@/lib/i18n-context";
import { toast } from "sonner";
import { statusFromLastSeen } from "@/lib/node-status";
import { Check, Laptop, Server } from "lucide-react";

interface PickNode {
  id: string;
  node_id: string;
  hostname: string | null;
  os_name: string | null;
  last_seen: string | null;
}
interface PickAnswer { nodes: PickNode[]; matched: number; total: number }

interface AddDevicesDialogProps {
  groupId: string;
  onMembersAdded?: () => void;
}

/** Rows per page; the server's picker answers at most 50 */
const PAGE = 50;
const SEARCH_PAUSE_MS = 250;
const DOT = { online: "bg-green-600", away: "bg-yellow-600", offline: "bg-zinc-500" } as const;

/** Add devices to a static group. The server searches and pages (GET /nodes/pick with `exclude_group`: the
 *  group's own members are left out there), so the dialog never loads the whole fleet; the selection is kept
 *  while the search or the page changes. Who added them is the signed-in user (the server records it). */
export function AddDevicesDialog({ groupId, onMembersAdded }: AddDevicesDialogProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [result, setResult] = useState<PickAnswer | null>(null);
  // a search is under way: the last answer stays on screen until the new one is there (no blank list, no jump)
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<Map<string, string>>(new Map());
  const seq = useRef(0);
  const router = useRouter();

  useEffect(() => {
    if (!open) return;
    const mine = ++seq.current;
    setBusy(true);
    const timer = setTimeout(() => {
      const params = new URLSearchParams({ q: query.trim(), limit: String(PAGE), offset: String(page * PAGE), exclude_group: groupId });
      apiClient.get<PickAnswer>(`/nodes/pick?${params}`, { showErrorToast: false })
        .then((res) => { if (mine === seq.current) setResult(res ?? { nodes: [], matched: 0, total: 0 }); })
        .catch(() => { if (mine === seq.current) setResult({ nodes: [], matched: 0, total: 0 }); })
        .finally(() => { if (mine === seq.current) setBusy(false); });
    }, query ? SEARCH_PAUSE_MS : 0);
    return () => clearTimeout(timer);
  }, [open, query, page, groupId]);

  const reset = () => { seq.current++; setQuery(""); setPage(0); setResult(null); setBusy(false); setSelected(new Map()); };
  const onOpenChange = (next: boolean) => { setOpen(next); if (!next) reset(); };
  const search = (value: string) => { setQuery(value); setPage(0); };

  const toggle = (node: PickNode) => {
    setSelected((prev) => {
      const next = new Map(prev);
      if (next.has(node.id)) next.delete(node.id); else next.set(node.id, node.hostname || node.node_id);
      return next;
    });
  };

  const handleSubmit = async () => {
    if (selected.size === 0) return;
    setLoading(true);
    try {
      const res = await apiClient.richPost(`/groups/${groupId}/members`, { nodeIds: [...selected.keys()] }, { showErrorToast: false });
      if (res.ok) {
        onOpenChange(false);
        onMembersAdded?.();
        router.refresh();
      } else {
        toast.error(t("addDevices.failed", { error: res.error || t("addDevices.unknownError") }));
      }
    } finally {
      setLoading(false);
    }
  };

  const nodes = result?.nodes ?? [];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">+ {t("addDevices.button")}</Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>{t("addDevices.title")}</DialogTitle>
          <DialogDescription>{t("addDevices.description")}</DialogDescription>
        </DialogHeader>
        <SearchInput value={query} onChange={search} label={t("addDevices.search")} testId="add-devices-search" autoFocus />
        <div className="max-h-[400px] overflow-y-auto" data-testid="add-devices-list" aria-busy={busy}>
          {result === null ? (
            <p className="py-8 text-center text-muted-foreground">{t("addDevices.loading")}</p>
          ) : nodes.length === 0 ? (
            <p className="py-8 text-center text-muted-foreground">{query.trim() ? t("addDevices.noMatches") : t("addDevices.none")}</p>
          ) : (
            <div className="space-y-2">
              {nodes.map((node) => {
                const chosen = selected.has(node.id);
                const server = (node.os_name ?? "").includes("Server");
                return (
                  <button
                    type="button"
                    key={node.id}
                    onClick={() => toggle(node)}
                    aria-pressed={chosen}
                    className={`w-full rounded-lg border p-3 text-left transition-colors ${
                      chosen ? "border-primary bg-primary/10" : "border-border hover:border-primary/50"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-3">
                        <div className={`h-2 w-2 rounded-full ${DOT[statusFromLastSeen(node.last_seen, Date.now())]}`} />
                        <div>
                          <p className="font-medium">{node.hostname || node.node_id}</p>
                          <p className="text-xs text-muted-foreground">{node.node_id}</p>
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        {node.os_name && (
                          <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                            {server ? <Server className="size-3.5" aria-hidden="true" /> : <Laptop className="size-3.5" aria-hidden="true" />}
                            {server ? t("addDevices.server") : t("addDevices.client")}
                          </span>
                        )}
                        {chosen && <Check className="size-4 text-primary" aria-label={t("addDevices.selected")} />}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
        {result && <ListPager page={page} total={result.matched} onPage={setPage} size={PAGE} />}
        <DialogFooter className="items-center gap-2 sm:justify-between">
          <span className="text-sm text-muted-foreground" aria-live="polite" data-testid="add-devices-chosen">
            {selected.size > 0 && (
              <>
                {t("addDevices.chosen", { count: selected.size })}{" "}
                <Button type="button" variant="link" size="sm" className="h-auto p-0" onClick={() => setSelected(new Map())}>
                  {t("addDevices.clear")}
                </Button>
              </>
            )}
          </span>
          <div className="flex gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t("common.cancel")}
            </Button>
            <Button onClick={handleSubmit} disabled={loading || selected.size === 0}>
              {loading ? t("addDevices.adding") : t(selected.size === 1 ? "addDevices.submitOne" : "addDevices.submit", { count: selected.size })}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
