"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { Download, ScrollText } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { API_BASE } from "@/lib/api-config";
import { getAuthHeader, useAuth } from "@/lib/auth-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { Section, StateText } from "@/components/ui/facts";
import { BusyButton } from "@/components/ui/busy-button";

type Translate = (key: string, params?: Record<string, string | number>) => string;

type Passed = { node: string; why: "no_agent" | "agent_too_old" | "not_seen" | "not_up"; minutes?: number | null; state?: string };
type LogPart = { name: string; error?: string | null; truncated?: boolean; skipped?: string | null; timedOut?: boolean };
export type ClusterRunLogs = {
  state: "none" | "collecting" | "ready" | "failed" | "skipped";
  wanted?: boolean;
  reasonCode?: string | null;
  reason?: string | null;
  detail?: { passed?: Passed[] } | null;
  affected?: string | null;
  collector?: string | null;
  collectorId?: string | null;
  jobStatus?: string | null;
  queuedAt?: string | null;
  finishedAt?: string | null;
  fileName?: string | null;
  sizeBytes?: number | null;
  truncated?: boolean | null;
  parts?: LogPart[];
  manifestNote?: string | null;
};

const POLL_MS = 10000;
// reasons the server names by code (the agent's own error text is shown as it is)
const CODED = ["no_file", "checksum", "unreadable", "too_big", "no_answer", "cancelled", "job_gone"];

function passedText(t: Translate, p: Passed): string {
  const why = p.why === "not_seen"
    ? (p.minutes == null ? t("clusterRunLogs.why.never_seen") : t("clusterRunLogs.why.not_seen", { minutes: p.minutes }))
    : p.why === "not_up" ? t("clusterRunLogs.why.not_up", { state: p.state ?? "-" })
    : t(`clusterRunLogs.why.${p.why}`);
  return `${p.node}: ${why}`;
}

/** C8-18: the run page's "Cluster logs" - collected when a confirmed or automatic run failed or stopped (state, size, time,
 *  why not; the download for users with clusters:run, audited by the server). */
export function ClusterRunLogsSection({ t, runId, runActive }: { t: Translate; runId: string; runActive: boolean }) {
  const { hasPermission } = useAuth();
  const [logs, setLogs] = useState<ClusterRunLogs | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    apiClient.request<ClusterRunLogs>(`/cluster-runs/${encodeURIComponent(runId)}/logs`, { showErrorToast: false }).then((res) => {
      if (!cancelled && res.ok && res.data) setLogs(res.data);
    });
    return () => { cancelled = true; };
  }, [runId, tick, runActive]);

  // while collecting (and right after the run ended) the state changes on its own
  const waiting = logs?.state === "collecting" || (logs?.state === "none" && logs.wanted === true);
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => { if (document.visibilityState === "visible") setTick((n) => n + 1); }, POLL_MS);
    return () => clearInterval(timer);
  }, [waiting]);

  if (!logs || runActive) return null;

  const download = async () => {
    const res = await fetch(`${API_BASE}/cluster-runs/${encodeURIComponent(runId)}/logs/download`, { headers: getAuthHeader() });
    if (!res.ok) { toast.error(t("clusterRunLogs.downloadFailed")); return; }
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = logs.fileName ?? `cluster-logs-${runId}.zip`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const canDownload = hasPermission("clusters:run");
  const size = logs.sizeBytes != null ? t("clusterRunLogs.mb", { value: formatNumber(logs.sizeBytes / (1024 * 1024), { maximumFractionDigits: 1, minimumFractionDigits: 1 }) }) : "-";
  const passed = logs.detail?.passed ?? [];
  const failedParts = (logs.parts ?? []).filter((p) => p.error || p.skipped);
  const collector = logs.collector
    ? (logs.collectorId ? <Link href={`/nodes/${logs.collectorId}`} className="hover:underline">{logs.collector}</Link> : logs.collector)
    : "-";

  return (
    <Section title={t("clusterRunLogs.title")} icon={ScrollText} testId="cluster-run-logs"
      action={logs.state === "ready" && canDownload ? (
        <BusyButton size="sm" variant="outline" onAction={download} data-testid="cluster-run-logs-download">
          <Download aria-hidden="true" />{t("clusterRunLogs.download")}
        </BusyButton>) : undefined}>
      <div className="space-y-1 text-sm" data-testid="cluster-run-logs-state" data-state={logs.state}>
        {logs.state === "none" && (
          <p className="text-muted-foreground">{t(logs.wanted ? "clusterRunLogs.noneWanted" : "clusterRunLogs.none")}</p>
        )}
        {logs.state === "collecting" && (
          <p>{t("clusterRunLogs.collecting", { time: formatDateTime(logs.queuedAt) })} {t("clusterRunLogs.on")} {collector}
            {logs.affected && logs.collector !== logs.affected ? ` ${t("clusterRunLogs.forNode", { node: logs.affected })}` : ""}</p>
        )}
        {logs.state === "ready" && (
          <p><StateText tone="good">{t("clusterRunLogs.ready", { size, time: formatDateTime(logs.finishedAt) })}</StateText>{" "}
            {t("clusterRunLogs.on")} {collector}
            {logs.affected && logs.collector !== logs.affected ? ` ${t("clusterRunLogs.forNode", { node: logs.affected })}` : ""}</p>
        )}
        {logs.state === "failed" && (
          <p><StateText tone="bad">{t("clusterRunLogs.failed")}</StateText>{": "}
            {logs.reasonCode && CODED.includes(logs.reasonCode) ? t(`clusterRunLogs.reason.${logs.reasonCode}`) : (logs.reason ?? "-")}</p>
        )}
        {logs.state === "skipped" && <p><StateText tone="warn">{t("clusterRunLogs.skipped")}</StateText></p>}
        {passed.length > 0 && (
          <ul className="list-inside list-disc text-muted-foreground" data-testid="cluster-run-logs-passed">
            {passed.map((p) => <li key={p.node}>{passedText(t, p)}</li>)}
          </ul>
        )}
        {logs.truncated && logs.manifestNote && (
          // the agent's own note (English): what was cut for the size cap or left out for the time limit
          <p className="text-amber-700 dark:text-amber-400" data-testid="cluster-run-logs-truncated">{t("clusterRunLogs.truncated", { note: logs.manifestNote })}</p>
        )}
        {logs.state === "ready" && failedParts.length > 0 && (
          <p className="text-muted-foreground">{t("clusterRunLogs.partsFailed", { parts: failedParts.map((p) => p.name).join(", ") })}</p>
        )}
        {logs.state === "ready" && !canDownload && <p className="text-muted-foreground">{t("clusterRunLogs.needsPermission")}</p>}
      </div>
    </Section>
  );
}
