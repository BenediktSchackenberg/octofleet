"use client";

import { useState } from "react";
import { FolderTree, Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { Section, StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { Account } from "./accounts-section";
import { EXAMPLES } from "./examples";
import { LoadedList, type Loaded } from "./loaded";

export type Source = { id: string; name: string; host: string; base_dns: string[]; enabled: boolean;
  last_run_at: string | null; last_error: string | null; running: boolean };

/**
 * Settings -> Discovery -> Active Directory sources: one table (state, last scan, the last error in words) and the
 * form for a new source; Preview counts the computers a source would find before it is saved or switched on.
 */
export function SourcesSection({ sources, accounts, canEdit, onChanged }: {
  sources: Loaded<Source[]>; accounts: Account[]; canEdit: boolean; onChanged: () => Promise<void>;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const [name, setName] = useState("");
  const [host, setHost] = useState("");
  const [baseDns, setBaseDns] = useState("");
  const [credentialId, setCredentialId] = useState("");
  const [ldapFilter, setLdapFilter] = useState("");
  const [searchScope, setSearchScope] = useState("subtree");
  const [scheduleMinutes, setScheduleMinutes] = useState("60");
  const [staleDays, setStaleDays] = useState("90");
  const [enabled, setEnabled] = useState(false);
  const [preview, setPreview] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const adAccounts = accounts.filter((account) => account.kind === "ad");

  const body = () => ({
    name: name.trim() || "Preview", host: host.trim(), credentialId,
    baseDns: baseDns.split(/\n+/).map((dn) => dn.trim()).filter(Boolean),
    ldapFilter: ldapFilter.trim() || null, searchScope, scheduleMinutes: Number(scheduleMinutes),
    staleDays: Number(staleDays), enabled,
  });
  const runPreview = async () => {
    setBusy(true);
    setPreview(null);
    const result = await apiClient.richPost<{ count: number; sample: { hostname: string | null; fqdn: string | null }[] }>(
      "/discovery/sources/preview", body(), { showErrorToast: false });
    setBusy(false);
    if (!result.ok || !result.data) { setPreview({ ok: false, text: result.error ?? "" }); return; }
    const names = result.data.sample.slice(0, 5).map((s) => s.fqdn || s.hostname).filter(Boolean).join(", ");
    setPreview({ ok: true, text: d("previewFound", { count: result.data.count }) + (names ? ` - ${names}` : "") });
  };
  const create = async () => {
    const result = await apiClient.richPost("/discovery/sources", body(), { showErrorToast: false });
    if (!result.ok) { setSaveError(result.error); return; }
    setName(""); setHost(""); setBaseDns(""); setLdapFilter(""); setEnabled(false); setPreview(null); setSaveError(null);
    await onChanged();
  };
  const toggle = async (source: Source) => {
    if (await apiClient.patch(`/discovery/sources/${source.id}`, { enabled: !source.enabled })) await onChanged();
  };
  const scan = async (source: Source) => {
    if (await apiClient.post(`/discovery/sources/${source.id}/scan`, {})) await onChanged();
  };
  const remove = async (source: Source) => {
    if (!window.confirm(d("confirmDeleteSource", { name: source.name }))) return;
    if (await apiClient.delete(`/discovery/sources/${source.id}`)) await onChanged();
  };

  const ready = host.trim() && baseDns.trim() && credentialId;
  return (
    <Section title={d("adSources")} icon={FolderTree} testId="discovery-sources">
      <p className="mb-4 text-sm text-muted-foreground">{d("adNote")}</p>
      <LoadedList list={sources} empty={d("noSources")} testId="discovery-sources">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("name")}</TableHead><TableHead>{d("dcHost")}</TableHead>
            <TableHead>{d("baseDnsColumn")}</TableHead><TableHead>{d("state")}</TableHead>
            <TableHead>{d("lastScan")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((source) => (
              <TableRow key={source.id} data-testid={`discovery-source-${source.id}`}>
                <TableCell className="font-medium">{source.name}</TableCell>
                <TableCell className="font-mono text-xs">{source.host}</TableCell>
                <TableCell className="max-w-72 font-mono text-xs">
                  {source.base_dns.map((dn) => <div key={dn} className="truncate" title={dn}>{dn}</div>)}</TableCell>
                <TableCell>{source.running ? <StateText tone="warn">{d("running")}</StateText>
                  : source.enabled ? <StateText tone="good">{d("enabled")}</StateText> : d("disabled")}</TableCell>
                <TableCell className="max-w-96 whitespace-normal">
                  {source.last_run_at ? formatDateTime(source.last_run_at) : <span className="text-muted-foreground">{d("never")}</span>}
                  {source.last_error && <div className="text-xs" data-testid="discovery-source-error">
                    <StateText tone="bad">{source.last_error}</StateText></div>}
                </TableCell>
                <TableCell className="text-right">
                  {canEdit && <div className="flex justify-end gap-2">
                    <Button size="sm" variant="outline" onClick={() => void toggle(source)}>
                      {source.enabled ? d("disable") : d("enable")}</Button>
                    <Button size="sm" variant="outline" disabled={source.running} onClick={() => void scan(source)}>{d("scan")}</Button>
                    <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500"
                      onClick={() => void remove(source)} aria-label={d("deleteNamed", { name: source.name })}>
                      <Trash2 aria-hidden="true" /></Button>
                  </div>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>

      {canEdit && (
        <div className="mt-10 space-y-4" data-testid="discovery-source-form">
          <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{d("addSource")}</h3>
          <div className="flex flex-wrap gap-4">
            <FormField label={d("name")} htmlFor="discovery-source-name" required className="w-64">
              <Input id="discovery-source-name" value={name} maxLength={255} placeholder={d("ex.sourceName")}
                onChange={(e) => setName(e.target.value)} />
            </FormField>
            <FormField label={d("dcHost")} htmlFor="discovery-source-host" required help={d("dcHostHelp")} className="w-80">
              <Input id="discovery-source-host" value={host} placeholder={EXAMPLES.dc} onChange={(e) => setHost(e.target.value)} />
            </FormField>
            <FormField label={d("readAccount")} htmlFor="discovery-source-account" required help={adAccounts.length ? undefined : d("noAdAccount")}
              className="w-64">
              <select id="discovery-source-account" className={`${SELECT_FIELD} w-full`} value={credentialId}
                onChange={(e) => setCredentialId(e.target.value)}>
                <option value="">{d("selectAccount")}</option>
                {adAccounts.map((account) => <option key={account.id} value={account.id}>{account.name}</option>)}
              </select>
            </FormField>
          </div>
          <div className="flex flex-wrap gap-4">
            <FormField label={d("baseDns")} htmlFor="discovery-source-dns" required help={d("baseDnsHelp")} className="w-[28rem]">
              <Textarea id="discovery-source-dns" rows={3} value={baseDns} placeholder={EXAMPLES.baseDns}
                className="font-mono text-xs" onChange={(e) => setBaseDns(e.target.value)} />
            </FormField>
            <FormField label={d("ldapFilter")} htmlFor="discovery-source-filter" help={d("ldapFilterHelp")} className="w-80">
              <Input id="discovery-source-filter" value={ldapFilter} placeholder={EXAMPLES.filter} className="font-mono text-xs"
                onChange={(e) => setLdapFilter(e.target.value)} />
            </FormField>
          </div>
          <div className="flex flex-wrap gap-4">
            <FormField label={d("searchScope")} htmlFor="discovery-source-scope" help={d("searchScopeHelp")} className="w-56">
              <select id="discovery-source-scope" className={`${SELECT_FIELD} w-full`} value={searchScope}
                onChange={(e) => setSearchScope(e.target.value)}>
                <option value="subtree">{d("subtree")}</option><option value="onelevel">{d("onelevel")}</option>
              </select>
            </FormField>
            <FormField label={d("scheduleMinutes")} htmlFor="discovery-source-interval" help={d("scheduleHelp")} className="w-48">
              <Input id="discovery-source-interval" type="number" min={15} max={10080} value={scheduleMinutes}
                onChange={(e) => setScheduleMinutes(e.target.value)} />
            </FormField>
            <FormField label={d("staleDays")} htmlFor="discovery-source-stale" help={d("staleHelp")} className="w-48">
              <Input id="discovery-source-stale" type="number" min={1} max={3650} value={staleDays}
                onChange={(e) => setStaleDays(e.target.value)} />
            </FormField>
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />{d("scanOnSchedule")}
            <span className="text-muted-foreground">- {d("scanOnScheduleHelp")}</span>
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" disabled={!ready || busy} onClick={() => void runPreview()}>{d("preview")}</Button>
            <Button disabled={!ready || !name.trim()} onClick={() => void create()}>{d("addSource")}</Button>
          </div>
          {preview && <p role="status" className="text-sm" data-testid="discovery-preview-result">
            <StateText tone={preview.ok ? "good" : "bad"}>{preview.text}</StateText></p>}
          {saveError && <p role="alert" className="text-sm"><StateText tone="bad">{saveError}</StateText></p>}
        </div>
      )}
    </Section>
  );
}
