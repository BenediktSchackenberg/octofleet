"use client";

import Link from "next/link";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { EolLine, type Eol } from "@/components/discovery/eol";
import { fingerprintLines, type Fingerprint } from "@/components/discovery/fingerprint-block";
import { formatDate, formatDateTime, formatNumber } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { SearchInput } from "@/components/ui/search-input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ouPath } from "@/components/discovery/ou";
import { EXAMPLES } from "@/components/discovery/examples";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";
import { LostAgents, useLostCount } from "@/components/discovery/agent-presence";
import { PushHistory, PushState, usePushPolling, type PushHistoryItem, type PushJob } from "@/components/discovery/push-state";
import { MethodFailures, ptrReason, type MethodStatus } from "@/components/discovery/method-status";
import { OS_FAMILIES, TYPES } from "@/components/discovery/kinds";
import { useListVersion } from "@/components/discovery/list-version";
import { countKey } from "@/lib/plural";

export type DiscoveredRow = {
  key: string; origin: "host" | "pxe"; id: string; source: string; sources: string[] | null;
  hostname: string | null; fqdn: string | null; ip: string | null; mac: string | null;
  os_name: string | null; ou: string | null; first_seen: string | null; last_seen: string;
  last_logon: string | null; stale: boolean; ignored: boolean; pxe_status: string | null;
  manufacturer: string | null; model: string | null;
  details: { service?: string; ptr?: { status: string; name?: string; reason?: string };
    ssh?: { status: string; banner?: string }; fingerprint?: Fingerprint };
  push: PushJob | null;
  /** the device's other rows (one row per device: discovered_merge) and the install jobs of all of them */
  members?: { origin: "host" | "pxe"; id: string; source: string; hostname: string | null; fqdn?: string | null;
    ip: string | null; mac: string | null; ignored: boolean; status?: string }[];
  member_ignored?: boolean;
  history?: PushHistoryItem[];
  /** the node whose agent was removed on this device (its uninstall said goodbye) */
  agent_removed?: { at: string; node: string; hostname: string } | null;
  vendor: { vendor?: string; local?: boolean } | null;
  ignored_rule: { id: string; name: string } | null;
  eol: Eol | null;
  kind: string | null; kind_confidence: string | null;
  device_type?: string | null; os_family?: string | null; os_confidence?: string | null;
  classification: { kind: string; confidence: string; by: string | null; os: { name: string; release: string | null } | null;
    evidence: { type: string; value: string; rules?: { name: string; kind: string; origin: string }[] }[];
    osFamily?: { family: string; confidence: string; evidence: { type: string; value: string; why: string }[] } } | null;
};

const CONFIDENCE_TONE: Record<string, string> = { high: "text-green-600 dark:text-green-500", medium: "text-amber-600 dark:text-amber-500",
  low: "text-muted-foreground" };
type Account = { id: string; name: string; kind: string; username?: string; scope?: string | null };

const PAGE = 50;
const SOURCES = ["ad", "neighbor", "probe", "pxe", "manual"] as const;
const FILTER_KEYS = ["source", "type", "os", "osName", "ou", "search"] as const;
type Filters = Record<(typeof FILTER_KEYS)[number], string> & { ignored: boolean; stale: boolean };
const EMPTY: Filters = { source: "", type: "", os: "", osName: "", ou: "", search: "", ignored: false, stale: false };

/** aabbccddeeff -> aa:bb:cc:dd:ee:ff (both tables' notations end up the same) */
const formatMac = (mac: string) => mac.match(/.{2}/g)?.join(":") ?? mac;

/** The filters live in the URL, so a link (and the old /without-agent and /discovered-systems links) opens the same list. */
function readFilters(params: URLSearchParams): Filters {
  // older links: ?kind=linux / windows is the OS, another kind the type; ?os=<text> was the OS name filter
  const kind = params.get("kind") ?? "";
  const os = params.get("os") ?? "";
  const family = (OS_FAMILIES as readonly string[]).includes(os) ? os : (kind === "linux" || kind === "windows" ? kind : "");
  const type = params.get("type") ?? (kind && kind !== "linux" && kind !== "windows" ? (kind === "computer" ? "pc" : kind) : "");
  return { source: params.get("source") ?? "", type: (TYPES as readonly string[]).includes(type) ? type : "", os: family,
    osName: params.get("osName") ?? (os && !(OS_FAMILIES as readonly string[]).includes(os) ? os : ""), ou: params.get("ou") ?? "",
    search: params.get("search") ?? "", ignored: params.get("ignored") === "1", stale: params.get("stale") === "1" };
}

/**
 * Fleet -> Discovered: every device without an agent, from every method (Active Directory, neighbor reports, the
 * subnet probe, PXE self-registration, manual push targets) in one list. Nothing here is configuration: the methods,
 * accounts and switches are in Settings -> Discovery; a row's actions are ignore and install (with its state inline).
 */
/** The list of one round of requests; the page applies it (no state here) */
async function fetchDiscovered(filters: Filters, offset: number) {
  const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
  if (filters.source) params.set("source", filters.source);
  if (filters.type) params.set("device_type", filters.type);
  if (filters.os) params.set("os_family", filters.os);
  if (filters.osName) params.set("os_name", filters.osName);
  if (filters.ou) params.set("ou", filters.ou);
  if (filters.search) params.set("search", filters.search);
  if (filters.ignored) params.set("include_ignored", "true");
  if (filters.stale) params.set("include_stale", "true");
  const found = await load(`/discovered?${params}`, (r: { rows: DiscoveredRow[]; total: number }) => r);
  const status = await load("/discovery/status", (r: { methods: MethodStatus[] }) => r.methods);
  return { found, methods: status.data ?? [] };
}

// useSearchParams needs a Suspense boundary (static build); the list reads its filters in its first render
export default function DiscoveredPage() {
  return <Suspense fallback={null}><DiscoveredList /></Suspense>;
}

function DiscoveredList() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const { hasPermission } = useAuth();
  const canPush = hasPermission("nodes:push");
  const canWrite = hasPermission("nodes:write");
  const searchParams = useSearchParams();
  const [filters, setFilters] = useState<Filters | null>(() => readFilters(new URLSearchParams(searchParams.toString())));
  const [rows, setRows] = useState<Loaded<DiscoveredRow[]>>(LOADING);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [choosing, setChoosing] = useState<string | null>(null);
  const [methods, setMethods] = useState<MethodStatus[]>([]);

  const versionLoaded = useRef<() => Promise<void>>(async () => {});
  const apply = useCallback(async ({ found, methods }: Awaited<ReturnType<typeof fetchDiscovered>>) => {
    setRows({ data: found.data?.rows ?? null, error: found.error });
    setTotal(found.data?.total ?? 0);
    setMethods(methods);
    await versionLoaded.current();
  }, []);
  const reload = useCallback(async () => {
    if (!filters) return;
    await apply(await fetchDiscovered(filters, offset));
  }, [filters, offset, apply]);
  // state is set in the callback, never in the effect; an answer for older filters or another page is dropped
  useEffect(() => {
    if (!filters) return;
    let live = true;
    void fetchDiscovered(filters, offset).then((r) => (live ? apply(r) : undefined));
    return () => { live = false; };
  }, [filters, offset, apply]);
  // an agent registered, a node was deleted, a new device: "The list changed" (a cheap check, not the list)
  const listVersion = useListVersion(reload);
  useEffect(() => { versionLoaded.current = listVersion.loaded; }, [listVersion.loaded]);
  // a queued install moves on its own (running, waiting for a host key approval ...): the rows follow it
  usePushPolling((rows.data ?? []).map((row) => row.push), reload);

  const readAccounts = () => load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((c) => c.kind === "ssh"));
  const loadAccounts = async () => setAccounts((await readAccounts()).data ?? []);
  useEffect(() => {
    if (!canPush) return;
    void load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((c) => c.kind === "ssh"))
      .then((list) => setAccounts(list.data ?? []));
  }, [canPush]);

  const lostCount = useLostCount();
  const [showLost, setShowLost] = useState(false);

  const update = (change: Partial<Filters>) => {
    const next = { ...(filters ?? EMPTY), ...change };
    setFilters(next);
    setOffset(0);
    const params = new URLSearchParams();
    for (const key of FILTER_KEYS) if (next[key]) params.set(key, next[key]);
    if (next.ignored) params.set("ignored", "1");
    if (next.stale) params.set("stale", "1");
    window.history.replaceState(null, "", `${window.location.pathname}${params.size ? `?${params}` : ""}`);
  };

  const ignore = async (row: DiscoveredRow) => {
    if (await apiClient.patch(`/discovered/${row.origin}/${row.id}/ignore`, { ignored: !row.ignored })) await reload();
  };
  // a PXE row: hand it to provisioning (the registry's state "waiting for provisioning")
  const provision = async (row: DiscoveredRow) => {
    if (await apiClient.patch(`/discovered-systems/${row.id}`, { status: "pending" })) await reload();
  };
  const install = async (row: DiscoveredRow, accountId: string) => {
    setChoosing(null);
    if (await apiClient.post(`/without-agent/${row.id}/push`, { credentialId: accountId, transport: "ssh" })) await reload();
  };
  // Install agent never starts at once: the accounts are read again (one added or deleted since the page loaded), the
  // chooser names the account and the host, and only its Install button starts the push
  const startInstall = (row: DiscoveredRow) => {
    setChoosing(row.key);
    void loadAccounts();
  };
  const isWindows = (row: DiscoveredRow) => !!row.os_name?.toLowerCase().includes("windows") || row.details?.service === "winrm";
  const canInstall = (row: DiscoveredRow) => canPush && row.origin === "host" && !row.ignored && !isWindows(row)
    && accounts.length > 0 && !(row.push && ["queued", "retry", "running", "awaiting_host_key", "waiting_for_agent"].includes(row.push.status));
  const name = (row: DiscoveredRow) => row.fqdn || row.hostname || row.ip || (row.mac && formatMac(row.mac)) || row.id;
  // a PXE row can be removed from the registry (it registers again on its next network boot)
  const remove = async (row: DiscoveredRow) => {
    if (!confirm(t("discoveredPage.confirmDelete", { mac: row.mac ? formatMac(row.mac) : row.id }))) return;
    if (await apiClient.delete(`/discovered-systems/${row.id}`)) await reload();
  };
  // a resolver that is down is one line above the list, not a failure in every row
  const resolverDown = methods.some((m) => m.method === "ptr" && !m.ok);
  const evidence = (row: DiscoveredRow) => {
    const fpLines = row.details?.fingerprint ? fingerprintLines(t, row.details.fingerprint) : [];
    const lines: string[] = [];
    const ptr = row.details?.ptr;
    if (ptr?.status === "name" && ptr.name) lines.push(d("evidence.ptr", { name: ptr.name }));
    else if (ptr?.status === "nxdomain") lines.push(d("evidence.noPtr"));
    else if (ptr?.status === "failed" && !resolverDown) lines.push(d("evidence.ptrFailed", { reason: ptrReason(t, ptr.reason ?? "error") }));
    const ssh = row.details?.ssh;
    if (ssh?.status === "banner" && ssh.banner) lines.push(d("evidence.banner", { banner: ssh.banner }));
    else if (ssh?.status === "timeout") lines.push(d("evidence.noBanner"));
    else if (ssh?.status === "reset") lines.push(d("evidence.reset"));
    else if (ssh?.status === "closed") lines.push(d("evidence.closed"));
    return [...lines, ...fpLines];
  };
  const f = filters ?? EMPTY;
  const filtered = FILTER_KEYS.some((key) => f[key]) || f.ignored || f.stale;

  return (
    <div className="p-6 space-y-6">
      <PageHeader title={d("title")} description={d("description")}
        actions={hasPermission("settings:read")
          ? <Button size="sm" variant="outline" asChild><Link href="/settings/discovery">{d("settings")}</Link></Button>
          : undefined} />
      <div className="flex flex-wrap items-center gap-2">
        <SearchInput value={f.search} onChange={(value) => update({ search: value })} label={d("search")} className="w-72"
          testId="discovered-search" />
        <select aria-label={d("source")} className={SELECT_FIELD} value={f.source} onChange={(ev) => update({ source: ev.target.value })}
          data-testid="discovered-source">
          <option value="">{d("allSources")}</option>
          {SOURCES.map((s) => <option key={s} value={s}>{d(`sources.${s}`)}</option>)}
        </select>
        <select aria-label={d("type")} className={SELECT_FIELD} value={f.type} onChange={(ev) => update({ type: ev.target.value })}
          data-testid="discovered-type">
          <option value="">{d("allTypes")}</option>
          {TYPES.map((k) => <option key={k} value={k}>{d(`types.${k}`)}</option>)}
        </select>
        <select aria-label={d("osFamily")} className={SELECT_FIELD} value={f.os} onChange={(ev) => update({ os: ev.target.value })}
          data-testid="discovered-os">
          <option value="">{d("allOs")}</option>
          {OS_FAMILIES.map((k) => <option key={k} value={k}>{d(`osFamilies.${k}`)}</option>)}
        </select>
        {/* text filters with a visible label and an "e.g." example, so an empty field never looks like a filter */}
        <label className="flex items-center gap-1.5 text-sm text-muted-foreground">{d("os")}
          <Input className="h-9 w-40 text-foreground" placeholder={d("example", { value: t("discovery.ex.os") })} value={f.osName}
            onChange={(ev) => update({ osName: ev.target.value })} /></label>
        <label className="flex items-center gap-1.5 text-sm text-muted-foreground">{d("ou")}
          <Input className="h-9 w-40 text-foreground" placeholder={d("example", { value: EXAMPLES.ou })} value={f.ou}
            onChange={(ev) => update({ ou: ev.target.value })} /></label>
        <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={f.ignored}
          onChange={(ev) => update({ ignored: ev.target.checked })} />{d("showIgnored")}</label>
        <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={f.stale}
          onChange={(ev) => update({ stale: ev.target.checked })} />{d("showStale")}</label>
        {filtered && <button type="button" className="text-sm text-muted-foreground underline hover:text-foreground"
          onClick={() => update(EMPTY)}>{d("resetFilters")}</button>}
        {lostCount !== null && lostCount > 0 && <label className="flex items-center gap-1 text-sm" data-testid="discovered-lost-filter">
          <input type="checkbox" checked={showLost} onChange={(ev) => setShowLost(ev.target.checked)} />
          {t("discovery.presence.filter", { count: lostCount })}</label>}
        <Button size="sm" variant="outline" onClick={() => void reload()}>{t("common.refresh")}</Button>
      </div>
      {listVersion.changed && <p className="flex items-center gap-3 text-sm" role="status" data-testid="discovered-changed">
        {d("listChanged")}<Button size="sm" variant="outline" onClick={() => void reload()}>{t("common.refresh")}</Button></p>}
      {showLost && <LostAgents accounts={accounts} canPush={canPush} />}
      <MethodFailures list={methods} />
      {canPush && accounts.length === 0 &&
        <p className="text-sm text-muted-foreground" data-testid="discovered-no-account">{d("noInstallAccount")}</p>}
      <LoadedList list={rows} empty={filtered ? d("noMatches") : d("empty")} testId="discovered">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("device")}</TableHead><TableHead>{d("kind")}</TableHead><TableHead>{d("sourcesColumn")}</TableHead>
            <TableHead>{d("os")}</TableHead><TableHead>{d("address")}</TableHead><TableHead>{d("ou")}</TableHead>
            <TableHead>{d("seen")}</TableHead><TableHead>{d("agent")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((row) => (
              <TableRow key={row.key} data-testid={`discovered-row-${row.key}`}>
                <TableCell className="font-medium">{name(row)}
                  {row.stale && <span className="ml-2 text-xs"><StateText tone="warn">{d("stale")}</StateText></span>}
                  {row.ignored && <span className="ml-2 text-xs text-muted-foreground" data-testid="discovered-ignored">
                    {row.ignored_rule ? d("ignoredByRule", { name: row.ignored_rule.name || d("ignoreRules.unnamed") }) : d("ignored")}</span>}
                  {(row.manufacturer || row.model) &&
                    <div className="text-xs text-muted-foreground">{[row.manufacturer, row.model].filter(Boolean).join(" ")}</div>}
                  {/* the removal is the install state's first line when the device's newest install is the agent removed */}
                  {row.agent_removed && !(row.push?.status === "succeeded" && row.history?.[0]?.removed) && <div className="text-xs" data-testid="discovered-agent-removed">
                    <StateText tone="warn">{t("discovery.presence.removed", { time: formatDateTime(row.agent_removed.at) })}</StateText></div>}
                  {evidence(row).map((line) => <div key={line} className="break-all font-normal text-xs text-muted-foreground"
                    data-testid="discovered-evidence">{line}</div>)}
                  {(row.members ?? []).map((member) => <div key={`${member.origin}:${member.id}`} data-testid="discovered-member"
                    className="break-all font-normal text-xs text-muted-foreground">
                    {d("member", { source: d(`sources.${member.source}`),
                      what: [member.fqdn || member.hostname, member.ip, member.mac && formatMac(member.mac)].filter(Boolean).join(", ") })}
                    {member.ignored && !row.ignored && ` - ${d("memberIgnored")}`}</div>)}
                </TableCell>
                <TableCell className="max-w-64 whitespace-normal" data-testid="discovered-kind-cell"><KindCell row={row} /></TableCell>
                <TableCell>
                  <div className="flex flex-wrap gap-1">
                    {(row.sources?.length ? row.sources : [row.source]).map((s) => (
                      <span key={s} className="rounded-full border px-2 py-0.5 text-xs" data-testid="discovered-source-badge">
                        {d(`sources.${s}`)}</span>
                    ))}
                  </div>
                  {row.pxe_status && <div className="mt-1 text-xs text-muted-foreground">{t(`discoveredPage.status.${row.pxe_status}`)}</div>}
                </TableCell>
                <TableCell className="max-w-64 whitespace-normal">{row.os_name || (row.classification?.os
                  ? [row.classification.os.name, row.classification.os.release].filter(Boolean).join(" ")
                  : <span className="text-muted-foreground">-</span>)}
                  {row.eol && <div><EolLine eol={row.eol} /></div>}</TableCell>
                <TableCell className="font-mono text-xs">{row.ip || "-"}{row.mac && <div>{formatMac(row.mac)}</div>}
                  {row.vendor && <div className="font-sans text-muted-foreground" data-testid="discovered-vendor">
                    {row.vendor.local ? d("localMac") : row.vendor.vendor}</div>}</TableCell>
                <TableCell className="max-w-48 truncate" title={row.ou || ""} data-testid="discovered-ou">
                  {row.ou ? ouPath(row.ou) : <span className="text-muted-foreground">-</span>}</TableCell>
                <TableCell className="text-xs">
                  <div>{d("lastSeen", { date: formatDate(row.last_seen) })}</div>
                  {row.first_seen && <div className="text-muted-foreground">{d("firstSeen", { date: formatDate(row.first_seen) })}</div>}
                </TableCell>
                <TableCell className="max-w-80 whitespace-normal text-xs">
                  {row.push ? <PushState job={row.push} canPush={canPush} onChanged={reload} target={name(row)}
                    removed={row.history?.[0]?.id === row.push.id ? row.history[0].removed : null} /> : <span className="text-muted-foreground">-</span>}
                  {row.history && <PushHistory items={row.history} />}
                </TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    {canInstall(row) && (choosing === row.key
                      ? <InstallChooser host={name(row)} accounts={accounts} onCancel={() => setChoosing(null)}
                          onInstall={(accountId) => void install(row, accountId)} />
                      : <Button size="sm" onClick={() => startInstall(row)}>{d("install")}</Button>)}
                    {canWrite && row.origin === "pxe" && row.pxe_status === "discovered" &&
                      <Button size="sm" variant="outline" onClick={() => void provision(row)}>{t("discoveredPage.provision")}</Button>}
                    {canWrite && !row.ignored_rule && <Button size="sm" variant="outline" onClick={() => void ignore(row)}>
                      {row.ignored ? d("restore") : d("ignore")}</Button>}
                    {canWrite && row.origin === "pxe" && <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                      onClick={() => void remove(row)}>{t("common.delete")}</Button>}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      <div className="flex items-center gap-2 text-sm">
        <span className="text-muted-foreground" data-testid="discovered-count">{d(countKey("count", total), { count: formatNumber(total) })}</span>
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("discovery.previous")}</Button>
        <Button size="sm" variant="outline" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>{t("discovery.next")}</Button>
      </div>
    </div>
  );
}

/** Kind, confidence and the evidence that decided it; an unknown row: "Add rule from this" with its evidence */
/** Which account installs on which host - named before anything starts; Install is the confirmation */
function InstallChooser({ host, accounts, onInstall, onCancel }: {
  host: string; accounts: Account[]; onInstall: (accountId: string) => void; onCancel: () => void;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const [picked, setPicked] = useState("");
  const chosen = accounts.find((a) => a.id === picked) ?? (accounts.length === 1 ? accounts[0] : undefined);
  return (
    <div className="flex max-w-80 flex-col items-end gap-1.5 text-left" data-testid="discovered-install-chooser">
      {accounts.length > 1 && <select aria-label={d("installWith")} className={SELECT_FIELD} value={picked}
        onChange={(ev) => setPicked(ev.target.value)}>
        <option value="">{d("installWith")}</option>
        {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}{a.username ? ` (${a.username})` : ""}</option>)}
      </select>}
      {chosen
        ? <p className="text-xs" data-testid="discovered-install-confirm">{d("installConfirm", { host,
          account: chosen.username ? `${chosen.name} (${chosen.username})` : chosen.name })}</p>
        : accounts.length === 0 && <p className="text-xs text-muted-foreground">{d("noInstallAccount")}</p>}
      <div className="flex gap-2">
        <Button size="sm" variant="outline" onClick={onCancel}>{t("common.cancel")}</Button>
        <Button size="sm" disabled={!chosen} onClick={() => chosen && onInstall(chosen.id)}>{d("installNow")}</Button>
      </div>
    </div>
  );
}

function KindCell({ row }: { row: DiscoveredRow }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const c = row.classification;
  if (!c) return <span className="text-xs text-muted-foreground">{d("classifying")}</span>;
  const decided = c.evidence.filter((e) => e.rules?.some((r) => r.kind === c.kind));
  const raw = c.evidence.find((e) => ["ssh_banner", "http_title", "snmp_descr", "redfish", "tls_subject"].includes(e.type)) ?? c.evidence[0];
  return (
    <div className="space-y-1 text-xs">
      <div className="text-sm"><span className="font-medium">{d(`kinds.${c.kind}`)}</span>{" "}
        <span className={CONFIDENCE_TONE[c.confidence] ?? ""} data-testid="discovered-confidence">{d(`confidence.${c.confidence}`)}</span>
        {c.by === "admin" && <span className="text-muted-foreground"> - {d("byAdminRule")}</span>}</div>
      {decided.length > 0 && <div className="text-muted-foreground" data-testid="discovered-kind-evidence">
        {decided.map((e) => e.rules!.filter((r) => r.kind === c.kind).map((r) => r.name).join(", ")).join("; ")}</div>}
      {c.osFamily && c.osFamily.family !== "unknown" && <div data-testid="discovered-os-line"
        title={c.osFamily.evidence.map((e) => `${e.why}: ${e.value}`).join("\n")}>
        {d("osLine", { family: d(`osFamilies.${c.osFamily.family}`), confidence: d(`confidence.${c.osFamily.confidence}`) })}
        {c.osFamily.evidence[0] && <span className="text-muted-foreground"> - {c.osFamily.evidence[0].why}</span>}</div>}
      {c.kind === "unknown" && raw && (
        <Link className="underline hover:text-foreground" data-testid="discovered-add-rule"
          href={`/settings/discovery?ruleEvidence=${encodeURIComponent(raw.type)}&ruleValue=${encodeURIComponent(raw.value)}#discovery-rules`}>
          {d("addRule")}</Link>)}
    </div>
  );
}
