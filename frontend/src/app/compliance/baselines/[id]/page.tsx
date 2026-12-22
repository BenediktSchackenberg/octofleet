"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ArrowLeft, Play, Trash2, ShieldCheck, Zap } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { FactGroup, Section, StateText } from "@/components/ui/facts";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { BusyButton } from "@/components/ui/busy-button";

interface BaselineDetail {
  id: string; name: string; description: string; baseline_type: string; version: number;
  rules: any[]; assignments: any[]; created_at: string; updated_at: string;
}

interface Evaluation {
  id: string; node_id: string; evaluated_at: string; compliant: boolean;
  total_rules: number; passed: number; failed: number; skipped: number; details: any[];
}

const SEVERITY_KEYS = ["critical", "high", "medium", "low", "info"];
const TYPE_KEYS = ["software", "service", "registry", "firewall", "custom"];

export default function BaselineDetail() {
  const { t } = useI18n();
  const severityLabel = (s: string) => (SEVERITY_KEYS.includes(s) ? t(`compliance.severity.${s}`) : s);
  const typeLabel = (s: string) => (TYPE_KEYS.includes(s) ? t(`compliance.types.${s}`) : s);
  const params = useParams();
  const id = params.id as string;
  const [baseline, setBaseline] = useState<BaselineDetail | null>(null);
  const [evaluations, setEvaluations] = useState<Evaluation[]>([]);
  const [loading, setLoading] = useState(true);
  const [evaluating, setEvaluating] = useState(false);
  const [remediating, setRemediating] = useState(false);

  const fetchData = async () => {
    try {
      const [bRes, eRes] = await Promise.all([
        apiClient.get<BaselineDetail>(`/baselines/${id}`, { showErrorToast: false }),
        apiClient.get<Evaluation[]>(`/baselines/${id}/evaluations`, { showErrorToast: false }),
      ]);
      if (bRes) setBaseline(bRes);
      if (eRes) setEvaluations(eRes);
    } finally { setLoading(false); }
  };

  useEffect(() => { fetchData(); }, [id]);

  const evaluate = async () => {
    setEvaluating(true);
    try {
      await apiClient.post(`/baselines/${id}/evaluate`, {}, { showErrorToast: false });
      await fetchData();
    } finally { setEvaluating(false); }
  };

  const deleteRule = async (ruleId: string) => {
    await apiClient.delete(`/baselines/rules/${ruleId}`, { showErrorToast: false });
    await fetchData();
  };

  const remediateAll = async () => {
    setRemediating(true);
    try {
      await apiClient.post(`/baselines/${id}/remediate-all`, {}, { showErrorToast: false });
      await fetchData();
    } finally { setRemediating(false); }
  };

  if (loading) return <p className="p-6 text-sm text-muted-foreground">{t("common.loading")}</p>;
  if (!baseline) return <p className="p-6 text-sm text-muted-foreground">{t("baselineDetail.notFound")}</p>;

  const latestEvals = evaluations.slice(0, 20);
  const compliancePct = latestEvals.length > 0
    ? Math.round(latestEvals.filter((e) => e.compliant).length / latestEvals.length * 100) : 0;
  const SEV: Record<string, string> = { critical: "text-red-600 dark:text-red-500", high: "text-orange-600 dark:text-orange-500", medium: "text-amber-600 dark:text-amber-500" };

  return (
    <div className="p-6 space-y-10">
      <div className="space-y-2">
        <Link href="/compliance" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("compliance.back")}</Link>
        <PageHeader title={baseline.name} description={baseline.description || undefined}
          actions={<>
            <BusyButton size="sm" variant="outline" onAction={evaluate} disabled={evaluating}><Play aria-hidden="true" />{evaluating ? t("baselineDetail.evaluating") : t("baselineDetail.evaluate")}</BusyButton>
            <Button size="sm" variant="outline" onClick={remediateAll} disabled={remediating}><Zap aria-hidden="true" />{remediating ? t("baselineDetail.remediating") : t("baselineDetail.remediateAll")}</Button>
          </>} />
      </div>

      <Section title={t("compliance.compliance")} icon={ShieldCheck}>
        <div className="max-w-xl">
          <FactGroup title={t("compliance.compliance")} items={[
            [t("compliance.compliance"), <StateText tone={compliancePct >= 80 ? "good" : "bad"}>{compliancePct}%</StateText>],
            [t("compliance.columns.type"), typeLabel(baseline.baseline_type)],
            [t("compliance.columns.version"), String(baseline.version)],
            [t("compliance.columns.rules"), String(baseline.rules.length)],
            [t("compliance.columns.assignments"), String(baseline.assignments.length)],
          ]} />
        </div>
      </Section>

      {/* Rules */}
      <Section title={t("compliance.columns.rules")}>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("common.name")}</TableHead>
                <TableHead>{t("compliance.columns.type")}</TableHead>
                <TableHead>{t("baselineDetail.expected")}</TableHead>
                <TableHead>{t("compliance.columns.severity")}</TableHead>
                <TableHead>{t("common.actions")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {baseline.rules.map((r: any) => (
                <TableRow key={r.id}>
                  <TableCell>{r.rule_name}</TableCell>
                  <TableCell>{typeLabel(r.rule_type)}</TableCell>
                  <TableCell>{JSON.stringify(r.expected_value)}</TableCell>
                  <TableCell>
                    <span className={SEV[r.severity] ?? ""}>{severityLabel(r.severity)}</span>
                  </TableCell>
                  <TableCell>
                    <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onAction={() => deleteRule(r.id)} aria-label={t("common.delete")}><Trash2 aria-hidden="true" /></BusyButton>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
      </Section>

      {/* Evaluation History */}
      <Section title={t("baselineDetail.history")}>
          {evaluations.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("baselineDetail.noEvaluations")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("compliance.columns.node")}</TableHead>
                  <TableHead>{t("baselineDetail.date")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                  <TableHead>{t("baselineDetail.passed")}</TableHead>
                  <TableHead>{t("baselineDetail.failed")}</TableHead>
                  <TableHead>{t("baselineDetail.skipped")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {evaluations.map((ev) => (
                  <TableRow key={ev.id}>
                    <TableCell>{ev.node_id?.toString().slice(0, 8)}...</TableCell>
                    <TableCell>{formatDateTime(ev.evaluated_at)}</TableCell>
                    <TableCell>
                      {ev.compliant
                        ? <StateText tone="good">{t("baselineDetail.compliant")}</StateText>
                        : <StateText tone="bad">{t("baselineDetail.nonCompliant")}</StateText>}
                    </TableCell>
                    <TableCell className="tabular-nums">{ev.passed}</TableCell>
                    <TableCell className="tabular-nums">{ev.failed}</TableCell>
                    <TableCell className="tabular-nums text-muted-foreground">{ev.skipped}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
      </Section>
    </div>
  );
}
