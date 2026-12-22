"use client";

import { useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDate } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadedList, type Loaded } from "@/components/discovery/loaded";
import { SUBHEADING } from "@/components/discovery/accounts-block";
import { EXAMPLES } from "@/components/discovery/examples";
import { BusyButton } from "@/components/ui/busy-button";

export type Eol = { product: string; name: string; release: string | null; label: string | null; display: string;
  state: "supported" | "extended" | "unsupported" | "unknown_release"; eolFrom: string | null; eoesFrom: string | null;
  override: string | null };

const month = (value: string) => value.slice(0, 7);

/**
 * The row's end-of-life line: "Ubuntu 16.04 - unsupported since 2021-04" (red), "Debian 11 - extended support only,
 * until 2031-06" (amber), "Debian 13 - supported until 2030-06", "FreeBSD - release not in the EOL data".
 */
export function EolLine({ eol }: { eol: Eol }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.eol.${key}`, vars);
  const os = eol.display;
  const override = eol.override !== null ? ` ${d("byOverride")}` : "";
  if (eol.state === "unknown_release") {
    return <span className="text-xs text-muted-foreground" data-testid="discovered-eol">{d("unknownRelease", { os })}</span>;
  }
  if (eol.state === "unsupported") {
    return <span className="text-xs" data-testid="discovered-eol"><StateText tone="bad">
      {eol.eolFrom ? d("unsupportedSince", { os, date: month(eol.eolFrom) }) : d("unsupported", { os })}{override}</StateText></span>;
  }
  if (eol.state === "extended") {
    return <span className="text-xs" data-testid="discovered-eol"><StateText tone="warn">
      {eol.eoesFrom ? d("extendedUntil", { os, date: month(eol.eoesFrom) }) : d("extended", { os })}{override}</StateText></span>;
  }
  return <span className="text-xs text-muted-foreground" data-testid="discovered-eol">
    {eol.eolFrom ? d("supportedUntil", { os, date: month(eol.eolFrom) }) : d("supported", { os })}{override}</span>;
}

export type EolOverride = { product: string; release: string; eolFrom: string | null; eoesFrom: string | null; note: string };

/** Settings -> Discovery -> Reference data: end-of-life dates the admin sets per product and release */
export function EolOverridesBlock({ overrides, canEdit, onChanged }: {
  overrides: Loaded<{ overrides: EolOverride[]; products: string[] }>; canEdit: boolean; onChanged: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.eol.${key}`, vars);
  const [product, setProduct] = useState("ubuntu");
  const [release, setRelease] = useState("");
  const [eolFrom, setEolFrom] = useState("");
  const [eoesFrom, setEoesFrom] = useState("");
  const [note, setNote] = useState("");
  const save = async () => {
    if (await apiClient.put("/discovery/eol-overrides", { product, release, eolFrom: eolFrom || null, eoesFrom: eoesFrom || null, note })) {
      setRelease(""); setEolFrom(""); setEoesFrom(""); setNote("");
      await onChanged();
    }
  };
  const remove = async (o: EolOverride) => {
    if (await apiClient.delete(`/discovery/eol-overrides/${encodeURIComponent(o.product)}/${encodeURIComponent(o.release)}`)) await onChanged();
  };
  return (
    <div className="space-y-3" data-testid="discovery-eol-overrides-block">
      <h3 className={SUBHEADING}>{d("overrides")}</h3>
      <p className="max-w-4xl text-sm text-muted-foreground">{d("overridesNote")}</p>
      {canEdit && (
        <div className="flex flex-wrap items-start gap-4" data-testid="discovery-eol-override-form">
          <FormField label={d("product")} htmlFor="eol-product" className="w-44">
            <select id="eol-product" className={`${SELECT_FIELD} w-full`} value={product} onChange={(e) => setProduct(e.target.value)}>
              {(overrides.data?.products ?? []).map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </FormField>
          <FormField label={d("release")} htmlFor="eol-release" className="w-32">
            <Input id="eol-release" value={release} placeholder={EXAMPLES.eolRelease} onChange={(e) => setRelease(e.target.value)} />
          </FormField>
          <FormField label={d("eolFrom")} htmlFor="eol-from" className="w-44">
            <Input id="eol-from" type="date" value={eolFrom} onChange={(e) => setEolFrom(e.target.value)} />
          </FormField>
          <FormField label={d("eoesFrom")} htmlFor="eoes-from" className="w-44">
            <Input id="eoes-from" type="date" value={eoesFrom} onChange={(e) => setEoesFrom(e.target.value)} />
          </FormField>
          <FormField label={d("note")} htmlFor="eol-note" className="w-64">
            <Input id="eol-note" value={note} placeholder={d("notePlaceholder")} onChange={(e) => setNote(e.target.value)} />
          </FormField>
          <BusyButton className="mt-6" disabled={!release.trim() || (!eolFrom && !eoesFrom)} onAction={() => save()}>{d("save")}</BusyButton>
        </div>
      )}
      <LoadedList list={{ data: overrides.data?.overrides ?? null, error: overrides.error }} empty={d("noOverrides")} testId="discovery-eol-overrides">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("product")}</TableHead><TableHead>{d("release")}</TableHead><TableHead>{d("eolFrom")}</TableHead>
            <TableHead>{d("eoesFrom")}</TableHead><TableHead>{d("note")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((o) => (
              <TableRow key={`${o.product}/${o.release}`} data-testid={`discovery-eol-override-${o.product}-${o.release}`}>
                <TableCell>{o.product}</TableCell><TableCell>{o.release}</TableCell>
                <TableCell>{o.eolFrom ? formatDate(o.eolFrom) : "-"}</TableCell><TableCell>{o.eoesFrom ? formatDate(o.eoesFrom) : "-"}</TableCell>
                <TableCell className="whitespace-normal">{o.note || "-"}</TableCell>
                <TableCell className="text-right">{canEdit &&
                  <BusyButton size="sm" variant="outline" className="text-red-600 dark:text-red-500" onAction={() => remove(o)}>{t("common.delete")}</BusyButton>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
    </div>
  );
}
