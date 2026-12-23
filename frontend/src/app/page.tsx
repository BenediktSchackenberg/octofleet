"use client";

import { useState, useEffect, useMemo } from "react";
import { getAuthHeader } from "@/lib/auth-context";
import { apiClient } from "@/lib/api-client";
import { JOB_FAILURES_PATH } from "@/lib/tasks";
import { Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import Link from "next/link";
import { Briefcase, Activity, AlertCircle, Monitor, Shield, ShieldAlert, TrendingUp, Bug, Bell as BellIcon, Zap, Star, Clock, Download, Database, type LucideIcon } from "lucide-react";
import { useFavorites } from "@/hooks/useFavorites";
import { useRecentlyOpened } from "@/hooks/useRecentlyOpened";
import { useAuth } from "@/lib/auth-context";
import { RoleDashboard, type DashboardRole } from "@/components/dashboard/RoleDashboard";
import { ResponsiveContainer, AreaChart, Area } from "recharts";
import { toast } from "sonner";
import { formatLocalDate, formatNumber, formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { VulnerabilitySummaryFreshness } from "@/components/vulnerability-summary-freshness";
import { routeLabel } from "@/lib/routes";
import { CRIT_PERCENT, WARN_PERCENT, performanceHref, worstMetric } from "@/lib/node-health";
import { BusyButton } from "@/components/ui/busy-button";
import { RefreshButton } from "@/components/ui/busy-button";

// Skeleton Components for Loading State
function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`animate-pulse bg-muted rounded ${className}`} />;
}

function DashboardSkeleton() {
  return (
    <div className="space-y-10">
      <div>
        <Skeleton className="mb-2 h-8 w-64" />
        <Skeleton className="h-4 w-48" />
      </div>
      {[1, 2].map((i) => (
        <div key={i} className="space-y-3 border-t pt-6">
          <Skeleton className="h-5 w-40" />
          <div className="grid gap-x-10 gap-y-4 md:grid-cols-2 2xl:grid-cols-4">
            {[1, 2, 3, 4].map((j) => <Skeleton key={j} className="h-28 w-full" />)}
          </div>
        </div>
      ))}
    </div>
  );
}

interface DashboardSummary {
  counts: {
    total: number;
    online: number;
    away: number;
    offline: number;
    unassigned: number;
  };
  recent_events: Array<{
    type: string;
    subject: string;
    subject_id: string;
    timestamp: string | null;
  }>;
  vulnerabilities?: {
    critical: number;
    high: number;
    medium: number;
    low: number;
    /** From the cached vulnerability summary: as of when, and when the last scan finished */
    as_of?: string | null;
    refreshing?: boolean;
    pending_nodes?: number;
    scan_completed_at?: string | null;
  };
  jobs?: {
    pending: number;
    running: number;
    completed: number;
    failed: number;
    success: number;
  };
}

/** GET /patches/fleet/summary: nodes per update state, as the Fleet updates page counts them */
interface FleetUpdatesSummary {
  nodes: number; current: number; pending: number; security: number; reboot: number; failed: number; stale: number;
  as_of: string; refreshing: boolean;
}

/** The Updates card's rows: the Fleet updates page's filter (?pending=1, …) and the dot colour; rows
 *  that only point at problems are shown when they count something */
const UPDATE_ROWS = [
  ["security", "bg-red-500", true],
  ["pending", "bg-sky-500", true],
  ["reboot", "bg-yellow-500", true],
  ["failed", "bg-orange-500", false],
  ["stale", "bg-zinc-500", false],
] as const;

/** One style for the links in the card headers ("Show nodes →", …) */
const CARD_LINK = "text-xs font-semibold normal-case tracking-normal text-primary hover:underline";

interface MetricsSummary {
  nodesWithMetrics: number;
  totalNodes: number;
  fleetAverages: {
    cpuPercent: number | null;
    ramPercent: number | null;
    diskPercent: number | null;
  };
  nodes: Array<{
    nodeId: string;
    hostname: string;
    cpuPercent: number | null;
    ramPercent: number | null;
    diskPercent: number | null;
  }>;
}

export default function HomePage() {
  const { isAdmin, user } = useAuth();
  const { t } = useI18n();
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [metrics, setMetrics] = useState<MetricsSummary | null>(null);
  const [timeseries, setTimeseries] = useState<{timeseries: Array<{time: string; cpu: number; ram: number; disk: number; nodes: number}>; current: {cpu: number; ram: number; disk: number}} | null>(null);
  const [sqlCatalog, setSqlCatalog] = useState<{versions: Array<{version: string; count: number; latestCu: number}>; total: number} | null>(null);
  const [loading, setLoading] = useState(true);
  const [systemHealth, setSystemHealth] = useState<{status: string, database: string} | null>(null);
  const [recentAlerts, setRecentAlerts] = useState<any[]>([]);
  // Jobs of the last 24 h, counted like the Jobs page the card links to (jobs, failed by failure time)
  const [jobCounts, setJobCounts] = useState<{ total: number; running: number; success: number; failed: number } | null>(null);
  const [showAllPerf, setShowAllPerf] = useState(false);
  const [taskCounts, setTaskCounts] = useState<{ approvals: number; findings: number; failedJobs: number; offline: number } | null>(null);
  const [fleetUpdates, setFleetUpdates] = useState<FleetUpdatesSummary | null>(null);
  const [eventStats, setEventStats] = useState<{ stats: Array<{ event_type: string; count: number }>; retention: any } | null>(null);
  const { favorites } = useFavorites();
  const { recent } = useRecentlyOpened();

  // Time-based greeting
  const greeting = useMemo(() => {
    const h = new Date().getHours();
    if (h >= 5 && h < 12) return t("dashboard.greeting.morning");
    if (h >= 12 && h < 17) return t("dashboard.greeting.afternoon");
    if (h >= 17 && h < 22) return t("dashboard.greeting.evening");
    return t("dashboard.greeting.night");
  }, [t]);

  

  function getHeaders() {
    return getAuthHeader();
  }

  useEffect(() => {
    fetchSummary();
    fetchMetrics();
    fetchTimeseries();
    fetchSqlCatalog();
    fetchSystemHealth();
    fetchRecentAlerts();
    fetchTaskCounts();
    fetchJobCounts();
    fetchEventStats();
    fetchFleetUpdates();
  }, []);

  async function fetchSummary() {
    try {
      const data = await apiClient.get<DashboardSummary>("/dashboard/summary");
      if (data) setSummary(data);
    } catch (e) {
      console.error("Failed to fetch summary:", e);
    } finally {
      setLoading(false);
    }
  }

  async function fetchSystemHealth() {
    const data = await apiClient.get<any>("/health", { showErrorToast: false });
    if (data) setSystemHealth(data);
    else setSystemHealth({ status: 'error', database: 'unknown' });
  }

  async function fetchRecentAlerts() {
    const data = await apiClient.get<any[]>("/alert-history?limit=5");
    if (data) setRecentAlerts(data);
  }

  async function fetchJobCounts() {
    const data = await apiClient.get<{ counts?: { total: number; running: number; success: number; failed: number } }>("/jobs?since_hours=24&limit=1", { showErrorToast: false });
    if (data?.counts) setJobCounts(data.counts);
  }

  async function fetchTaskCounts() {
    const c = { approvals: 0, findings: 0, failedJobs: 0, offline: 0 };
    const results = await Promise.allSettled([
      apiClient.get<{ pending: any[] }>("/pending-nodes"),
      apiClient.get<{ findings: any[]; total: number }>("/security/findings?severity=critical&limit=1"),
      apiClient.get<{ total?: number }>(`${JOB_FAILURES_PATH}&limit=1`, { showErrorToast: false }),
      // the server's node status counts (the whole node list is not needed for one number)
      apiClient.get<DashboardSummary>("/dashboard/summary", { showErrorToast: false }),
    ]);
    if (results[0].status === "fulfilled" && results[0].value?.pending) c.approvals = results[0].value.pending.length;
    if (results[1].status === "fulfilled" && results[1].value) c.findings = results[1].value.total || results[1].value.findings?.length || 0;
    // Open job failures of the last 7 days - the same number as on the Tasks page the widget links to
    if (results[2].status === "fulfilled") c.failedJobs = results[2].value?.total || 0;
    if (results[3].status === "fulfilled" && results[3].value?.counts) {
      // Offline by the server's node status (no contact for an hour) - the Fleet status group's number
      c.offline = results[3].value.counts.offline;
    }
    setTaskCounts(c);
  }

  // Without packages:read (403) the card is left out
  async function fetchFleetUpdates() {
    const data = await apiClient.get<FleetUpdatesSummary>("/patches/fleet/summary", { showErrorToast: false });
    setFleetUpdates(data ?? null);
  }

  async function fetchEventStats() {
    try {
      const data = await apiClient.get<{ stats: Array<{ event_type: string; count: number }>; retention: any }>("/events/stats?days=7");
      if (data) setEventStats(data);
    } catch (e) {
      console.error("Failed to fetch event stats:", e);
    }
  }

  async function fetchMetrics() {
    const data = await apiClient.get<MetricsSummary>("/metrics/summary");
    if (data) setMetrics(data);
  }

  async function fetchSqlCatalog() {
    const data = await apiClient.get<any>("/mssql/cumulative-updates");
    if (data) {
      const cus = data.cumulativeUpdates || [];
      const byVersion: Record<string, {count: number; latestCu: number}> = {};
      cus.forEach((cu: any) => {
        if (!byVersion[cu.version]) {
          byVersion[cu.version] = { count: 0, latestCu: 0 };
        }
        byVersion[cu.version].count++;
        if (cu.cu_number > byVersion[cu.version].latestCu) {
          byVersion[cu.version].latestCu = cu.cu_number;
        }
      });
      const versions = Object.entries(byVersion)
        .map(([version, data]) => ({ version, ...data }))
        .sort((a, b) => b.version.localeCompare(a.version));
      setSqlCatalog({ versions, total: cus.length });
    }
  }

  async function fetchTimeseries() {
    const data = await apiClient.get<any>("/metrics/timeseries?hours=1&bucket_minutes=5");
    if (data) setTimeseries(data);
  }

  const perfNodes = (Array.isArray(metrics?.nodes) ? metrics.nodes : [])
    .filter((n) => n.cpuPercent !== null || n.ramPercent !== null)
    .sort((a, b) => Math.max(b.cpuPercent || 0, b.ramPercent || 0, b.diskPercent || 0) - Math.max(a.cpuPercent || 0, a.ramPercent || 0, a.diskPercent || 0));
  const PERF_ROWS = 8;

  // Security events of the last 7 days by kind
  const eventKinds: Record<string, string> = {
    logon: t("dashboard.eventTypes.logon"), network: t("nodes.network"), process: t("nodeDetail.process"),
    service: t("nodeDetail.service"), file: t("dashboard.eventTypes.file"),
  };
  const eventGroups: Record<string, number> = {};
  (eventStats?.stats ?? []).forEach((s) => {
    const key = Object.keys(eventKinds).find((p) => (s.event_type || "").toLowerCase().startsWith(p)) || "other";
    eventGroups[key] = (eventGroups[key] || 0) + (s.count || 0);
  });
  const eventTotal = Object.values(eventGroups).reduce((x, y) => x + y, 0);

  const sparks = timeseries && timeseries.timeseries?.length > 0 ? ([
    ["cpu", "CPU", "var(--chart-1)"], ["ram", "RAM", "var(--chart-2)"], ["disk", t("dashboard.disk"), "var(--chart-4)"],
  ] as const) : [];

  return (
    loading ? (
      <div className="p-6"><DashboardSkeleton /></div>
    ) : (
    <div className="p-6">
    <RoleDashboard role={((): DashboardRole => { const r = user?.roles?.[0]; return r === "admin" || r === "operator" || r === "auditor" || r === "viewer" ? r : "admin"; })()}>
    <div className="mt-6 space-y-10">
      {/* Header: the greeting, one line, at most four small actions */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-foreground">{greeting}{user?.username ? `, ${user.username}` : ""}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{t("dashboard.fleetOverview")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {isAdmin() && (
            <>
              <Button asChild size="sm" variant="outline"><Link href="/jobs?new=true"><Zap aria-hidden="true" />{t("dashboard.newJob")}</Link></Button>
              <BusyButton size="sm" variant="outline" onAction={async () => {
                const res = await apiClient.post("/vulnerabilities/scan", {});
                if (res) toast.success(t("dashboard.scanStarted"));
              }}><Bug aria-hidden="true" />{t("dashboard.scanVulnerabilities")}</BusyButton>
              <Button asChild size="sm" variant="outline"><Link href="/alerts"><BellIcon aria-hidden="true" />{t("dashboard.viewAlerts")}</Link></Button>
            </>
          )}
          <RefreshButton onRefresh={() => Promise.all([fetchSummary(), fetchMetrics(), fetchTimeseries(), fetchSqlCatalog(),
            fetchTaskCounts(), fetchFleetUpdates(), fetchJobCounts()])} />
        </div>
      </div>

      {/* What needs someone: one line, as on the Tasks page */}
      {taskCounts && (taskCounts.approvals + taskCounts.findings + taskCounts.failedJobs + taskCounts.offline > 0) && (
        <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
          <span className="flex items-center gap-2 font-medium"><AlertCircle className="h-4 w-4 text-amber-500" aria-hidden="true" />{t("dashboard.todayTasks")}</span>
          {taskCounts.approvals > 0 && (
            <Link href="/tasks?tab=approvals" className="text-amber-600 hover:underline dark:text-amber-500">{t(taskCounts.approvals === 1 ? "dashboard.pendingApprovalsOne" : "dashboard.pendingApprovalsOther", { count: taskCounts.approvals })}</Link>
          )}
          {taskCounts.findings > 0 && (
            <Link href="/security/findings" className="text-red-600 hover:underline dark:text-red-500">{t(taskCounts.findings === 1 ? "dashboard.criticalFindingsOne" : "dashboard.criticalFindingsOther", { count: taskCounts.findings })}</Link>
          )}
          {taskCounts.failedJobs > 0 && (
            <Link href="/tasks?tab=jobs" className="text-red-600 hover:underline dark:text-red-500">{t(taskCounts.failedJobs === 1 ? "dashboard.failedJobsOne" : "dashboard.failedJobsOther", { count: taskCounts.failedJobs })}</Link>
          )}
          {taskCounts.offline > 0 && (
            <Link href="/nodes?status=offline" className="text-muted-foreground hover:underline">{t(taskCounts.offline === 1 ? "dashboard.offlineDevicesOne" : "dashboard.offlineDevicesOther", { count: taskCounts.offline })}</Link>
          )}
          <Link href="/tasks" className="text-muted-foreground hover:text-foreground">{t("dashboard.viewAll")}</Link>
        </p>
      )}

      {/* Favourites and recently opened: one line each */}
      <div className="space-y-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex w-40 items-center gap-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground"><Star className="h-3.5 w-3.5" aria-hidden="true" />{t("dashboard.favorites")}</span>
          {favorites.length > 0 ? favorites.map((fav) => (
            <Link key={`${fav.type}-${fav.id}`} href={fav.href} className="inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 hover:bg-muted">
              <Star className="h-3 w-3 fill-amber-400 text-amber-400" aria-hidden="true" />{fav.label}
            </Link>
          )) : <span className="text-muted-foreground">{t("dashboard.favoritesHint")}</span>}
        </div>
        {recent.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="flex w-40 items-center gap-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground"><Clock className="h-3.5 w-3.5" aria-hidden="true" />{t("dashboard.recentlyOpened")}</span>
            {recent.slice(0, 8).map((item, i) => (
              <Link key={i} href={item.href} className="rounded-md border px-2 py-0.5 hover:bg-muted">{routeLabel(item.href, t, item.name)}</Link>
            ))}
          </div>
        )}
      </div>

      {/* The fleet's numbers once, as groups of facts; every count links to the list it counts.
          First "is my fleet safe and current?" (threats, updates), then nodes and jobs. */}
      <Section title={t("dashboard.fleetTitle")} icon={Monitor}>
        <div className="grid gap-x-10 gap-y-9 md:grid-cols-2 2xl:grid-cols-4">
          <LinkGroup title={t("dashboard.criticalThreats")} icon={ShieldAlert} href="/vulnerabilities" linkText={t("dashboard.showVulnerabilities")}
            rows={[
              [t("dashboard.critical"), summary?.vulnerabilities?.critical || 0, "/vulnerabilities?tab=nodes&severity=critical", "bad"],
              [t("dashboard.highRisk"), summary?.vulnerabilities?.high || 0, "/vulnerabilities?tab=nodes&severity=high", "warn"],
            ]}
            footer={<VulnerabilitySummaryFreshness asOf={summary?.vulnerabilities?.as_of} scanCompletedAt={summary?.vulnerabilities?.scan_completed_at}
              refreshing={summary?.vulnerabilities?.refreshing} pendingNodes={summary?.vulnerabilities?.pending_nodes} onRefreshed={fetchSummary} className="flex-wrap" />} />
          {fleetUpdates && (
            <LinkGroup title={t("dashboard.updates.title")} icon={Download} href="/patches/updates" linkText={t("dashboard.updates.show")}
              rows={[
                [t("dashboard.updates.current"), `${fleetUpdates.current} / ${fleetUpdates.nodes}`, "/patches/updates", undefined, t("dashboard.updates.currentHint")],
                ...UPDATE_ROWS.filter(([key, , always]) => always || fleetUpdates[key] > 0).map(([key]): GroupRow =>
                  [t(`dashboard.updates.${key}`), fleetUpdates[key], `/patches/updates?${key}=1`, key === "security" || key === "failed" ? "bad" : key === "stale" ? undefined : "warn"]),
              ]}
              footer={<span>{t("dashboard.updates.asOf", { time: formatTime(fleetUpdates.as_of) })}</span>} />
          )}
          <LinkGroup title={t("dashboard.fleetStatus")} icon={Monitor} href="/nodes" linkText={t("dashboard.showNodes")}
            rows={[
              [t("dashboard.nodesTotal"), summary?.counts.total || 0, "/nodes"],
              [t("common.online"), summary?.counts.online || 0, "/nodes?status=online", "good"],
              ...((summary?.counts.away ?? 0) > 0 ? [[t("nodeDetail.away"), summary?.counts.away || 0, "/nodes?status=away", "warn"] as GroupRow] : []),
              [t("common.offline"), summary?.counts.offline || 0, "/nodes?status=offline"],
            ]} />
          <LinkGroup title={t("dashboard.jobs24h")} icon={Briefcase} href="/jobs?range=24h" linkText={t("dashboard.showJobs")}
            rows={[
              [t("common.success"), jobCounts?.success ?? 0, "/jobs?status=success&range=24h", "good"],
              [t("dashboard.failed"), jobCounts?.failed ?? 0, "/jobs?status=failed&range=24h", "bad"],
              ...((jobCounts?.running ?? 0) > 0 ? [[t("dashboard.running"), jobCounts?.running ?? 0, "/jobs?status=running", "warn"] as GroupRow] : []),
            ]} />
        </div>
      </Section>

      {/* Performance: the fleet's current load and the busiest nodes */}
      <Section title={t("dashboard.fleetPerformance")} icon={TrendingUp}
        action={<Link href="/performance" className={CARD_LINK}>{t("dashboard.detailedAnalytics")}</Link>}>
        {sparks.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("dashboard.noPerformanceData")} - {t("dashboard.checkAgents")}</p>
        ) : (
          <div className="space-y-6">
            <div className="grid gap-x-10 gap-y-4 sm:grid-cols-3">
              {sparks.map(([key, label, color]) => (
                <div key={key} className="min-w-0">
                  <div className="mb-1 flex items-baseline justify-between text-sm">
                    <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</span>
                    <span className="tabular-nums font-medium">{timeseries?.current?.[key]?.toFixed(0) || 0}%</span>
                  </div>
                  <div className="h-10 border-b">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={timeseries!.timeseries} margin={{ top: 0, right: 0, left: 0, bottom: 0 }}>
                        <Area type="monotone" dataKey={key} stroke={color} fill={color} fillOpacity={0.15} strokeWidth={1.5} dot={false} isAnimationActive={false} />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              ))}
            </div>
            {perfNodes.length > 0 && (
              <div>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("dashboard.nodeColumn")}</TableHead>
                      <TableHead className="text-right">CPU</TableHead>{/* i18n-ignore */}
                      <TableHead className="text-right">RAM</TableHead>{/* i18n-ignore */}
                      <TableHead className="text-right">{t("dashboard.disk")}</TableHead>
                      <TableHead>{t("common.status")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(showAllPerf ? perfNodes : perfNodes.slice(0, PERF_ROWS)).map((node) => {
                      const cpu = node.cpuPercent || 0, ram = node.ramPercent || 0, disk = node.diskPercent || 0;
                      const worst = worstMetric({ cpu, ram, disk });
                      const why = worst.level === "ok" ? undefined : t("dashboard.perfWhy", {
                        metric: t(`dashboard.perfMetric.${worst.metric}`), value: Math.round(worst.value),
                        threshold: worst.level === "crit" ? CRIT_PERCENT : WARN_PERCENT,
                      });
                      const pct = (v: number) => <span className={v >= CRIT_PERCENT ? "text-red-600 dark:text-red-500" : v >= WARN_PERCENT ? "text-amber-600 dark:text-amber-500" : ""}>{Math.round(v)}%</span>;
                      return (
                        <TableRow key={node.nodeId}>
                          <TableCell><Link href={performanceHref(node.nodeId, worst)} className="text-primary hover:underline" title={why}>{node.hostname}</Link></TableCell>
                          <TableCell className="text-right tabular-nums">{pct(cpu)}</TableCell>
                          <TableCell className="text-right tabular-nums">{pct(ram)}</TableCell>
                          <TableCell className="text-right tabular-nums">{pct(disk)}</TableCell>
                          <TableCell title={why}>
                            {worst.level === "crit" ? <StateText tone="bad">{t("dashboard.critical")}</StateText>
                              : worst.level === "warn" ? <StateText tone="warn">{t("common.warning")}</StateText>
                              : <span className="text-muted-foreground">{t("dashboard.healthy")}</span>}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
                {perfNodes.length > PERF_ROWS && (
                  <button type="button" onClick={() => setShowAllPerf((v) => !v)} className="mt-2 text-sm text-primary hover:underline">
                    {showAllPerf ? t("dashboard.showLess") : t("dashboard.showAllCount", { count: perfNodes.length })}
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </Section>

      {/* Activity and the server itself */}
      <Section title={t("dashboard.activityTitle")} icon={Activity}>
        <div className="grid gap-x-10 gap-y-9 xl:grid-cols-2">
          <div className="min-w-0">
            <GroupHeading title={t("dashboard.fleetIncidents")} icon={AlertCircle} href="/alerts" linkText={t("dashboard.incidentLog")} />
            {recentAlerts.length === 0 ? (
              <p className="border-t py-1.5 text-sm text-muted-foreground">{t("dashboard.noIncidents")}</p>
            ) : (
              <ul className="border-t text-sm">
                {recentAlerts.slice(0, 5).map((alert: any) => (
                  <li key={alert.id} className="flex items-center justify-between gap-3 border-b py-1.5">
                    <span className={`truncate ${alert.event_type === "node_offline" || alert.event_type === "job_failed" ? "text-red-600 dark:text-red-500" : alert.event_type === "node_online" ? "text-green-600 dark:text-green-500" : ""}`}>
                      {alert.message || alert.event_type}
                    </span>
                    <span className="shrink-0 tabular-nums text-muted-foreground">{formatTime(alert.sent_at, { hour: "2-digit", minute: "2-digit" })}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="space-y-9">
            <LinkGroup title={t("dashboard.securityEvents")} icon={Shield} href="/events?source=security" linkText={t("dashboard.details")}
              rows={eventTotal === 0 ? [[t("dashboard.last7days"), t("dashboard.noEvents")]] : [
                [t("dashboard.last7days"), formatNumber(eventTotal)],
                ...Object.keys(eventKinds).filter((k) => eventGroups[k]).map((k): GroupRow => [eventKinds[k], formatNumber(eventGroups[k])]),
              ]} />
            <div className="grid gap-x-10 gap-y-9 sm:grid-cols-2">
              <LinkGroup title={t("dashboard.infrastructureHealth")} icon={Activity}
                rows={[
                  ["Core API", systemHealth?.status === "ok" ? t("common.online") : (systemHealth?.status || t("common.offline")), undefined, systemHealth ? (systemHealth.status === "ok" ? "good" : "bad") : undefined],
                  [t("dashboard.database"), systemHealth?.database === "connected" ? t("common.online") : t("common.error"), undefined, systemHealth ? (systemHealth.database === "connected" ? "good" : "bad") : undefined],
                ]} />
              <LinkGroup title={t("dashboard.sqlLifecycle")} icon={Database} href="/sql" linkText={t("dashboard.manage")}
                rows={sqlCatalog && sqlCatalog.total > 0 ? [
                  [t("dashboard.syncableCus"), String(sqlCatalog.total)],
                  ...sqlCatalog.versions.slice(0, 3).map((v): GroupRow => [v.version, `CU${v.latestCu}`]),
                ] : [[t("dashboard.syncableCus"), t("dashboard.noCus")]]} />
            </div>
          </div>
        </div>
      </Section>
    </div>
    </RoleDashboard>
    </div>
    )
  );
}

/** label, value, link to what it counts, tone of the value, hover text */
type GroupRow = [label: string, value: number | string, href?: string, tone?: "good" | "bad" | "warn", hint?: string];

const TONE: Record<string, string> = {
  good: "text-green-600 dark:text-green-500", bad: "text-red-600 dark:text-red-500", warn: "text-amber-600 dark:text-amber-500",
};

/** A group's title with an optional link on the right ("Show updates →") */
function GroupHeading({ title, icon: Icon, href, linkText }: { title: string; icon: LucideIcon; href?: string; linkText?: string }) {
  return (
    <div className="mb-1.5 flex items-center justify-between gap-3">
      <h3 className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">
        <Icon className="h-3.5 w-3.5" aria-hidden="true" />{title}
      </h3>
      {href && linkText && <Link href={href} className={CARD_LINK}>{linkText}</Link>}
    </div>
  );
}

/** A group of counts, each row a link to the list it counts (a count of 0 is grey, not coloured) */
function LinkGroup({ title, icon, href, linkText, rows, footer }: {
  title: string; icon: LucideIcon; href?: string; linkText?: string; rows: GroupRow[]; footer?: React.ReactNode;
}) {
  return (
    <div className="min-w-0">
      <GroupHeading title={title} icon={icon} href={href} linkText={linkText} />
      <dl className="border-t text-sm">
        {rows.map(([label, value, rowHref, tone, hint]) => {
          const zero = value === 0;
          const content = (
            <>
              <dt className="truncate text-muted-foreground" title={hint}>{label}</dt>
              <dd data-count className={`tabular-nums font-medium ${zero ? "text-muted-foreground" : tone ? TONE[tone] : ""}`}>{typeof value === "number" ? formatNumber(value) : value}</dd>
            </>
          );
          const cls = "grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 border-b py-1.5";
          return rowHref
            ? <Link key={label} href={rowHref} className={`${cls} hover:bg-muted/40`}>{content}</Link>
            : <div key={label} className={cls}>{content}</div>;
        })}
      </dl>
      {footer && <div className="mt-1.5 text-xs text-muted-foreground">{footer}</div>}
    </div>
  );
}
