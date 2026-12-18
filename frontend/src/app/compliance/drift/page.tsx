"use client";
import { useEffect, useState } from "react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ArrowLeft } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { toast } from "sonner";
import { formatDateTime } from "@/lib/format";

interface DriftEvent {
  id: string; node_id: string; expected: any; actual: any; severity: string;
  status: string; detected_at: string; rule_name?: string; baseline_name?: string; waive_reason?: string;
}

const SEVERITY_KEYS = ["critical", "high", "medium", "low", "info"];
const STATUS_KEYS = ["open", "acknowledged", "resolved", "waived", "remediating"];

export default function DriftEvents() {
  const { t } = useI18n();
  const severityLabel = (s: string) => (SEVERITY_KEYS.includes(s) ? t(`compliance.severity.${s}`) : s);
  const statusLabel = (s: string) => (STATUS_KEYS.includes(s) ? t(`complianceDrift.status.${s}`) : s);
  const [events, setEvents] = useState<DriftEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState({ status: "", severity: "" });
  const [waiveModal, setWaiveModal] = useState<string | null>(null);
  const [waiveReason, setWaiveReason] = useState("");
  const [remediating, setRemediating] = useState<string | null>(null);

  const fetchData = async () => {
    try {
      const params = new URLSearchParams();
      if (filter.status) params.set("status", filter.status);
      if (filter.severity) params.set("severity", filter.severity);
      const res = await apiClient.get<DriftEvent[]>(`/baselines/drift?${params}`, { showErrorToast: false });
      if (res) setEvents(res);
    } finally { setLoading(false); }
  };

  useEffect(() => { fetchData(); }, [filter]);

  const acknowledge = async (id: string) => {
    await apiClient.post(`/baselines/drift/${id}/acknowledge`, {}, { showErrorToast: false });
    await fetchData();
  };

  const remediate = async (id: string) => {
    setRemediating(id);
    try {
      const res = await apiClient.richPost(`/baselines/drift/${id}/remediate`, {}, { showErrorToast: false });
      if (!res.ok) {
        toast.error(t("complianceDrift.remediateFailed"), { description: res.error ?? undefined });
      }
      await fetchData();
    } finally { setRemediating(null); }
  };

  const waive = async () => {
    if (!waiveModal) return;
    await apiClient.post(`/baselines/drift/${waiveModal}/waive`, { reason: waiveReason }, { showErrorToast: false });
    setWaiveModal(null);
    setWaiveReason("");
    await fetchData();
  };

  // severity and state as coloured text (style guide: badges only for attention markers in a header)
  const severityColor: Record<string, string> = {
    critical: "text-red-600 dark:text-red-500", high: "text-orange-600 dark:text-orange-500", medium: "text-amber-600 dark:text-amber-500",
  };
  const statusColor: Record<string, string> = {
    open: "text-red-600 dark:text-red-500", acknowledged: "text-amber-600 dark:text-amber-500", resolved: "text-green-600 dark:text-green-500",
    remediating: "text-blue-600 dark:text-blue-400",
  };

  if (loading) return <p className="p-6 text-sm text-muted-foreground">{t("common.loading")}</p>;

  return (
    <div className="p-6 space-y-6">
      <div className="space-y-2">
        <Link href="/compliance" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("compliance.back")}</Link>
        <PageHeader title={t("complianceDrift.title")} />
      </div>
      <div className="flex items-center justify-between">
        <div className="flex gap-2">
          <select value={filter.status} onChange={(e) => setFilter({ ...filter, status: e.target.value })}
            className="h-9 rounded-md border bg-background px-3 text-sm">
            <option value="">{t("complianceDrift.allStatuses")}</option>
            <option value="open">{t("complianceDrift.status.open")}</option>
            <option value="acknowledged">{t("complianceDrift.status.acknowledged")}</option>
            <option value="resolved">{t("complianceDrift.status.resolved")}</option>
            <option value="waived">{t("complianceDrift.status.waived")}</option>
            <option value="remediating">{t("complianceDrift.status.remediating")}</option>
          </select>
          <select value={filter.severity} onChange={(e) => setFilter({ ...filter, severity: e.target.value })}
            className="h-9 rounded-md border bg-background px-3 text-sm">
            <option value="">{t("complianceDrift.allSeverities")}</option>
            <option value="critical">{t("compliance.severity.critical")}</option>
            <option value="high">{t("compliance.severity.high")}</option>
            <option value="medium">{t("compliance.severity.medium")}</option>
            <option value="low">{t("compliance.severity.low")}</option>
          </select>
        </div>
      </div>

      <div>
          {events.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("complianceDrift.none")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("compliance.columns.baseline")}</TableHead>
                  <TableHead>{t("compliance.columns.rule")}</TableHead>
                  <TableHead>{t("compliance.columns.node")}</TableHead>
                  <TableHead>{t("compliance.columns.severity")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                  <TableHead>{t("complianceDrift.detected")}</TableHead>
                  <TableHead>{t("common.actions")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {events.map((ev) => (
                  <TableRow key={ev.id}>
                    <TableCell>{ev.baseline_name || "-"}</TableCell>
                    <TableCell>{ev.rule_name || "-"}</TableCell>
                    <TableCell>{ev.node_id?.toString().slice(0, 8)}...</TableCell>
                    <TableCell>
                      <span className={severityColor[ev.severity] ?? ""}>{severityLabel(ev.severity)}</span>
                    </TableCell>
                    <TableCell>
                      <span className={statusColor[ev.status] ?? "text-muted-foreground"}>{statusLabel(ev.status)}</span>
                    </TableCell>
                    <TableCell>{formatDateTime(ev.detected_at)}</TableCell>
                    <TableCell>
                      {(ev.status === "open" || ev.status === "acknowledged") && (
                        <div className="flex gap-1">
                          <button onClick={() => remediate(ev.id)} disabled={remediating === ev.id}
                            className="rounded-md border bg-background px-2 py-1 text-xs hover:bg-muted disabled:opacity-50">
                            {remediating === ev.id ? "..." : t("complianceDrift.remediate")}
                          </button>
                          {ev.status === "open" && (
                            <button onClick={() => acknowledge(ev.id)}
                              className="rounded-md border bg-background px-2 py-1 text-xs hover:bg-muted disabled:opacity-50">{t("complianceDrift.acknowledge")}</button>
                          )}
                          <button onClick={() => setWaiveModal(ev.id)}
                            className="rounded-md border bg-background px-2 py-1 text-xs hover:bg-muted disabled:opacity-50">{t("complianceDrift.waive")}</button>
                        </div>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
      </div>

      {waiveModal && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
          <div className="w-96 space-y-4 rounded-lg border bg-popover p-6 text-popover-foreground">
            <h2 className="text-lg font-bold dark:text-white">{t("complianceDrift.waiveTitle")}</h2>
            <textarea value={waiveReason} onChange={(e) => setWaiveReason(e.target.value)} rows={3} placeholder={t("complianceDrift.waiveReason")}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm" />
            <div className="flex gap-2 justify-end">
              <button onClick={() => setWaiveModal(null)} className="rounded-md border px-4 py-2 text-sm hover:bg-muted">{t("common.cancel")}</button>
              <button onClick={waive} className="rounded-md bg-primary px-4 py-2 text-sm text-primary-foreground hover:bg-primary/90">{t("complianceDrift.waive")}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
