"use client";
import { apiClient } from "@/lib/api-client";
import { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { AlertTriangle, CheckCircle, XCircle, Eye, Bug, X } from "lucide-react";
import { StandardPage } from "@/components/ui/StandardPage";
import { formatDateTime } from "@/lib/format";

interface Finding {
  id: string; type: string; title: string; description: string; severity: string; score: number; status: string;
  first_seen: string; last_seen: string; node_id: string; user_id: string;
  node_uuid?: string | null; node_hostname?: string | null;
}
interface FindingsAnswer {
  findings: Finding[]; total: number;
  node?: { id: string; nodeId: string; hostname: string } | null;
}

const SEVERITIES = ["critical", "high", "medium", "low", "info"] as const;
const STATUSES = ["open", "acknowledged", "resolved", "false_positive"] as const;

/** Filters kept in the URL (?node=&severity=&status=); the node page links with ?node=<node UUID> */
interface Filters { node: string; severity: string; status: string }
const NO_FILTERS: Filters = { node: "", severity: "", status: "" };

function filtersFromUrl(): Filters {
  const p = new URLSearchParams(window.location.search);
  const severity = p.get("severity") || "";
  const status = p.get("status") || "";
  return {
    node: p.get("node") || "",
    severity: (SEVERITIES as readonly string[]).includes(severity) ? severity : "",
    status: (STATUSES as readonly string[]).includes(status) ? status : "",
  };
}

/** replaceState: no history entry per change */
function filtersToUrl(f: Filters) {
  const url = new URL(window.location.href);
  for (const key of ["node", "severity", "status"]) url.searchParams.delete(key);
  if (f.node) url.searchParams.set("node", f.node);
  if (f.severity) url.searchParams.set("severity", f.severity);
  if (f.status) url.searchParams.set("status", f.status);
  window.history.replaceState(null, "", url.toString());
}

export default function FindingsPage() {
  const { t } = useI18n();
  const [findings, setFindings] = useState<Finding[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<Filters | null>(null);
  const [node, setNode] = useState<{ id: string; hostname: string } | null>(null);
  const [nodeMissing, setNodeMissing] = useState(false);
  const { token } = useAuth();

  useEffect(() => { setFilter(filtersFromUrl()); }, []);

  const update = (next: Filters) => { filtersToUrl(next); setFilter(next); };

  const fetchFindings = useCallback(async (f: Filters) => {
    const params = new URLSearchParams();
    if (f.node) params.set("node", f.node);
    if (f.severity) params.set("severity", f.severity);
    if (f.status) params.set("status", f.status);
    const res = await apiClient.richGet<FindingsAnswer>(`/findings?${params}`, { showErrorToast: false });
    // ?node= of a node that does not exist (any more): say so instead of an empty or whole-fleet list
    setNodeMissing(!!f.node && res.status === 404);
    setFindings(res.data?.findings || []);
    setTotal(res.data?.total || 0);
    setNode(res.data?.node ?? null);
    setLoading(false);
  }, []);

  useEffect(() => { if (token && filter) fetchFindings(filter); }, [token, filter, fetchFindings]);

  async function updateStatus(id: string, status: string) {
    await apiClient.put(`/findings/${id}`, { status }, { showErrorToast: false });
    if (filter) fetchFindings(filter);
  }

  const sevColors: Record<string, string> = { critical: "text-red-400 bg-red-500/20", high: "text-orange-400 bg-orange-500/20", medium: "text-yellow-400 bg-yellow-500/20", low: "text-blue-400 bg-blue-500/20", info: "text-zinc-400 bg-zinc-500/20" };
  const f = filter ?? NO_FILTERS;

  return (
    <StandardPage
      title={t("findingsPage.title")}
      description={t("findingsPage.description", { count: total })}
      icon={<Bug className="h-6 w-6" />}
      loading={loading}
      filters={
        <div className="flex flex-wrap items-center gap-3">
          {f.node && (
            <span data-testid="findings-node-chip"
              className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-sm">
              {t("findingsPage.node")}
              {nodeMissing ? (
                <span className="text-red-400">{t("findingsPage.nodeNotFound")}</span>
              ) : (
                <Link href={`/nodes/${encodeURIComponent(node?.id ?? f.node)}`} className="font-medium hover:underline">
                  {node?.hostname || f.node}
                </Link>
              )}
              <button type="button" onClick={() => update({ ...f, node: "" })}
                aria-label={t("findingsPage.removeNodeFilter")} title={t("findingsPage.removeNodeFilter")}
                className="ml-0.5 rounded-full p-0.5 text-muted-foreground hover:text-foreground">
                <X className="h-3.5 w-3.5" />
              </button>
            </span>
          )}
          <select value={f.severity} onChange={e => update({ ...f, severity: e.target.value })} className="px-3 py-2 bg-zinc-800 border border-zinc-700 rounded-lg text-sm">
            <option value="">{t("findingsPage.allSeverities")}</option>
            {SEVERITIES.map(s => <option key={s} value={s}>{s}</option>)}
          </select>
          <select value={f.status} onChange={e => update({ ...f, status: e.target.value })} className="px-3 py-2 bg-zinc-800 border border-zinc-700 rounded-lg text-sm">
            <option value="">{t("findingsPage.allStatuses")}</option>
            {STATUSES.map(s => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
      }
    >
        {findings.length === 0 ? <div className="text-center py-20"><AlertTriangle className="h-16 w-16 text-zinc-700 mx-auto mb-4" /><h3 className="text-lg font-semibold mb-2">{t("findingsPage.none")}</h3><p className="text-zinc-400 text-sm">{f.node ? t("findingsPage.noneForNode") : t("findingsPage.noneHint")}</p></div> :
        <div className="space-y-3" data-testid="findings-list">
          {findings.map(x => (
            <div key={x.id} className="bg-zinc-900 border border-zinc-800 rounded-xl p-4 flex items-center gap-4">
              <div className={`px-2 py-1 rounded text-xs font-bold ${sevColors[x.severity] || sevColors.info}`}>{x.severity.toUpperCase()}</div>
              <div className="flex-1 min-w-0">
                <div className="font-semibold truncate">{x.title}</div>
                <div className="text-zinc-400 text-xs">
                  {x.type} ·{" "}
                  {x.node_uuid ? (
                    <Link href={`/nodes/${x.node_uuid}`} className="hover:underline">{x.node_hostname || x.node_id}</Link>
                  ) : (x.node_id || t("findingsPage.fleetWide"))}
                  {" "}· {t("findingsPage.score")}: {x.score ?? "-"}
                </div>
              </div>
              <div className="text-xs text-zinc-500">{formatDateTime(x.last_seen)}</div>
              <div className="flex gap-1">
                {x.status === "open" && <button onClick={() => updateStatus(x.id, "acknowledged")} title={t("findingsPage.acknowledge")} className="p-1.5 text-zinc-500 hover:text-yellow-400"><Eye className="h-4 w-4" /></button>}
                {x.status !== "resolved" && <button onClick={() => updateStatus(x.id, "resolved")} title={t("findingsPage.resolve")} className="p-1.5 text-zinc-500 hover:text-green-400"><CheckCircle className="h-4 w-4" /></button>}
                {x.status !== "false_positive" && <button onClick={() => updateStatus(x.id, "false_positive")} title={t("findingsPage.falsePositive")} className="p-1.5 text-zinc-500 hover:text-red-400"><XCircle className="h-4 w-4" /></button>}
              </div>
              <span className={`px-2 py-1 rounded text-xs ${x.status === "open" ? "bg-red-500/20 text-red-300" : x.status === "resolved" ? "bg-green-500/20 text-green-300" : "bg-zinc-700 text-zinc-300"}`}>{x.status}</span>
            </div>
          ))}
        </div>}
    </StandardPage>
  );
}
