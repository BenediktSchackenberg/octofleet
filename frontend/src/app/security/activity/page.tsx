"use client";

import { useTabParam } from "@/hooks/useTabParam";
import { useState, useEffect } from "react";
import { apiClient } from "@/lib/api-client";
import { API_BASE } from "@/lib/api-config";
import { getAuthHeader } from "@/lib/auth-context";
import Link from "next/link";
import { formatDateTime, formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { AlertTriangle, Lock } from "lucide-react";
import { SearchSelect } from "@/components/search-select";
import { useNodePick } from "@/hooks/useNodePick";

export default function ActivityPage() {
  const { t } = useI18n();
  const [tab, setTab] = useTabParam<"files" | "users">("files", ["files", "users"]);
  const [fileData, setFileData] = useState<any>(null);
  const [userData, setUserData] = useState<any>(null);
  const [hours, setHours] = useState(24);
  const [nodeFilter, setNodeFilter] = useState("");
  // the events carry the agent node ID; the node is chosen by search (/nodes/pick), not from the whole fleet
  const nodePick = useNodePick(true, "node_id");
  const [loading, setLoading] = useState(false);

  const loadData = async () => {
    setLoading(true);
    const params = new URLSearchParams({ hours: String(hours) });
    if (nodeFilter) params.set("node_id", nodeFilter);
    
    const [fRes, uRes] = await Promise.all([
      apiClient.get(`/security/activity/files?${params}`, { showErrorToast: false }),
      apiClient.get(`/security/activity/users?${params}`, { showErrorToast: false })
    ]);
    setFileData(fRes);
    setUserData(uRes);
    setLoading(false);
  };

  useEffect(() => { loadData(); }, [hours, nodeFilter]);

  // A plain link would not send the session, so download through fetch with the auth header.
  const exportCsv = async () => {
    const params = new URLSearchParams({ hours: String(hours), format: "csv" });
    if (nodeFilter) params.set("node_id", nodeFilter);
    const res = await fetch(`${API_BASE}/security/activity/export?${params}`, { headers: getAuthHeader() });
    if (!res.ok) return;
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = "file-activity.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <Link href="/security" className="hover:text-white">{t("nav.securityCenter")}</Link><span>/</span><span className="text-white">{t("securityActivity.breadcrumb")}</span>
      </div>
      <div className="flex justify-between items-center">
        <h1 className="text-2xl font-bold">{t("securityActivity.title")}</h1>
        <button onClick={exportCsv} className="px-4 py-2 bg-green-600 hover:bg-green-700 rounded text-sm">{t("securityActivity.exportCsv")}</button>
      </div>

      <div className="flex gap-4 items-center">
        <div className="w-72">
          <SearchSelect options={nodePick.options} value={nodeFilter || null} label={t("securityActivity.node")}
            placeholder={t("searchSelect.placeholderNodeOr", { none: t("securityActivity.allNodes") })}
            onQuery={nodePick.search} more={nodePick.more} emptyText={nodePick.loading ? t("common.loading") : undefined}
            onChange={(id) => { setNodeFilter(id ?? ""); nodePick.pick(id); }} />
        </div>
        <select className="bg-zinc-800 border border-zinc-600 rounded px-3 py-2 text-white text-sm" value={hours} onChange={e => setHours(Number(e.target.value))}>
          <option value={1}>{t("securityActivity.lastHour")}</option><option value={6}>{t("securityActivity.hours", { count: 6 })}</option><option value={24}>{t("securityActivity.hours", { count: 24 })}</option><option value={72}>{t("securityActivity.days", { count: 3 })}</option><option value={168}>{t("securityActivity.days", { count: 7 })}</option>
        </select>
        {loading && <span className="text-muted-foreground animate-pulse text-sm">{t("common.loading")}</span>}
      </div>

      <div className="flex gap-1 border-b border-border">
        {(["files", "users"] as const).map(k => (
          <button key={k} onClick={() => setTab(k)} className={`px-4 py-2 text-sm font-medium border-b-2 ${tab === k ? "border-blue-500 text-white" : "border-transparent text-muted-foreground hover:text-zinc-200"}`}>
            {k === "files" ? t("securityActivity.fileActivity") : t("securityActivity.userActivity")}
          </button>
        ))}
      </div>

      {tab === "files" && fileData && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="bg-zinc-800 rounded-lg border border-border p-4">
              <h3 className="text-sm font-semibold text-muted-foreground mb-2">{t("securityActivity.operations")}</h3>
              {(fileData.operationsDistribution || []).map((o: any) => (
                <div key={o.operation} className="flex justify-between text-sm py-1 border-b border-border">
                  <span className="text-muted-foreground">{o.operation}</span>
                  <span className="text-white font-mono">{o.count}</span>
                </div>
              ))}
            </div>
            <div className="bg-zinc-800 rounded-lg border border-border p-4">
              <h3 className="text-sm font-semibold text-muted-foreground mb-2">{t("securityActivity.topUsers")}</h3>
              {(fileData.topUsers || []).map((u: any) => (
                <div key={u.username} className="flex justify-between text-sm py-1 border-b border-border">
                  <span className="text-muted-foreground">{u.username}</span>
                  <span className="text-white font-mono">{u.count}</span>
                </div>
              ))}
              {(!fileData.topUsers || fileData.topUsers.length === 0) && <p className="text-muted-foreground text-sm">{t("securityActivity.noUserData")}</p>}
            </div>
          </div>

          <div className="bg-zinc-800 rounded-lg border border-border p-4">
            <h3 className="text-sm font-semibold text-muted-foreground mb-2">{t("securityActivity.topPaths")}</h3>
            <div className="max-h-64 overflow-y-auto space-y-1">
              {(fileData.topPaths || []).map((p: any, i: number) => (
                <div key={i} className="flex justify-between text-sm py-1 border-b border-border">
                  <span className="text-muted-foreground font-mono text-xs truncate max-w-[70%]">{p.path}</span>
                  <span className="text-white font-mono">{p.count}</span>
                </div>
              ))}
            </div>
          </div>

          <div className="bg-zinc-800 rounded-lg border border-border p-4">
            <h3 className="text-sm font-semibold text-muted-foreground mb-2">{t("securityActivity.recentEvents")}</h3>
            <div className="max-h-80 overflow-y-auto">
              <table className="w-full text-xs">
                <thead className="text-muted-foreground"><tr><th className="text-left pb-1">{t("securityActivity.col.time")}</th><th className="text-left pb-1">{t("securityActivity.col.node")}</th><th className="text-left pb-1">{t("securityActivity.col.type")}</th><th className="text-left pb-1">{t("securityActivity.col.path")}</th><th className="text-left pb-1">{t("securityActivity.col.user")}</th></tr></thead>
                <tbody className="text-muted-foreground">
                  {(fileData.recentEvents || []).map((e: any) => (
                    <tr key={e.id} className="border-t border-border">
                      <td className="py-1">{formatTime(e.ts)}</td>
                      <td>{e.nodeId}</td>
                      <td>{e.eventType}</td>
                      <td className="font-mono truncate max-w-[200px]">{e.payload?.file?.path || e.payload?.path || ""}</td>
                      <td>{e.payload?.user?.name || ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "users" && userData && (
        <div className="space-y-4">
          <div className="bg-zinc-800 rounded-lg border border-border p-4">
            <h3 className="text-sm font-semibold text-muted-foreground mb-2">{t("securityActivity.userSummary")}</h3>
            <table className="w-full text-sm">
              <thead className="text-muted-foreground text-left"><tr><th className="pb-2">{t("securityActivity.col.user")}</th><th className="pb-2">{t("securityActivity.col.events")}</th><th className="pb-2">{t("securityActivity.col.uniqueOps")}</th><th className="pb-2">{t("securityActivity.col.uniqueFiles")}</th><th className="pb-2">{t("securityActivity.col.lastActive")}</th></tr></thead>
              <tbody className="text-muted-foreground">
                {(userData.users || []).map((u: any) => (
                  <tr key={u.username} className="border-t border-border">
                    <td className="py-1.5 font-medium">{u.username}</td>
                    <td className="font-mono">{u.totalEvents}</td>
                    <td className="font-mono">{u.uniqueOps}</td>
                    <td className="font-mono">{u.uniqueFiles}</td>
                    <td className="text-xs">{formatDateTime(u.lastActivity)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {(!userData.users || userData.users.length === 0) && <p className="text-muted-foreground text-sm py-4 text-center">{t("securityActivity.noUserActivity")}</p>}
          </div>

          {userData.afterHoursActivity?.length > 0 && (
            <div className="bg-red-900/20 border border-red-800 rounded-lg p-4">
              <h3 className="text-sm font-semibold text-red-400 mb-2 flex items-center gap-2"><AlertTriangle className="h-4 w-4" aria-hidden="true" />{t("securityActivity.afterHours")}</h3>
              {userData.afterHoursActivity.map((u: any) => (
                <div key={u.username} className="flex justify-between text-sm py-1">
                  <span className="text-muted-foreground">{u.username}</span>
                  <span className="text-red-300 font-mono">{t("securityActivity.eventCount", { count: u.count })}</span>
                </div>
              ))}
            </div>
          )}

          {userData.sensitiveAccess?.length > 0 && (
            <div className="bg-yellow-900/20 border border-yellow-800 rounded-lg p-4">
              <h3 className="text-sm font-semibold text-yellow-400 mb-2 flex items-center gap-2"><Lock className="h-4 w-4" aria-hidden="true" />{t("securityActivity.sensitive")}</h3>
              <table className="w-full text-sm">
                <thead className="text-muted-foreground text-left"><tr><th className="pb-1">{t("securityActivity.col.user")}</th><th className="pb-1">{t("securityActivity.col.path")}</th><th className="pb-1">{t("securityActivity.col.count")}</th></tr></thead>
                <tbody className="text-muted-foreground">
                  {userData.sensitiveAccess.map((s: any, i: number) => (
                    <tr key={i} className="border-t border-border">
                      <td className="py-1">{s.username}</td>
                      <td className="font-mono text-xs">{s.path}</td>
                      <td className="font-mono">{s.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
