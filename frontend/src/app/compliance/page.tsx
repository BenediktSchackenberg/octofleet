"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { apiClient } from "@/lib/api-client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Shield, ShieldCheck, Plus, Play } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { FactGroup, FactGroups, Section, StateText } from "@/components/ui/facts";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { formatDateTime, formatLocalDate } from "@/lib/format";
import { BusyButton } from "@/components/ui/busy-button";

interface Baseline {
  id: string;
  name: string;
  description: string;
  baseline_type: string;
  version: number;
  enabled: boolean;
  rule_count: number;
  assignment_count: number;
  created_at: string;
}

interface DriftSummary {
  total_baselines: number;
  compliance_pct: number;
  total_open_drifts: number;
  drifts_by_severity: Record<string, number>;
  top_noncompliant_nodes: { node_id: string; drift_count: number }[];
  last_evaluation: string | null;
}

interface TrendPoint {
  date: string;
  total: number;
  compliant: number;
  pct: number;
}

const SEVERITY_KEYS = ["critical", "high", "medium", "low", "info"];
const TYPE_KEYS = ["software", "service", "registry", "firewall", "custom"];

export default function ComplianceDashboard() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write"); // evaluate and create baselines
  const severityLabel = (s: string) => (SEVERITY_KEYS.includes(s) ? t(`compliance.severity.${s}`) : s);
  const typeLabel = (s: string) => (TYPE_KEYS.includes(s) ? t(`compliance.types.${s}`) : s);
  const [baselines, setBaselines] = useState<Baseline[]>([]);
  const [summary, setSummary] = useState<DriftSummary | null>(null);
  const [trends, setTrends] = useState<TrendPoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [evaluating, setEvaluating] = useState<string | null>(null);

  const fetchData = async () => {
    try {
      const [bRes, sRes, tRes] = await Promise.all([
        apiClient.get<Baseline[]>(`/baselines`, { showErrorToast: false }),
        apiClient.get<DriftSummary>(`/baselines/drift/summary`, { showErrorToast: false }),
        apiClient.get<TrendPoint[]>(`/baselines/compliance/trends`, { showErrorToast: false }),
      ]);
      if (bRes) setBaselines(bRes);
      if (sRes) setSummary(sRes);
      if (tRes) setTrends(tRes);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { fetchData(); }, []);

  const evaluateBaseline = async (id: string) => {
    setEvaluating(id);
    try {
      await apiClient.post(`/baselines/${id}/evaluate`, {}, { showErrorToast: false });
      await fetchData();
    } finally {
      setEvaluating(null);
    }
  };

  const evaluateAll = async () => {
    setEvaluating("all");
    try {
      for (const b of baselines) {
        await apiClient.post(`/baselines/${b.id}/evaluate`, {}, { showErrorToast: false });
      }
      await fetchData();
    } finally {
      setEvaluating(null);
    }
  };

  if (loading) {
    return (
      <div className="p-6">
        <PageHeader title={t("complianceDashboard.title")} />
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      </div>
    );
  }

  const SEVERITY_TEXT: Record<string, string> = {
    critical: "text-red-600 dark:text-red-500", high: "text-orange-600 dark:text-orange-500", medium: "text-amber-600 dark:text-amber-500",
  };
  const pct = summary?.compliance_pct ?? 0;
  const drifts = summary?.drifts_by_severity ?? {};
  const driftRows = SEVERITY_KEYS.filter((s) => (drifts[s] ?? 0) > 0).map((s): [string, React.ReactNode] => [
    severityLabel(s), <span className={SEVERITY_TEXT[s] ?? ""}>{drifts[s]}</span>,
  ]);

  return (
    <div className="p-6 space-y-10">
      <PageHeader
        title={t("complianceDashboard.title")}
        description={t("complianceDashboard.description")}
        actions={canEdit ? <>
          <BusyButton size="sm" variant="outline" onAction={evaluateAll} disabled={!!evaluating || baselines.length === 0}>
            <Play aria-hidden="true" />{evaluating === "all" ? t("complianceDashboard.evaluating") : t("complianceDashboard.evaluateAll")}
          </BusyButton>
          <Button size="sm" variant="outline" asChild>
            <Link href="/compliance/baselines/new"><Plus aria-hidden="true" />{t("complianceDashboard.createBaseline")}</Link>
          </Button>
        </> : undefined}
      />

      {/* The fleet's state once: compliance and open drifts as facts, the trend below them */}
      <Section title={t("compliance.compliance")} icon={Shield}
        action={<Link href="/compliance/drift" className="text-sm text-primary hover:underline">{t("complianceDashboard.viewDrift")} →</Link>}>
        <FactGroups>
          <FactGroup title={t("complianceDashboard.baselines")} items={[
            [t("complianceDashboard.totalBaselines"), String(summary?.total_baselines ?? 0)],
            [t("compliance.compliance"), <StateText tone={pct >= 80 ? "good" : pct >= 50 ? "warn" : "bad"}>{pct}%</StateText>],
            [t("complianceDashboard.lastEvaluation"), summary?.last_evaluation ? formatDateTime(summary.last_evaluation) : t("time.never")],
          ]} />
          <FactGroup title={t("complianceDashboard.openDrifts")} items={driftRows.length ? [
            ...driftRows,
            [t("complianceDashboard.allOpen"), <Link href="/compliance/drift" className="hover:underline">{summary?.total_open_drifts ?? 0}</Link>],
          ] : [[t("complianceDashboard.allOpen"), "0"]]} />
        </FactGroups>

        {trends.length > 0 && (
          <div className="mt-10">
            <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("complianceDashboard.trend")}</h3>
            <div className="flex h-32 items-end gap-1 border-b">
              {trends.map((point, i) => (
                <div key={i} className="flex flex-1 flex-col items-center gap-1" title={`${formatLocalDate(point.date)}: ${point.pct}% (${point.compliant}/${point.total})`}>
                  <div className={`w-full rounded-t ${point.pct >= 80 ? "bg-green-500" : point.pct >= 50 ? "bg-amber-500" : "bg-red-500"}`}
                    style={{ height: `${Math.max(4, point.pct * 1.2)}px` }} />
                </div>
              ))}
            </div>
            <div className="mt-1 flex justify-between text-xs text-muted-foreground">
              <span>{formatLocalDate(trends[0].date)}</span>
              <span>{formatLocalDate(trends[trends.length - 1].date)}</span>
            </div>
          </div>
        )}
      </Section>

      <Section title={t("complianceDashboard.baselinesCount", { count: baselines.length })} icon={ShieldCheck}>
        {baselines.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("complianceDashboard.noBaselines")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("common.name")}</TableHead>
                <TableHead>{t("compliance.columns.type")}</TableHead>
                <TableHead className="text-right">{t("compliance.columns.rules")}</TableHead>
                <TableHead className="text-right">{t("compliance.columns.assignments")}</TableHead>
                <TableHead className="text-right">{t("compliance.columns.version")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {baselines.map((b) => (
                <TableRow key={b.id} className="align-top">
                  <TableCell className="whitespace-normal">
                    <Link href={`/compliance/baselines/${b.id}`} className="font-medium text-primary hover:underline">{b.name}</Link>
                    {b.description && <div className="text-muted-foreground">{b.description}</div>}
                  </TableCell>
                  <TableCell>{typeLabel(b.baseline_type)}</TableCell>
                  <TableCell className="text-right tabular-nums">{b.rule_count}</TableCell>
                  <TableCell className="text-right tabular-nums">{b.assignment_count}</TableCell>
                  <TableCell className="text-right tabular-nums">{b.version}</TableCell>
                  <TableCell className="text-right">
                    <BusyButton size="sm" variant="outline" onAction={() => evaluateBaseline(b.id)} disabled={!!evaluating}>
                      {evaluating === b.id ? t("complianceDashboard.evaluating") : t("complianceDashboard.evaluate")}
                    </BusyButton>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Section>
    </div>
  );
}
