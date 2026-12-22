"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Pencil, Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatDateTime } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { BusyButton, RunningSince } from "@/components/ui/busy-button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SUBHEADING, type Account } from "./accounts-block";
import { AddButton } from "./add-button";
import { EXAMPLES } from "./examples";
import { LoadedList, type Loaded } from "./loaded";
import { NoCaDocsLink, SkippedDcs, type SkippedDc } from "./dc-messages";
import { countKey } from "@/lib/plural";
import { DeleteSourceDialog } from "@/components/discovery/delete-source-dialog";

/** What the last successful scan did */
export type ScanResult = { computers: number; new: number; removed: number; full: boolean; dc: string; durationSeconds: number };

/** mode: "ldap" (this server reads AD over LDAPS) or "agent" (a domain-joined agent reads it, agent-sources-block) */
export type Source = { id: string; name: string; mode?: string; domain: string | null; host: string | null; last_dc: string | null;
  last_skipped?: SkippedDc[]; last_result?: ScanResult | null;
  base_dns: string[]; enabled: boolean; credential_id?: string | null; ldap_filter?: string | null;
  search_scope?: string; schedule_minutes?: number; stale_days?: number;
  last_run_at: string | null; last_error: string | null; running: boolean; certificate_expires?: string | null;
  /** when the running scan started (server time); a requested scan not started yet: scan_requested */
  running_started_at?: string | null; scan_requested?: boolean };

/** A scan of the source is queued (Scan now, not started yet) or runs */
export const scanActive = (s: Pick<Source, "running" | "scan_requested" | "enabled" | "mode">) =>
  s.running || Boolean(s.scan_requested && (s.mode !== "agent" || s.enabled));

type Translate = (key: string, vars?: Record<string, string | number>) => string;

/** A scan's result in one line: "1,204 computers (full scan, 3 s)" */
export const scanResultText = (t: Translate, result: ScanResult) =>
  t(countKey("discovery.scanResult", result.computers), { count: result.computers,
    kind: result.full ? t("discovery.fullScan") : t("discovery.deltaScan"), duration: scanDuration(result.durationSeconds) });

/** The state cell of a source while its scan is queued or runs: "Scanning... 0:42" from the server's start time */
export function ScanRunning({ source, testId }: { source: Source; testId?: string }) {
  const { t } = useI18n();
  return source.running
    ? <RunningSince since={source.running_started_at} text={t("discovery.scanning")} testId={testId} />
    : <RunningSince text={t("discovery.scanQueued")} testId={testId} />;
}

/**
 * Settings -> Discovery -> Active Directory -> Sources, after the read accounts: one table (state, last scan, the last error in words) and the
 * form for a new source; Preview counts the computers a source would find before it is saved or switched on.
 */
/** A scan's duration as the source row shows it: "<1 s" under a second (never "0 s"), else whole seconds */
export const scanDuration = (seconds: number | null | undefined) =>
  seconds == null ? "-" : seconds < 1 ? "<1 s" : `${Math.round(seconds)} s`;

export function SourcesBlock({ sources, accounts, canEdit, onChanged, bare = false }: {
  sources: Loaded<Source[]>; accounts: Account[]; canEdit: boolean; onChanged: () => Promise<void>; bare?: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  // ?source=<id>: the link of a skipped DC (overview card, Fleet -> Discovered) - that source is marked and scrolled to
  const marked = useSearchParams().get("source");
  const scrolled = useRef(false);
  useEffect(() => {
    if (!marked || scrolled.current || !sources.data?.some((s) => s.id === marked)) return;
    scrolled.current = true;
    document.getElementById(`discovery-source-${marked}`)?.scrollIntoView?.({ block: "center" });
  }, [marked, sources.data]);
  const [name, setName] = useState("");
  const [domain, setDomain] = useState("");
  const [host, setHost] = useState("");
  const [baseDns, setBaseDns] = useState("");
  const [credentialId, setCredentialId] = useState("");
  const [ldapFilter, setLdapFilter] = useState("");
  const [searchScope, setSearchScope] = useState("subtree");
  const [scheduleMinutes, setScheduleMinutes] = useState("60");
  const [staleDays, setStaleDays] = useState("90");
  const [enabled, setEnabled] = useState(false);
  const [preview, setPreview] = useState<{ ok: boolean; text: string; skipped?: SkippedDc[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Source | null>(null);
  const [deleting, setDeleting] = useState<Source | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const adAccounts = accounts.filter((account) => account.kind === "ad");

  const body = () => ({
    name: name.trim() || "Preview", domain: domain.trim() || null, host: host.trim() || null, credentialId,
    baseDns: baseDns.split(/\n+/).map((dn) => dn.trim()).filter(Boolean),
    ldapFilter: ldapFilter.trim() || null, searchScope, scheduleMinutes: Number(scheduleMinutes),
    staleDays: Number(staleDays), enabled,
  });
  const runPreview = async () => {
    setBusy(true);
    setPreview(null);
    const result = await apiClient.richPost<{ count: number; dc: string; skipped?: SkippedDc[];
      sample: { hostname: string | null; fqdn: string | null }[] }>("/discovery/sources/preview", body(), { showErrorToast: false });
    setBusy(false);
    if (!result.ok || !result.data) { setPreview({ ok: false, text: result.error ?? "" }); return; }
    const names = result.data.sample.slice(0, 5).map((s) => s.fqdn || s.hostname).filter(Boolean).join(", ");
    setPreview({ ok: true, text: d(countKey("previewFound", result.data.count), { count: result.data.count }) + ` (${d("answeredBy", { dc: result.data.dc })})`
      + (names ? ` - ${names}` : ""), skipped: result.data.skipped ?? [] });
  };
  const reset = () => {
    setFormOpen(false); setEditing(null); setName(""); setDomain(""); setHost(""); setBaseDns(""); setCredentialId(""); setLdapFilter("");
    setSearchScope("subtree"); setScheduleMinutes("60"); setStaleDays("90"); setEnabled(false); setPreview(null);
    setSaveError(null);
  };
  /** Edit: the form below gets every field of the source; Preview checks it before Save */
  const edit = (source: Source) => {
    setFormOpen(true); setEditing(source); setName(source.name); setDomain(source.domain ?? ""); setHost(source.host ?? "");
    setBaseDns(source.base_dns.join("\n")); setCredentialId(source.credential_id ?? ""); setLdapFilter(source.ldap_filter ?? "");
    setSearchScope(source.search_scope ?? "subtree"); setScheduleMinutes(String(source.schedule_minutes ?? 60));
    setStaleDays(String(source.stale_days ?? 90)); setEnabled(source.enabled); setPreview(null); setSaveError(null);
    document.getElementById("discovery-source-form")?.scrollIntoView?.({ block: "start" });
  };
  const save = async () => {
    const result = editing
      ? await apiClient.request(`/discovery/sources/${editing.id}`, {
        method: "PATCH", showErrorToast: false, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body()),
      })
      : await apiClient.richPost("/discovery/sources", body(), { showErrorToast: false });
    if (!result.ok) { setSaveError(result.error); return; }
    reset();
    await onChanged();
  };
  const toggle = async (source: Source) => {
    if (await apiClient.patch(`/discovery/sources/${source.id}`, { enabled: !source.enabled })) await onChanged();
  };
  const scan = async (source: Source) => {
    if (await apiClient.post(`/discovery/sources/${source.id}/scan`, {})) await onChanged();
  };

  const ready = (domain.trim() || host.trim()) && baseDns.trim() && credentialId;
  return (
    <div data-testid="discovery-sources">
      {!bare && <h3 className={SUBHEADING}>{d("adSources")}</h3>}
      <p className="mb-4 text-sm text-muted-foreground">{d("adSourcesNote")}</p>
      <LoadedList list={sources} empty={d("noSources")} testId="discovery-sources">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("name")}</TableHead><TableHead>{d("domainColumn")}</TableHead>
            <TableHead>{d("baseDnsColumn")}</TableHead><TableHead>{d("state")}</TableHead>
            <TableHead>{d("lastScan")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((source) => (
              <Fragment key={source.id}>
              <TableRow id={`discovery-source-${source.id}`} data-testid={`discovery-source-${source.id}`}
                data-marked={source.id === marked ? "true" : undefined}
                className={[source.id === marked ? "bg-amber-500/10" : "", source.last_skipped?.length ? "border-b-0" : ""].join(" ").trim() || undefined}>
                <TableCell className="font-medium">{source.name}</TableCell>
                <TableCell className="font-mono text-xs">
                  <div>{source.domain ?? source.host}</div>
                  {source.domain && source.host && <div className="text-muted-foreground">{d("pinnedDc", { dc: source.host })}</div>}
                  {source.last_dc && <div className="text-muted-foreground" data-testid="discovery-source-dc">
                    {d("answeredBy", { dc: source.last_dc })}</div>}
                </TableCell>
                <TableCell className="max-w-72 font-mono text-xs">
                  {source.base_dns.map((dn) => <div key={dn} className="truncate" title={dn}>{dn}</div>)}</TableCell>
                <TableCell>{scanActive(source) ? <ScanRunning source={source} testId={`discovery-source-running-${source.id}`} />
                  : source.enabled ? <StateText tone="good">{d("enabled")}</StateText> : d("disabled")}</TableCell>
                {/* the last scan in short lines that do not break inside: when, what (computers, full or delta, how
                    long), then which DC answered and what changed - a long DC name is cut with its full text on hover */}
                <TableCell className="max-w-80 whitespace-normal">
                  <div className="whitespace-nowrap">
                    {source.last_run_at ? formatDateTime(source.last_run_at) : <span className="text-muted-foreground">{d("never")}</span>}</div>
                  {source.last_result && (() => {
                    const result = source.last_result;
                    const where = `${result.dc ? `${result.dc} - ` : ""}${d("scanChanges", { added: result.new, removed: result.removed })}`;
                    return (
                      <div className="text-xs text-muted-foreground" data-testid={`discovery-source-result-${source.id}`}>
                        <div className="whitespace-nowrap">{scanResultText(t, result)}</div>
                        <div className="truncate" title={where}>{where}</div>
                      </div>);
                  })()}
                  {source.certificate_expires && <div className="text-xs" data-testid="discovery-source-certificate">
                    <StateText tone="warn">{d("sourceCertificateExpires", { date: formatDate(source.certificate_expires) })}</StateText></div>}
                  {source.last_error && <div className="text-xs" data-testid="discovery-source-error">
                    <StateText tone="bad">{source.last_error}</StateText><NoCaDocsLink text={source.last_error} /></div>}
                </TableCell>
                <TableCell className="text-right">
                  {canEdit && <div className="flex justify-end gap-2">
                    <BusyButton size="sm" variant="outline" onAction={() => toggle(source)}>
                      {source.enabled ? d("disable") : d("enable")}</BusyButton>
                    <BusyButton size="sm" variant="outline" busy={scanActive(source)} onAction={() => scan(source)}
                      data-testid={`discovery-source-scan-${source.id}`}>{d("scan")}</BusyButton>
                    <Button size="sm" variant="outline" onClick={() => edit(source)}
                      aria-label={d("editNamed", { name: source.name })}><Pencil aria-hidden="true" />{d("edit")}</Button>
                    <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500"
                      onClick={() => setDeleting(source)} aria-label={d("deleteNamed", { name: source.name })}>
                      <Trash2 aria-hidden="true" /></Button>
                  </div>}
                </TableCell>
              </TableRow>
              {/* the DCs the last scan skipped: a line of their own under the row, the full width, at the table's size
                  (in the domain column they were squeezed into a narrow column in small type) */}
              {!!source.last_skipped?.length && (
                <TableRow data-testid={`discovery-source-skipped-row-${source.id}`}
                  className={source.id === marked ? "bg-amber-500/10" : undefined}>
                  <TableCell colSpan={6} className="whitespace-normal pt-0">
                    <SkippedDcs skipped={source.last_skipped} testId={`discovery-source-skipped-${source.id}`} size="text-sm" />
                  </TableCell>
                </TableRow>)}
              </Fragment>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>

      {canEdit && !formOpen && <AddButton label={d("addSource")} onClick={() => setFormOpen(true)} testId="discovery-source-add" />}
      {canEdit && formOpen && (
        <div className="mt-6 space-y-4" id="discovery-source-form" data-testid="discovery-source-form">
          <h4 className="text-sm font-medium">{editing ? d("editSource", { name: editing.name }) : d("addSource")}</h4>
          {editing && <p className="text-sm text-muted-foreground" data-testid="discovery-source-edit-note">{d("editSourceNote")}</p>}
          <div className="flex flex-wrap gap-4">
            <FormField label={d("name")} htmlFor="discovery-source-name" required className="w-64">
              <Input id="discovery-source-name" value={name} maxLength={255} placeholder={d("ex.sourceName")}
                onChange={(e) => setName(e.target.value)} />
            </FormField>
            <FormField label={d("domain")} htmlFor="discovery-source-domain" required={!host.trim()} help={d("domainHelp")}
              className="w-72">
              <Input id="discovery-source-domain" value={domain} placeholder={EXAMPLES.domain}
                onChange={(e) => setDomain(e.target.value)} />
            </FormField>
            <FormField label={d("dcHost")} htmlFor="discovery-source-host" help={d("dcHostHelp")} className="w-80">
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
            <BusyButton variant="outline" disabled={!ready || busy} onAction={() => runPreview()}>{d("preview")}</BusyButton>
            <BusyButton disabled={!ready || !name.trim()} onAction={() => save()}>
              {editing ? d("saveSource") : d("addSource")}</BusyButton>
            <Button variant="outline" onClick={reset}>{t("common.cancel")}</Button>
          </div>
          {preview && <div role="status" className="text-sm" data-testid="discovery-preview-result">
            <StateText tone={preview.ok ? "good" : "bad"}>{preview.text}</StateText>
            {!preview.ok && <NoCaDocsLink text={preview.text} />}
            <SkippedDcs skipped={preview.skipped} testId="discovery-preview-skipped" /></div>}
          {saveError && <p role="alert" className="text-sm"><StateText tone="bad">{saveError}</StateText></p>}
        </div>
      )}
      {deleting && <DeleteSourceDialog key={deleting.id} source={deleting} onClose={() => setDeleting(null)} onDeleted={onChanged} />}
    </div>
  );
}

