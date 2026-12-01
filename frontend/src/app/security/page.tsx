"use client";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from "react";
import Link from "next/link";

import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { Activity, AlertTriangle, ChevronRight, Database, Eye, Settings, ShieldAlert, Wrench } from "lucide-react";
import { formatNumber } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

interface DashboardData {
  findings_by_severity: { severity: string; status: string; count: number }[];
  events_24h: number;
  file_events_24h: number;
  active_monitoring: number;
  top_event_types: { event_type: string; count: number }[];
}

const SEVERITIES = ["critical", "high", "medium", "low", "info"] as const;
const SEVERITY_TEXT: Record<string, string> = {
  critical: "text-red-600 dark:text-red-500",
  high: "text-orange-600 dark:text-orange-500",
  medium: "text-amber-600 dark:text-amber-500",
};

export default function SecurityPage() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState(false);
  const { token } = useAuth();
  const { t } = useI18n();

  useEffect(() => {
    if (!token) return;
    apiClient.get<DashboardData>(`/security/dashboard`, { showErrorToast: false })
      .then((d) => d ? setData(d) : setError(true))
      .catch(() => setError(true));
  }, [token]);

  const bySeverity = (sev: string, status?: string) => (data?.findings_by_severity ?? [])
    .filter((f) => f.severity === sev && (!status || f.status === status))
    .reduce((sum, f) => sum + f.count, 0);
  const findingsTotal = data?.findings_by_severity?.reduce((sum, f) => sum + f.count, 0) || 0;
  const openFindings = data?.findings_by_severity?.filter((f) => f.status === "open").reduce((sum, f) => sum + f.count, 0) || 0;

  // a count that has a list is a link to it
  const countLink = (n: number, href: string, tone?: string) => n > 0
    ? <Link href={href} className={`hover:underline ${tone ?? ""}`}>{formatNumber(n)}</Link>
    : <span className="text-muted-foreground">0</span>;

  const links = [
    { href: "/security/profiles", icon: Eye, title: t("securityOverview.profiles"), text: t("securityOverview.profilesText") },
    { href: "/security/rules", icon: Settings, title: t("securityOverview.rules"), text: t("securityOverview.rulesText") },
    { href: "/remediation", icon: Wrench, title: t("securityOverview.remediation"), text: t("securityOverview.remediationText") },
    { href: "/settings/retention", icon: Database, title: t("securityOverview.retention"), text: t("securityOverview.retentionText") },
  ];

  return (
    <div className="p-6 space-y-10">
      <PageHeader title={t("securityOverview.title")} description={t("securityOverview.description")} />

      {error ? (
        <p role="alert" className="text-sm text-red-500">{t("securityOverview.loadError")}</p>
      ) : !data ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : (
        <>
          <Section title={t("securityOverview.findingsTitle")} icon={ShieldAlert}
            action={<Link href="/security/findings" className="text-sm text-primary hover:underline">{t("securityOverview.allFindings")}</Link>}>
            {findingsTotal === 0 ? (
              <p className="text-sm text-muted-foreground">{t("securityOverview.noFindings")}</p>
            ) : (
              <FactGroups>
                <FactGroup title={t("securityOverview.openBySeverity")} items={SEVERITIES.map((sev): [string, React.ReactNode] => [
                  t(`securityOverview.severity.${sev}`),
                  countLink(bySeverity(sev, "open"), `/security/findings?severity=${sev}&status=open`, SEVERITY_TEXT[sev]),
                ])} />
                <FactGroup title={t("securityOverview.state")} items={[
                  [t("securityOverview.open"), countLink(openFindings, "/security/findings?status=open")],
                  [t("securityOverview.total"), formatNumber(findingsTotal)],
                ]} />
              </FactGroups>
            )}
          </Section>

          <Section title={t("securityOverview.activityTitle")} icon={Activity}>
            <FactGroups>
              <FactGroup title={t("securityOverview.last24h")} items={[
                [t("securityOverview.securityEvents"), countLink(data.events_24h ?? 0, "/events")],
                [t("securityOverview.fileEvents"), countLink(data.file_events_24h ?? 0, "/events?source=file")],
                [t("securityOverview.activeMonitoring"), countLink(data.active_monitoring ?? 0, "/security/profiles"), t("securityOverview.activeMonitoringHint")],
              ]} />
              <div className="min-w-0">
                <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("securityOverview.topTypes")}</h3>
                {(data.top_event_types ?? []).length === 0 ? (
                  <p className="text-sm text-muted-foreground">{t("securityOverview.noEvents")}</p>
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t("securityOverview.eventType")}</TableHead>
                        <TableHead className="text-right">{t("securityOverview.count")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {data.top_event_types.map((evt) => (
                        <TableRow key={evt.event_type}>
                          <TableCell className="font-mono">{evt.event_type}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatNumber(evt.count)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
            </FactGroups>
          </Section>

          <Section title={t("securityOverview.configureTitle")} icon={AlertTriangle}>
            <ul className="divide-y border-y">
              {links.map(({ href, icon: Icon, title, text }) => (
                <li key={href}>
                  <Link href={href} className="group flex items-center gap-3 py-2 text-sm hover:bg-muted/40">
                    <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                    <span className="font-medium">{title}</span>
                    <span className="text-muted-foreground">{text}</span>
                    <ChevronRight className="ml-auto h-4 w-4 text-muted-foreground group-hover:text-foreground" aria-hidden="true" />
                  </Link>
                </li>
              ))}
            </ul>
          </Section>
        </>
      )}
    </div>
  );
}
