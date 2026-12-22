"use client";

import Link from "next/link";
import { Download } from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { EolLine, type Eol } from "@/components/discovery/eol";
import { fingerprintLines, type Fingerprint } from "@/components/discovery/fingerprint-block";
import { formatDate, formatDateTime, formatNumber } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { StateText } from "@/components/ui/facts";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { SearchInput } from "@/components/ui/search-input";
import { useUrlText } from "@/hooks/useUrlText";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ouPath } from "@/components/discovery/ou";
import { EXAMPLES } from "@/components/discovery/examples";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";
import { LostAgents, useLostCount } from "@/components/discovery/agent-presence";
import { InstallDialog } from "@/components/discovery/install-dialog";
import { ApproveHostKeyButton, OPEN_PUSH_STATES, PushHistory, PushState, checkHostKeysHref, refusedKey, useCancelInstall,
  usePushPolling, type PushHistoryItem, type PushJob } from "@/components/discovery/push-state";
import { MethodFailures, ptrReason, type MethodStatus } from "@/components/discovery/method-status";
import { KINDS, OS_FAMILIES, TYPES } from "@/components/discovery/kinds";
import { useListVersion } from "@/components/discovery/list-version";
import { BulkBar, InstallPanel, PushPrerequisites, RowDecisions, UNMANAGED_KINDS, type Decision, type InstallRequest }
  from "@/components/discovery/row-actions";
import { ConfidenceInfo, ConfidenceLegend, KIND_HINTS } from "@/components/discovery/confidence";
import { MissInfo, type MissSettings } from "@/components/discovery/miss-settings-block";
import { RowNames, type AddressConflict, type ClusterHost, type LinkedRow } from "@/components/discovery/row-names";
import { AddressCell, formatMac } from "@/components/discovery/address-cell";
import { PRIMARY, RowActions, type RowMenuItem } from "@/components/discovery/row-menu";
import { countKey } from "@/lib/plural";
import { BusyButton } from "@/components/ui/busy-button";

export type DiscoveredRow = {
  key: string; origin: "host" | "pxe"; id: string; source: string; sources: string[] | null;
  hostname: string | null; fqdn: string | null; ip: string | null; mac: string | null; addresses?: string[];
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
  linked: LinkedRow[]; alsoKnownAs: string[]; ptrName?: string; conflict: AddressConflict | null; clusterHosts?: ClusterHost[]; alsoAt?: string[];
  disabled: boolean; stale_reasons: string[]; clusterId?: string | null;
  installRequest: InstallRequest | null; unmanaged: boolean; unmanagedBy: Decision | null;
  kindSet: (Decision & { kind: string }) | null;
  misses: number; not_seen: boolean;
};

const CONFIDENCE_TONE: Record<string, string> = { high: "text-green-600 dark:text-green-500", medium: "text-amber-600 dark:text-amber-500",
  low: "text-muted-foreground" };
type Account = { id: string; name: string; kind: string; username?: string; scope?: string | null };

/** rows per request: the first 200, then "Load 200 more" (the API never returns every row; the counts are exact) */
const PAGE = 200;
const SOURCES = ["ad", "neighbor", "probe", "pxe", "manual"] as const;
/** The list's views, in the summary line's order (discovered.VIEWS on the server) */
const VIEWS = ["needs_action", "requested", "unmanaged", "not_seen", "stale", "disabled", "cluster", "ignored", "all"] as const;
type View = (typeof VIEWS)[number] | "install" | "unknown";
// type and os (family) are the two selects; kind only from an older link whose kind is no type; osName the OS text
const FILTER_KEYS = ["source", "type", "os", "osName", "kind", "ou", "search", "row", "ignore_rule"] as const;
type Filters = Record<(typeof FILTER_KEYS)[number], string> & { view: View; sort: string };
/** Each filter's name in the page's URL: the API's own (GET /api/v1/discovered), so a link and the API read the same -
 * /discovered?device_type=vm&os_family=linux filters as the API call with that query does */
const URL_KEY: Record<(typeof FILTER_KEYS)[number], string> = { source: "source", type: "device_type", os: "os_family",
  osName: "os_name", kind: "kind", ou: "ou", search: "search", row: "row", ignore_rule: "ignore_rule" };
/** Read from a link, never written: the names before (?type=, ?os=, ?osName=, ?stale=1, ?ignored=1) */
const OLD_URL_KEYS = ["type", "os", "osName", "stale", "ignored"];

/** The filters as the page's URL: only what is set, by URL_KEY; other parameters (?approve=) are kept */
function filterUrl(filters: Filters, keep?: URLSearchParams): URLSearchParams {
  const url = new URLSearchParams();
  const ours = new Set<string>([...Object.values(URL_KEY), ...OLD_URL_KEYS, "view", "sort"]);
  keep?.forEach((value, key) => { if (!ours.has(key)) url.append(key, value); });
  // the view only when it is not what the filters imply (readFilters: a row, source or search opens All)
  if (filters.view !== (filters.row || filters.source || filters.search ? "all" : "needs_action")) url.set("view", filters.view);
  for (const key of FILTER_KEYS) if (filters[key]) url.set(URL_KEY[key], filters[key]);
  if (filters.sort !== "kind") url.set("sort", filters.sort);
  return url;
}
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

/** The filters live in the URL, so a link (and the old /without-agent and /discovered-systems links) opens the same list.
 * Before the views, "stale=1" and "ignored=1" were checkboxes: they open those views. Before the Type and OS filters,
 * ?kind=linux / windows was the OS (a Linux VM is type VM), another kind the type, and ?os=<text> the OS name. Before
 * the URL used the API's names, ?type=, ?os=<family> and ?osName= were Type, OS and OS name. */
function readFilters(params: URLSearchParams): Filters {
  const known = [...VIEWS, "install", "unknown"] as string[];
  const view = (params.get("view") && known.includes(params.get("view")!) ? params.get("view")
    : params.get("stale") === "1" ? "stale" : params.get("ignored") === "1" ? "ignored"
    : params.get("row") || params.get("source") || params.get("search") ? "all" : "needs_action") as View;
  const oldKind = params.get("kind") ?? "";
  const os = params.get("os") ?? "";
  const isFamily = (OS_FAMILIES as readonly string[]).includes(os);
  const osFamily = params.get("os_family") ?? "";
  const kindIsFamily = oldKind === "linux" || oldKind === "windows";
  const family = (OS_FAMILIES as readonly string[]).includes(osFamily) ? osFamily : isFamily ? os : kindIsFamily ? oldKind : "";
  const typeOfKind = oldKind === "computer" ? "pc" : (TYPES as readonly string[]).includes(oldKind) ? oldKind : "";
  const type = params.get("device_type") ?? params.get("type") ?? typeOfKind;
  const kind = oldKind && !kindIsFamily && !typeOfKind && (KINDS as readonly string[]).includes(oldKind) ? oldKind : "";
  return { source: params.get("source") ?? "", type: (TYPES as readonly string[]).includes(type) ? type : "", os: family,
    osName: params.get("os_name") ?? params.get("osName") ?? (os && !isFamily ? os : ""), kind, ou: params.get("ou") ?? "",
    search: params.get("search") ?? "", row: params.get("row") ?? "", ignore_rule: params.get("ignore_rule") ?? "", view, sort: params.get("sort") === "last_seen" ? "last_seen" : "kind" };
}

/** The list's filters as the API's query (the list and the CSV export use the same) */
function filterParams(filters: Filters, extra: Record<string, string> = {}): URLSearchParams {
  const params = new URLSearchParams(extra);
  params.set("view", filters.view);
  if (filters.sort !== "kind") params.set("sort", filters.sort);
  if (filters.source) params.set("source", filters.source);
  if (filters.type) params.set("device_type", filters.type);
  if (filters.os) params.set("os_family", filters.os);
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.osName) params.set("os_name", filters.osName);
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
 * The list has no scroll box of its own: the page scrolls, the column headers and the kind group headers stick to
 * the top. The columns fit 1024 px with the menu open (under 1280 px the OS is a line in the kind cell, useWide); IP / MAC
 * and the actions have a fixed width, the device takes what is left. Should a window still be too narrow, the page
 * scrolls sideways and the actions stay on its right edge.
 */
const ACTIONS_COLUMN = "sticky right-0 w-[10.25rem] min-w-[10.25rem] whitespace-normal bg-background shadow-[inset_1px_0_0_var(--border)]";
/** a full IPv6 address is two lines of 20 characters here (Address breaks only after a ":") */
const ADDRESS_COLUMN = "w-[10.5rem] min-w-[10.5rem] max-w-[10.5rem] whitespace-normal";
const HEAD = "sticky top-0 z-20 bg-background shadow-[inset_0_-1px_0_var(--border)]";

/** 1280 px and wider: the OS has its own column; narrower, it is a line in the kind cell (rendered once, not hidden by CSS) */
const WIDE = "(min-width: 1280px)";
const onWide = (change: () => void) => {
  const query = window.matchMedia(WIDE);
  query.addEventListener("change", change);
  return () => query.removeEventListener("change", change);
};
const useWide = () => useSyncExternalStore(onWide, () => window.matchMedia(WIDE).matches, () => true);

export default function DiscoveredPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const { hasPermission } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const canPush = hasPermission("discovery:push");
  const canWrite = hasPermission("discovery:manage");
  const wide = useWide();
  // the group headers stick right under the column headers, whose height depends on the window (a header can wrap)
  const [headHeight, setHeadHeight] = useState(32);
  const headObserver = useRef<ResizeObserver | null>(null);
  const headRef = useCallback((head: HTMLTableSectionElement | null) => {
    headObserver.current?.disconnect();
    if (!head) return;
    headObserver.current = new ResizeObserver(() => setHeadHeight(head.getBoundingClientRect().height));
    headObserver.current.observe(head);
  }, []);
  const filters = useMemo(() => readFilters(new URLSearchParams(params.toString())), [params]);
  // the filters update() asked for until the URL shows them (then the URL is the truth again: a link, Back)
  const requested = useRef<Filters | null>(null);
  useEffect(() => {
    if (requested.current && filterUrl(requested.current).toString() === filterUrl(filters).toString()) requested.current = null;
  }, [filters]);
  // a link with an old name (?os=linux, ?type=vm, ?stale=1, ?kind=linux) or a value the list does not know: the URL is
  // written as the filters were read, so what the address bar says is what the list applies
  useEffect(() => {
    const now = new URLSearchParams(params.toString());
    const canonical = filterUrl(filters, now);
    const sorted = (url: URLSearchParams) => [...url.entries()].map(([k, v]) => `${k}=${v}`).sort().join("&");
    if (sorted(canonical) !== sorted(now)) router.replace(`${pathname}${canonical.size ? `?${canonical}` : ""}`, { scroll: false });
  }, [filters, params, pathname, router]);
  const [rows, setRows] = useState<Loaded<DiscoveredRow[]>>(LOADING);
  const [total, setTotal] = useState(0);
  // how many pages are loaded: a reload (after an action) refreshes them all, in order, so the place in the list stays
  const pages = useRef(1);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  // the rows Install agent asks for (one row, or the rows chosen for a bulk install): the dialog names them
  const [choosing, setChoosing] = useState<string[] | null>(null);
  const [reviewing, setReviewing] = useState<string | null>(null);
  const [installing, setInstalling] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [methods, setMethods] = useState<MethodStatus[]>([]);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const choose = (key: string, on: boolean) => setChosen((list) => on ? [...list, key] : list.filter((k) => k !== key));
  // every matching row (not only this page) with the list's filters, as the server's CSV
  const exportCsv = async () => {
    setExporting(true);
    setExportError(await apiClient.download(`/discovered/export?${filterParams(filters)}`, "discovered.csv"));
    setExporting(false);
  };

  // an agent registered, a node was deleted, a new device: "The list changed" (a cheap check, not the list)
  const versionLoaded = useRef<() => Promise<void>>(async () => {});
  const listVersion = useListVersion(useCallback(async () => reload(), [reload]));
  useEffect(() => { versionLoaded.current = listVersion.loaded; }, [listVersion.loaded]);
  // a queued install moves on its own (running, waiting for a host key approval ...): the rows follow it
  usePushPolling((rows.data ?? []).map((row) => row.push), reload);

  const query = filterParams(filters).toString();
  const page = (offset: number) => load(`/discovered?${query}&limit=${PAGE}&offset=${offset}`,
    (r: { rows: DiscoveredRow[]; total: number }) => r);
  useEffect(() => {
    let current = true;
    void (async () => {
      const list: DiscoveredRow[] = [];
      let count = 0;
      for (let index = 0; index < pages.current; index += 1) {
        const found = await page(index * PAGE);
        if (!current) return;
        if (!found.data) {
          if (index === 0) { setRows({ data: null, error: found.error }); setTotal(0); return; }
          break;
        }
        list.push(...found.data.rows.filter((row) => !list.some((other) => other.key === row.key)));
        count = found.data.total;
        if (found.data.rows.length < PAGE) break;
      }
      pages.current = Math.max(1, Math.ceil(list.length / PAGE));
      setRows({ data: list, error: null });
      setTotal(count);
      await versionLoaded.current();
    })();
    void load("/discovered/summary", (r: Summary) => r).then((found) => { if (current) setSummary(found.data); });
    void load("/discovery/status", (r: { methods: MethodStatus[] }) => r.methods).then((found) => { if (current) setMethods(found.data ?? []); });
    return () => { current = false; };
    // page() reads the same query; listing it would refetch on every render
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, version]);
  const shown = rows.data?.length ?? 0;
  const loadMore = async () => {
    setLoadingMore(true);
    setMoreError(null);
    const found = await page(shown);
    setLoadingMore(false);
    if (!found.data) { setMoreError(found.error); return; }
    const next = found.data;
    setRows((list) => ({ data: [...(list.data ?? []), ...next.rows.filter((row) => !list.data?.some((other) => other.key === row.key))],
      error: null }));
    setTotal(next.total);
    pages.current += 1;
  };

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
    // from the filters last asked for: router.replace lands later, and two quick changes must not undo each other
    const next = { ...(requested.current ?? filters), ...change };
    requested.current = next;
    pages.current = 1;
    setChosen([]);
    const url = filterUrl(next);
    router.replace(`${pathname}${url.size ? `?${url}` : ""}`, { scroll: false });
  };

  // the text filters keep their own text; the URL follows 300 ms after the last key (useUrlText: typing while a
  // router.replace is still on its way lost keys - 'linux-app42' became '2')
  const searchField = useUrlText(filters.search, (value) => update({ search: value, row: "" }));
  const osNameField = useUrlText(filters.osName, (value) => update({ osName: value }));
  const ouField = useUrlText(filters.ou, (value) => update({ ou: value }));

  const ignore = async (row: DiscoveredRow) => {
    if (await apiClient.patch(`/discovered/${row.origin}/${row.id}/ignore`, { ignored: !row.ignored })) reload();
  };
  // a PXE row: hand it to provisioning (the registry's state "waiting for provisioning")
  const provision = async (row: DiscoveredRow) => {
    if (await apiClient.patch(`/discovered-systems/${row.id}`, { status: "pending" })) reload();
  };
  const retry = async (jobId: string) => {
    if (await apiClient.post(`/client-push/jobs/${jobId}/retry`, {})) reload();
  };
  // Install agent never starts at once: the accounts are read again (one added or deleted since the page loaded), the
  // dialog names the host (name, IP, MAC) and the account, the server checks scope and host key first, and only its
  // Install button starts the push
  const startInstall = async (keys: string[]) => {
    await loadAccounts();
    setChoosing(keys);
  };
  const { cancel: cancelInstall, dialog: cancelDialog } = useCancelInstall(async () => reload());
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
    if (!(await confirm({ title: t("discoveredPage.confirmDelete", { mac: row.mac ? formatMac(row.mac) : row.id }),
      confirmLabel: t("common.delete"), tone: "danger", testId: "discovered-delete-confirm" }))) return;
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
  // Every row has the same actions layout: one primary button (install an agent where one belongs, keep an agent-less
  // device as unmanaged, set the kind of an unknown one, show an ignored row again, provision a PXE row), the rest in "...".
  const agentless = (row: DiscoveredRow) => UNMANAGED_KINDS.includes(row.kind ?? "");
  const canKeepUnmanaged = (row: DiscoveredRow) => canWrite && row.origin === "host" && !row.unmanaged && !row.ignored;
  const primaryOf = (row: DiscoveredRow) => {
    if (canWrite && row.ignored && !row.ignored_rule)
      return <BusyButton size="sm" variant="outline" className={PRIMARY} onAction={() => ignore(row)}>{d("restore")}</BusyButton>;
    if (row.origin === "pxe")
      return canWrite && row.pxe_status === "discovered"
        ? <BusyButton size="sm" className={PRIMARY} onAction={() => provision(row)}>{t("discoveredPage.provision")}</BusyButton> : null;
    if (canInstallWindows(row))
      return <Button size="sm" className={PRIMARY} aria-expanded={installing === row.key}
        onClick={() => setInstalling(installing === row.key ? null : row.key)}>{d("install")}</Button>;
    // one action per state: a waiting install offers Approve, a failed one its next step (Retry now, or Check host
    // keys after a refused key), not Retry and Install side by side - installing with another account is in "..."
    const job = row.push;
    if (canPush && job && job.status === "awaiting_host_key")
      return <ApproveHostKeyButton job={job} target={String(name(row))} onChanged={async () => reload()} className={PRIMARY}
        label={d("push.approveShort")} />;
    // a cancelled install, or one whose account was deleted, is installed again (Install agent): no Retry
    if (canPush && job && (job.status === "failed" || job.status === "retry") && job.transport !== "winrm" && !job.account_gone) {
      if (refusedKey(job))
        return <Button size="sm" variant="outline" className={PRIMARY} asChild>
          <Link href={checkHostKeysHref(String(name(row)))} data-testid="push-check-host-keys" title={d("push.checkHostKeys")}>
            {d("push.checkHostKeysShort")}</Link></Button>;
      return <BusyButton size="sm" className={PRIMARY} data-testid="discovered-retry" onAction={() => retry(job.id)}>{t("discovery.retryNow")}</BusyButton>;
    }
    if (canInstall(row)) return <BusyButton size="sm" className={PRIMARY} onAction={() => startInstall([row.key])}>{d("install")}</BusyButton>;
    // a Linux row without an installation account: the button says it cannot yet, the line under it what it needs
    if (canPushRow(row)) return <Button size="sm" className={PRIMARY} disabled title={d("actions.pushNeeds")}>{d("install")}</Button>;
    if (agentless(row) && canKeepUnmanaged(row))
      return <BusyButton size="sm" variant="outline" className={PRIMARY} title={d("actions.keepUnmanaged")}
        onAction={() => keepUnmanaged(row)}>{d("actions.keepUnmanagedShort")}</BusyButton>;
    if (canWrite && row.origin === "host" && !row.ignored && (row.kind ?? "unknown") === "unknown")
      return <Button size="sm" variant="outline" className={PRIMARY} asChild><Link href={setKindHref(row)}>{d("actions.setKind")}</Link></Button>;
    return null;
  };
  const menuOf = (row: DiscoveredRow): RowMenuItem[] => {
    const items: RowMenuItem[] = [];
    // after a failed install the primary button is its next step; another account is still one click away
    if (canInstall(row) && row.push && ["failed", "retry"].includes(row.push.status) && !row.push.account_gone)
      items.push({ label: d("installOther"), onSelect: () => void startInstall([row.key]), testId: "discovered-menu-install" });
    // an open install (a wrong host, a wrong account): stopped after the confirm naming the host
    const job = row.push;
    if (canPush && job && OPEN_PUSH_STATES.includes(job.status))
      items.push({ label: d("push.cancel.action"), onSelect: () => void cancelInstall(job.id, String(name(row))), danger: true,
        testId: "discovered-menu-cancel" });
    if (!canWrite) return items;
    // a computer can be kept unmanaged too (an appliance PC); for agent-less kinds it is the primary button
    if (canKeepUnmanaged(row) && !agentless(row)) items.push({ label: d("actions.keepUnmanaged"), onSelect: () => void keepUnmanaged(row),
      testId: "discovered-menu-unmanaged" });
    if (row.origin === "host" && !row.ignored && (row.kind ?? "unknown") !== "unknown")
      items.push({ label: d("actions.setKind"), href: setKindHref(row), testId: "discovered-menu-kind" });
    if (!row.ignored) items.push({ label: d("ignore"), onSelect: () => void ignore(row), testId: "discovered-menu-ignore" });
    if (!row.ignored && row.origin === "host") items.push({ label: d("ignoreSimilar"), href: ignoreHref(row), testId: "discovered-ignore-similar" });
    if (row.origin === "pxe") items.push({ label: t("common.delete"), onSelect: () => void remove(row), danger: true, testId: "discovered-menu-delete" });
    return items;
  };
  const filtered = FILTER_KEYS.some((key) => filters[key]);
  const grouped = filters.sort === "kind";

  return (
    <div className="p-6 space-y-6">
      {dialog}
      <PageHeader title={d("title")} description={d("description")}
        actions={hasPermission("discovery:read") ? <>
          <BusyButton size="sm" variant="outline" disabled={exporting} data-testid="discovered-export" onAction={() => exportCsv()}>
            <Download className="mr-1 h-4 w-4" />{exporting ? d("exporting") : d("export")}</BusyButton>
          <Button size="sm" variant="outline" asChild><Link href="/settings/discovery">{d("settings")}</Link></Button>
        </> : undefined} />
      {exportError && <p role="alert" className="text-sm"><StateText tone="bad">{d("exportFailed", { error: exportError })}</StateText></p>}
      <SummaryLine summary={summary} view={filters.view} onView={(view) => update({ view, type: "", kind: "", row: "" })} />
      <div className="flex flex-wrap items-center gap-2">
        <SearchInput {...searchField.field} label={d("search")} className="w-72"
          testId="discovered-search" />
        <select aria-label={d("source")} className={SELECT_FIELD} value={filters.source} onChange={(ev) => update({ source: ev.target.value })}
          data-testid="discovered-source">
          <option value="">{d("allSources")}</option>
          {SOURCES.map((s) => <option key={s} value={s}>{d(`sources.${s}`)}</option>)}
        </select>
        <select aria-label={d("type")} className={SELECT_FIELD} value={filters.type} onChange={(ev) => update({ type: ev.target.value, kind: "" })}
          data-testid="discovered-type">
          <option value="">{d("allTypes")}</option>
          {TYPES.map((k) => <option key={k} value={k}>{d(`types.${k}`)}</option>)}
        </select>
        <select aria-label={d("osFamily")} className={SELECT_FIELD} value={filters.os} onChange={(ev) => update({ os: ev.target.value })}
          data-testid="discovered-os">
          <option value="">{d("allOs")}</option>
          {OS_FAMILIES.map((k) => <option key={k} value={k}>{d(`osFamilies.${k}`)}</option>)}
        </select>
        {/* text filters with a visible label and an "e.g." example, so an empty field never looks like a filter */}
        <label className="flex items-center gap-1.5 text-sm text-muted-foreground">{d("os")}
          <Input className="h-9 w-40 text-foreground" placeholder={d("example", { value: t("discovery.ex.os") })} value={osNameField.value}
            data-testid="discovered-os-name" onChange={(ev) => osNameField.onChange(ev.target.value)} onFocus={osNameField.onFocus}
            onBlur={osNameField.onBlur} onKeyDown={osNameField.onKeyDown} /></label>
        <label className="flex items-center gap-1.5 text-sm text-muted-foreground">{d("ou")}
          <Input className="h-9 w-40 text-foreground" placeholder={d("example", { value: EXAMPLES.ou })} value={ouField.value}
            data-testid="discovered-ou-filter" onChange={(ev) => ouField.onChange(ev.target.value)} onFocus={ouField.onFocus}
            onBlur={ouField.onBlur} onKeyDown={ouField.onKeyDown} /></label>
        <select aria-label={d("sortBy")} className={SELECT_FIELD} value={filters.sort} onChange={(ev) => update({ sort: ev.target.value })}
          data-testid="discovered-sort">
          <option value="kind">{d("sortKind")}</option>
          <option value="last_seen">{d("sortLastSeen")}</option>
        </select>
        {(filtered || filters.view !== "needs_action" || filters.sort !== "kind") &&
          <button type="button" className="text-sm text-muted-foreground underline hover:text-foreground"
            onClick={() => update({ source: "", type: "", os: "", osName: "", kind: "", ou: "", search: "", row: "", ignore_rule: "",
              view: "needs_action", sort: "kind" })}>
            {d("resetFilters")}</button>}
        {lostCount !== null && lostCount > 0 && <label className="flex items-center gap-1 text-sm" data-testid="discovered-lost-filter">
          <input type="checkbox" checked={showLost} onChange={(ev) => setShowLost(ev.target.checked)} />
          {t("discovery.presence.filter", { count: lostCount })}</label>}
        <BusyButton size="sm" variant="outline" onAction={reload}>{t("common.refresh")}</BusyButton>
      </div>
      {listVersion.changed && <p className="flex items-center gap-3 text-sm" role="status" data-testid="discovered-changed">
        {d("listChanged")}<BusyButton size="sm" variant="outline" onAction={reload}>{t("common.refresh")}</BusyButton></p>}
      {showLost && <LostAgents accounts={accounts} canPush={canPush} />}
      <ConfidenceLegend />
      <MethodFailures list={methods} />
      {canWrite && <BulkBar keys={chosen} onClear={() => setChosen([])} onDone={reload}
        onInstall={canPush && accounts.length > 0 ? () => void startInstall(chosen.filter((key) => key.startsWith("host:"))) : undefined} />}
      {cancelDialog}
      {(() => {
        const hosts = (rows.data ?? []).filter((row) => choosing?.includes(row.key));
        return hosts.length > 0 && <InstallDialog accounts={accounts} onClose={() => setChoosing(null)}
          onDone={() => { if (hosts.length > 1) setChosen([]); reload(); }}
          hosts={hosts.map((row) => ({ id: row.id, name: String(name(row)), ip: row.ip, mac: row.mac }))} />;
      })()}
      <LoadedList list={rows} empty={filtered || filters.view !== "needs_action" ? d("noMatches") : d("empty")} testId="discovered">{(items) => (
        <Table pageScroll>
          <TableHeader ref={headRef}><TableRow>
            {canWrite && <TableHead className={`${HEAD} w-8`}><input type="checkbox" aria-label={d("actions.chooseAll")}
              data-testid="discovered-choose-all"
              checked={items.length > 0 && items.every((row) => chosen.includes(row.key))}
              onChange={(ev) => setChosen(ev.target.checked ? items.map((row) => row.key) : [])} /></TableHead>}
            <TableHead className={HEAD}>{d("device")}</TableHead><TableHead className={HEAD}>{d("kind")}</TableHead>
            {wide && <TableHead className={`${HEAD} whitespace-normal`}>{d("os")}</TableHead>}
            <TableHead className={`${HEAD} ${ADDRESS_COLUMN}`}>{d("address")}</TableHead>
            <TableHead className={`${HEAD} w-[7rem]`}>{d("seen")}</TableHead>
            <TableHead className={`${HEAD} ${ACTIONS_COLUMN} z-30`}><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((row, index) => (
              <Fragment key={row.key}>
                {/* the kind's group header sticks under the column headers until the next group pushes it away */}
                {grouped && (index === 0 || (items[index - 1].kind ?? "unknown") !== (row.kind ?? "unknown")) && (
                  <TableRow className="hover:bg-transparent" data-testid="discovered-group">
                    <TableCell colSpan={(canWrite ? 6 : 5) + (wide ? 1 : 0)} style={{ top: headHeight }}
                      className="sticky z-10 bg-muted py-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      {d(`kinds.${row.kind ?? "unknown"}`)}</TableCell>
                  </TableRow>)}
              <TableRow data-testid={`discovered-row-${row.key}`}>
                {canWrite && <TableCell><input type="checkbox" aria-label={d("actions.choose", { name: name(row) })}
                  checked={chosen.includes(row.key)} onChange={(ev) => choose(row.key, ev.target.checked)} /></TableCell>}
                {/* notes under the name (OU, stale reasons, address conflicts, what each method saw) wrap instead of widening the table */}
                <TableCell className="min-w-[9rem] whitespace-normal font-medium [overflow-wrap:anywhere]">{name(row)}
                  {row.disabled && <span className="ml-2 text-xs" data-testid="discovered-disabled"><StateText tone="warn">{d("disabledInAd")}</StateText></span>}
                  {row.ignored && <span className="ml-2 text-xs text-muted-foreground" data-testid="discovered-ignored">
                    {row.ignored_rule ? d("ignoredByRule", { name: row.ignored_rule.name || d("ignoreRules.unnamed") }) : d("ignored")}</span>}
                  {/* an AD row's OU path (the full DN on hover): one grey line instead of a mostly empty column */}
                  {row.ou && <div className="text-xs font-normal text-muted-foreground" title={row.ou} data-testid="discovered-ou">{ouPath(row.ou)}</div>}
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
                        : d(countKey("missedProbe", row.misses), { date: formatDate(row.last_seen), n: row.misses });
                      return row.not_seen ? <StateText tone="warn">{text}</StateText> : <span className="text-muted-foreground">{text}</span>;
                    })()}</div>}
                  <RowDecisions rowId={row.id} install={row.installRequest ?? null} unmanaged={row.unmanagedBy ?? null}
                    kindSet={row.kindSet ?? null} canPush={canPush} canWrite={canWrite} onChanged={reload} />
                  <RowNames alsoKnownAs={row.alsoKnownAs ?? []} conflict={row.conflict ?? null} clusterHosts={row.clusterHosts ?? []} alsoAt={row.alsoAt ?? []} linked={row.linked ?? []}
                    lastLogon={row.last_logon} source={row.source} mac={row.mac} />
                  {/* the device's other rows that RowNames does not list: a PXE registration, and a row ignored there */}
                  {(row.members ?? []).filter((member) => member.origin === "pxe" || (member.ignored && !row.ignored)).map((member) =>
                    <div key={`${member.origin}:${member.id}`} data-testid="discovered-member" className="break-all text-xs font-normal text-muted-foreground">
                      {d("member", { source: d(`sources.${member.source}`),
                        what: [member.fqdn || member.hostname, member.ip, member.mac && formatMac(member.mac)].filter(Boolean).join(", ") })}
                      {member.ignored && !row.ignored && ` - ${d("memberIgnored")}`}</div>)}
                </TableCell>
                <TableCell className="whitespace-normal" data-testid="discovered-kind-cell"><KindCell row={row} />
                  {/* under 1280 px the OS column is folded into this cell */}
                  {!wide && <div className="mt-1 text-xs" data-testid="discovered-os-text"><OsText row={row} /></div>}</TableCell>
                {wide && <TableCell className="min-w-[6rem] max-w-36 whitespace-normal" data-testid="discovered-os-cell"><OsText row={row} /></TableCell>}
                <TableCell className={ADDRESS_COLUMN} data-testid="discovered-address-cell">
                  <AddressCell addresses={row.addresses ?? (row.ip ? [row.ip] : [])} mac={row.mac} vendor={row.vendor} /></TableCell>
                {/* seen: by which methods (badges), then when; when it was first seen on hover */}
                <TableCell className="w-[7rem] whitespace-normal text-xs">
                  <div className="mb-1 flex flex-wrap gap-1">
                    {(row.sources?.length ? row.sources : [row.source]).map((s) => (
                      <span key={s} className="rounded-full border px-2 py-0.5" data-testid="discovered-source-badge">
                        {d(`sources.${s}`)}</span>
                    ))}
                  </div>
                  {row.pxe_status && <div className="text-muted-foreground">{t(`discoveredPage.status.${row.pxe_status}`)}</div>}
                  <div data-testid="discovered-last-seen" title={row.first_seen ? d("firstSeen", { date: formatDate(row.first_seen) }) : undefined}>
                    {d("lastSeen", { date: formatDate(row.last_seen) })}</div>
                </TableCell>
                {/* above the other cells when the page scrolls sideways, below the stuck group header */}
                <TableCell className={`${ACTIONS_COLUMN} z-[1]`} data-testid="discovered-actions">
                  {/* the agent install state of this device, above the buttons that start one */}
                  {row.push && <div className="mb-1 text-left text-xs" data-testid="discovered-push-state">
                    <PushState job={row.push} canPush={canPush} onChanged={async () => reload()} target={String(name(row))} stateOnly
                      removed={row.history?.[0]?.id === row.push.id ? row.history[0].removed : null} /></div>}
                  {/* earlier installs of the device, and what became of their agents */}
                  {row.history && <div className="mb-1 text-left text-xs"><PushHistory items={row.history} /></div>}
                  <RowActions name={String(name(row))} primary={primaryOf(row)} items={menuOf(row)} />
                  {canPushRow(row) && accounts.length === 0 && <PushPrerequisites />}
                  {installing === row.key && <InstallPanel rowId={row.id} onDone={() => { setInstalling(null); reload(); }} />}
                </TableCell>
              </TableRow>
              </Fragment>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-muted-foreground" data-testid="discovered-count">{shown < total
          ? d("countShown", { shown: formatNumber(shown), count: formatNumber(total) }) : d(countKey("count", total), { count: formatNumber(total) })}</span>
        {shown < total && <BusyButton size="sm" variant="outline" disabled={loadingMore} data-testid="discovered-load-more"
          onAction={() => loadMore()}>{loadingMore ? t("common.loading") : d("loadMore", { n: formatNumber(Math.min(PAGE, total - shown)) })}</BusyButton>}
        {moreError && <span role="alert"><StateText tone="bad">{moreError}</StateText></span>}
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
      {summary.missSettings && <MissInfo settings={summary.missSettings} settingsHref="/settings/discovery/rules#discovery-misses" />}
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
    <div className="min-w-[7rem] max-w-[12rem] space-y-1 text-xs">
      <div className="text-sm"><span className="font-medium">{d(`kinds.${kind}`)}</span>{" "}
        {row.kindSet ? <span className="text-muted-foreground">{d("setByHand")}</span>
          : <ConfidenceInfo kind={kind} confidence={c.confidence} deciding={deciding} toneClass={CONFIDENCE_TONE[c.confidence] ?? ""}
              addRuleHref={raw ? ruleHref(row.id, raw) : null} />}
        {c.by === "admin" && !row.kindSet && <span className="text-muted-foreground"> - {d("byAdminRule")}</span>}</div>
      {KIND_HINTS.includes(kind) && <div className="text-muted-foreground" data-testid="discovered-kind-hint">{d(`kindHint.${kind}`)}</div>}
      {decided.length > 0 && <div className="text-muted-foreground" data-testid="discovered-kind-evidence">
        {decided.map((e) => e.rules!.filter((r) => r.kind === c.kind).map((r) => r.name).join(", ")).join("; ")}</div>}
      {c.osFamily && c.osFamily.family !== "unknown" && <div data-testid="discovered-os-family"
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

/** The operating system: AD's, else what the classification found; its end of life under it */
function OsText({ row }: { row: DiscoveredRow }) {
  return <>{row.os_name || (row.classification?.os
    ? [row.classification.os.name, row.classification.os.release].filter(Boolean).join(" ")
    : <span className="text-muted-foreground">-</span>)}
    {row.eol && <div><EolLine eol={row.eol} /></div>}</>;
}
