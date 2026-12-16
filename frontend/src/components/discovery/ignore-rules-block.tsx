"use client";

import { useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadedList, type Loaded } from "@/components/discovery/loaded";
import { SUBHEADING } from "@/components/discovery/accounts-block";
import { EXAMPLES } from "@/components/discovery/examples";

export type IgnoreRule = { id: string; name: string; enabled: boolean; cidr: string | null; namePattern: string | null;
  kind: string | null; source: string | null };

const KINDS = ["linux", "windows", "storage", "appliance", "switch", "printer", "bmc", "hypervisor", "vm", "unknown"];
const SOURCES = ["ad", "neighbor", "probe", "pxe", "manual"];

/**
 * Settings -> Discovery -> Ignore rules: rows of Fleet -> Discovered that match every condition of a rule (subnet,
 * name pattern, kind, source) count as ignored - hidden unless "Show ignored", where they name the rule.
 */
export function IgnoreRulesBlock({ rules, canEdit, onChanged }: { rules: Loaded<{ rules: IgnoreRule[] }>; canEdit: boolean;
  onChanged: () => void | Promise<void> }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const [name, setName] = useState("");
  const [cidr, setCidr] = useState("");
  const [pattern, setPattern] = useState("");
  const [kind, setKind] = useState("");
  const [source, setSource] = useState("");
  const any = Boolean(cidr.trim() || pattern.trim() || kind || source);

  const add = async () => {
    if (await apiClient.post("/discovery/ignore-rules", { name, cidr: cidr || null, namePattern: pattern || null,
      kind: kind || null, source: source || null })) {
      setName(""); setCidr(""); setPattern(""); setKind(""); setSource("");
      await onChanged();
    }
  };
  const toggle = async (rule: IgnoreRule) => {
    if (await apiClient.put(`/discovery/ignore-rules/${rule.id}`, { ...rule, enabled: !rule.enabled })) await onChanged();
  };
  const remove = async (rule: IgnoreRule) => {
    if (!confirm(d("ignoreRules.confirmDelete", { name: rule.name || d("ignoreRules.unnamed") }))) return;
    if (await apiClient.delete(`/discovery/ignore-rules/${rule.id}`)) await onChanged();
  };
  const conditions = (rule: IgnoreRule) => [
    rule.cidr && d("ignoreRules.inSubnet", { cidr: rule.cidr }),
    rule.namePattern && d("ignoreRules.named", { pattern: rule.namePattern }),
    rule.kind && d("ignoreRules.ofKind", { kind: d(`kinds.${rule.kind}`) }),
    rule.source && d("ignoreRules.fromSource", { source: d(`sources.${rule.source}`) }),
  ].filter(Boolean).join(", ");

  return (
    <div className="space-y-6" id="discovery-ignore-rules">
      {canEdit && (
        <div className="space-y-3" data-testid="discovery-ignore-rule-form">
          <h3 className={SUBHEADING}>{d("ignoreRules.add")}</h3>
          <div className="flex flex-wrap items-start gap-4">
            <FormField label={d("ignoreRules.name")} htmlFor="ignore-rule-name" className="w-56">
              <Input id="ignore-rule-name" value={name} placeholder={d("ignoreRules.namePlaceholder")} onChange={(e) => setName(e.target.value)} />
            </FormField>
            <FormField label={d("ignoreRules.cidr")} htmlFor="ignore-rule-cidr" className="w-44">
              <Input id="ignore-rule-cidr" value={cidr} placeholder={EXAMPLES.ignoreCidr} onChange={(e) => setCidr(e.target.value)} />
            </FormField>
            <FormField label={d("ignoreRules.pattern")} htmlFor="ignore-rule-pattern" help={d("ignoreRules.patternHelp")} className="w-56">
              <Input id="ignore-rule-pattern" value={pattern} placeholder={EXAMPLES.ignorePattern} onChange={(e) => setPattern(e.target.value)} />
            </FormField>
            <FormField label={d("kind")} htmlFor="ignore-rule-kind" className="w-40">
              <select id="ignore-rule-kind" className={`${SELECT_FIELD} w-full`} value={kind} onChange={(e) => setKind(e.target.value)}>
                <option value="">{d("ignoreRules.anyKind")}</option>
                {KINDS.map((k) => <option key={k} value={k}>{d(`kinds.${k}`)}</option>)}
              </select>
            </FormField>
            <FormField label={d("source")} htmlFor="ignore-rule-source" className="w-40">
              <select id="ignore-rule-source" className={`${SELECT_FIELD} w-full`} value={source} onChange={(e) => setSource(e.target.value)}>
                <option value="">{d("ignoreRules.anySource")}</option>
                {SOURCES.map((s) => <option key={s} value={s}>{d(`sources.${s}`)}</option>)}
              </select>
            </FormField>
            <Button className="mt-6" disabled={!any} onClick={() => void add()}>{d("ignoreRules.addButton")}</Button>
          </div>
        </div>
      )}
      <LoadedList list={{ data: rules.data?.rules ?? null, error: rules.error }} empty={d("ignoreRules.none")} testId="discovery-ignore-rules">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("ignoreRules.name")}</TableHead><TableHead>{d("ignoreRules.conditions")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((rule) => (
              <TableRow key={rule.id} data-testid={`discovery-ignore-rule-${rule.id}`} className={rule.enabled ? "" : "opacity-60"}>
                <TableCell>{rule.name || d("ignoreRules.unnamed")}
                  {!rule.enabled && <div className="text-xs text-muted-foreground">{d("rules.off")}</div>}</TableCell>
                <TableCell className="whitespace-normal">{conditions(rule)}</TableCell>
                <TableCell className="text-right">
                  {canEdit && <div className="flex justify-end gap-2">
                    <Button size="sm" variant="outline" onClick={() => void toggle(rule)}>{rule.enabled ? d("rules.switchOff") : d("rules.switchOn")}</Button>
                    <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500" onClick={() => void remove(rule)}>{t("common.delete")}</Button>
                  </div>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
    </div>
  );
}
