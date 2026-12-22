"use client";

import { useState, useEffect } from "react";
import { Plus, Play, Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

interface Rule {
  id: string;
  name: string;
  description?: string;
  ruleType: string;
  severity: string;
  enabled: boolean;
  cooldownSeconds: number;
  conditions: unknown;
}

const EMPTY = { name: "", description: "", ruleType: "threshold", severity: "medium", enabled: true, cooldownSeconds: 300, conditions: "{}", actions: "[]" };
const FIELD = "h-9 rounded-md border bg-background px-3 text-sm";
const SEVERITIES = ["critical", "high", "medium", "low"] as const;
const RULE_TYPES = ["threshold", "pattern", "time"] as const;
const SEVERITY_TEXT: Record<string, string> = {
  critical: "text-red-600 dark:text-red-500",
  high: "text-orange-600 dark:text-orange-500",
  medium: "text-amber-600 dark:text-amber-500",
  low: "text-muted-foreground",
};

export default function RulesPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [formError, setFormError] = useState<string | null>(null);
  const [evalResult, setEvalResult] = useState<{ evaluated: number; findingsCreated: number } | null>(null);

  const load = () => apiClient.get<{ rules: Rule[] }>(`/security/rules`, { showErrorToast: false })
    .then((d) => setRules(d?.rules || [])).catch(() => setRules([]));

  useEffect(() => { load(); }, []);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    let conditions: unknown, actions: unknown;
    try {
      conditions = JSON.parse(form.conditions);
      actions = JSON.parse(form.actions);
    } catch {
      setFormError(t("rulesPage.invalidJson"));
      return;
    }
    const res = await apiClient.richPost(`/security/rules`, { ...form, conditions, actions }, { showErrorToast: false });
    if (!res.ok) { setFormError(res.error || t("rulesPage.saveError")); return; }
    setShowForm(false);
    setFormError(null);
    setForm(EMPTY);
    load();
  };

  const deleteRule = async (rule: Rule) => {
    if (!(await confirm({ title: t("rulesPage.confirmDelete", { name: rule.name }), confirmLabel: t("common.delete"), tone: "danger",
      testId: "security-rule-delete-confirm" }))) return;
    await apiClient.delete(`/security/rules/${rule.id}`, { showErrorToast: false });
    load();
  };

  const evaluate = async () => {
    const res = await apiClient.post<{ evaluated: number; findingsCreated: number }>(`/security/rules/evaluate`, {}, { showErrorToast: false });
    setEvalResult(res ?? null);
  };

  const severityLabel = (s: string) => (SEVERITIES as readonly string[]).includes(s) ? t(`rulesPage.severity.${s}`) : s;
  const typeLabel = (s: string) => (RULE_TYPES as readonly string[]).includes(s) ? t(`rulesPage.type.${s}`) : s;

  return (
    <div className="p-6 space-y-10">
      {dialog}
      <PageHeader
        title={t("rulesPage.title")}
        description={t("rulesPage.description")}
        actions={<>
          <BusyButton size="sm" variant="outline" onAction={evaluate}><Play aria-hidden="true" />{t("rulesPage.evaluate")}</BusyButton>
          <Button size="sm" variant="outline" onClick={() => setShowForm((v) => !v)} aria-expanded={showForm}><Plus aria-hidden="true" />{t("rulesPage.newRule")}</Button>
        </>}
      />

      {evalResult && (
        <p role="status" className="text-sm">{t("rulesPage.evaluated", { rules: evalResult.evaluated, findings: evalResult.findingsCreated })}</p>
      )}

      {showForm && (
        <Section title={t("rulesPage.newRule")}>
          <form onSubmit={save} className="grid max-w-3xl gap-3 sm:grid-cols-2">
            <label className="grid gap-1 text-sm">{t("rulesPage.name")}
              <input required className={FIELD} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="grid gap-1 text-sm">{t("rulesPage.typeLabel")}
              <select className={FIELD} value={form.ruleType} onChange={(e) => setForm({ ...form, ruleType: e.target.value })}>
                {RULE_TYPES.map((v) => <option key={v} value={v}>{typeLabel(v)}</option>)}
              </select></label>
            <label className="grid gap-1 text-sm sm:col-span-2">{t("rulesPage.descriptionLabel")}
              <input className={FIELD} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
            <label className="grid gap-1 text-sm">{t("rulesPage.severityLabel")}
              <select className={FIELD} value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                {SEVERITIES.map((v) => <option key={v} value={v}>{severityLabel(v)}</option>)}
              </select></label>
            <label className="grid gap-1 text-sm">{t("rulesPage.cooldown")}
              <input type="number" min={0} className={FIELD} value={form.cooldownSeconds} onChange={(e) => setForm({ ...form, cooldownSeconds: parseInt(e.target.value) || 0 })} /></label>
            <label className="grid gap-1 text-sm sm:col-span-2">{t("rulesPage.conditions")}
              <textarea className="h-24 rounded-md border bg-background px-3 py-2 font-mono text-sm" value={form.conditions}
                placeholder='{"eventType":"file.deleted","threshold":100,"timeWindowSeconds":600}' /* i18n-ignore */
                onChange={(e) => setForm({ ...form, conditions: e.target.value })} /></label>
            <label className="grid gap-1 text-sm sm:col-span-2">{t("rulesPage.actions")}
              <textarea className="h-16 rounded-md border bg-background px-3 py-2 font-mono text-sm" value={form.actions}
                placeholder='[{"type":"create_finding","title":"Mass deletion detected"}]' /* i18n-ignore */
                onChange={(e) => setForm({ ...form, actions: e.target.value })} /></label>
            {formError && <p role="alert" className="text-sm text-red-500 sm:col-span-2">{formError}</p>}
            <div className="flex gap-2 sm:col-span-2">
              <Button type="submit" size="sm">{t("common.save")}</Button>
              <Button type="button" size="sm" variant="outline" onClick={() => { setShowForm(false); setFormError(null); }}>{t("common.cancel")}</Button>
            </div>
          </form>
        </Section>
      )}

      <Section title={t("rulesPage.listTitle", { count: rules?.length ?? 0 })}>
        {rules === null ? (
          <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        ) : rules.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("rulesPage.empty")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("rulesPage.name")}</TableHead>
                <TableHead>{t("rulesPage.typeLabel")}</TableHead>
                <TableHead>{t("rulesPage.severityLabel")}</TableHead>
                <TableHead>{t("rulesPage.state")}</TableHead>
                <TableHead>{t("rulesPage.conditions")}</TableHead>
                <TableHead className="text-right">{t("rulesPage.cooldown")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rules.map((r) => (
                <TableRow key={r.id} className="align-top">
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{r.name}</div>
                    {r.description && <div className="text-muted-foreground">{r.description}</div>}
                  </TableCell>
                  <TableCell>{typeLabel(r.ruleType)}</TableCell>
                  <TableCell><span className={SEVERITY_TEXT[r.severity] ?? ""}>{severityLabel(r.severity)}</span></TableCell>
                  <TableCell>{r.enabled
                    ? <span className="text-green-600 dark:text-green-500">{t("rulesPage.active")}</span>
                    : <span className="text-muted-foreground">{t("rulesPage.disabled")}</span>}</TableCell>
                  <TableCell className="max-w-sm truncate font-mono text-xs" title={JSON.stringify(r.conditions)}>{JSON.stringify(r.conditions)}</TableCell>
                  <TableCell className="text-right tabular-nums">{t("rulesPage.seconds", { n: r.cooldownSeconds })}</TableCell>
                  <TableCell className="text-right">
                    <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onAction={() => deleteRule(r)} aria-label={t("rulesPage.deleteRule", { name: r.name })}>
                      <Trash2 aria-hidden="true" />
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
