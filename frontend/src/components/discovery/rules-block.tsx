"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EXAMPLES } from "@/components/discovery/examples";
import { countKey } from "@/lib/plural";
import { BusyButton } from "@/components/ui/busy-button";

export type Rule = { id: string; origin: "shipped" | "admin"; enabled: boolean; priority: number; evidence: string;
  pattern: string; kind: string; confidence: string; name: string; osName: string | null; osProduct: string | null;
  osRelease: string | null };
export type Rules = { rules: Rule[]; kinds: string[]; evidence: string[] };
/** The device a rule is written for (opened from a row of Fleet -> Discovered) */
export type RuleDevice = { id: string; name: string; kind: string | null; evidence: { type: string; value: string }[] };
type Reach = { count: number; changing: number; rows: { id: string; name: string; kind: string }[] };
type Preview = { matches: { name: string; kind: string }[]; patternMatches: boolean | null; reach: Reach | null };

export const escapeRegex = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The editor's starting values: a new rule (from a row's evidence or empty), or a rule to edit or view */
export type Draft = { rule?: Rule; evidence?: string; sample?: string };

/**
 * The side panel of a classification rule: one field per line with a grey example, and a live preview - whether the
 * pattern matches the example, which rules match it now, and how many devices the rule would classify now (and how
 * many change kind) with the first of them. Admin rules are edited; shipped rules are shown and only switched off.
 */
export function RuleEditor({ open, draft, device, kinds, types, canEdit, onClose, onSaved }: {
  open: boolean; draft: Draft; device: RuleDevice | null; kinds: string[]; types: string[]; canEdit: boolean;
  onClose: () => void; onSaved: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const rule = draft.rule;
  const readOnly = !canEdit || rule?.origin === "shipped";
  const [evidence, setEvidence] = useState(rule?.evidence ?? draft.evidence ?? "ssh_banner");
  const [sample, setSample] = useState(draft.sample ?? "");
  const [pattern, setPattern] = useState(rule?.pattern ?? (draft.sample ? `^${escapeRegex(draft.sample)}$` : ""));
  const [kind, setKind] = useState(rule?.kind ?? "appliance");
  const [confidence, setConfidence] = useState(rule?.confidence ?? "high");
  const [name, setName] = useState(rule?.name ?? "");
  const [osName, setOsName] = useState(rule?.osName ?? "");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || (!sample && !pattern)) return;
    let current = true;
    const timer = setTimeout(async () => {
      const r = await apiClient.richPost<Preview>("/discovery/rules/test",
        { evidence, value: sample, pattern: pattern || null, kind }, { showErrorToast: false });
      if (current) setPreview(r && r.ok && r.data ? r.data : null);
    }, 300);
    return () => { current = false; clearTimeout(timer); };
  }, [open, evidence, sample, pattern, kind]);

  const save = async () => {
    const body = { evidence, pattern, kind, confidence, name, osName: osName || null, enabled: rule?.enabled ?? true,
      priority: rule?.priority ?? 100 };
    const result = await apiClient.request(rule ? `/discovery/rules/${rule.id}` : "/discovery/rules", {
      method: rule ? "PUT" : "POST", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body) });
    if (!result.ok) { setError(result.error); return; }
    await onSaved();
  };
  const field = (id: string) => `rule-${id}`;
  const title = rule ? (readOnly ? d("rules.view") : d("rules.edit")) : d("rules.add");

  return (
    <Sheet open={open} onOpenChange={(next) => { if (!next) onClose(); }}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-xl" data-testid="discovery-rule-panel">
        <SheetHeader>
          <SheetTitle>{title}</SheetTitle>
          <SheetDescription>{t("discovered.rules.note")}</SheetDescription>
        </SheetHeader>
        {device && <div className="mt-4 rounded-md border bg-muted/40 p-3 text-sm" data-testid="discovery-rule-device">
          <div className="font-medium">{d("rules.forDevice", { name: device.name })}</div>
          <div className="text-xs text-muted-foreground">{d("rules.deviceKind", { kind: d(`kinds.${device.kind ?? "unknown"}`) })}</div>
          {device.evidence.map((e) => <div key={`${e.type}:${e.value}`} className="mt-1 break-all font-mono text-xs">
            <span className="font-sans text-muted-foreground">{d(`evidenceType.${e.type}`)}: </span>{e.value}</div>)}
        </div>}
        <div className="mt-4 space-y-4">
          <FormField label={d("rules.evidence")} htmlFor={field("evidence")}>
            <select id={field("evidence")} className={`${SELECT_FIELD} w-full`} value={evidence} disabled={readOnly}
              onChange={(e) => setEvidence(e.target.value)}>
              {types.map((type) => <option key={type} value={type}>{d(`evidenceType.${type}`)}</option>)}
            </select>
          </FormField>
          <FormField label={d("rules.sample")} htmlFor={field("sample")} help={d("rules.sampleHelp")}>
            <Input id={field("sample")} value={sample} placeholder={EXAMPLES.ruleSample} onChange={(e) => setSample(e.target.value)} />
          </FormField>
          <FormField label={d("rules.pattern")} htmlFor={field("pattern")} help={d("rules.patternHelp")}>
            <Input id={field("pattern")} className="font-mono" value={pattern} placeholder={EXAMPLES.rulePattern} disabled={readOnly}
              onChange={(e) => setPattern(e.target.value)} />
          </FormField>
          <FormField label={d("kind")} htmlFor={field("kind")}>
            <select id={field("kind")} className={`${SELECT_FIELD} w-full`} value={kind} disabled={readOnly} onChange={(e) => setKind(e.target.value)}>
              {kinds.map((k) => <option key={k} value={k}>{d(`kinds.${k}`)}</option>)}
            </select>
          </FormField>
          <FormField label={d("rules.confidence")} htmlFor={field("confidence")}>
            <select id={field("confidence")} className={`${SELECT_FIELD} w-full`} value={confidence} disabled={readOnly}
              onChange={(e) => setConfidence(e.target.value)}>
              {["high", "medium", "low"].map((c) => <option key={c} value={c}>{d(`confidence.${c}`)}</option>)}
            </select>
          </FormField>
          <FormField label={d("rules.name")} htmlFor={field("name")}>
            <Input id={field("name")} value={name} placeholder={d("rules.namePlaceholder")} disabled={readOnly} onChange={(e) => setName(e.target.value)} />
          </FormField>
          <FormField label={d("rules.osName")} htmlFor={field("os")}>
            <Input id={field("os")} value={osName} placeholder={EXAMPLES.ruleOs} disabled={readOnly} onChange={(e) => setOsName(e.target.value)} />
          </FormField>
          {preview && <div className="space-y-1 text-sm" data-testid="discovery-rule-preview">
            {sample && preview.patternMatches === false && <p><StateText tone="warn">{d("rules.noMatch")}</StateText></p>}
            {sample && preview.patternMatches === true && <p><StateText tone="good">{d("rules.matches")}</StateText></p>}
            {sample && <p className="text-muted-foreground">{preview.matches.length
              ? d("rules.matchedBy", { rules: preview.matches.map((m) => `${m.name} (${d(`kinds.${m.kind}`)})`).join(", ") })
              : d("rules.matchedByNone")}</p>}
            {preview.reach === null && pattern && <p className="text-muted-foreground">{d("rules.reachUnknown")}</p>}
            {preview.reach && <div data-testid="discovery-rule-reach">
              <p>{d(countKey("rules.reach", preview.reach.count), { n: preview.reach.count, m: preview.reach.changing })}</p>
              <ul className="ml-4 list-disc text-xs text-muted-foreground">
                {preview.reach.rows.map((row) => <li key={row.id}>
                  <Link className="underline hover:text-foreground" href={`/discovered?row=${row.id}`}>{row.name}</Link>
                  {" "}({d(`kinds.${row.kind}`)})</li>)}
              </ul>
            </div>}
          </div>}
          {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
          <div className="flex gap-2">
            {!readOnly && <BusyButton disabled={!pattern.trim()} onAction={() => save()}>{rule ? d("rules.save") : d("rules.addButton")}</BusyButton>}
            <Button variant="outline" onClick={onClose}>{readOnly ? d("rules.close") : t("common.cancel")}</Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}

/** The rules grouped by evidence type, each group foldable; the full pattern on hover and in the panel */
export function RuleGroups({ rules, canEdit, search, onOpen, onChanged }: {
  rules: Rule[]; canEdit: boolean; search: string; onOpen: (rule: Rule) => void; onChanged: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const groups = useMemo(() => {
    const out = new Map<string, Rule[]>();
    for (const rule of rules) out.set(rule.evidence, [...(out.get(rule.evidence) ?? []), rule]);
    return [...out.entries()];
  }, [rules]);
  const toggle = async (rule: Rule) => {
    if (await apiClient.patch(`/discovery/rules/${rule.id}`, { enabled: !rule.enabled })) await onChanged();
  };
  const remove = async (rule: Rule) => {
    if (!(await confirm({ title: d("rules.confirmDelete", { name: rule.name || rule.pattern }), confirmLabel: t("common.delete"),
      tone: "danger", testId: "discovery-rule-delete-confirm" }))) return;
    if (await apiClient.delete(`/discovery/rules/${rule.id}`)) await onChanged();
  };
  if (!rules.length) return <p className="text-sm text-muted-foreground" data-testid="discovery-rules-empty">{d("rules.none")}</p>;
  return (
    <div className="space-y-3">
      {dialog}
      {groups.map(([type, list]) => (
        // a new search or filter unfolds the groups again (key), a group folded by hand stays folded until then
        <details key={`${type}:${search}`} open={Boolean(search) || list.some((r) => r.origin === "admin")} className="rounded-md border"
          data-testid={`discovery-rule-group-${type}`}>
          <summary className="cursor-pointer select-none px-3 py-2 text-sm font-medium">
            {d(`evidenceType.${type}`)} <span className="font-normal text-muted-foreground">
              {d(countKey("rules.groupCount", list.length), { n: list.length, admin: list.filter((r) => r.origin === "admin").length,
                off: list.filter((r) => !r.enabled).length })}</span>
          </summary>
          <Table>
            <TableHeader><TableRow>
              <TableHead>{d("rules.name")}</TableHead><TableHead>{d("rules.pattern")}</TableHead>
              <TableHead>{d("kind")}</TableHead><TableHead>{d("rules.origin")}</TableHead>
              <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {list.map((rule) => (
                <TableRow key={rule.id} data-testid={`discovery-rule-${rule.id}`} className={rule.enabled ? "" : "opacity-60"}>
                  <TableCell className="max-w-64 whitespace-normal">{rule.name || "-"}
                    {rule.osName && <div className="text-xs text-muted-foreground">{[rule.osName, rule.osRelease].filter(Boolean).join(" ")}</div>}</TableCell>
                  <TableCell className="max-w-80 truncate font-mono text-xs" title={rule.pattern}>{rule.pattern}</TableCell>
                  <TableCell>{d(`kinds.${rule.kind}`)} <span className="text-xs text-muted-foreground">{d(`confidence.${rule.confidence}`)}</span></TableCell>
                  <TableCell>{rule.origin === "admin" ? d("rules.admin") : d("rules.shipped")}
                    {!rule.enabled && <div className="text-xs text-muted-foreground">{d("rules.off")}</div>}</TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Button size="sm" variant="outline" onClick={() => onOpen(rule)}>
                        {canEdit && rule.origin === "admin" ? d("rules.edit") : d("rules.view")}</Button>
                      {canEdit && <BusyButton size="sm" variant="outline" onAction={() => toggle(rule)}>
                        {rule.enabled ? d("rules.switchOff") : d("rules.switchOn")}</BusyButton>}
                      {canEdit && rule.origin === "admin" && <BusyButton size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                        onAction={() => remove(rule)}>{t("common.delete")}</BusyButton>}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </details>
      ))}
    </div>
  );
}
