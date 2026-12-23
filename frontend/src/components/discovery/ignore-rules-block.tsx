"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatNumber } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EXAMPLES } from "@/components/discovery/examples";
import { KINDS } from "./kinds";
import { countKey } from "@/lib/plural";
import { BusyButton } from "@/components/ui/busy-button";

export type IgnoreRule = { id: string; name: string; enabled: boolean; cidr: string | null; namePattern: string | null;
  kind: string | null; source: string | null; hides?: number };
export type IgnoreDraft = { rule?: IgnoreRule; cidr?: string; namePattern?: string; kind?: string; source?: string; device?: string };
type Preview = { count: number; rows: { key: string; name: string; kind: string; source: string }[] };

export const IGNORE_SOURCES = ["ad", "neighbor", "probe", "pxe", "manual"];

/** A rule's conditions in words */
export function useConditions() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  return (rule: Pick<IgnoreRule, "cidr" | "namePattern" | "kind" | "source">) => [
    rule.cidr && d("ignoreRules.inSubnet", { cidr: rule.cidr }),
    rule.namePattern && d("ignoreRules.named", { pattern: rule.namePattern }),
    rule.kind && d("ignoreRules.ofKind", { kind: d(`kinds.${rule.kind}`) }),
    rule.source && d("ignoreRules.fromSource", { source: d(`sources.${rule.source}`) }),
  ].filter(Boolean).join(", ");
}

/**
 * The side panel of an ignore rule: one field per line with a grey example, and before it is saved the devices it
 * would hide now (count and the first rows). Opened from a row of Fleet -> Discovered, it starts from that row.
 */
export function IgnoreRuleEditor({ draft, onClose, onSaved }: { draft: IgnoreDraft; onClose: () => void; onSaved: () => void }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const rule = draft.rule;
  const [name, setName] = useState(rule?.name ?? "");
  const [cidr, setCidr] = useState(rule?.cidr ?? draft.cidr ?? "");
  const [pattern, setPattern] = useState(rule?.namePattern ?? draft.namePattern ?? "");
  const [kind, setKind] = useState(rule?.kind ?? draft.kind ?? "");
  const [source, setSource] = useState(rule?.source ?? draft.source ?? "");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const body = { name, cidr: cidr.trim() || null, namePattern: pattern.trim() || null, kind: kind || null, source: source || null,
    enabled: rule?.enabled ?? true };
  const any = Boolean(body.cidr || body.namePattern || body.kind || body.source);
  const key = JSON.stringify(body);

  useEffect(() => {
    if (!any) return;
    let current = true;
    const timer = setTimeout(async () => {
      const r = await apiClient.richPost<Preview>("/discovery/ignore-rules/preview", JSON.parse(key), { showErrorToast: false });
      if (!current) return;
      setPreview(r && r.ok && r.data ? r.data : null);
      setError(r && !r.ok ? r.error : null);
    }, 300);
    return () => { current = false; clearTimeout(timer); };
  }, [key, any]);

  const save = async () => {
    const result = await apiClient.request(rule ? `/discovery/ignore-rules/${rule.id}` : "/discovery/ignore-rules", {
      method: rule ? "PUT" : "POST", showErrorToast: false, headers: { "Content-Type": "application/json" }, body: key });
    if (!result.ok) { setError(result.error); return; }
    onSaved();
  };
  return (
    <Sheet open onOpenChange={(next) => { if (!next) onClose(); }}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-xl" data-testid="discovery-ignore-panel">
        <SheetHeader>
          <SheetTitle>{rule ? d("ignoreRules.edit") : d("ignoreRules.add")}</SheetTitle>
          <SheetDescription>{d("ignoreRules.note")}</SheetDescription>
        </SheetHeader>
        {draft.device && <p className="mt-4 rounded-md border bg-muted/40 p-3 text-sm" data-testid="discovery-ignore-device">
          {d("ignoreRules.fromDevice", { name: draft.device })}</p>}
        <div className="mt-4 space-y-4">
          <FormField label={d("ignoreRules.name")} htmlFor="ignore-rule-name">
            <Input id="ignore-rule-name" value={name} placeholder={d("ignoreRules.namePlaceholder")} onChange={(e) => setName(e.target.value)} />
          </FormField>
          <FormField label={d("ignoreRules.cidr")} htmlFor="ignore-rule-cidr" help={d("ignoreRules.cidrHelp")}>
            <Input id="ignore-rule-cidr" value={cidr} placeholder={EXAMPLES.ignoreCidr} onChange={(e) => setCidr(e.target.value)} />
          </FormField>
          <FormField label={d("ignoreRules.pattern")} htmlFor="ignore-rule-pattern" help={d("ignoreRules.patternHelp")}>
            <Input id="ignore-rule-pattern" value={pattern} placeholder={EXAMPLES.ignorePattern} onChange={(e) => setPattern(e.target.value)} />
          </FormField>
          <FormField label={d("kind")} htmlFor="ignore-rule-kind">
            <select id="ignore-rule-kind" className={`${SELECT_FIELD} w-full`} value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">{d("ignoreRules.anyKind")}</option>
              {KINDS.map((k) => <option key={k} value={k}>{d(`kinds.${k}`)}</option>)}
            </select>
          </FormField>
          <FormField label={d("source")} htmlFor="ignore-rule-source">
            <select id="ignore-rule-source" className={`${SELECT_FIELD} w-full`} value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="">{d("ignoreRules.anySource")}</option>
              {IGNORE_SOURCES.map((s) => <option key={s} value={s}>{d(`sources.${s}`)}</option>)}
            </select>
          </FormField>
          {!any && <p className="text-sm text-muted-foreground">{d("ignoreRules.needCondition")}</p>}
          {any && preview && <div className="text-sm" data-testid="discovery-ignore-preview">
            <p>{d(countKey("ignoreRules.wouldHide", preview.count), { n: formatNumber(preview.count) })}</p>
            <ul className="ml-4 list-disc text-xs text-muted-foreground">
              {preview.rows.map((row) => <li key={row.key}>{row.name} ({d(`kinds.${row.kind}`)}, {d(`sources.${row.source}`)})</li>)}
            </ul>
          </div>}
          {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
          <div className="flex gap-2">
            <BusyButton disabled={!any} onAction={() => save()}>{rule ? d("rules.save") : d("ignoreRules.addButton")}</BusyButton>
            <Button variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

/** The ignore rules, each with "hides N devices now" (a link to those rows) */
export function IgnoreRuleList({ rules, canEdit, onEdit, onChanged }: { rules: IgnoreRule[]; canEdit: boolean;
  onEdit: (rule: IgnoreRule) => void; onChanged: () => void }) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const conditions = useConditions();
  const toggle = async (rule: IgnoreRule) => {
    const { hides: _hides, ...body } = rule;
    void _hides;
    if (await apiClient.put(`/discovery/ignore-rules/${rule.id}`, { ...body, enabled: !rule.enabled })) onChanged();
  };
  const remove = async (rule: IgnoreRule) => {
    if (!(await confirm({ title: d("ignoreRules.confirmDelete", { name: rule.name || d("ignoreRules.unnamed") }),
      confirmLabel: t("common.delete"), tone: "danger", testId: "discovery-ignore-rule-delete-confirm" }))) return;
    if (await apiClient.delete(`/discovery/ignore-rules/${rule.id}`)) onChanged();
  };
  if (!rules.length) return <p className="text-sm text-muted-foreground" data-testid="discovery-ignore-rules-empty">{d("ignoreRules.none")}</p>;
  return (
    <>
      {dialog}
      <Table>
        <TableHeader><TableRow>
          <TableHead>{d("ignoreRules.name")}</TableHead><TableHead>{d("ignoreRules.conditions")}</TableHead>
          <TableHead>{d("ignoreRules.hidesColumn")}</TableHead>
          <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {rules.map((rule) => (
            <TableRow key={rule.id} data-testid={`discovery-ignore-rule-${rule.id}`} className={rule.enabled ? "" : "opacity-60"}>
              <TableCell>{rule.name || d("ignoreRules.unnamed")}
                {!rule.enabled && <div className="text-xs text-muted-foreground">{d("rules.off")}</div>}</TableCell>
              <TableCell className="whitespace-normal">{conditions(rule)}</TableCell>
              <TableCell data-testid="discovery-ignore-hides">{rule.enabled
                ? <Link className="underline hover:text-foreground" href={`/discovered?view=ignored&ignore_rule=${rule.id}`}>
                    {d(countKey("ignoreRules.hides", rule.hides ?? 0), { n: formatNumber(rule.hides ?? 0) })}</Link>
                : <span className="text-muted-foreground">-</span>}</TableCell>
              <TableCell className="text-right">
                {canEdit && <div className="flex justify-end gap-2">
                  <Button size="sm" variant="outline" onClick={() => onEdit(rule)}>{d("rules.edit")}</Button>
                  <BusyButton size="sm" variant="outline" onAction={() => toggle(rule)}>{rule.enabled ? d("rules.switchOff") : d("rules.switchOn")}</BusyButton>
                  <BusyButton size="sm" variant="outline" className="text-red-600 dark:text-red-500" onAction={() => remove(rule)}>{t("common.delete")}</BusyButton>
                </div>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </>
  );
}
