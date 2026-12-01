"use client";

import Link from "next/link";
import { Activity, ListChecks, Server, Shield } from "lucide-react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { FactGroup, Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatLocalDate, formatNumber } from "@/lib/format";

/** GET /reports/executive-dashboard (snake_case as the API sends it) */
export interface ExecutiveDashboardData {
  nodes: { total: number; online: number; away: number; offline: number };
  vulnerabilities: {
    critical: number; high: number; medium: number; low: number; affected_nodes: number; nodes_with_critical: number;
    last_scan: string | null; as_of: string | null; pending_nodes: number;
  };
  updates: { nodes: number; current: number; pending: number; security: number; reboot: number; failed: number; stale: number; as_of: string } | null;
  kpis: { active_alerts: number; open_findings: number; patch_compliance_pct: number | null };
  trend_7d: {
    since: string | null;
    days: { date: string; nodes_seen: number | null; critical_cves: number | null; nodes_with_critical: number | null; alerts: number }[];
  };
  top_vulnerabilities: { cve: string; severity: string; cvss_score: number | null; software_name: string | null; affected_nodes: number }[];
  recent_jobs: { id: string; name: string; status: string; node_count: number; created_at: string | null }[];
}

const SEVERITY_TONE: Record<string, "bad" | "warn" | undefined> = { CRITICAL: "bad", HIGH: "warn" };

/** The Reports page's first tab: the fleet's numbers from the same sources as the dashboard, each once;
 *  a number that a page lists links to it. The trend shows recorded days only - a day without numbers is
 *  a gap, not a zero. */
export function ExecutiveDashboard({ data }: { data: ExecutiveDashboardData }) {
  const { t } = useI18n();
  const e = (key: string, params?: Record<string, string | number>) => t(`executiveDashboard.${key}`, params);
  const v = data.vulnerabilities;
  const u = data.updates;
  const link = (href: string, value: number, tone?: "bad" | "warn") => (
    <Link href={href} className="hover:underline">{tone && value > 0 ? <StateText tone={tone}>{formatNumber(value)}</StateText> : formatNumber(value)}</Link>
  );
  const recorded = data.trend_7d.days.filter((d) => d.nodes_seen !== null);

  return (
    <div className="space-y-14" data-testid="executive-dashboard">
      <Section title={e("fleet")} icon={Server}>
        <div className="grid gap-x-10 gap-y-9 xl:grid-cols-3">
          <FactGroup title={e("nodes")} items={[
            [e("total"), link("/nodes", data.nodes.total)],
            [e("online"), link("/nodes?status=online", data.nodes.online)],
            [e("away"), link("/nodes?status=away", data.nodes.away)],
            [e("offline"), link("/nodes?status=offline", data.nodes.offline, "bad")],
          ]} />
          <FactGroup title={e("vulnerabilities")} items={[
            [e("criticalCves"), link("/vulnerabilities?tab=nodes&severity=critical", v.critical, "bad")],
            [e("nodesWithCritical"), link("/vulnerabilities?tab=nodes&severity=critical", v.nodes_with_critical, "bad")],
            [e("highCves"), link("/vulnerabilities?tab=nodes&severity=high", v.high, "warn")],
            [e("mediumLow"), `${formatNumber(v.medium)} / ${formatNumber(v.low)}`],
            [e("affectedNodes"), link("/vulnerabilities?tab=nodes", v.affected_nodes)],
            [e("lastScan"), v.last_scan ? formatDateTime(v.last_scan) : e("never")],
          ]} />
          <FactGroup title={e("operations")} items={[
            [e("upToDate"), u ? link("/patches/updates", u.current) : e("computing"), e("upToDateHint")],
            [e("pendingUpdates"), u ? link("/patches/updates?pending=1", u.pending, "warn") : null],
            [e("securityUpdates"), u ? link("/patches/updates?security=1", u.security, "bad") : null],
            [e("patchCompliance"), data.kpis.patch_compliance_pct !== null ? `${data.kpis.patch_compliance_pct} %` : null, e("patchComplianceHint")],
            [e("activeAlerts"), link("/alerts", data.kpis.active_alerts, "bad")],
            [e("openFindings"), link("/security/findings?status=open", data.kpis.open_findings, "warn")],
          ]} />
        </div>
        {v.pending_nodes > 0 && (
          <p className="mt-3 text-xs text-muted-foreground">{e("pendingNodes", { count: v.pending_nodes })}</p>
        )}
      </Section>

      <Section title={e("trend")} icon={Activity}>
        {recorded.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="trend-empty">{e("trendNone")}</p>
        ) : (
          <>
            <p className="mb-3 text-sm text-muted-foreground">
              {data.trend_7d.since && recorded.length < data.trend_7d.days.length
                ? e("trendSince", { date: formatLocalDate(data.trend_7d.since) }) : e("trendHint")}
            </p>
            <div className="h-64" data-testid="trend-chart">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data.trend_7d.days.map((d) => ({ ...d, label: formatLocalDate(d.date) }))}
                  margin={{ top: 8, right: 24, bottom: 0, left: 0 }}>
                  <XAxis dataKey="label" fontSize={12} />
                  <YAxis allowDecimals={false} fontSize={12} />
                  {/* the theme's popover colours: readable in dark and light mode */}
                  <Tooltip contentStyle={{ background: "var(--popover)", color: "var(--popover-foreground)",
                    border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }}
                    labelStyle={{ color: "var(--popover-foreground)" }} />
                  {/* null = no numbers that day: a gap */}
                  <Line dataKey="nodes_seen" name={e("nodesSeen")} stroke="#22c55e" strokeWidth={2} connectNulls={false} />
                  <Line dataKey="critical_cves" name={e("criticalCves")} stroke="#ef4444" strokeWidth={2} connectNulls={false} />
                  <Line dataKey="alerts" name={e("alertsFired")} stroke="#f59e0b" strokeWidth={2} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </>
        )}
      </Section>

      <Section title={e("topVulnerabilities")} icon={Shield}
        action={<Link href="/vulnerabilities?tab=cves" className="text-xs text-primary hover:underline">{e("allCves")} →</Link>}>
        {data.top_vulnerabilities.length === 0 ? (
          <p className="text-sm text-muted-foreground">{e("noCves")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{e("cve")}</TableHead>
                <TableHead>{e("severity")}</TableHead>
                <TableHead>{e("cvss")}</TableHead>
                <TableHead>{e("software")}</TableHead>
                <TableHead className="text-right">{e("nodesColumn")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.top_vulnerabilities.map((c) => (
                <TableRow key={c.cve}>
                  <TableCell><Link href={`/vulnerabilities?cve=${encodeURIComponent(c.cve)}`} className="font-mono hover:underline">{c.cve}</Link></TableCell>
                  <TableCell><StateText tone={SEVERITY_TONE[c.severity]}>{e(`sev.${c.severity.toLowerCase()}`)}</StateText></TableCell>
                  <TableCell>{c.cvss_score ?? "-"}</TableCell>
                  <TableCell className="max-w-64 truncate">{c.software_name ?? "-"}</TableCell>
                  <TableCell className="text-right">{formatNumber(c.affected_nodes)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>

      <Section title={e("recentJobs")} icon={ListChecks}
        action={<Link href="/jobs" className="text-xs text-primary hover:underline">{e("allJobs")} →</Link>}>
        {data.recent_jobs.length === 0 ? (
          <p className="text-sm text-muted-foreground">{e("noJobs")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{e("job")}</TableHead>
                <TableHead>{e("state")}</TableHead>
                <TableHead className="text-right">{e("nodesColumn")}</TableHead>
                <TableHead>{e("created")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.recent_jobs.map((j) => (
                <TableRow key={j.id}>
                  <TableCell><Link href={`/jobs/${j.id}`} className="hover:underline">{j.name}</Link></TableCell>
                  <TableCell>{j.status}</TableCell>
                  <TableCell className="text-right">{formatNumber(j.node_count)}</TableCell>
                  <TableCell>{j.created_at ? formatDateTime(j.created_at) : "-"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>
    </div>
  );
}
