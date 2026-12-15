"use client";

import { useState, useEffect, useCallback } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import {
  Shield, AlertCircle, Monitor, Activity, FileText, ClipboardCheck,
  Server, Wrench, Eye, ChevronDown, CheckCircle, XCircle,
  Bug, Bell, Zap, BarChart3, Clock, Download, LucideIcon,
} from "lucide-react";
import {
  StatCard,
  QuickActionCard,
  ActivityFeed,
  ComplianceGauge,
  type ActivityItem,
} from "./DashboardWidgets";
import { formatDateTime } from "@/lib/format";

// ─── Types ───────────────────────────────────────────────────────────

export type DashboardRole = "admin" | "operator" | "auditor" | "viewer";

interface RoleDashboardProps {
  role: DashboardRole;
  onRoleSwitch?: (role: DashboardRole) => void;
  /** If provided, render children as the main content (used for admin to keep existing dashboard) */
  children?: React.ReactNode;
}

interface DashboardSummary {
  counts: { total: number; online: number; away: number; offline: number; unassigned: number };
  /** The Vulnerabilities page's counts (the vulnerability cache); `total` with unknown severity */
  vulnerabilities?: { total: number; critical: number; high: number; medium: number; low: number };
}

/** The Jobs page's counts (GET /jobs counts): failed in the window, running (running or queued) at any age */
interface JobCounts { total: number; running: number; pending: number; success: number; failed: number; cancelled: number }

/** The Fleet updates page's cards (GET /patches/fleet/summary): `current` - nothing pending, the last search did not
 *  fail and is at most 7 days old */
interface FleetUpdatesSummary { nodes: number; current: number }

/** An audit log entry (GET /audit) */
interface AuditEntry { id: number; timestamp: string; username: string | null; action: string; resource_type: string | null; resource_name: string | null }

const QUIET = { showErrorToast: false };
/** The jobs of the last 24 hours, as the admin dashboard's Jobs card and the Jobs page count them */
export const JOBS_24H_PATH = "/jobs?since_hours=24&limit=1";

interface SystemHealth {
  status: string;
  database: string;
}

/** An alert sent for an alert rule (GET /alert-history) */
interface AlertHistoryEntry {
  id: string;
  event_type: string;
  event_data?: { message?: string } | string | null;
  rule_name?: string | null;
  created_at: string;
}

const DANGER_ALERTS = new Set(["node_offline", "vulnerability_critical"]);
const WARNING_ALERTS = new Set(["job_failed", "disk_warning"]);

function alertMessage(a: AlertHistoryEntry): string {
  let data = a.event_data;
  if (typeof data === "string") {
    try { data = JSON.parse(data); } catch { data = null; }
  }
  return (typeof data === "object" && data?.message) || a.rule_name || a.event_type;
}

// ─── Role labels ─────────────────────────────────────────────────────

const roleLabels: Record<DashboardRole, { labelKey: string; icon: LucideIcon }> = {
  admin: { labelKey: "dashboard.roles.admin", icon: Shield },
  operator: { labelKey: "dashboard.roles.operator", icon: Wrench },
  auditor: { labelKey: "dashboard.roles.auditor", icon: FileText },
  viewer: { labelKey: "dashboard.roles.viewer", icon: Eye },
};

const allRoles: DashboardRole[] = ["admin", "operator", "auditor", "viewer"];

// ─── Role Banner ─────────────────────────────────────────────────────

function RoleBanner({ role, onSwitch }: { role: DashboardRole; onSwitch: (r: DashboardRole) => void }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const { labelKey, icon: RoleIcon } = roleLabels[role];

  return (
    <div className="mb-4 flex items-center gap-2 text-sm">
      <div className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-muted/60 border border-border/40">
        <RoleIcon className="h-3.5 w-3.5 text-muted-foreground" />
        <span className="text-foreground font-medium">{t("dashboard.viewingAs")} <span className="font-bold">{t(labelKey)}</span></span>
        <span className="text-muted-foreground">·</span>
        <div className="relative">
          <button
            onClick={() => setOpen(!open)}
            className="text-blue-400 hover:text-blue-300 font-medium flex items-center gap-0.5"
          >
            {t("dashboard.switchRole")} <ChevronDown className={`h-3 w-3 transition-transform ${open ? "rotate-180" : ""}`} />
          </button>
          {open && (
            <div className="absolute top-full left-0 mt-1 bg-card border border-border rounded-lg shadow-xl z-50 min-w-[140px]">
              {allRoles.filter(r => r !== role).map(r => {
                const { labelKey: rl, icon: RI } = roleLabels[r];
                return (
                  <button
                    key={r}
                    onClick={() => { onSwitch(r); setOpen(false); }}
                    className="flex items-center gap-2 px-3 py-2 w-full text-left hover:bg-muted text-sm text-foreground first:rounded-t-lg last:rounded-b-lg"
                  >
                    <RI className="h-3.5 w-3.5 text-muted-foreground" />
                    {t(rl)}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ─── Admin Dashboard ─────────────────────────────────────────────────

function AdminDashboard() {
  // Admin renders the existing full dashboard passed as children - see RoleDashboard
  return null;
}

// ─── Operator Dashboard ──────────────────────────────────────────────

function OperatorDashboard() {
  const { t } = useI18n();
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [jobs, setJobs] = useState<JobCounts | null>(null);
  const [updates, setUpdates] = useState<FleetUpdatesSummary | null>(null);
  const [alerts, setAlerts] = useState<AlertHistoryEntry[]>([]);
  const [loading, setLoading] = useState(true);

  // each card from the source of the list it links to - one request each, the server's counts (no lists)
  useEffect(() => {
    Promise.all([
      apiClient.get<DashboardSummary>("/dashboard/summary"),
      apiClient.get<{ counts?: JobCounts }>(JOBS_24H_PATH, QUIET),
      apiClient.get<FleetUpdatesSummary>("/patches/fleet/summary", QUIET),
      apiClient.get<AlertHistoryEntry[]>("/alert-history?limit=10", QUIET),
    ]).then(([s, j, u, a]) => {
      if (s) setSummary(s);
      if (j?.counts) setJobs(j.counts);
      if (u) setUpdates(u);
      if (a) setAlerts(Array.isArray(a) ? a : []);
    }).finally(() => setLoading(false));
  }, []);

  if (loading) return <DashboardLoadingSkeleton />;

  const offline = summary?.counts.offline ?? 0;
  const findings = summary?.vulnerabilities?.total ?? 0;
  // Fleet updates' "Up to date": nodes with nothing pending whose last search worked and is at most 7 days old
  const upToDate = updates && updates.nodes > 0 ? Math.round((updates.current / updates.nodes) * 100) : null;

  const alertItems: ActivityItem[] = alerts.slice(0, 8).map((a, i) => ({
    id: a.id || String(i),
    icon: DANGER_ALERTS.has(a.event_type) ? XCircle : WARNING_ALERTS.has(a.event_type) ? AlertCircle : Bell,
    description: alertMessage(a),
    timestamp: formatDateTime(a.created_at),
    variant: (DANGER_ALERTS.has(a.event_type) ? "danger" : WARNING_ALERTS.has(a.event_type) ? "warning" : "default") as "danger" | "warning" | "default",
  }));

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        <StatCard icon={XCircle} label={t("dashboard.failedJobs24h")} value={jobs ? jobs.failed : "-"} trend={jobs?.failed ? "down" : "neutral"}
          href={jobs ? "/jobs?status=failed&range=24h" : undefined} />
        <StatCard icon={Activity} label={t("dashboard.runningJobs")} value={jobs ? jobs.running : "-"} trend="neutral"
          href={jobs ? "/jobs?status=running" : undefined} />
        <StatCard icon={Monitor} label={t("dashboard.offlineNodesStat")} value={offline} trend={offline > 0 ? "down" : "up"} href="/nodes?status=offline" />
        <StatCard icon={Bug} label={t("dashboard.openFindings")} value={findings} trend={findings ? "down" : "neutral"} href="/vulnerabilities" />
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        {/* without packages:read (403) the gauge is left out, as the admin dashboard's Updates card */}
        {updates && (
          <ComplianceGauge percentage={upToDate ?? 100} label={t("dashboard.updatesUpToDate")} href="/patches/updates"
            detail={t("dashboard.updatesUpToDateOf", { current: updates.current, nodes: updates.nodes })} />
        )}
        <ActivityFeed items={alertItems} title={t("dashboard.recentAlerts")} emptyMessage={t("dashboard.noRecentAlerts")} />
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        <QuickActionCard icon={Zap} title={t("dashboard.quickScan")} description={t("dashboard.quickScanDescription")} onClick={() => {}} />
        <QuickActionCard icon={Server} title={t("dashboard.viewNodes")} description={t("dashboard.viewNodesDescription")} onClick={() => window.location.href = "/nodes"} />
        <QuickActionCard icon={BarChart3} title={t("dashboard.jobHistory")} description={t("dashboard.jobHistoryDescription")} onClick={() => window.location.href = "/jobs"} />
      </div>
    </div>
  );
}

// ─── Auditor Dashboard ───────────────────────────────────────────────

function AuditorDashboard() {
  const { t } = useI18n();
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [audit, setAudit] = useState<{ entries: AuditEntry[]; total: number } | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      apiClient.get<DashboardSummary>("/dashboard/summary"),
      // the audit log (GET /audit, audit:read) - the list the card links to; /eventlog had no such route
      apiClient.get<{ entries: AuditEntry[]; total: number }>("/audit?limit=15", QUIET),
    ]).then(([s, e]) => {
      if (s) setSummary(s);
      if (e) setAudit({ entries: Array.isArray(e.entries) ? e.entries : [], total: e.total ?? 0 });
    }).finally(() => setLoading(false));
  }, []);

  if (loading) return <DashboardLoadingSkeleton />;

  const vulns = summary?.vulnerabilities;
  const totalFindings = vulns?.total ?? 0;
  const scored = vulns ? vulns.critical + vulns.high + vulns.medium + vulns.low : 0;
  const complianceScore = scored > 0
    ? Math.round(100 - ((vulns?.critical ?? 0) * 4 + (vulns?.high ?? 0) * 2 + (vulns?.medium ?? 0)) / scored * 10)
    : 100;

  const auditItems: ActivityItem[] = (audit?.entries ?? []).slice(0, 10).map((e, i) => ({
    id: String(e.id ?? i),
    icon: ClipboardCheck,
    description: [e.username, e.action, e.resource_name || e.resource_type].filter(Boolean).join(" · "),
    timestamp: e.timestamp ? formatDateTime(e.timestamp) : "-",
  }));

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        <StatCard icon={Shield} label={t("dashboard.criticalFindings")} value={vulns?.critical ?? 0} trend={vulns?.critical ? "down" : "up"}
          trendLabel={vulns?.critical ? t("dashboard.needsAttention") : t("dashboard.clean")} href="/vulnerabilities?tab=nodes&severity=critical" />
        <StatCard icon={AlertCircle} label={t("dashboard.highFindings")} value={vulns?.high ?? 0} trend="neutral" href="/vulnerabilities?tab=nodes&severity=high" />
        <StatCard icon={Bug} label={t("dashboard.totalFindings")} value={totalFindings} trend="neutral" href="/vulnerabilities" />
        <StatCard icon={FileText} label={t("dashboard.auditEvents")} value={audit ? audit.total : "-"} trend="neutral" href={audit ? "/audit" : undefined} />
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <ComplianceGauge percentage={Math.max(0, complianceScore)} label={t("dashboard.securityPosture")} size="lg" href="/vulnerabilities" />
        <ActivityFeed items={auditItems} title={t("dashboard.recentAuditLog")} emptyMessage={t("dashboard.noAuditEntries")} />
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        <QuickActionCard icon={Download} title={t("dashboard.exportReport")} description={t("dashboard.exportReportDescription")} onClick={() => {}} />
        <QuickActionCard icon={ClipboardCheck} title={t("dashboard.auditLog")} description={t("dashboard.auditLogDescription")} onClick={() => window.location.href = "/audit"} />
        <QuickActionCard icon={Shield} title={t("dashboard.securityFindings")} description={t("dashboard.securityFindingsDescription")} onClick={() => window.location.href = "/security"} />
      </div>
    </div>
  );
}

// ─── Viewer Dashboard (read-only summary) ────────────────────────────

function ViewerDashboard() {
  const { t } = useI18n();
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiClient.get<DashboardSummary>("/dashboard/summary").then(s => {
      if (s) setSummary(s);
    }).finally(() => setLoading(false));
  }, []);

  if (loading) return <DashboardLoadingSkeleton />;

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        <StatCard icon={Monitor} label={t("dashboard.totalNodes")} value={summary?.counts.total ?? 0} trend="neutral" href="/nodes" />
        <StatCard icon={CheckCircle} label={t("common.online")} value={summary?.counts.online ?? 0} trend="up" href="/nodes?status=online" />
        <StatCard icon={Clock} label={t("nodeDetail.away")} value={summary?.counts.away ?? 0} trend="neutral" href="/nodes?status=away" />
        <StatCard icon={XCircle} label={t("common.offline")} value={summary?.counts.offline ?? 0} trend={summary?.counts.offline ? "down" : "neutral"} href="/nodes?status=offline" />
      </div>
      <Card className="border-border/50 shadow-md">
        <CardContent className="p-6 text-center text-muted-foreground">
          <Eye className="h-8 w-8 mx-auto mb-2 text-muted-foreground" />
          <p className="text-sm">{t("dashboard.readOnly")}</p>
        </CardContent>
      </Card>
    </div>
  );
}

// ─── Loading skeleton ────────────────────────────────────────────────

function DashboardLoadingSkeleton() {
  return (
    <div className="space-y-4">
      <div className="grid gap-4 md:grid-cols-4">
        {[1, 2, 3, 4].map(i => (
          <Card key={i} className="border-border/50">
            <CardContent className="p-4">
              <div className="animate-pulse space-y-2">
                <div className="h-3 w-16 bg-muted rounded" />
                <div className="h-8 w-12 bg-muted rounded" />
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

// ─── Main Component ──────────────────────────────────────────────────

export function RoleDashboard({ role: initialRole, onRoleSwitch, children }: RoleDashboardProps) {
  const [activeRole, setActiveRole] = useState<DashboardRole>(initialRole);

  const handleSwitch = useCallback((r: DashboardRole) => {
    setActiveRole(r);
    onRoleSwitch?.(r);
  }, [onRoleSwitch]);

  return (
    <div>
      <RoleBanner role={activeRole} onSwitch={handleSwitch} />
      {activeRole === "admin" && children ? children : (
        activeRole === "admin" ? <AdminDashboard /> :
        activeRole === "operator" ? <OperatorDashboard /> :
        activeRole === "auditor" ? <AuditorDashboard /> :
        <ViewerDashboard />
      )}
    </div>
  );
}
