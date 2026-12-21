"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadedList, type Loaded } from "@/components/discovery/loaded";
import { SUBHEADING } from "@/components/discovery/accounts-block";
import { EXAMPLES } from "@/components/discovery/examples";

export type Rule = { id: string; origin: "shipped" | "admin"; enabled: boolean; priority: number; evidence: string;
  pattern: string; kind: string; confidence: string; name: string; osName: string | null; osProduct: string | null;
  osRelease: string | null };
export type Rules = { rules: Rule[]; kinds: string[]; evidence: string[] };

const escapeRegex = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * Settings -> Discovery -> Classification rules: evidence + regular expression -> kind. Admin rules win over the
 * shipped ones; shipped rules can be switched off. A row of Fleet -> Discovered with an unknown kind links here with
 * its evidence (?ruleEvidence=&ruleValue=), and the form starts from it.
 */
export function RulesBlock({ rules, canEdit, onChanged }: { rules: Loaded<Rules>; canEdit: boolean; onChanged: () => void | Promise<void> }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  // "Add rule from this": the evidence of an unknown row, as an exact (escaped) pattern to start from
  const searchParams = useSearchParams();
  const [fromRow] = useState(() => {
    const type = searchParams.get("ruleEvidence");
    const value = searchParams.get("ruleValue");
    return type && value ? { type, value } : null;
  });
  const [evidence, setEvidence] = useState(fromRow?.type ?? "ssh_banner");
  const [sample, setSample] = useState(fromRow?.value ?? "");
  const [pattern, setPattern] = useState(fromRow ? `^${escapeRegex(fromRow.value)}$` : "");
  const [kind, setKind] = useState("appliance");
  const [confidence, setConfidence] = useState("high");
  const [name, setName] = useState("");
  const [osName, setOsName] = useState("");
  const [preview, setPreview] = useState<{ matches: { name: string; kind: string }[]; patternMatches: boolean | null } | null>(null);

  useEffect(() => {
    if (fromRow) document.getElementById("discovery-rules")?.scrollIntoView();
  }, [fromRow]);

  useEffect(() => {
    if (!sample) return;
    const timer = setTimeout(async () => {
      const r = await apiClient.richPost<{ matches: { name: string; kind: string }[]; patternMatches: boolean | null }>(
        "/discovery/rules/test", { evidence, value: sample, pattern: pattern || null }, { showErrorToast: false });
      setPreview(r && r.ok && r.data ? r.data : null);
    }, 300);
    return () => clearTimeout(timer);
  }, [evidence, sample, pattern]);

  const add = async () => {
    if (await apiClient.post("/discovery/rules", { evidence, pattern, kind, confidence, name, osName: osName || null })) {
      setPattern(""); setSample(""); setName(""); setOsName("");
      await onChanged();
    }
  };
  const toggle = async (rule: Rule) => {
    if (await apiClient.patch(`/discovery/rules/${rule.id}`, { enabled: !rule.enabled })) await onChanged();
  };
  const remove = async (rule: Rule) => {
    if (!confirm(d("rules.confirmDelete", { name: rule.name || rule.pattern }))) return;
    if (await apiClient.delete(`/discovery/rules/${rule.id}`)) await onChanged();
  };
  const kinds = rules.data?.kinds ?? [];
  const types = rules.data?.evidence ?? [];

  return (
    <div className="space-y-6" id="discovery-rules">
      {canEdit && (
        <div className="space-y-3" data-testid="discovery-rule-form">
          <h3 className={SUBHEADING}>{d("rules.add")}</h3>
          <div className="flex flex-wrap items-start gap-4">
            <FormField label={d("rules.evidence")} htmlFor="rule-evidence" className="w-48">
              <select id="rule-evidence" className={`${SELECT_FIELD} w-full`} value={evidence} onChange={(e) => setEvidence(e.target.value)}>
                {types.map((type) => <option key={type} value={type}>{d(`evidenceType.${type}`)}</option>)}
              </select>
            </FormField>
            <FormField label={d("rules.sample")} htmlFor="rule-sample" help={d("rules.sampleHelp")} className="w-96">
              <Input id="rule-sample" value={sample} placeholder={EXAMPLES.ruleSample} onChange={(e) => setSample(e.target.value)} />
            </FormField>
            <FormField label={d("rules.pattern")} htmlFor="rule-pattern" help={d("rules.patternHelp")} className="w-96">
              <Input id="rule-pattern" className="font-mono" value={pattern} placeholder={EXAMPLES.rulePattern} onChange={(e) => setPattern(e.target.value)} />
            </FormField>
          </div>
          <div className="flex flex-wrap items-start gap-4">
            <FormField label={d("kind")} htmlFor="rule-kind" className="w-40">
              <select id="rule-kind" className={`${SELECT_FIELD} w-full`} value={kind} onChange={(e) => setKind(e.target.value)}>
                {kinds.map((k) => <option key={k} value={k}>{d(`kinds.${k}`)}</option>)}
              </select>
            </FormField>
            <FormField label={d("rules.confidence")} htmlFor="rule-confidence" className="w-32">
              <select id="rule-confidence" className={`${SELECT_FIELD} w-full`} value={confidence} onChange={(e) => setConfidence(e.target.value)}>
                {["high", "medium", "low"].map((c) => <option key={c} value={c}>{d(`confidence.${c}`)}</option>)}
              </select>
            </FormField>
            <FormField label={d("rules.name")} htmlFor="rule-name" className="w-64">
              <Input id="rule-name" value={name} placeholder={d("rules.namePlaceholder")} onChange={(e) => setName(e.target.value)} />
            </FormField>
            <FormField label={d("rules.osName")} htmlFor="rule-os" className="w-48">
              <Input id="rule-os" value={osName} placeholder={EXAMPLES.ruleOs} onChange={(e) => setOsName(e.target.value)} />
            </FormField>
            <Button className="mt-6" disabled={!pattern.trim()} onClick={() => void add()}>{d("rules.addButton")}</Button>
          </div>
          {sample && preview && (
            <p className="text-sm" data-testid="discovery-rule-preview">
              {preview.patternMatches === false && <StateText tone="warn">{d("rules.noMatch")} </StateText>}
              {preview.patternMatches === true && <StateText tone="good">{d("rules.matches")} </StateText>}
              {preview.matches.length
                ? d("rules.matchedBy", { rules: preview.matches.map((m) => `${m.name} (${d(`kinds.${m.kind}`)})`).join(", ") })
                : d("rules.matchedByNone")}
            </p>
          )}
        </div>
      )}
      <LoadedList list={{ data: rules.data?.rules ?? null, error: rules.error }} empty={d("rules.none")} testId="discovery-rules">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("rules.name")}</TableHead><TableHead>{d("rules.evidence")}</TableHead><TableHead>{d("rules.pattern")}</TableHead>
            <TableHead>{d("kind")}</TableHead><TableHead>{d("rules.origin")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((rule) => (
              <TableRow key={rule.id} data-testid={`discovery-rule-${rule.id}`} className={rule.enabled ? "" : "opacity-60"}>
                <TableCell className="max-w-64 whitespace-normal">{rule.name || "-"}
                  {rule.osName && <div className="text-xs text-muted-foreground">{[rule.osName, rule.osRelease].filter(Boolean).join(" ")}</div>}</TableCell>
                <TableCell>{d(`evidenceType.${rule.evidence}`)}</TableCell>
                <TableCell className="max-w-80 truncate font-mono text-xs" title={rule.pattern}>{rule.pattern}</TableCell>
                <TableCell>{d(`kinds.${rule.kind}`)} <span className="text-xs text-muted-foreground">{d(`confidence.${rule.confidence}`)}</span></TableCell>
                <TableCell>{rule.origin === "admin" ? d("rules.admin") : d("rules.shipped")}
                  {!rule.enabled && <div className="text-xs text-muted-foreground">{d("rules.off")}</div>}</TableCell>
                <TableCell className="text-right">
                  {canEdit && <div className="flex justify-end gap-2">
                    <Button size="sm" variant="outline" onClick={() => void toggle(rule)}>{rule.enabled ? d("rules.switchOff") : d("rules.switchOn")}</Button>
                    {rule.origin === "admin" && <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                      onClick={() => void remove(rule)}>{t("common.delete")}</Button>}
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
