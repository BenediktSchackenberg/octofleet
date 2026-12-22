"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AlertTriangle, Bell, Briefcase, Check, RefreshCw, UserCheck, X } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { FactGroup, StateText } from "@/components/ui/facts";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDateTime } from "@/lib/format";
import { useTabParam } from "@/hooks/useTabParam";
import { JOB_FAILURES_PATH, withinTaskWindow } from "@/lib/tasks";
import { approveHref } from "@/components/discovery/host-key-approval";
import { BusyButton } from "@/components/ui/busy-button";

/** The Tasks page (docs/UI-STYLE.md): what someone has to act on - agents waiting for approval, failed
 *  jobs, failed remediations, alerts that could not be sent - as one list with state tabs. The fleet's
 *  states (critical CVEs, critical findings, offline nodes) are not tasks: nobody completes them, they
 *  clear when the nodes are fixed. They are one line each above the list, linking to their pages. */

type TaskType = "approval" | "job_failed" | "remediation_failed" | "alert_failed";

/** One action item. `state`, `description` are shown as they are (already translated). */
interface TaskItem {
  id: string;
  type: TaskType;
  /** The item's kind in words, linking to the item: the job type ("Search for updates"), "Agent approval" */
  label: string;
  link: string;
  object: string;
  /** The object's own page (e.g. the node) */
  objectLink?: string;
  state: string;
  tone: "bad" | "warn" | "good";
  /** Resolved since (a later run succeeded): shown dimmed */
  resolved?: boolean;
  description: string;
  /** When it happened (ISO); null if the source has no time */
  at: string | null;
  /** An agent waiting for approval: approve or reject it right in the row */
  pending?: { id: string; hostname: string; ipAddress?: string };
}

const TYPE_ICONS: Record<TaskType, LucideIcon> = {
  approval: UserCheck, job_failed: Briefcase, remediation_failed: AlertTriangle, alert_failed: Bell,
};

const FILTERS = ["all", "approvals", "jobs", "remediations", "alerts"] as const;
type Filter = (typeof FILTERS)[number];
const FILTER_TYPES: Record<Exclude<Filter, "all">, TaskType> = {
  approvals: "approval", jobs: "job_failed", remediations: "remediation_failed", alerts: "alert_failed",
};
/** Former tabs (links from the dashboard, bookmarks): their content is the fleet state above the list */
const RETIRED_FILTERS: Record<string, Filter> = { critical: "all", security: "all", devices: "all" };

type T = (key: string, params?: Record<string, string | number>) => string;

/** "3 min ago", "5 h ago", "2 d ago" */
function ago(t: T, iso: string | null): string {
  if (!iso) return "";
  const minutes = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60000));
  if (minutes < 60) return t("tasksPage.ago.minutes", { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return t("tasksPage.ago.hours", { count: hours });
  return t("tasksPage.ago.days", { count: Math.floor(hours / 24) });
}

function firstLine(text?: string | null): string {
  return (text || "").trim().split("\n")[0].slice(0, 160);
}

/** The lines that say why a job failed: its output without the agent's progress lines */
function lastLines(text?: string | null): string {
  const lines = (text || "").split("\n").map((l) => l.trim()).filter(Boolean);
  const failing = lines.filter((l) => /fail|error|denied|refused|not |cannot|unable|users/i.test(l));
  return (failing.length ? failing : lines).slice(0, 2).join(" – ");
}

// ─── Data ────────────────────────────────────────────────────────────

/** The fleet's states: not tasks, shown as one line each */
interface FleetState {
  cveNodes: number;
  criticalCves: number;
  scannedAt: string | null;
  findings: number;
  offline: number;
}

interface JobFailure {
  node_id: string; hostname?: string | null; command_type: string; job_id: string; job_name?: string | null;
  failures: number; first_failed_at: string; last_failed_at: string; last_success_at?: string | null;
  resolved: boolean; reason?: string | null;
}

/** Job types whose jobs differ by what they run (the server groups their failures by job name too) */
const VARIANT_TYPES = new Set(["run", "script", "install_package", "uninstall_package", "update_package"]);

/** The job type's name ("Search for updates"); the job's name for types without one */
function jobTypeLabel(t: T, f: JobFailure): string {
  const key = `tasksPage.jobTypes.${f.command_type}`;
  const label = t(key);
  return label === key ? f.job_name || f.command_type : label;
}

async function fetchTasks(t: T, showResolved: boolean, canPush = false): Promise<{ tasks: TaskItem[]; state: FleetState; resolvedJobs: number }> {
  const tasks: TaskItem[] = [];
  const quiet = { showErrorToast: false };

  const [pending, jobs, vulnSummary, vulnNodes, remediation, findings, nodeCounts, alerts, waitingKeys] = await Promise.allSettled([
    apiClient.get<{ pending: { id: string; hostname?: string; ipAddress?: string; agentVersion?: string; createdAt?: string }[] }>("/pending-nodes", quiet),
    apiClient.get<{ failures: JobFailure[]; total: number; resolved: number }>(
      `${JOB_FAILURES_PATH}&limit=100${showResolved ? "&include_resolved=true" : ""}`, quiet),
    apiClient.get<{ severity_counts?: Record<string, number>; last_completed_scan?: { completed_at?: string } }>("/vulnerabilities/summary", quiet),
    apiClient.get<{ nodes: unknown[]; total?: number }>("/vulnerabilities/by-node?severity=critical&limit=1", quiet),
    apiClient.get<{ recent_jobs?: { id: string; software_name?: string; software_version?: string; cve_id?: string; status?: string; error_message?: string; completed_at?: string; updated_at?: string; created_at?: string }[] }>("/remediation/summary", quiet),
    apiClient.get<{ findings: { closedAt?: string | null }[]; total: number }>("/security/findings?severity=critical&limit=50", quiet),
    // the counts only (node_status.py, as the dashboard and the Nodes list), not the whole node list
    apiClient.get<{ counts?: { offline?: number } }>("/dashboard/summary", quiet),
    apiClient.get<{ id: string; rule_name?: string; channel_name?: string; event_type?: string; status?: string; error_message?: string; created_at?: string }[]>("/alert-history?limit=50", quiet),
    // installations waiting for a host key approval: only for who may approve them
    canPush ? apiClient.get<{ count: number; jobs: { id: string; target: string; fingerprint: string; since: string }[] }>("/client-push/waiting", quiet)
      : Promise.resolve(null),
  ]);
  const value = <V,>(r: PromiseSettledResult<V>): V | null => (r.status === "fulfilled" ? r.value : null);

  // Agents waiting for approval
  for (const p of value(pending)?.pending ?? []) {
    tasks.push({
      id: `approval-${p.id}`, type: "approval", label: t("tasksPage.types.approval"), link: "/nodes",
      object: p.hostname || p.id,
      state: t("tasksPage.status.waitingApproval"), tone: "warn",
      description: [p.ipAddress, p.agentVersion && t("tasksPage.agentVersion", { version: p.agentVersion })].filter(Boolean).join(" · "),
      at: p.createdAt ?? null,
      pending: { id: p.id, hostname: p.hostname || p.id, ipAddress: p.ipAddress },
    });
  }

  // Installations that wait for a host key approval: one entry, to the oldest job's approval dialog
  const waiting = value(waitingKeys);
  if (waiting?.count && waiting.jobs[0]) {
    const oldest = waiting.jobs[0];
    tasks.push({
      id: "host-key-waiting", type: "approval", label: t("tasksPage.types.hostKeyApproval"), link: approveHref(oldest.id),
      object: waiting.count === 1 ? oldest.target : t("discovery.hostKey.waiting", { n: waiting.count }),
      state: t("tasksPage.status.waitingApproval"), tone: "warn",
      description: waiting.jobs.slice(0, 3).map((job) => job.target).join(", ") + (waiting.count > 3 ? " ..." : ""),
      at: oldest.since,
    });
  }

  // Failed jobs of the last 7 days, one entry per node and job type (repeats counted), newest failure
  // first; gone once a later run of the same kind succeeded on that node (shown as resolved on request)
  const jobsRes = value(jobs);
  for (const f of jobsRes?.failures ?? []) {
    const repeated = f.failures > 1 ? t("tasksPage.repeatedSince", { time: formatDateTime(f.first_failed_at) }) : null;
    tasks.push({
      id: `job-${f.node_id}-${f.command_type}-${f.job_id}`, type: "job_failed",
      label: jobTypeLabel(t, f), link: `/jobs/${f.job_id}`,
      object: f.hostname || f.node_id, objectLink: `/nodes/${f.node_id}`,
      state: f.resolved
        ? t("tasksPage.status.resolved", { time: formatDateTime(f.last_success_at) })
        : f.failures > 1 ? t("tasksPage.status.failedTimes", { count: f.failures }) : t("tasksPage.status.failed"),
      tone: f.resolved ? "good" : "bad",
      resolved: f.resolved,
      // commands, scripts and packages: the job's name says which one
      description: [VARIANT_TYPES.has(f.command_type) ? f.job_name : null, firstLine(lastLines(f.reason)), repeated]
        .filter(Boolean).join(" · "),
      at: f.last_failed_at,
    });
  }

  // Failed remediation jobs
  for (const r of (value(remediation)?.recent_jobs ?? []).filter((x) => x.status === "failed" && withinTaskWindow(x.completed_at || x.updated_at || x.created_at))) {
    tasks.push({
      id: `rem-${r.id}`, type: "remediation_failed", label: t("tasksPage.types.remediation_failed"), link: "/remediation",
      object: [r.software_name, r.software_version].filter(Boolean).join(" ") || r.id,
      state: t("tasksPage.status.failed"), tone: "bad",
      description: [r.cve_id, firstLine(r.error_message)].filter(Boolean).join(" · "),
      at: r.completed_at || r.updated_at || r.created_at || null,
    });
  }

  // Alerts that could not be sent (the alert history is a delivery log; only failures need action)
  const alertRows = value(alerts);
  for (const a of (Array.isArray(alertRows) ? alertRows : []).filter((x) => x.status === "failed" && withinTaskWindow(x.created_at))) {
    tasks.push({
      id: `alert-${a.id}`, type: "alert_failed", label: t("tasksPage.types.alert_failed"), link: "/alerts",
      object: a.rule_name || a.event_type || a.id,
      state: t("tasksPage.status.notSent"), tone: "bad",
      description: [a.channel_name, firstLine(a.error_message)].filter(Boolean).join(" · "),
      at: a.created_at ?? null,
    });
  }

  // Open items first, then the newest
  tasks.sort((a, b) => Number(!!a.resolved) - Number(!!b.resolved)
    || (b.at ? new Date(b.at).getTime() : 0) - (a.at ? new Date(a.at).getTime() : 0));

  // The fleet's states (same counting as the dashboard): offline = no contact for an hour, counted by the
  // server (node_status.py; is_online stays true once a node reported)
  const vulnNodesRes = value(vulnNodes);
  const state: FleetState = {
    cveNodes: vulnNodesRes?.total ?? vulnNodesRes?.nodes?.length ?? 0,
    criticalCves: value(vulnSummary)?.severity_counts?.CRITICAL ?? 0,
    scannedAt: value(vulnSummary)?.last_completed_scan?.completed_at ?? null,
    findings: (value(findings)?.findings ?? []).filter((x) => !x.closedAt).length,
    offline: value(nodeCounts)?.counts?.offline ?? 0,
  };
  return { tasks, state, resolvedJobs: jobsRes?.resolved ?? 0 };
}

// ─── Page ────────────────────────────────────────────────────────────

export default function TasksPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const router = useRouter();
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [state, setState] = useState<FleetState | null>(null);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useTabParam<Filter>("all", FILTERS, "tab", RETIRED_FILTERS);
  const [showResolved, setShowResolved] = useState(false);
  const [resolvedJobs, setResolvedJobs] = useState(0);
  const { hasPermission } = useAuth();
  const canApprove = hasPermission("nodes:write");
  const canPush = hasPermission("discovery:push");
  /** The pending agent being approved or rejected */
  const [acting, setActing] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await fetchTasks(t, showResolved, canPush);
      setTasks(result.tasks);
      setState(result.state);
      setResolvedJobs(result.resolvedJobs);
    } finally {
      setLoading(false);
    }
  }, [t, showResolved, canPush]);

  useEffect(() => {
    load();
    const interval = setInterval(load, 60000);
    return () => clearInterval(interval);
  }, [load]);

  // Approve or reject a waiting agent here (same routes as the Nodes page), then reload the list
  const decide = async (pending: NonNullable<TaskItem["pending"]>, approve: boolean) => {
    const who = pending.ipAddress ? `${pending.hostname} (${pending.ipAddress})` : pending.hostname;
    if (!(await confirm(approve
      ? { title: t("tasksPage.approveConfirm", { agent: who }), body: t("tasksPage.approveConfirmBody"),
        confirmLabel: t("tasksPage.approve"), testId: "pending-approve-confirm" }
      : { title: t("tasksPage.rejectConfirm", { agent: who }), body: t("tasksPage.rejectConfirmBody"),
        confirmLabel: t("tasksPage.reject"), tone: "danger", testId: "pending-reject-confirm" }))) return;
    setActing(pending.id);
    try {
      if (approve) await apiClient.post(`/pending-nodes/${pending.id}/approve`, {});
      else await apiClient.delete(`/pending-nodes/${pending.id}/reject`);
      await load();
    } catch {
      // the API client shows the error
    } finally {
      setActing(null);
    }
  };

  const open = tasks.filter((x) => !x.resolved);
  const count = (f: Filter) => f === "all" ? open.length : open.filter((x) => x.type === FILTER_TYPES[f]).length;
  const filtered = useMemo(
    () => (filter === "all" ? tasks : tasks.filter((x) => x.type === FILTER_TYPES[filter])), [tasks, filter]);

  /** A fleet state: its count as coloured text (green when none) and a link to the page that lists it */
  const stateRow = (label: string, n: number | undefined, text: string, href: string): [string, React.ReactNode] => [label,
    n === undefined ? "…" : n === 0
      ? <StateText tone="good">{t("tasksPage.fleet.none")}</StateText>
      : <Link href={href} className="hover:underline"><StateText tone="bad">{text}</StateText> →</Link>];

  return (
    <div className="min-h-screen bg-background p-6">
      {dialog}
      <div className="max-w-7xl space-y-8">
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold">{t("tasksPage.title")}</h1>
            <p className="mt-1 text-sm text-muted-foreground">{t("tasksPage.subtitle")}</p>
          </div>
          <BusyButton variant="outline" size="sm" onAction={load} disabled={loading}>
            <RefreshCw className={loading ? "animate-spin" : ""} aria-hidden="true" />{t("tasksPage.refresh")}
          </BusyButton>
        </div>

        {/* The fleet's states: not tasks - they clear when the nodes are fixed */}
        <div className="max-w-2xl">
          <FactGroup title={t("tasksPage.fleet.title")} items={[
            stateRow(t("tasksPage.fleet.criticalCves"), state?.cveNodes,
              t("tasksPage.fleet.cveNodes", { nodes: state?.cveNodes ?? 0, cves: state?.criticalCves ?? 0 }),
              "/vulnerabilities?tab=nodes&severity=critical"),
            stateRow(t("tasksPage.fleet.findings"), state?.findings,
              t("tasksPage.fleet.findingsOpen", { count: state?.findings ?? 0 }), "/security/findings"),
            stateRow(t("tasksPage.fleet.offline"), state?.offline,
              t("tasksPage.fleet.offlineNodes", { count: state?.offline ?? 0 }), "/nodes?status=offline"),
          ]} />
          {state?.scannedAt && (
            <p className="mt-1.5 text-xs text-muted-foreground">{t("tasksPage.fleet.scanned", { time: formatDateTime(state.scannedAt) })}</p>
          )}
        </div>

        <div>
          {/* What to act on, by kind: each count once, in its tab */}
          <Tabs value={filter} onValueChange={setFilter}>
            <TabsList variant="line" aria-label={t("tasksPage.filters.label")}
              className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
              {FILTERS.map((f) => (
                <TabsTrigger key={f} value={f}>
                  {t(`tasksPage.filters.${f}`)} <span className="text-muted-foreground">{loading && !state ? "…" : count(f)}</span>
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
          <div className="mt-3 mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <p>{t("tasksPage.window")}</p>
            <label className="flex cursor-pointer items-center gap-2">
              <input type="checkbox" checked={showResolved} onChange={(e) => setShowResolved(e.target.checked)} />
              {t("tasksPage.showResolved", { count: resolvedJobs })}
            </label>
          </div>

          {loading && !state ? (
            <p className="py-3 text-sm text-muted-foreground">{t("common.loading")}</p>
          ) : filtered.length === 0 ? (
            // Empty is one line
            <p className="border-t py-3 text-sm"><StateText tone="good">{t("tasksPage.empty")}</StateText></p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-52">{t("tasksPage.columns.task")}</TableHead>
                  <TableHead>{t("tasksPage.columns.object")}</TableHead>
                  <TableHead className="w-40">{t("tasksPage.columns.status")}</TableHead>
                  <TableHead>{t("tasksPage.columns.details")}</TableHead>
                  <TableHead className="w-48">{t("tasksPage.columns.when")}</TableHead>
                  {canApprove && filtered.some((x) => x.pending) && <TableHead className="w-48"><span className="sr-only">{t("tasksPage.columns.actions")}</span></TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((task) => {
                  const Icon = TYPE_ICONS[task.type];
                  return (
                    <TableRow key={task.id} className={`cursor-pointer ${task.resolved ? "opacity-60" : ""}`} onClick={() => router.push(task.link)}>
                      <TableCell>
                        <Link href={task.link} className="inline-flex items-center gap-1.5 font-medium hover:underline" onClick={(e) => e.stopPropagation()}>
                          <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />{task.label}
                        </Link>
                      </TableCell>
                      <TableCell className="max-w-[260px] truncate">
                        {task.objectLink
                          ? <Link href={task.objectLink} className="hover:underline" onClick={(e) => e.stopPropagation()}>{task.object}</Link>
                          : task.object}
                      </TableCell>
                      <TableCell><StateText tone={task.tone}>{task.state}</StateText></TableCell>
                      <TableCell className="max-w-[420px] whitespace-normal break-words text-muted-foreground">{task.description || "-"}</TableCell>
                      <TableCell className="whitespace-nowrap text-muted-foreground" title={task.at ?? undefined}>
                        {task.at ? <>{formatDateTime(task.at)} · {ago(t, task.at)}</> : "-"}
                      </TableCell>
                      {canApprove && filtered.some((x) => x.pending) && (
                        <TableCell className="text-right">
                          {task.pending && (
                            <div className="flex justify-end gap-2 whitespace-nowrap">
                              <Button variant="outline" size="sm" disabled={acting === task.pending.id}
                                onClick={(e) => { e.stopPropagation(); decide(task.pending!, true); }}>
                                <Check aria-hidden="true" />{t("tasksPage.approve")}
                              </Button>
                              <Button variant="outline" size="sm" className="text-red-500 hover:text-red-500" disabled={acting === task.pending.id}
                                onClick={(e) => { e.stopPropagation(); decide(task.pending!, false); }}>
                                <X aria-hidden="true" />{t("tasksPage.reject")}
                              </Button>
                            </div>
                          )}
                        </TableCell>
                      )}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </div>
      </div>
    </div>
  );
}
