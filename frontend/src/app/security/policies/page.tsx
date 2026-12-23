"use client";
import { apiClient } from "@/lib/api-client";
import { useState, useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { Plus, Trash2 } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

interface Policy { id: string; name: string; description: string; version: number; definition: Record<string, unknown>; enabled: boolean; severity: string; created_at: string; }

const FIELD = "h-9 rounded-md border bg-background px-3 text-sm";
const SEVERITIES = ["critical", "high", "medium", "low", "info"] as const;
const SEVERITY_TEXT: Record<string, string> = {
  critical: "text-red-600 dark:text-red-500",
  high: "text-orange-600 dark:text-orange-500",
  medium: "text-amber-600 dark:text-amber-500",
};
const EMPTY = { name: "", description: "", severity: "medium", definition: "{}", enabled: true };

export default function PoliciesPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const [policies, setPolicies] = useState<Policy[] | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [formError, setFormError] = useState<string | null>(null);
  const { token } = useAuth();

  async function fetchPolicies() {
    const data = await apiClient.get<{ policies: Policy[] }>(`/security/policies`, { showErrorToast: false });
    setPolicies(data?.policies || []);
  }
  useEffect(() => { if (token) fetchPolicies(); }, [token]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    let definition: unknown;
    try { definition = JSON.parse(form.definition); } catch { setFormError(t("policiesPage.invalidJson")); return; }
    const res = await apiClient.richPost(`/security/policies`, { name: form.name, description: form.description, severity: form.severity, definition, enabled: form.enabled }, { showErrorToast: false });
    if (!res.ok) { setFormError(res.error || t("policiesPage.saveError")); return; }
    setShowCreate(false); setFormError(null); setForm(EMPTY); fetchPolicies();
  }

  async function togglePolicy(p: Policy) {
    await apiClient.put(`/security/policies/${p.id}`, { enabled: !p.enabled }, { showErrorToast: false });
    fetchPolicies();
  }

  async function deletePolicy(p: Policy) {
    if (!(await confirm({ title: t("policiesPage.confirmDelete", { name: p.name }), confirmLabel: t("common.delete"), tone: "danger",
      testId: "security-policy-delete-confirm" }))) return;
    await apiClient.delete(`/security/policies/${p.id}`, { showErrorToast: false });
    fetchPolicies();
  }

  const severityLabel = (s: string) => (SEVERITIES as readonly string[]).includes(s) ? t(`policiesPage.severity.${s}`) : s;

  return (
    <div className="p-6 space-y-10">
      {dialog}
      <PageHeader
        title={t("policiesPage.title")}
        description={t("policiesPage.description")}
        actions={<Button size="sm" variant="outline" onClick={() => setShowCreate((v) => !v)} aria-expanded={showCreate}><Plus aria-hidden="true" />{t("policiesPage.newPolicy")}</Button>}
      />

      {showCreate && (
        <Section title={t("policiesPage.newPolicy")}>
          <form onSubmit={handleSubmit} className="grid max-w-3xl gap-3 sm:grid-cols-2">
            <label className="grid gap-1 text-sm">{t("policiesPage.name")}
              <input required className={FIELD} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="grid gap-1 text-sm">{t("policiesPage.severityLabel")}
              <select className={FIELD} value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                {SEVERITIES.map((s) => <option key={s} value={s}>{severityLabel(s)}</option>)}
              </select></label>
            <label className="grid gap-1 text-sm sm:col-span-2">{t("policiesPage.descriptionLabel")}
              <input className={FIELD} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
            <label className="grid gap-1 text-sm sm:col-span-2">{t("policiesPage.definition")}
              <textarea rows={5} className="rounded-md border bg-background px-3 py-2 font-mono text-sm" value={form.definition} onChange={(e) => setForm({ ...form, definition: e.target.value })} /></label>
            {formError && <p role="alert" className="text-sm text-red-500 sm:col-span-2">{formError}</p>}
            <div className="flex gap-2 sm:col-span-2">
              <Button type="submit" size="sm">{t("common.create")}</Button>
              <Button type="button" size="sm" variant="outline" onClick={() => { setShowCreate(false); setFormError(null); }}>{t("common.cancel")}</Button>
            </div>
          </form>
        </Section>
      )}

      <Section title={t("policiesPage.listTitle", { count: policies?.length ?? 0 })}>
        {policies === null ? (
          <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        ) : policies.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("policiesPage.empty")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("policiesPage.name")}</TableHead>
                <TableHead>{t("policiesPage.severityLabel")}</TableHead>
                <TableHead>{t("policiesPage.state")}</TableHead>
                <TableHead className="text-right">{t("policiesPage.version")}</TableHead>
                <TableHead>{t("policiesPage.created")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {policies.map((p) => (
                <TableRow key={p.id} className="align-top">
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{p.name}</div>
                    {p.description && <div className="text-muted-foreground">{p.description}</div>}
                  </TableCell>
                  <TableCell><span className={SEVERITY_TEXT[p.severity] ?? ""}>{severityLabel(p.severity)}</span></TableCell>
                  <TableCell>{p.enabled
                    ? <span className="text-green-600 dark:text-green-500">{t("policiesPage.enabled")}</span>
                    : <span className="text-muted-foreground">{t("policiesPage.disabled")}</span>}</TableCell>
                  <TableCell className="text-right tabular-nums">{p.version}</TableCell>
                  <TableCell>{formatDateTime(p.created_at)}</TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Button size="sm" variant="outline" onClick={() => togglePolicy(p)}>{p.enabled ? t("policiesPage.disable") : t("policiesPage.enable")}</Button>
                      <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onAction={() => deletePolicy(p)} aria-label={t("policiesPage.deletePolicy", { name: p.name })}>
                        <Trash2 aria-hidden="true" />
                      </BusyButton>
                    </div>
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
