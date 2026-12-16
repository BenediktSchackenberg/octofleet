"use client";

import Link from "next/link";
import { Download } from "lucide-react";
import { Fragment, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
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
import { InstallDialog } from "@/components/discovery/install-dialog";
import { PushHistory, PushState, usePushPolling, type PushHistoryItem, type PushJob } from "@/components/discovery/push-state";
import { MethodFailures, ptrReason, type MethodStatus } from "@/components/discovery/method-status";
import { KINDS } from "@/components/discovery/kinds";
import { BulkBar, InstallPanel, PushPrerequisites, RowDecisions, UNMANAGED_KINDS, type Decision, type InstallRequest }
  from "@/components/discovery/row-actions";
import { ConfidenceInfo, ConfidenceLegend, KIND_HINTS } from "@/components/discovery/confidence";
import { missSummary, type MissSettings } from "@/components/discovery/miss-settings-block";
import { RowNames, type AddressConflict, type ClusterHost, type LinkedRow } from "@/components/discovery/row-names";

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
    evidence: { type: string; value: string; rules?: { name: string; kind: string; origin: string }[] }[] } | null;
  linked: LinkedRow[]; alsoKnownAs: string[]; ptrName?: string; conflict: AddressConflict | null; clusterHosts?: ClusterHost[]; alsoAt?: string[];
  disabled: boolean; stale_reasons: string[]; clusterId?: string | null;
  installRequest: InstallRequest | null; unmanaged: boolean; unmanagedBy: Decision | null;
  kindSet: (Decision & { kind: string }) | null;
  misses: number; not_seen: boolean;
};

const CONFIDENCE_TONE: Record<string, string> = { high: "text-green-600 dark:text-green-500", medium: "text-amber-600 dark:text-amber-500",
  low: "text-muted-foreground" };
type Account = { id: string; name: string; kind: string; username?: string; scope?: string | null };

const PAGE = 50;
const SOURCES = ["ad", "neighbor", "probe", "pxe", "manual"] as const;
/** The list's views, in the summary line's order (discovered.VIEWS on the server) */
const VIEWS = ["needs_action", "requested", "unmanaged", "not_seen", "stale", "disabled", "cluster", "ignored", "all"] as const;
type View = (typeof VIEWS)[number] | "install" | "unknown";
const FILTER_KEYS = ["source", "kind", "os", "ou", "search", "row", "ignore_rule"] as const;
type Filters = Record<(typeof FILTER_KEYS)[number], string> & { view: View; sort: string };
type Summary = { views: Record<string, number>; staleReasons: Record<string, number>; missSettings?: MissSettings };

/** "Add rule from this" / "Set kind": the rules page with its add panel, the row's evidence and the device on top */
const ruleHref = (rowId: string, raw?: { type: string; value: string }) => {
  const query = new URLSearchParams({ add: "1", row: rowId });
  if (raw) { query.set("ruleEvidence", raw.type); query.set("ruleValue", raw.value); }
  return `/settings/discovery/rules?${query}`;
};

/** "Ignore similar": the ignore page with its add panel, from the row's subnet (/24), kind and method */
const ignoreHref = (row: { id: string; ip: string | null; kind: string | null; source: string; fqdn: string | null; hostname: string | null }) => {
  const query = new URLSearchParams({ add: "1", row: row.id, device: row.fqdn || row.hostname || row.ip || row.id });
  if (row.ip && /^\d+\.\d+\.\d+\.\d+$/.test(row.ip)) query.set("cidr", `${row.ip.split(".").slice(0, 3).join(".")}.0/24`);
  if (row.kind && row.kind !== "unknown") query.set("kind", row.kind);
  query.set("source", row.source);
  return `/settings/discovery/ignore?${query}`;
};

/** aabbccddeeff -> aa:bb:cc:dd:ee:ff (both tables' notations end up the same) */
const formatMac = (mac: string) => mac.match(/.{2}/g)?.join(":") ?? mac;

/** The filters live in the URL, so a link (and the old /without-agent and /discovered-systems links) opens the same list.
 * Before the views, "stale=1" and "ignored=1" were checkboxes: they open those views. */
function readFilters(params: URLSearchParams): Filters {
  const known = [...VIEWS, "install", "unknown"] as string[];
  const view = (params.get("view") && known.includes(params.get("view")!) ? params.get("view")
    : params.get("stale") === "1" ? "stale" : params.get("ignored") === "1" ? "ignored"
    : params.get("row") || params.get("source") || params.get("search") ? "all" : "needs_action") as View;
  return { source: params.get("source") ?? "", kind: params.get("kind") ?? "", os: params.get("os") ?? "", ou: params.get("ou") ?? "",
    search: params.get("search") ?? "", row: params.get("row") ?? "", ignore_rule: params.get("ignore_rule") ?? "", view, sort: params.get("sort") === "last_seen" ? "last_seen" : "kind" };
}

/** The list's filters as the API's query (the list and the CSV export use the same) */
function filterParams(filters: Filters, extra: Record<string, string> = {}): URLSearchParams {
  const params = new URLSearchParams(extra);
  params.set("view", filters.view);
  if (filters.sort !== "kind") params.set("sort", filters.sort);
  if (filters.source) params.set("source", filters.source);
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.os) params.set("os_name", filters.os);
  if (filters.ou) params.set("ou", filters.ou);
  if (filters.search) params.set("search", filters.search);
  if (filters.row) params.set("row", filters.row);
  if (filters.ignore_rule) params.set("ignore_rule", filters.ignore_rule);
  return params;
}

/**
 * Fleet -> Discovered: every device without an agent, from every method (Active Directory, neighbor reports, the
 * subnet probe, PXE self-registration, manual push targets) in one list. On top, a summary line whose counts are the
 * list's views; the default view is "Needs action", grouped by kind with install candidates first. Nothing here is
 * configuration: the methods, accounts and switches are in Settings -> Discovery.
 */
/**
 * The actions column stays visible: sticky on the right edge of the table's scroll area, with its own background
 * and a line on its left, and wide enough that a button never breaks into single words. The table scrolls
 * sideways (the shared Table's overflow-x-auto) when the other columns need more room than the window has.
 */
const ACTIONS_COLUMN = "sticky right-0 z-10 min-w-[11rem] w-[14rem] max-w-[14rem] whitespace-normal bg-background shadow-[inset_1px_0_0_var(--border)]";

export default function DiscoveredPage() {
  return <Suspense fallback={null}><DiscoveredList /></Suspense>;
}

function DiscoveredList() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const { hasPermission } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const canPush = hasPermission("discovery:push");
  const canWrite = hasPermission("discovery:manage");
  const filters = useMemo(() => readFilters(new URLSearchParams(params.toString())), [params]);
  const [rows, setRows] = useState<Loaded<DiscoveredRow[]>>(LOADING);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [version, setVersion] = useState(0);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [choosing, setChoosing] = useState<string | null>(null);
  const [reviewing, setReviewing] = useState<string | null>(null);
  const [installing, setInstalling] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [methods, setMethods] = useState<MethodStatus[]>([]);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const reload = () => setVersion((v) => v + 1);
  const choose = (key: string, on: boolean) => setChosen((list) => on ? [...list, key] : list.filter((k) => k !== key));
  // every matching row (not only this page) with the list's filters, as the server's CSV
  const exportCsv = async () => {
    setExporting(true);
    setExportError(await apiClient.download(`/discovered/export?${filterParams(filters)}`, "discovered.csv"));
    setExporting(false);
  };

  const query = filterParams(filters, { limit: String(PAGE), offset: String(offset) }).toString();
  useEffect(() => {
    let current = true;
    void load(`/discovered?${query}`, (r: { rows: DiscoveredRow[]; total: number }) => r).then((found) => {
      if (!current) return;
      setRows({ data: found.data?.rows ?? null, error: found.error });
      setTotal(found.data?.total ?? 0);
    });
    void load("/discovered/summary", (r: Summary) => r).then((found) => { if (current) setSummary(found.data); });
    void load("/discovery/status", (r: { methods: MethodStatus[] }) => r.methods).then((found) => { if (current) setMethods(found.data ?? []); });
    return () => { current = false; };
  }, [query, version]);

  const readAccounts = () => load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((c) => c.kind === "ssh"));
  const loadAccounts = async () => setAccounts((await readAccounts()).data ?? []);
  useEffect(() => {
    if (!canPush) return;
    let current = true;
    void load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials.filter((c) => c.kind === "ssh"))
      .then((list) => { if (current) setAccounts(list.data ?? []); });
    return () => { current = false; };
  }, [canPush]);

  const lostCount = useLostCount();
  const [showLost, setShowLost] = useState(false);

  const update = (change: Partial<Filters>) => {
    const next = { ...filters, ...change };
    setOffset(0);
    setChosen([]);
    const url = new URLSearchParams();
    if (next.view !== "needs_action") url.set("view", next.view);
    for (const key of FILTER_KEYS) if (next[key]) url.set(key, next[key]);
    if (next.sort !== "kind") url.set("sort", next.sort);
    router.replace(`${pathname}${url.size ? `?${url}` : ""}`, { scroll: false });
  };

  const ignore = async (row: DiscoveredRow) => {
    if (await apiClient.patch(`/discovered/${row.origin}/${row.id}/ignore`, { ignored: !row.ignored })) reload();
  };
  // a PXE row: hand it to provisioning (the registry's state "waiting for provisioning")
  const provision = async (row: DiscoveredRow) => {
    if (await apiClient.patch(`/discovered-systems/${row.id}`, { status: "pending" })) reload();
  };
  const install = async (row: DiscoveredRow, accountId: string) => {
    setChoosing(null);
    if (await apiClient.post(`/without-agent/${row.id}/push`, { credentialId: accountId, transport: "ssh" })) reload();
  };
  // Install agent never starts at once: the accounts are read again (one added or deleted since the page loaded), the
  // dialog names the host (name, IP, MAC) and the account, the server checks scope and host key first, and only its
  // Install button starts the push
  const startInstall = async (row: DiscoveredRow) => {
    await loadAccounts();
    setChoosing(row.key);
  };
  const isWindows = (row: DiscoveredRow) => !!row.os_name?.toLowerCase().includes("windows") || row.details?.service === "winrm";
  // no agent belongs on a disabled computer account or a failover cluster's name object
  const noAgent = (row: DiscoveredRow) => row.disabled || row.kind === "cluster";
  const open = (row: DiscoveredRow) => row.origin === "host" && !row.ignored && !noAgent(row) && !row.unmanaged && !row.not_seen
    && !row.installRequest?.pending;
  const pushing = (row: DiscoveredRow) => !!row.push && ["queued", "retry", "running", "awaiting_host_key", "waiting_for_agent"].includes(row.push.status);
  // Linux and other non-Windows candidates: SSH push with an installation account (without one, what it needs)
  const canPushRow = (row: DiscoveredRow) => canPush && open(row) && !isWindows(row) && !pushing(row)
    && !UNMANAGED_KINDS.includes(row.kind ?? "") && row.kind !== "unknown";
  const canInstall = (row: DiscoveredRow) => canPushRow(row) && accounts.length > 0;
  // Windows: an enrollment-token one-liner (no Windows push)
  const canInstallWindows = (row: DiscoveredRow) => canPush && open(row) && isWindows(row);
  // the strongest name: AD's, else a PTR name (marked as such), else the address
  const name = (row: DiscoveredRow) => row.fqdn || row.hostname || (row.ptrName && d("ptrNamed", { name: row.ptrName }))
    || row.ip || (row.mac && formatMac(row.mac)) || row.id;
  // a PXE row can be removed from the registry (it registers again on its next network boot)
  const keepUnmanaged = async (row: DiscoveredRow) => {
    if (await apiClient.patch(`/discovered/host/${row.id}/unmanaged`, { unmanaged: true })) reload();
  };
  // "Set kind": a rule from the row's evidence, with a preview of what it would classify (Settings -> Discovery)
  const setKindHref = (row: DiscoveredRow) => {
    const raw = row.classification?.evidence.find((e) => ["ssh_banner", "http_title", "snmp_descr", "redfish", "tls_subject"].includes(e.type))
      ?? row.classification?.evidence[0];
    return ruleHref(row.id, raw);
  };
  const remove = async (row: DiscoveredRow) => {
    if (!confirm(t("discoveredPage.confirmDelete", { mac: row.mac ? formatMac(row.mac) : row.id }))) return;
    if (await apiClient.delete(`/discovered-systems/${row.id}`)) reload();
  };
  // a resolver that is down is one line above the list, not a failure in every row
  const resolverDown = methods.some((m) => m.method === "ptr" && !m.ok);
  const evidence = (row: DiscoveredRow) => {
    const fpLines = row.details?.fingerprint ? fingerprintLines(t, row.details.fingerprint) : [];
    const lines: string[] = [];
    const ptr = row.details?.ptr;
    // a PTR name is the row's name or "also known as" (RowNames); here only a missing or failed lookup
    if (ptr?.status === "nxdomain") lines.push(d("evidence.noPtr"));
    else if (ptr?.status === "failed" && !resolverDown) lines.push(d("evidence.ptrFailed", { reason: ptrReason(t, ptr.reason ?? "error") }));
    const ssh = row.details?.ssh;
    if (ssh?.status === "banner" && ssh.banner) lines.push(d("evidence.banner", { banner: ssh.banner }));
    else if (ssh?.status === "timeout") lines.push(d("evidence.noBanner"));
    else if (ssh?.status === "reset") lines.push(d("evidence.reset"));
    else if (ssh?.status === "closed") lines.push(d("evidence.closed"));
    return [...lines, ...fpLines];
  };
  const filtered = FILTER_KEYS.some((key) => filters[key]);
  const grouped = filters.sort === "kind";

  return (
    <div className="p-6 space-y-6">
      <PageHeader title={d("title")} description={d("description")}
        actions={hasPermission("discovery:read") ? <>
          <Button size="sm" variant="outline" disabled={exporting} data-testid="discovered-export" onClick={() => void exportCsv()}>
            <Download className="mr-1 h-4 w-4" />{exporting ? d("exporting") : d("export")}</Button>
          <Button size="sm" variant="outline" asChild><Link href="/settings/discovery">{d("settings")}</Link></Button>
        </> : undefined} />
      {exportError && <p role="alert" className="text-sm"><StateText tone="bad">{d("exportFailed", { error: exportError })}</StateText></p>}
      <SummaryLine summary={summary} view={filters.view} onView={(view) => update({ view, kind: "", row: "" })} />
      <div className="flex flex-wrap items-center gap-2">
        <SearchInput value={filters.search} onChange={(value) => update({ search: value, row: "" })} label={d("search")} className="w-72"
          testId="discovered-search" />
        <select aria-label={d("source")} className={SELECT_FIELD} value={filters.source} onChange={(ev) => update({ source: ev.target.value })}
          data-testid="discovered-source">
          <option value="">{d("allSources")}</option>
          {SOURCES.map((s) => <option key={s} value={s}>{d(`sources.${s}`)}</option>)}
        </select>
        <select aria-label={d("kind")} className={SELECT_FIELD} value={filters.kind} onChange={(ev) => update({ kind: ev.target.value })}
          data-testid="discovered-kind">
          <option value="">{d("allKinds")}</option>
          {KINDS.map((k) => <option key={k} value={k}>{d(`kinds.${k}`)}</option>)}
        </select>
        {/* text filters with a visible label and an "e.g." example, so an empty field never looks like a filter */}
        <label className="flex items-center gap-1.5 text-sm text-muted-foreground">{d("os")}
          <Input className="h-9 w-40 text-foreground" placeholder={d("example", { value: t("discovery.ex.os") })} value={filters.os}
            onChange={(ev) => update({ os: ev.target.value })} /></label>
        <label className="flex items-center gap-1.5 text-sm text-muted-foreground">{d("ou")}
          <Input className="h-9 w-40 text-foreground" placeholder={d("example", { value: EXAMPLES.ou })} value={filters.ou}
            onChange={(ev) => update({ ou: ev.target.value })} /></label>
        <select aria-label={d("sortBy")} className={SELECT_FIELD} value={filters.sort} onChange={(ev) => update({ sort: ev.target.value })}
          data-testid="discovered-sort">
          <option value="kind">{d("sortKind")}</option>
          <option value="last_seen">{d("sortLastSeen")}</option>
        </select>
        {(filtered || filters.view !== "needs_action" || filters.sort !== "kind") &&
          <button type="button" className="text-sm text-muted-foreground underline hover:text-foreground"
            onClick={() => update({ source: "", kind: "", os: "", ou: "", search: "", row: "", ignore_rule: "", view: "needs_action", sort: "kind" })}>
            {d("resetFilters")}</button>}
        <Button size="sm" variant="outline" onClick={reload}>{t("common.refresh")}</Button>
      </div>
      <ConfidenceLegend />
      <MethodFailures list={methods} />
      {canWrite && <BulkBar keys={chosen} onClear={() => setChosen([])} onDone={reload} />}
      <LoadedList list={rows} empty={filtered || filters.view !== "needs_action" ? d("noMatches") : d("empty")} testId="discovered">{(items) => (
        <Table>
          <TableHeader><TableRow>
            {canWrite && <TableHead className="w-8"><input type="checkbox" aria-label={d("actions.chooseAll")}
              data-testid="discovered-choose-all"
              checked={items.length > 0 && items.every((row) => chosen.includes(row.key))}
              onChange={(ev) => setChosen(ev.target.checked ? items.map((row) => row.key) : [])} /></TableHead>}
            <TableHead>{d("device")}</TableHead><TableHead>{d("kind")}</TableHead>
            <TableHead className="whitespace-normal">{d("os")}</TableHead><TableHead>{d("address")}</TableHead><TableHead>{d("ou")}</TableHead>
            <TableHead>{d("seen")}</TableHead>
            <TableHead className={ACTIONS_COLUMN}><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((row, index) => (
              <Fragment key={row.key}>
                {grouped && (index === 0 || (items[index - 1].kind ?? "unknown") !== (row.kind ?? "unknown")) && (
                  <TableRow className="bg-muted/40 hover:bg-muted/40" data-testid="discovered-group">
                    <TableCell colSpan={canWrite ? 8 : 7} className="py-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      {d(`kinds.${row.kind ?? "unknown"}`)}</TableCell>
                  </TableRow>)}
              <TableRow data-testid={`discovered-row-${row.key}`}>
                {canWrite && <TableCell><input type="checkbox" aria-label={d("actions.choose", { name: name(row) })}
                  checked={chosen.includes(row.key)} onChange={(ev) => choose(row.key, ev.target.checked)} /></TableCell>}
                {/* notes under the name (stale reasons, address conflicts, what each method saw) wrap instead of widening the table */}
                <TableCell className="min-w-[12rem] max-w-[24rem] whitespace-normal font-medium">{name(row)}
                  {row.disabled && <span className="ml-2 text-xs" data-testid="discovered-disabled"><StateText tone="warn">{d("disabledInAd")}</StateText></span>}
                  {row.ignored && <span className="ml-2 text-xs text-muted-foreground" data-testid="discovered-ignored">
                    {row.ignored_rule ? d("ignoredByRule", { name: row.ignored_rule.name || d("ignoreRules.unnamed") }) : d("ignored")}</span>}
                  {row.stale && row.stale_reasons?.length > 0 && <div className="text-xs font-normal" data-testid="discovered-stale">
                    <StateText tone="warn">{d("probablyStale", { reasons: row.stale_reasons.map((r) => d(`staleReason.${r}`)).join(", ") })}</StateText>
                    {" "}<button type="button" className="underline hover:text-foreground" aria-expanded={reviewing === row.key}
                      onClick={() => setReviewing(reviewing === row.key ? null : row.key)}>{d("reviewInAd")}</button>
                    {reviewing === row.key && <p className="mt-1 max-w-xl whitespace-normal text-muted-foreground" data-testid="discovered-review">
                      {d("reviewInAdText")}</p>}</div>}
                  {row.kind === "cluster" && <div className="text-xs font-normal text-muted-foreground" data-testid="discovered-cluster">
                    {d("clusterName")}{" "}
                    {row.clusterId
                      ? <Link className="underline hover:text-foreground" href={`/clusters/${encodeURIComponent(row.clusterId)}`}>{d("clusterPage")}</Link>
                      : <Link className="underline hover:text-foreground" href="/settings/failover-clusters">{d("clusterSettings")}</Link>}</div>}
                  {(row.manufacturer || row.model) &&
                    <div className="text-xs text-muted-foreground">{[row.manufacturer, row.model].filter(Boolean).join(" ")}</div>}
                  {/* the removal is the install state's first line when the device's newest install is the agent removed */}
                  {row.agent_removed && !(row.push?.status === "succeeded" && row.history?.[0]?.removed) && <div className="text-xs" data-testid="discovered-agent-removed">
                    <StateText tone="warn">{t("discovery.presence.removed", { time: formatDateTime(row.agent_removed.at) })}</StateText></div>}
                  {evidence(row).map((line) => <div key={line} className="break-all font-normal text-xs text-muted-foreground"
                    data-testid="discovered-evidence">{line}</div>)}
                  {row.misses > 0 && <div className="text-xs font-normal" data-testid="discovered-missed">
                    {(() => {
                      const text = row.source === "neighbor"
                        ? d("missedNeighbor", { date: formatDate(row.last_seen), days: row.misses * (summary?.missSettings?.neighborDays ?? 7) })
                        : d("missedProbe", { date: formatDate(row.last_seen), n: row.misses });
                      return row.not_seen ? <StateText tone="warn">{text}</StateText> : <span className="text-muted-foreground">{text}</span>;
                    })()}</div>}
                  <RowDecisions rowId={row.id} install={row.installRequest ?? null} unmanaged={row.unmanagedBy ?? null}
                    kindSet={row.kindSet ?? null} canPush={canPush} canWrite={canWrite} onChanged={reload} />
                  <RowNames alsoKnownAs={row.alsoKnownAs ?? []} conflict={row.conflict ?? null} clusterHosts={row.clusterHosts ?? []} alsoAt={row.alsoAt ?? []} linked={row.linked ?? []}
                    lastLogon={row.last_logon} source={row.source} />
                </TableCell>
                <TableCell className="max-w-64 whitespace-normal" data-testid="discovered-kind-cell"><KindCell row={row} /></TableCell>
                <TableCell className="min-w-[6rem] max-w-28 whitespace-normal">{row.os_name || (row.classification?.os
                  ? [row.classification.os.name, row.classification.os.release].filter(Boolean).join(" ")
                  : <span className="text-muted-foreground">-</span>)}
                  {row.eol && <div><EolLine eol={row.eol} /></div>}</TableCell>
                <TableCell className="font-mono text-xs">{row.ip || "-"}{row.mac && <div>{formatMac(row.mac)}</div>}
                  {row.vendor && <div className="font-sans text-muted-foreground" data-testid="discovered-vendor">
                    {row.vendor.local ? d("localMac") : row.vendor.vendor}</div>}</TableCell>
                <TableCell className="max-w-32 truncate" title={row.ou || ""} data-testid="discovered-ou">
                  {row.ou ? ouPath(row.ou) : <span className="text-muted-foreground">-</span>}</TableCell>
                {/* seen: by which methods (badges), then when */}
                <TableCell className="text-xs">
                  <div className="mb-1 flex flex-wrap gap-1">
                    {(row.sources?.length ? row.sources : [row.source]).map((s) => (
                      <span key={s} className="rounded-full border px-2 py-0.5" data-testid="discovered-source-badge">
                        {d(`sources.${s}`)}</span>
                    ))}
                  </div>
                  {row.pxe_status && <div className="text-muted-foreground">{t(`discoveredPage.status.${row.pxe_status}`)}</div>}
                  <div>{d("lastSeen", { date: formatDate(row.last_seen) })}</div>
                  {row.first_seen && <div className="text-muted-foreground">{d("firstSeen", { date: formatDate(row.first_seen) })}</div>}
                </TableCell>
                <TableCell className={`${ACTIONS_COLUMN} text-right`} data-testid="discovered-actions">
                  {/* the agent install state of this device, next to the buttons that start one */}
                  {row.push && <div className="mb-1 text-left text-xs" data-testid="discovered-push-state">
                    <PushState job={row.push} canPush={canPush} onChanged={async () => reload()} /></div>}
                  <div className="flex flex-wrap justify-end gap-2 [&>*]:whitespace-nowrap">
                    {canInstallWindows(row) && installing !== row.key &&
                      <Button size="sm" onClick={() => setInstalling(row.key)}>{d("install")}</Button>}
                    {canInstall(row) && (choosing === row.key
                      ? <InstallChooser host={name(row)} accounts={accounts} onCancel={() => setChoosing(null)}
                          onInstall={(accountId) => void install(row, accountId)} />
                      : <Button size="sm" onClick={() => startInstall(row)}>{d("install")}</Button>)}
                    {canWrite && row.origin === "host" && !row.unmanaged && !row.ignored && UNMANAGED_KINDS.includes(row.kind ?? "") &&
                      <Button size="sm" variant="outline" onClick={() => void keepUnmanaged(row)}>{d("actions.keepUnmanaged")}</Button>}
                    {canWrite && row.origin === "host" && !row.ignored && (row.kind ?? "unknown") === "unknown" &&
                      <Button size="sm" variant="outline" asChild><Link href={setKindHref(row)}>{d("actions.setKind")}</Link></Button>}
                    {canWrite && row.origin === "pxe" && row.pxe_status === "discovered" &&
                      <Button size="sm" variant="outline" onClick={() => void provision(row)}>{t("discoveredPage.provision")}</Button>}
                    {canWrite && !row.ignored_rule && <Button size="sm" variant="outline" onClick={() => void ignore(row)}>
                      {row.ignored ? d("restore") : d("ignore")}</Button>}
                    {canWrite && !row.ignored && row.origin === "host" && <Button size="sm" variant="ghost" asChild>
                      <Link href={ignoreHref(row)} data-testid="discovered-ignore-similar">{d("ignoreSimilar")}</Link></Button>}
                    {canWrite && row.origin === "pxe" && <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                      onClick={() => void remove(row)}>{t("common.delete")}</Button>}
                  </div>
                  {canPushRow(row) && accounts.length === 0 && <PushPrerequisites />}
                  {installing === row.key && <InstallPanel rowId={row.id} onDone={() => { setInstalling(null); reload(); }} />}
                </TableCell>
              </TableRow>
              </Fragment>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      {(() => {
        const row = choosing ? (rows.data ?? []).find((r) => r.key === choosing) : undefined;
        return row && <InstallDialog hosts={[{ id: row.id, name: name(row), ip: row.ip, mac: row.mac }]} accounts={accounts}
          onClose={() => setChoosing(null)} onDone={reload} />;
      })()}
      <div className="flex items-center gap-2 text-sm">
        <span className="text-muted-foreground" data-testid="discovered-count">{d(countKey("count", total), { count: formatNumber(total) })}</span>
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("discovery.previous")}</Button>
        <Button size="sm" variant="outline" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>{t("discovery.next")}</Button>
      </div>
    </div>
  );
}

/** The summary line: each count is a view of the list; the one shown is marked */
function SummaryLine({ summary, view, onView }: { summary: Summary | null; view: View; onView: (view: View) => void }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const count = (name: string) => formatNumber(summary?.views?.[name] ?? 0);
  const item = (name: View, label: string, tone?: "warn", inner = false) => (
    <button type="button" key={name} aria-pressed={view === name} data-testid={`discovered-view-${name}`} onClick={() => onView(name)}
      className={`rounded-md ${inner ? "px-0.5" : "px-2"} py-1 text-sm hover:bg-muted ${view === name ? "bg-muted font-semibold" : ""}`}>
      {tone ? <StateText tone={tone}>{label}</StateText> : label}</button>);
  if (!summary) return <div className="h-8" data-testid="discovered-summary-loading" />;
  return (
    <nav aria-label={d("summary")} className="flex flex-wrap items-center gap-x-1 gap-y-1" data-testid="discovered-summary">
      {item("needs_action", d("view.needs_action", { n: count("needs_action") }))}
      {/* the two parts of Needs action, in brackets: "(install candidates: 5, unknown: 1)" */}
      <span className="inline-flex items-center text-sm text-muted-foreground">(
        {item("install", d("view.install", { n: count("install") }), undefined, true)},{" "}
        {item("unknown", d("view.unknown", { n: count("unknown") }), undefined, true)})</span>
      <span className="text-muted-foreground" aria-hidden>·</span>
      {item("requested", d("view.requested", { n: count("requested") }))}
      {item("unmanaged", d("view.unmanaged", { n: count("unmanaged") }))}
      {item("not_seen", d("view.not_seen", { n: count("not_seen") }))}
      {summary.missSettings && <Link href="/settings/discovery#discovery-misses" data-testid="discovered-miss-settings"
        className="text-xs text-muted-foreground underline hover:text-foreground">{missSummary(t, summary.missSettings)}</Link>}
      <span className="text-muted-foreground" aria-hidden>·</span>
      {item("stale", d("view.stale", { n: count("stale") }), (summary.views?.stale ?? 0) > 0 ? "warn" : undefined)}
      {item("disabled", d("view.disabled", { n: count("disabled") }))}
      {item("cluster", d("view.cluster", { n: count("cluster") }))}
      <span className="text-muted-foreground" aria-hidden>·</span>
      {item("ignored", d("view.ignored", { n: count("ignored") }))}
      {item("all", d("view.all", { n: count("all") }))}
    </nav>
  );
}

/** Kind, confidence and the evidence that decided it; an unknown row: "Add rule from this" with its evidence */
function KindCell({ row }: { row: DiscoveredRow }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const c = row.classification;
  if (!c) return <span className="text-xs text-muted-foreground">{d("classifying")}</span>;
  // a kind set by hand wins over the rules (it is in the row's own line, RowDecisions)
  const kind = row.kindSet?.kind ?? c.kind;
  const decided = c.evidence.filter((e) => e.rules?.some((r) => r.kind === c.kind));
  const deciding = decided.flatMap((e) => e.rules!.filter((r) => r.kind === c.kind).map((r) => ({ rule: r.name, type: e.type, value: e.value })));
  const raw = c.evidence.find((e) => ["ssh_banner", "http_title", "snmp_descr", "redfish", "tls_subject"].includes(e.type)) ?? c.evidence[0];
  return (
    // wide enough that a written-out kind ("Computer (PC or notebook)") is not broken after every word
    <div className="min-w-[8rem] max-w-[12rem] space-y-1 text-xs">
      <div className="text-sm"><span className="font-medium">{d(`kinds.${kind}`)}</span>{" "}
        {row.kindSet ? <span className="text-muted-foreground">{d("setByHand")}</span>
          : <ConfidenceInfo kind={kind} confidence={c.confidence} deciding={deciding} toneClass={CONFIDENCE_TONE[c.confidence] ?? ""}
              addRuleHref={raw ? ruleHref(row.id, raw) : null} />}
        {c.by === "admin" && !row.kindSet && <span className="text-muted-foreground"> - {d("byAdminRule")}</span>}</div>
      {KIND_HINTS.includes(kind) && <div className="text-muted-foreground" data-testid="discovered-kind-hint">{d(`kindHint.${kind}`)}</div>}
      {decided.length > 0 && <div className="text-muted-foreground" data-testid="discovered-kind-evidence">
        {decided.map((e) => e.rules!.filter((r) => r.kind === c.kind).map((r) => r.name).join(", ")).join("; ")}</div>}
      {c.osFamily && c.osFamily.family !== "unknown" && <div data-testid="discovered-os-line"
        title={c.osFamily.evidence.map((e) => `${e.why}: ${e.value}`).join("\n")}>
        {d("osLine", { family: d(`osFamilies.${c.osFamily.family}`), confidence: d(`confidence.${c.osFamily.confidence}`) })}
        {c.osFamily.evidence[0] && <span className="text-muted-foreground"> - {c.osFamily.evidence[0].why}</span>}</div>}
      {c.kind === "unknown" && raw && (
        <Link className="underline hover:text-foreground" data-testid="discovered-add-rule"
          href={ruleHref(row.id, raw)}>
          {d("addRule")}</Link>)}
    </div>
  );
}
