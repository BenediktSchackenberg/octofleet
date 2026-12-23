"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Archive, Bug, ChevronDown, ChevronRight, Clock, ExternalLink, Flame, ListFilter, Loader2, RefreshCw, ShieldCheck, X } from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { formatDateTime, formatLocalDate, formatMonth, formatTime } from "@/lib/format";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useLiveReload } from "@/hooks/useLiveReload";
import { Button } from "@/components/ui/button";
import { Section } from "@/components/ui/facts";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CveLink, type CveSource } from "@/components/cve-link";
import { CoverageLine, KevBadge, StaleFeedsLine, type Coverage, type KevEntry, type StaleFeed } from "@/components/vulnerability-reliability";
import { BusyButton } from "@/components/ui/busy-button";

export interface NodeVulnerability {
  cve_id: string;
  software_name: string;
  software_version: string;
  description?: string | null;
  cvss_score?: number | null;
  cvss_vector?: string | null;
  severity?: string | null;
  published_date?: string | null;
  packages?: string[];
  fixed_version?: string | null;
  /** other_line: a side-by-side product (Visual C++, .NET, Java) whose fix is only in another line */
  fix_status?: "fixed" | "none" | "unknown" | "other_line";
  fixed_other_line?: OtherLineFix | null;
  /** Fleet views: the number of nodes the CVE affects. */
  affected_nodes?: number;
  /** Fleet views: on how many of them the package manager offers the fixed version now. */
  fix_offered_nodes?: number;
  /** Microsoft reports the CVE as exploited (MSRC: Windows, Exchange, SharePoint, SQL Server, .NET Framework). */
  exploited?: boolean;
  /** A finding from Microsoft's Security Update Guide; with fix_status "none": no fix yet (mitigation on MSRC). */
  microsoft?: boolean;
  /** In CISA's Known Exploited Vulnerabilities catalog */
  kev?: KevEntry | null;
  /** The source that reported the CVE (its link) and, for OSV, the advisory */
  source?: CveSource;
  osv_id?: string | null;
  reference_urls?: string[] | null;
  /** Microsoft's mitigation text of a CVE without a fix */
  mitigation?: string | null;
}

/** CVEs by their worst severity on the node (each CVE once) */
type SeverityCounts = Record<"CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "UNKNOWN", number>;

/** The node's software versions a scan looks at, and how many the last scan did not check; `windows`:
 *  they are programs (Windows), else packages. */
export interface NodePrograms { total: number; not_checked: number; windows: boolean }

/** Since when a node waits for its first scan ("new") or for a scan after its software changed. */
export interface NotScanned { since: string | null; reason: "new" | "software_changed" }

interface NodeVulnerabilitiesResponse {
  node: { id: string; hostname: string };
  programs?: NodePrograms;
  not_scanned_yet?: NotScanned | null;
  vulnerabilities: NodeVulnerability[];
  /** all CVEs of the node (or update); matching: those the severity and search leave */
  count: number;
  severity_counts?: SeverityCounts;
  matching?: number;
  /** One update across the fleet: nodes offered a version of it, and nodes where that version fixes a CVE. */
  update_offered_nodes?: number;
  kev_count?: number;
  fix_offered_nodes?: number;
}

/** CVEs of one node that one update fixes (source package on Linux, product on Windows). */
export interface VulnerabilityGroup {
  fix_unit: string;
  fix_unit_version: string;
  kernel_state: "running" | "old" | "pending" | null;
  packages: string[];
  cve_count: number;
  fixable_count: number;
  unknown_fix_count: number;
  /** CVEs fixed only in another line of a side-by-side product (not fixable here) */
  other_line_count?: number;
  fixed_other_line?: OtherLineFix | null;
  critical: number;
  high: number;
  medium: number;
  low: number;
  max_severity: string;
  max_cvss: number | null;
  exploited_count?: number;
  /** CVEs of the update in CISA's KEV catalog */
  kev_count?: number;
}

/** Whether a Windows node's build could be checked against Microsoft's Security Update Guide. */
interface WindowsUpdates {
  status: "checked" | "unknown";
  reason: "no_build" | "unsupported_release" | "no_data" | null;
  os_build: string | null;
  product: string | null;
  latest_kb?: string;
  latest_build?: string;
  up_to_date?: boolean;
}

/** Microsoft's data as the server has it (backend msrc.data_state): checked by the scheduled sync and before
 *  each scan of a Windows node */
export interface MicrosoftData {
  /** false with MSRC_SYNC=off: the server does not download it */
  enabled: boolean;
  /** "2026-12": the newest stored month; null before the first download */
  newest_month: string | null;
  /** the month of the newest Patch Tuesday */
  current_month: string | null;
  checked_at: string | null;
  error: string | null;
  /** Microsoft limits requests: not asked again before this time (the stored data is used meanwhile) */
  retry_at?: string | null;
}

/** Whether the scan can check the node's OS release at all (Windows; Linux releases with an advisory source) */
interface ScanSupport { supported: boolean | null; partial?: boolean; os: string | null }

interface NodeVulnerabilityGroupsResponse {
  node: { id: string; hostname: string };
  scan_support?: ScanSupport;
  groups: VulnerabilityGroup[];
  count: number;
  scan?: ScanStatus;
  windows_updates?: WindowsUpdates | null;
  /** Windows: Microsoft's data (MSRC) - the newest stored month and the last check; null for other nodes */
  microsoft_data?: MicrosoftData | null;
  severity_counts?: SeverityCounts;
  programs?: NodePrograms;
  /** older kernels, installed but not running: not counted, so the API sends them without CVE counts */
  old_kernels?: OldKernel[];
  /** NVD matches through an "every version" entry judged implausible: not counted, listed apart with why */
  not_counted?: NotCounted;
  /** checked share of the node's software by source, and the feeds whose data is out of date */
  coverage?: Coverage | null;
  stale_feeds?: StaleFeed[];
  /** CVEs a mitigation covers on the node (not counted): listed apart with their evidence */
  mitigated?: MitigatedCve[];
}

/** A CVE the node has mitigated (Vulnerabilities -> Mitigations): open again when the check fails */
export interface MitigatedCve {
  cve_id: string;
  severity: string | null;
  cvss_score: number | null;
  description: string | null;
  product: string | null;
  evidence: { definition: string; source: "microsoft_em" | "custom"; title: string; kind: string; source_url?: string | null;
    applied?: string; rule?: string; path?: string; service?: string; startMode?: string; state?: string };
  since: string | null;
}

/** A finding that is listed apart instead of counted, with the facts its reason names */
export interface NotCountedFinding {
  cve_id: string;
  software_name: string;
  software_version: string;
  severity: string;
  cvss_score: number | null;
  published_date: string | null;
  description?: string | null;
  /** "every_version": NVD lists every version of the product, without a version range */
  reason_code: string;
  /** the reason in English (API clients); the UI builds its own from the fields below */
  reason: string;
  /** the newest version NVD named for the product when the CVE was published (null: none) */
  known_version: string | null;
  /** release lines between known_version and the installed version */
  newer_lines?: number | null;
}

export interface NotCounted { count: number; findings: NotCountedFinding[] }

/** An older kernel that is installed but not running (a cleanup hint) */
interface OldKernel {
  fix_unit: string;
  fix_unit_version: string;
  packages: string[];
}

/** The running scan (with progress) and the last finished one, from the API. */
export interface ScanStatus {
  /** node_scan: a scan of this node only (node page), not of the fleet. */
  running_scan: { id: number; cancel_requested: boolean; started_at: string; checked: number; total: number; node_scan?: boolean } | null;
  last_completed_scan: { completed_at: string; status: string; packages_scanned: number; error_packages: number; node_scan?: boolean } | null;
  /** node page: no finished scan covers the node's current software yet (the last scan is older than the node or its change) */
  not_scanned_yet?: NotScanned | null;
}

/** Data older than this is marked as stale. */
const STALE_DAYS = 7;

function relativeAge(ms: number, t: (key: string, params?: Record<string, string | number>) => string) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return t("time.secondsAgo", { seconds });
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return t("time.minutesAgo", { minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return t("time.hoursAgo", { hours });
  return t("time.daysAgo", { days: Math.floor(hours / 24) });
}

/** "3 hours ago" for a timestamp, in the user's language */
export function useRelativeAge() {
  const { t } = useI18n();
  return (value: string) => relativeAge(Date.now() - new Date(value).getTime(), t);
}

/** How current the vulnerability data is: a running scan with its progress, or the age of the last finished scan. */
export function ScanStatusBanner({ status, onStop, inline = false, onlyNotable = false }: {
  status?: ScanStatus | null; onStop?: (scanId: number) => void;
  /** only a running scan, stale or partial data or no scan at all - a page that shows the last scan itself */
  onlyNotable?: boolean;
  /** one line of text (node page) instead of a box: grey, amber when stale, blue while a scan runs */
  inline?: boolean;
}) {
  const { t } = useI18n();
  if (!status) return null;
  if (inline) return <ScanStatusLine status={status} />;
  const s = (key: string, params?: Record<string, string | number>) => t(`vulnerabilityScan.${key}`, params);
  const warnClass = "border-yellow-500/40 bg-yellow-500/10 text-yellow-800 dark:text-yellow-300";
  const running = status.running_scan;
  if (running) {
    const started = new Date(running.started_at);
    return (
      <div role="status" className="flex items-start gap-2 rounded-lg border border-blue-500/40 bg-blue-500/10 p-3 text-sm text-blue-800 dark:text-blue-300">
        <Loader2 className="h-4 w-4 mt-0.5 shrink-0 animate-spin" />
        <span className="flex-1">{s(running.node_scan ? "nodeRunning" : "running", {
          time: formatTime(started),
          minutes: Math.max(0, Math.floor((Date.now() - started.getTime()) / 60000)),
          checked: Math.min(running.checked, running.total),
          total: running.total,
        })}</span>
        {onStop && (
          <Button size="sm" variant="outline" disabled={running.cancel_requested} onClick={() => onStop(running.id)}>
            {running.cancel_requested ? s("stopping") : s("stop")}
          </Button>
        )}
      </div>
    );
  }
  const last = status.last_completed_scan;
  if (!last) return <div role="status" className={`rounded-lg border p-3 text-sm ${warnClass}`}>{s("none")}</div>;
  const age = Date.now() - new Date(last.completed_at).getTime();
  const stale = age > STALE_DAYS * 24 * 60 * 60 * 1000;
  const partial = last.status === "partial";
  if (onlyNotable && !stale && !partial) return null;
  return (
    <div role="status" className={`rounded-lg border p-3 text-sm ${stale || partial ? warnClass : "text-muted-foreground"}`}>
      {s(last.node_scan ? "nodeDataFrom" : "dataFrom", { time: formatDateTime(last.completed_at), age: relativeAge(age, t) })}
      {partial && <> {s("partial", { count: last.error_packages })}</>}
      {stale && <> {s("stale", { days: STALE_DAYS })}</>}
    </div>
  );
}

/** ScanStatusBanner as one line of text with an icon */
function ScanStatusLine({ status }: { status: ScanStatus }) {
  const { t } = useI18n();
  // the age against when the line was first shown, not a clock read on every render
  const [now] = useState(() => Date.now());
  const s = (key: string, params?: Record<string, string | number>) => t(`vulnerabilityScan.${key}`, params);
  const line = "flex items-start gap-2 text-sm";
  const running = status.running_scan;
  if (running) {
    const started = new Date(running.started_at);
    return (
      <p role="status" className={`${line} text-blue-600 dark:text-blue-400`}>
        <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin" aria-hidden="true" />
        {s(running.node_scan ? "nodeRunning" : "running", {
          time: formatTime(started),
          minutes: Math.max(0, Math.floor((now - started.getTime()) / 60000)),
          checked: Math.min(running.checked, running.total),
          total: running.total,
        })}
      </p>
    );
  }
  const last = status.last_completed_scan;
  const warn = `${line} text-amber-600 dark:text-amber-500`;
  // a scan from before the node existed (or before its software changed) does not describe it
  if (status.not_scanned_yet) {
    const since = status.not_scanned_yet.since ? formatDateTime(status.not_scanned_yet.since) : "-";
    return (
      <p role="status" className={warn}>
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        {s(status.not_scanned_yet.reason === "new" ? "notScannedNew" : "notScannedChanged", { time: since })}
      </p>
    );
  }
  if (!last) return <p role="status" className={warn}><AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />{s("none")}</p>;
  const age = now - new Date(last.completed_at).getTime();
  const stale = age > STALE_DAYS * 24 * 60 * 60 * 1000;
  const partial = last.status === "partial";
  const Icon = stale || partial ? AlertTriangle : Clock;
  return (
    <p role="status" className={stale || partial ? warn : `${line} text-muted-foreground`}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>
        {s(last.node_scan ? "nodeDataFrom" : "dataFrom", { time: formatDateTime(last.completed_at), age: relativeAge(age, t) })}
        {partial && <> {s("partial", { count: last.error_packages })}</>}
        {stale && <> {s("stale", { days: STALE_DAYS })}</>}
      </span>
    </p>
  );
}

const PAGE_SIZE = 100;

export function severityClass(severity?: string | null): string {
  switch ((severity || "").toUpperCase()) {
    case "CRITICAL": return "bg-red-600 text-white";
    case "HIGH": return "bg-orange-500 text-white";
    case "MEDIUM": return "bg-yellow-500 text-black";
    case "LOW": return "bg-blue-500 text-white";
    default: return "bg-zinc-600 text-white";
  }
}


/** CVSS version label: "v3.1", or for 4.0 the FIRST nomenclature, e.g. "v4.0-BT" (base + threat metrics). */
export function cvssVersionLabel(vector?: string | null): string | null {
  const match = (vector || "").match(/^CVSS:(\d\.\d)\//);
  if (!match) return null;
  if (match[1] !== "4.0") return `v${match[1]}`;
  const metrics = Object.fromEntries((vector as string).split("/").slice(1).map((part) => part.split(":")));
  const given = (keys: string[]) => keys.some((key) => metrics[key] && metrics[key] !== "X");
  const threat = given(["E"]);
  const environmental = given(["CR", "IR", "AR", "MAV", "MAC", "MAT", "MPR", "MUI", "MVC", "MVI", "MVA", "MSC", "MSI", "MSA"]);
  return `v4.0-B${threat ? "T" : ""}${environmental ? "E" : ""}`;
}

/** A CVSS score, with its version unless a table shows that in its own column; the full vector as tooltip. */
export function CvssScore({ score, vector, version = true }: { score?: number | null; vector?: string | null; version?: boolean }) {
  if (score == null) return <>-</>;
  const label = version ? cvssVersionLabel(vector) : null;
  return (
    <span title={vector || undefined}>
      {Number(score).toFixed(1)}
      {label && <span className="ml-1 text-[10px] font-normal opacity-70">{label}</span>}
    </span>
  );
}

/** Link target for a node's vulnerabilities: one update in the grouped view, or the CVE list filtered by severity. */
/** Link to a node's Vulnerabilities tab. nodeId is the node's UUID - not its hostname: node pages resolve
 * UUIDs and agent IDs, and an agent ID can differ from the hostname. */
export function nodeVulnerabilitiesHref(nodeId: string,
  target?: { unit: string; version: string } | { severity: string } | { cve: string }) {
  const base = `/nodes/${encodeURIComponent(nodeId)}?tab=vulnerabilities`;
  if (!target) return base;
  if ("severity" in target) return `${base}&view=cves&severity=${encodeURIComponent(target.severity.toUpperCase())}`;
  if ("cve" in target) return `${base}&view=cves&q=${encodeURIComponent(target.cve)}`;
  return `${base}&unit=${encodeURIComponent(target.unit)}&unit_version=${encodeURIComponent(target.version)}`;
}

/** Number of known vulnerabilities of a node, or null while loading or on error. */
/** The node's CVE count for its tab label; "-" when the scan cannot check the node's release (0 would read as clean). */
export function useNodeVulnerabilityCount(nodeId: string) {
  return useNodeVulnerabilitySummary(nodeId).count;
}

/** The node's CVE count and the worst severity among them (the list is most severe first, so the first
 *  entry of one request says it) - for the tab label and its colour. The count is "-" when the scan
 *  cannot check the node's release (0 would read as clean). */
export interface NodeVulnerabilitySummary {
  count: number | "-" | null;
  worst: string | null;
  /** software versions the last scan did not check (null: not loaded) */
  notChecked?: number | null;
  /** no finished scan covers the node's current software yet */
  notScanned?: boolean;
}

export function useNodeVulnerabilitySummary(nodeId: string): NodeVulnerabilitySummary {
  const [summary, setSummary] = useState<NodeVulnerabilitySummary>({ count: null, worst: null });
  // loaded again when a scan of the node finishes (the tab says so), on focus and every 60 s while visible
  const live = useLiveReload();
  const changed = useVulnerabilitiesChanged(nodeId);
  useEffect(() => {
    let active = true;
    apiClient.get<NodeVulnerabilitiesResponse & { scan_support?: ScanSupport }>(`/vulnerabilities/node/${encodeURIComponent(nodeId)}?limit=1`, { showErrorToast: false })
      .then((d) => {
        if (!active) return;
        if (d?.scan_support?.supported === false) { setSummary({ count: "-", worst: null }); return; }
        setSummary({ count: d?.count ?? null, worst: String(d?.vulnerabilities?.[0]?.severity ?? "").toUpperCase() || null,
          notChecked: d?.programs?.not_checked ?? null, notScanned: !!d?.not_scanned_yet });
      })
      .catch(() => { if (active) setSummary({ count: null, worst: null }); });
    return () => { active = false; };
  }, [nodeId, live, changed]);
  return summary;
}

const CHANGED_EVENT = "octofleet:node-vulnerabilities-changed";

/** A scan of the node finished (or a fleet scan the tab followed): the page's other readers load again. */
function notifyVulnerabilitiesChanged(nodeId: string) {
  window.dispatchEvent(new CustomEvent(CHANGED_EVENT, { detail: nodeId }));
}

/** A counter that grows with each notifyVulnerabilitiesChanged for this node. */
function useVulnerabilitiesChanged(nodeId: string): number {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const changed = (event: Event) => { if ((event as CustomEvent<string>).detail === nodeId) setVersion((v) => v + 1); };
    window.addEventListener(CHANGED_EVENT, changed);
    return () => window.removeEventListener(CHANGED_EVENT, changed);
  }, [nodeId]);
  return version;
}

/** GET path; a new `version` loads it again and keeps the old data until the new one arrives. */
function useApi<T>(path: string | null, { version = 0, keepWhileLoading = false }: { version?: number; keepWhileLoading?: boolean } = {}) {
  // The result is kept with the path it belongs to, so another node shows "loading" until its own data
  // arrives. keepWhileLoading shows the last result of the same list meanwhile (more rows, another filter).
  const [result, setResult] = useState<{ path: string; data: T | null } | null>(null);
  const [last, setLast] = useState<{ path: string; data: T } | null>(null);
  useEffect(() => {
    if (!path) return;
    let active = true;
    apiClient.get<T>(path, { showErrorToast: false })
      .then((d) => { if (!active) return; setResult({ path, data: d ?? null }); if (d) setLast({ path, data: d }); })
      .catch(() => { if (active) setResult({ path, data: null }); });
    return () => { active = false; };
  }, [path, version]);
  const current = path && result?.path === path ? result : null;
  // only the same list (path without its query), never another node's
  const sameList = (a?: string | null, b?: string | null) => !!a && !!b && a.split("?")[0] === b.split("?")[0];
  const kept = keepWhileLoading && !current && last && sameList(last.path, path) ? last.data : null;
  return { data: current?.data ?? kept, failed: current !== null && current.data === null };
}

/** A fix NVD names in another line of a side-by-side product: that line installs next to this one, it does not replace it */
export interface OtherLineFix {
  version: string;
  line: string;
  installed_line: string;
}

/** Whether an update fixes the group's CVEs: how many are fixed, no fix yet, or not known (NVD). */
function GroupFix({ group }: { group: VulnerabilityGroup }) {
  const { t } = useI18n();
  if (group.fixable_count > 0) {
    return <span className="text-emerald-500">{t("nodes.vulnerabilities.fixAvailable", { count: group.fixable_count, total: group.cve_count })}</span>;
  }
  const other = group.fixed_other_line;
  if ((group.other_line_count ?? 0) > 0 && other) {
    return (
      <span data-testid="group-other-line" className="text-muted-foreground" title={t("nodes.vulnerabilities.otherLineHint", { line: other.line, installed: other.installed_line })}>
        {t("nodes.vulnerabilities.otherLineGroup", { line: other.line, installed: other.installed_line })}
      </span>
    );
  }
  return <span className="text-muted-foreground">{t(group.unknown_fix_count > 0 ? "nodes.vulnerabilities.fixUnknown" : "nodes.vulnerabilities.noFix")}</span>;
}

/** Microsoft's page for a CVE: its FAQ has the workaround or mitigation while there is no fix */
export function msrcUrl(cveId: string) {
  return `https://msrc.microsoft.com/update-guide/vulnerability/${encodeURIComponent(cveId)}`;
}

/** The product a Microsoft update is for ("Exchange Server SE"), when the unit is a KB and does not name it */
function microsoftProduct(unit: string, version: string, packages?: string[]) {
  const product = packages?.length === 1 ? packages[0] : null;
  return product && /^KB\d+$/.test(unit) && product !== version ? product : null;
}

function fixedIn(v: NodeVulnerability, t: (key: string) => string) {
  if (v.fixed_version) return v.fixed_version;
  return v.fix_status === "unknown" ? t("nodes.vulnerabilities.fixUnknown") : t("nodes.vulnerabilities.noFix");
}

const SEVERITY_TEXT = { critical: "text-red-500", high: "text-orange-500", medium: "text-yellow-500", low: "text-blue-500" } as const;

/** How many of an update's CVEs have each severity, e.g. "4 Critical · 58 High · 512 Medium". */
function SeverityCounts({ group }: { group: VulnerabilityGroup }) {
  const { t } = useI18n();
  const levels = (Object.keys(SEVERITY_TEXT) as (keyof typeof SEVERITY_TEXT)[]).filter((level) => group[level] > 0);
  return (
    <span className="inline-flex flex-wrap gap-x-2">
      {levels.map((level) => (
        <span key={level} className={SEVERITY_TEXT[level]}>
          {group[level]} {t(`nodes.vulnerabilities.severity.${level}`)}
        </span>
      ))}
    </span>
  );
}

function SeverityBadge({ severity }: { severity?: string | null }) {
  const { t } = useI18n();
  return (
    <span className={`px-2 py-0.5 rounded text-xs font-bold ${severityClass(severity)}`}>
      {t(`nodes.vulnerabilities.severity.${(severity || "unknown").toLowerCase()}`)}
    </span>
  );
}

function ExploitedBadge({ count }: { count?: number }) {
  const { t } = useI18n();
  return (
    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-xs font-sans font-bold bg-red-700 text-white" title={t("nodes.vulnerabilities.exploitedHint")}>
      <Flame className="size-3 shrink-0" aria-hidden="true" />
      {count ? t("nodes.vulnerabilities.exploitedCount", { count }) : t("nodes.vulnerabilities.exploited")}
    </span>
  );
}

/** Count of exploited CVEs in a group row: red text with an icon, like the severity counts next to it */
function ExploitedText({ count }: { count: number }) {
  const { t } = useI18n();
  return (
    <span className="inline-flex items-center gap-1 text-red-500" title={t("nodes.vulnerabilities.exploitedHint")}>
      <Flame className="size-3.5 shrink-0" aria-hidden="true" />
      {t("nodes.vulnerabilities.exploitedCount", { count })}
    </span>
  );
}

function KernelBadge({ state }: { state: VulnerabilityGroup["kernel_state"] }) {
  const { t } = useI18n();
  if (!state) return null;
  const label = { running: "kernelRunning", old: "kernelOld", pending: "kernelPending" }[state];
  const hint = state === "old" ? t("nodes.vulnerabilities.kernelOldHint") : state === "pending" ? t("nodes.vulnerabilities.kernelPendingHint") : undefined;
  const color = state === "old" ? "bg-zinc-600 text-white" : state === "pending" ? "bg-amber-600 text-white" : "bg-emerald-700 text-white";
  return <span className={`px-2 py-0.5 rounded text-xs ${color}`} title={hint}>{t(`nodes.vulnerabilities.${label}`)}</span>;
}

/** The CVEs of one update across all nodes (vulnerabilities page, "by software"), loaded when expanded. */
export function UpdateCves({ unit, version, affectedNodes }: { unit: string; version: string; affectedNodes?: number }) {
  const { t } = useI18n();
  const [shown, setShown] = useState(PAGE_SIZE);
  const { data, failed } = useApi<NodeVulnerabilitiesResponse>(
    `/vulnerabilities/by-software/cves?unit=${encodeURIComponent(unit)}&unit_version=${encodeURIComponent(version)}`);
  if (failed) return <p className="text-sm text-muted-foreground">{t("nodes.vulnerabilities.error")}</p>;
  if (!data) return <p className="text-sm text-muted-foreground animate-pulse">{t("nodes.vulnerabilities.loading")}</p>;
  const rows = data.vulnerabilities;
  return (
    <div className="space-y-2">
      {/* whether the fix can be installed now: what the nodes' package managers offer */}
      <p className="text-sm">
        {(data.fix_offered_nodes ?? 0) > 0 ? (
          <span className="text-green-500">{t("nodes.vulnerabilities.fixOfferedLine", { fix: data.fix_offered_nodes ?? 0, total: affectedNodes ?? "-" })}</span>
        ) : (
          <span className="text-muted-foreground">{t("nodes.vulnerabilities.fixNotOfferedLine")}</span>
        )}
        {(data.update_offered_nodes ?? 0) > (data.fix_offered_nodes ?? 0) && (
          <span className="text-amber-500"> {t("nodes.vulnerabilities.updateWithoutFixLine", { count: (data.update_offered_nodes ?? 0) - (data.fix_offered_nodes ?? 0) })}</span>
        )}
        {(data.fix_offered_nodes ?? 0) > 0 && (
          <span className="text-muted-foreground"> {t("nodes.vulnerabilities.installHint")} <Link href="/patches/updates" className="text-blue-400 hover:underline">{t("nodes.vulnerabilities.fleetUpdatesLink")}</Link></span>
        )}
      </p>
      <h4 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("nodes.vulnerabilities.updateCves", { count: rows.length })}</h4>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("nodes.vulnerabilities.cve")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.severityColumn")}</TableHead>
            <TableHead className="text-right">CVSS</TableHead>{/* i18n-ignore: name of the scoring system */}
            <TableHead>{t("nodes.vulnerabilities.cvssVersion")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.fixedIn")}</TableHead>
            <TableHead className="text-right">{t("nodes.vulnerabilities.nodesColumn")}</TableHead>
            <TableHead title={t("nodes.vulnerabilities.fixOfferedHelp")} className="cursor-help text-right underline decoration-dotted underline-offset-4">{t("nodes.vulnerabilities.fixOfferedColumn")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.slice(0, shown).map((v) => (
            <TableRow key={v.cve_id}>
              <CveCells v={v} />
              <FixedInCell v={v} />
              <TableCell className="text-right">{v.affected_nodes ?? "-"}</TableCell>
              <TableCell className={`text-right ${(v.fix_offered_nodes ?? 0) > 0 ? "text-green-500" : "text-muted-foreground"}`}>{v.fix_offered_nodes ?? 0}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {rows.length > shown && (
        <Button variant="outline" size="sm" onClick={() => setShown(shown + PAGE_SIZE)}>
          {t("nodes.vulnerabilities.showMore", { count: Math.min(PAGE_SIZE, rows.length - shown), remaining: rows.length - shown })}
        </Button>
      )}
    </div>
  );
}

interface UpdateNode {
  node_id: string; hostname: string; os_name: string | null; os_version: string | null; cves: number;
  /** the version the node's package manager offers now, and how many of the update's CVEs it fixes */
  offered_version?: string | null; fixes?: number;
}

const NODES_PAGE = 50;

/** The nodes one update's CVEs affect (vulnerabilities page, "by software"), a page at a time; each
 *  opens the node's Vulnerabilities tab on this update. */
export function UpdateNodes({ unit, version }: { unit: string; version: string }) {
  const { t } = useI18n();
  const [nodes, setNodes] = useState<UpdateNode[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const load = async (offset: number) => {
    setLoading(true);
    const res = await apiClient.get<{ total: number; nodes: UpdateNode[] }>(
      `/vulnerabilities/by-software/nodes?unit=${encodeURIComponent(unit)}&unit_version=${encodeURIComponent(version)}&limit=${NODES_PAGE}&offset=${offset}`,
      { showErrorToast: false });
    setLoading(false);
    if (!res) { setFailed(true); return; }
    setTotal(res.total);
    setNodes((prev) => offset === 0 ? res.nodes : [...prev, ...res.nodes]);
  };
  useEffect(() => { load(0); }, [unit, version]); // eslint-disable-line react-hooks/exhaustive-deps
  if (failed) return <p className="text-sm text-muted-foreground">{t("nodes.vulnerabilities.error")}</p>;
  if (total === null) return <p className="text-sm text-muted-foreground animate-pulse">{t("nodes.vulnerabilities.loading")}</p>;
  const remaining = total - nodes.length;
  return (
    <div className="space-y-2">
      <h4 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("nodes.vulnerabilities.updateNodes", { count: total })}</h4>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("nodes.vulnerabilities.nodesColumn")}</TableHead>
            <TableHead>OS</TableHead>
            <TableHead className="text-right">{t("nodes.vulnerabilities.updateNodeCves")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.offeredVersion")}</TableHead>
            <TableHead className="text-right">{t("nodes.vulnerabilities.fixesColumn")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {nodes.map((n) => (
            <TableRow key={n.node_id}>
              <TableCell><Link href={nodeVulnerabilitiesHref(n.node_id, { unit, version })} className="text-blue-400 hover:underline">{n.hostname}</Link></TableCell>
              <TableCell className="text-sm text-muted-foreground">{[n.os_name, n.os_version].filter(Boolean).join(" ") || "-"}</TableCell>
              <TableCell className="text-sm text-right tabular-nums">{n.cves}</TableCell>
              <TableCell className="font-mono text-sm text-muted-foreground">{n.offered_version ?? "-"}</TableCell>
              <TableCell className={`text-sm text-right tabular-nums ${(n.fixes ?? 0) > 0 ? "text-green-500" : "text-muted-foreground"}`}>{n.offered_version ? n.fixes ?? 0 : "-"}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {remaining > 0 && (
        <BusyButton variant="outline" size="sm" disabled={loading} onAction={() => load(nodes.length)}>
          {loading && <Loader2 className="animate-spin" />}
          {t("nodes.vulnerabilities.moreNodes", { count: Math.min(NODES_PAGE, remaining), remaining })}
        </BusyButton>
      )}
    </div>
  );
}

/** Whether the Windows build was checked against Microsoft's Security Update Guide - one line, amber when it could not be. */
function WindowsUpdatesNote({ state }: { state?: WindowsUpdates | null }) {
  const { t } = useI18n();
  if (!state) return null;
  const w = (key: string, params?: Record<string, string | number>) => t(`nodes.vulnerabilities.windows.${key}`, params);
  const params = { build: state.os_build ?? "-", product: state.product ?? "-", kb: state.latest_kb ?? "", latest: state.latest_build ?? "" };
  if (state.status !== "checked") {
    return (
      <p role="status" className="flex items-start gap-2 text-sm text-amber-600 dark:text-amber-500">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />{w(state.reason ?? "no_data", params)}
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      {w("checked", params)} {w(state.up_to_date ? "upToDate" : "behind", params)}
    </p>
  );
}

/** "checked 14:05" today, with the date on other days */
function checkedTime(value: string): string {
  const today = new Date().toDateString() === new Date(value).toDateString();
  return formatDateTime(value, today ? { hour: "numeric", minute: "2-digit" }
    : { year: "numeric", month: "2-digit", day: "2-digit", hour: "numeric", minute: "2-digit" });
}

/** One line on Microsoft's data a Windows node's CVEs come from: the month, whether the current Patch Tuesday's
 *  month is loaded (the wording of the Updates tab's "Microsoft:" item) and when it was checked - a scan checks
 *  it first - or why it could not be checked. */
export function MicrosoftDataLine({ data }: { data?: MicrosoftData | null }) {
  const { t } = useI18n();
  if (!data) return null;
  const m = (key: string, params?: Record<string, string | number>) => t(`nodes.vulnerabilities.microsoftData.${key}`, params);
  const month = formatMonth(data.newest_month), current = formatMonth(data.current_month);
  const notLoaded = !data.newest_month ? "none" : !!data.current_month && data.newest_month < data.current_month ? "older" : null;
  let text: string;
  let state: string;
  if (data.error && data.retry_at) {
    // Microsoft limits requests: when it is asked again, not the raw error
    state = "limited";
    text = m("limited", { time: checkedTime(data.retry_at) });
  } else if (data.error) {
    state = "failed";
    text = m("failed", { error: data.error });
  } else {
    const what = notLoaded === "none" ? m("noneLoaded") : notLoaded === "older" ? m("notLoaded", { month, current }) : m("loaded", { month });
    state = !data.enabled ? "off" : !data.checked_at ? "unchecked" : notLoaded ? "not-loaded" : "ok";
    text = !data.enabled ? m("off", { what }) : !data.checked_at ? m("unchecked", { what })
      : m("checked", { what, time: checkedTime(data.checked_at) });
  }
  const hint = [m("hint"), data.error && data.newest_month && m("failedHint", { month }),
    data.checked_at && formatDateTime(data.checked_at)].filter(Boolean).join("\n");
  return (
    <p data-testid="microsoft-data" data-state={state} title={hint}
      className={`flex items-start gap-2 text-sm ${state === "failed" || state === "limited" ? "text-amber-600 dark:text-amber-500" : "text-muted-foreground"}`}>
      {(state === "failed" || state === "limited") && <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />}
      {text}
    </p>
  );
}

/** Severities on the node tab as coloured text: critical red, high amber, the rest quiet (docs/UI-STYLE.md) */
const NODE_SEVERITY_TEXT: Record<string, string> = {
  CRITICAL: "text-red-500", HIGH: "text-amber-500", MEDIUM: "", LOW: "text-muted-foreground", UNKNOWN: "text-muted-foreground",
};

/** A severity tab with CVEs of it: the tab's own text colour, also in dark mode (as Failed on the Jobs list) */
const SEVERITY_TAB_TONE: Record<string, string> = { CRITICAL: "text-red-500 dark:text-red-500", HIGH: "text-amber-500 dark:text-amber-500" };

function SeverityText({ severity }: { severity?: string | null }) {
  const { t } = useI18n();
  const key = (severity || "unknown").toUpperCase();
  return <span className={NODE_SEVERITY_TEXT[key] ?? "text-muted-foreground"}>{t(`nodes.vulnerabilities.severity.${key.toLowerCase()}`)}</span>;
}

/** How many of an update's CVEs have each severity, as coloured text: "4 critical · 58 high · 512 medium" */
function GroupSeverities({ group }: { group: VulnerabilityGroup }) {
  const { t } = useI18n();
  const levels = (["critical", "high", "medium", "low"] as const).filter((level) => group[level] > 0);
  return (
    <span className="inline-flex flex-wrap gap-x-1.5 text-xs">
      {levels.map((level, i) => (
        <span key={level} className={NODE_SEVERITY_TEXT[level.toUpperCase()]}>
          {i > 0 && <span className="text-muted-foreground">· </span>}{group[level]} {t(`nodes.vulnerabilities.severity.${level}`)}
        </span>
      ))}
    </span>
  );
}

/** The running kernel (quiet) or a newer one waiting for a reboot (amber) */
function KernelText({ state }: { state: VulnerabilityGroup["kernel_state"] }) {
  const { t } = useI18n();
  if (state === "pending") return <span className="text-amber-500" title={t("nodes.vulnerabilities.kernelPendingHint")}>{t("nodes.vulnerabilities.kernelPending")}</span>;
  if (state === "running") return <span className="text-muted-foreground">{t("nodes.vulnerabilities.kernelRunning")}</span>;
  return null;
}

/** The CVE, linked to the source that reported it (Microsoft, OSV, NVD or CVE.org), with its badges */
function NvdLink({ v }: { v: NodeVulnerability }) {
  return (
    <span className="inline-flex items-center gap-2">
      <CveLink cveId={v.cve_id} source={v.source ?? (v.microsoft ? "microsoft" : undefined)} osvId={v.osv_id}
        references={v.reference_urls} title={v.description} />
      {v.exploited && <ExploitedBadge />}
      <KevBadge entry={v.kev} />
    </span>
  );
}

/** The columns every CVE table of the tab shares: CVE, severity, CVSS and its version */
function CveCells({ v }: { v: NodeVulnerability }) {
  return (
    <>
      <TableCell className="font-mono"><NvdLink v={v} /></TableCell>
      <TableCell><SeverityText severity={v.severity} /></TableCell>
      <TableCell className="text-right font-mono"><CvssScore score={v.cvss_score} vector={v.cvss_vector} version={false} /></TableCell>
      <TableCell className="font-mono text-xs text-muted-foreground" title={v.cvss_vector || undefined}>{cvssVersionLabel(v.cvss_vector)?.slice(1) ?? "-"}</TableCell>
    </>
  );
}

function FixedInCell({ v }: { v: NodeVulnerability }) {
  const { t } = useI18n();
  if (v.microsoft && v.fix_status === "none") {
    // Microsoft lists the CVE without a fix: a neutral badge, and Microsoft's page with the mitigation
    return (
      <TableCell>
        <span className="inline-flex items-center gap-2">
          <span className="px-2 py-0.5 rounded text-xs border text-muted-foreground" title={t("nodes.vulnerabilities.noFixYetHint")}>
            {t("nodes.vulnerabilities.noFix")}
          </span>
          <a href={msrcUrl(v.cve_id)} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-blue-400 hover:underline">
            {t("nodes.vulnerabilities.mitigation")} <ExternalLink className="size-3" aria-hidden="true" />
          </a>
        </span>
        {/* Microsoft's own workaround text, stored with the CVE: readable without leaving Octofleet */}
        {v.mitigation && <p data-testid="mitigation-text" className="mt-1 max-w-md whitespace-normal text-xs text-muted-foreground">{v.mitigation}</p>}
      </TableCell>
    );
  }
  const other = v.fixed_other_line;
  if (v.fix_status === "other_line" && other) {
    return (
      <TableCell data-testid="fix-other-line" className="text-muted-foreground">
        {t("nodes.vulnerabilities.otherLine", { line: other.line, installed: other.installed_line, version: other.version })}
        <p className="mt-1 max-w-md whitespace-normal text-xs">{t("nodes.vulnerabilities.otherLineHint", { line: other.line, installed: other.installed_line })}</p>
      </TableCell>
    );
  }
  if (other && v.fixed_version) {
    // one CVE, several packages: a fix for one line (e.g. 2015), and an old line next to it with none of its own
    return (
      <TableCell>
        <span className="font-mono">{fixedIn(v, t)}</span>
        <p data-testid="fix-other-line" className="mt-1 max-w-md whitespace-normal text-xs text-muted-foreground">
          {t("nodes.vulnerabilities.otherLine", { line: other.line, installed: other.installed_line, version: other.version })}
        </p>
      </TableCell>
    );
  }
  return <TableCell className={v.fixed_version ? "font-mono" : "text-muted-foreground"}>{fixedIn(v, t)}</TableCell>;
}

function PublishedCell({ v }: { v: NodeVulnerability }) {
  return <TableCell className="text-muted-foreground">{v.published_date ? formatLocalDate(v.published_date) : "-"}</TableCell>;
}

/** The CVEs of one update, loaded when its row is opened, a page at a time. */
function GroupCves({ nodeId, group }: { nodeId: string; group: VulnerabilityGroup }) {
  const { t } = useI18n();
  const { data, failed, loading, loadMore } = useCvePages(
    `/vulnerabilities/node/${encodeURIComponent(nodeId)}?unit=${encodeURIComponent(group.fix_unit)}&unit_version=${encodeURIComponent(group.fix_unit_version)}`);
  if (failed && !data) return <BusyButton variant="outline" busy={loading} onAction={loadMore}>{t("nodes.vulnerabilities.error")}</BusyButton>;
  if (!data) return <p className="text-sm text-muted-foreground animate-pulse">{t("nodes.vulnerabilities.loading")}</p>;
  const rows = data.vulnerabilities;
  const total = data.matching ?? data.count;
  return (
    <div className="space-y-2 py-2 pl-6">
      <p className="text-xs text-muted-foreground whitespace-normal">{group.packages.join(", ")}</p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("nodes.vulnerabilities.cve")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.severityColumn")}</TableHead>
            <TableHead className="text-right">CVSS</TableHead>{/* i18n-ignore: name of the scoring system */}
            <TableHead>{t("nodes.vulnerabilities.cvssVersion")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.fixedIn")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.published")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((v) => (
            <TableRow key={v.cve_id}>
              <CveCells v={v} />
              <FixedInCell v={v} />
              <PublishedCell v={v} />
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {total > rows.length && (
        <BusyButton variant="outline" size="sm" busy={loading} onAction={loadMore}>
          {t("nodes.vulnerabilities.showMore", { count: Math.min(PAGE_SIZE, total - rows.length), remaining: total - rows.length })}
        </BusyButton>
      )}
    </div>
  );
}

/** A node's vulnerabilities by the update that fixes them; a row opens its CVEs. */
function VulnerabilityGroups({ nodeId, groups }: { nodeId: string; groups: VulnerabilityGroup[] }) {
  const { t } = useI18n();
  const [open, setOpen] = useState<string | null>(null);
  // A link from the vulnerabilities page ("by software") opens the update it points to.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const unit = params.get("unit");
    if (!unit) return;
    const key = `${unit}|${params.get("unit_version") ?? ""}`;
    setOpen(key);
    setTimeout(() => document.getElementById(`update-${key}`)?.scrollIntoView({ block: "center" }), 300);
  }, []);
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{t("nodes.vulnerabilities.update")}</TableHead>
          <TableHead className="text-right">{t("nodes.vulnerabilities.cves")}</TableHead>
          <TableHead>{t("nodes.vulnerabilities.bySeverity")}</TableHead>
          <TableHead>{t("nodes.vulnerabilities.fix")}</TableHead>
          <TableHead className="text-right">{t("nodes.vulnerabilities.packagesColumn")}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {groups.map((g) => {
          const key = `${g.fix_unit}|${g.fix_unit_version}`;
          const expanded = open === key;
          const Chevron = expanded ? ChevronDown : ChevronRight;
          return [
            <TableRow key={key} id={`update-${key}`} className="cursor-pointer" onClick={() => setOpen(expanded ? null : key)} aria-expanded={expanded}>
              <TableCell>
                <span className="inline-flex items-center gap-2">
                  <Chevron className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="font-medium">{g.fix_unit}</span>
                  {microsoftProduct(g.fix_unit, g.fix_unit_version, g.packages) && (
                    <span>{microsoftProduct(g.fix_unit, g.fix_unit_version, g.packages)}</span>
                  )}
                  <span className="text-muted-foreground">{g.fix_unit_version}</span>
                  <KernelText state={g.kernel_state} />
                  {(g.exploited_count ?? 0) > 0 && <ExploitedText count={g.exploited_count ?? 0} />}
                  {(g.kev_count ?? 0) > 0 && <KevBadge count={g.kev_count} />}
                </span>
              </TableCell>
              <TableCell className="text-right font-mono">{g.cve_count}</TableCell>
              <TableCell><GroupSeverities group={g} /></TableCell>
              <TableCell><GroupFix group={g} /></TableCell>
              <TableCell className="text-right" title={g.packages.join(", ")}>{g.packages.length}</TableCell>
            </TableRow>,
            expanded && (
              <TableRow key={`${key}-cves`} className="hover:bg-transparent">
                <TableCell colSpan={5} className="whitespace-normal"><GroupCves nodeId={nodeId} group={g} /></TableCell>
              </TableRow>
            ),
          ];
        })}
      </TableBody>
    </Table>
  );
}

/** One row per CVE, filtered by severity and search on the server, a page at a time. */
function useCvePages(path: string, version = 0) {
  const key = JSON.stringify([path, version]);
  const [request, setRequest] = useState({ key, offset: 0, attempt: 0 });
  const offset = request.key === key ? request.offset : 0;
  const attempt = request.key === key ? request.attempt : 0;
  const [result, setResult] = useState<{
    key: string; offset: number; attempt: number; data: NodeVulnerabilitiesResponse | null; failed: boolean;
  } | null>(null);
  useEffect(() => {
    let active = true;
    const url = `${path}${path.includes("?") ? "&" : "?"}limit=${PAGE_SIZE}&offset=${offset}`;
    const finish = (answer: NodeVulnerabilitiesResponse | null) => {
      if (!active) return;
      setResult((previous) => {
        const kept = previous?.key === key ? previous.data : null;
        const data = answer ? { ...answer, vulnerabilities: offset > 0
          ? [...(kept?.vulnerabilities ?? []), ...answer.vulnerabilities] : answer.vulnerabilities } : kept;
        return { key, offset, attempt, data, failed: !answer };
      });
    };
    apiClient.get<NodeVulnerabilitiesResponse>(url, { showErrorToast: false })
      .then((answer) => finish(answer ?? null)).catch(() => finish(null));
    return () => { active = false; };
  }, [path, key, offset, attempt]);
  const current = result?.key === key ? result : null;
  return {
    data: current?.data ?? null,
    failed: current?.failed ?? false,
    loading: !current || current.offset !== offset || current.attempt !== attempt,
    loadMore: () => setRequest({ key, offset: current?.data?.vulnerabilities.length ?? 0, attempt: attempt + 1 }),
  };
}

function CveList({ nodeId, severity, query, version, total, onShowAll }: {
  nodeId: string; severity: string; query: string;
  /** reloads the list (a scan of the node finished) */
  version: number;
  /** all CVEs of the node, for "1 of 111 shown" */
  total: number;
  /** clears the severity and the search */
  onShowAll: () => void;
}) {
  const { t } = useI18n();
  const params = new URLSearchParams();
  if (severity !== "ALL") params.set("severity", severity);
  if (query.trim()) params.set("q", query.trim());
  const { data, failed, loading, loadMore } = useCvePages(`/vulnerabilities/node/${encodeURIComponent(nodeId)}?${params}`, version);
  if (failed && !data) return <BusyButton variant="outline" busy={loading} onAction={loadMore}>{t("nodes.vulnerabilities.error")}</BusyButton>;
  if (!data) return <p className="text-sm text-muted-foreground animate-pulse">{t("nodes.vulnerabilities.loading")}</p>;
  const rows = data.vulnerabilities;
  const matching = data.matching ?? rows.length;
  // A filtered list says so - which filters, how many of all - with one way back to all CVEs
  const filters = [
    severity !== "ALL" ? t(`nodes.vulnerabilities.severity.${severity.toLowerCase()}`) : null,
    query.trim() ? t("nodes.vulnerabilities.searchFilter", { q: query.trim() }) : null,
  ].filter(Boolean).join(", ");
  const filtered = filters ? (
    <p role="status" className="flex flex-wrap items-center gap-x-2 text-sm">
      <ListFilter className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <span>{t("nodes.vulnerabilities.filteredLine", { shown: matching, total, filters })}</span>
      <button type="button" onClick={onShowAll} className="text-blue-400 hover:underline">{t("nodes.vulnerabilities.showAll")}</button>
    </p>
  ) : null;
  if (matching === 0) return (
    <div className="space-y-2">
      {filtered}
      <p className="text-sm text-muted-foreground">{t("nodes.vulnerabilities.noMatch")}</p>
    </div>
  );
  return (
    <div className="space-y-3">
      {filtered}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("nodes.vulnerabilities.cve")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.severityColumn")}</TableHead>
            <TableHead className="text-right">CVSS</TableHead>{/* i18n-ignore: name of the scoring system */}
            <TableHead>{t("nodes.vulnerabilities.cvssVersion")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.update")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.fixedIn")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.published")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((v) => (
            <TableRow key={v.cve_id}>
              <CveCells v={v} />
              <TableCell title={(v.packages || []).join(", ") || undefined}>
                <span className="font-medium">{v.software_name}</span>
                {microsoftProduct(v.software_name, v.software_version, v.packages) && (
                  <span> {microsoftProduct(v.software_name, v.software_version, v.packages)}</span>
                )}
                <span className="text-muted-foreground"> {v.software_version}</span>
                {(v.packages?.length ?? 0) > 1 && (
                  <span className="text-xs text-muted-foreground"> {t("nodes.vulnerabilities.morePackages", { count: (v.packages?.length ?? 1) - 1 })}</span>
                )}
              </TableCell>
              <FixedInCell v={v} />
              <PublishedCell v={v} />
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {matching > rows.length && (
        <BusyButton variant="outline" size="sm" busy={loading} onAction={loadMore}>
          {t("nodes.vulnerabilities.showMore", { count: Math.min(PAGE_SIZE, matching - rows.length), remaining: matching - rows.length })}
        </BusyButton>
      )}
    </div>
  );
}

/** A node's vulnerabilities (node page tab): grouped by update, or as a flat CVE list. */
/** Seconds between reloads while a scan runs: this node's scan (seconds long) or a fleet scan. */
const NODE_SCAN_POLL_MS = 2000;

const FLEET_SCAN_POLL_MS = 15000;

interface ScanRecord { id: number; status: string; packages_scanned: number | null; error_message: string | null }

/** Scan now: checks this node's software versions (POST /vulnerabilities/scan?node=) and follows
 * the scan until it has finished; `onProgress` reloads the node's data while it runs and after. */
function useNodeScan(nodeId: string, onProgress: () => void) {
  const { t } = useI18n();
  const [scanId, setScanId] = useState<number | null>(null);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  const start = async () => {
    setMessage(null);
    const res = await apiClient.richPost<{ scan_id: number }>(
      `/vulnerabilities/scan?node=${encodeURIComponent(nodeId)}`, {}, { showErrorToast: false });
    if (res.ok && res.data) { setScanId(res.data.scan_id); onProgress(); }
    else setMessage({ text: t(res.status === 409 ? "nodes.vulnerabilities.scanBusy" : "nodes.vulnerabilities.scanStartFailed"), error: true });
  };
  useEffect(() => {
    if (scanId === null) return;
    let active = true;
    const timer = setInterval(async () => {
      const scan = await apiClient.get<ScanRecord>(`/vulnerabilities/scans/${scanId}`, { showErrorToast: false });
      if (!active || !scan) return;
      onProgress();
      if (scan.status === "running") return;
      setScanId(null);
      notifyVulnerabilitiesChanged(nodeId);
      setMessage(scan.status === "completed" || scan.status === "partial"
        ? { text: t("nodes.vulnerabilities.scanDone", { count: scan.packages_scanned ?? 0 }), error: false }
        : { text: t("nodes.vulnerabilities.scanFailed", { error: scan.error_message ?? scan.status }), error: true });
    }, NODE_SCAN_POLL_MS);
    return () => { active = false; clearInterval(timer); };
  }, [scanId]); // eslint-disable-line react-hooks/exhaustive-deps
  return { start, scanning: scanId !== null, message };
}

interface NotCheckedItem { name: string; version: string; publisher: string; reason: string }

/** "10 of 13 programs not checked": the CVE count says nothing about them. Opens the list with the reasons
 *  (loaded when opened); admins get a link to the mapping page, where a program is mapped to its NVD product. */
export function NotCheckedLine({ nodeId, programs, version }: { nodeId: string; programs?: NodePrograms; version: number }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotCheckedItem[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setFailed(false);
    apiClient.get<{ items: NotCheckedItem[] }>(`/vulnerabilities/node/${encodeURIComponent(nodeId)}/not-checked`, { showErrorToast: false })
      .then((d) => { if (active) setItems(d?.items ?? []); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [open, nodeId, version]);
  if (!programs || programs.not_checked === 0) return null;
  const v = (key: string, params?: Record<string, string | number>) => t(`nodes.vulnerabilities.${key}`, params);
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <div className="space-y-2">
      <p role="status" className="flex flex-wrap items-start gap-x-2 text-sm text-amber-600 dark:text-amber-500">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
          className="inline-flex items-center gap-1 hover:underline" data-testid="not-checked-toggle">
          {v(programs.windows ? "notCheckedPrograms" : "notCheckedPackages", { count: programs.not_checked, total: programs.total })}
          <Chevron className="size-3.5" aria-hidden="true" />
        </button>
        {hasPermission("settings:write") && (
          <Link href="/settings/vulnerability-mappings" className="text-blue-500 hover:underline">{v("notCheckedMapping")}</Link>
        )}
      </p>
      {open && (failed ? (
        <p className="text-sm text-muted-foreground">{v("error")}</p>
      ) : !items ? (
        <p className="text-sm text-muted-foreground animate-pulse">{v("loading")}</p>
      ) : (
        <Table data-testid="not-checked-list">
          <TableHeader>
            <TableRow>
              <TableHead>{v(programs.windows ? "notCheckedProgram" : "notCheckedPackage")}</TableHead>
              <TableHead>{v("notCheckedVersion")}</TableHead>
              <TableHead>{v("notCheckedPublisher")}</TableHead>
              <TableHead>{v("notCheckedReason")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((item) => (
              <TableRow key={`${item.name}|${item.version}|${item.publisher}`}>
                <TableCell className="font-medium">{item.name}</TableCell>
                <TableCell className="font-mono">{item.version}</TableCell>
                <TableCell className="text-muted-foreground">{item.publisher || "-"}</TableCell>
                <TableCell className="text-muted-foreground">{item.reason}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ))}
    </div>
  );
}

/** Older kernels that are installed but not running: not counted, a cleanup hint. */
/** What showed the mitigation in place: the applied EM mitigation, the rewrite rule or the service state */
function mitigationEvidence(e: MitigatedCve["evidence"], t: (key: string, vars?: Record<string, string | number>) => string): string {
  if (e.applied) return t("nodes.vulnerabilities.mitigatedApplied", { id: e.applied });
  if (e.rule) return t("nodes.vulnerabilities.mitigatedRule", { rule: e.rule, path: e.path ?? "/" });
  if (e.service) return t("nodes.vulnerabilities.mitigatedService", { service: e.service, state: [e.startMode, e.state].filter(Boolean).join(", ") });
  return "";
}

/** CVEs a mitigation covers on the node: not counted, open again as soon as the check fails */
function MitigatedCves({ items }: { items: MitigatedCve[] }) {
  const { t } = useI18n();
  return (
    <Section title={t("nodes.vulnerabilities.mitigated", { count: items.length })} icon={ShieldCheck}>
      <p className="mb-3 text-sm text-muted-foreground">
        {t("nodes.vulnerabilities.mitigatedHint")}{" "}
        <Link href="/settings/mitigations" className="text-primary hover:underline">{t("nodes.vulnerabilities.mitigatedManage")}</Link>
      </p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("nodes.vulnerabilities.cve")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.severityColumn")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.product")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.mitigatedBy")}</TableHead>
            <TableHead>{t("nodes.vulnerabilities.mitigatedSince")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((m) => (
            <TableRow key={m.cve_id}>
              <TableCell className="whitespace-nowrap"><CveLink cveId={m.cve_id} source="microsoft" /></TableCell>
              <TableCell><SeverityBadge severity={m.severity} /></TableCell>
              <TableCell>{m.product ?? "-"}</TableCell>
              <TableCell>
                <div>{m.evidence.title}</div>
                <div className="text-xs text-muted-foreground">{mitigationEvidence(m.evidence, t)}</div>
              </TableCell>
              <TableCell className="whitespace-nowrap">{m.since ? formatDateTime(m.since) : "-"}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}

function OldKernels({ kernels }: { kernels: OldKernel[] }) {
  const { t } = useI18n();
  return (
    <Section title={t("nodes.vulnerabilities.oldKernels", { count: kernels.length })} icon={Archive}>
      <p className="mb-3 text-sm text-muted-foreground">{t("nodes.vulnerabilities.oldKernelsHint")}</p>
      <details>
        <summary className="cursor-pointer text-sm text-muted-foreground hover:text-foreground">
          {t("nodes.vulnerabilities.oldKernelsShow", { count: kernels.length })}
        </summary>
        <Table className="mt-2">
          <TableHeader>
            <TableRow>
              <TableHead>{t("nodes.vulnerabilities.update")}</TableHead>
              <TableHead>{t("nodes.vulnerabilities.kernelVersion")}</TableHead>
              <TableHead>{t("nodes.vulnerabilities.packagesColumn")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {kernels.map((k) => (
              <TableRow key={`${k.fix_unit}|${k.fix_unit_version}`}>
                <TableCell className="font-medium">{k.fix_unit}</TableCell>
                <TableCell className="font-mono">{k.fix_unit_version}</TableCell>
                <TableCell className="text-muted-foreground">{k.packages.join(", ")}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </details>
    </Section>
  );
}

/** NVD matches through an "every version" entry judged implausible: not counted, listed with the reason per row. */
function NotCountedFindings({ notCounted }: { notCounted: NotCounted }) {
  const { t } = useI18n();
  const v = (key: string, params?: Record<string, string | number>) => t(`nodes.vulnerabilities.notCounted.${key}`, params);
  const reason = (f: NotCountedFinding) => {
    const params = { software: f.software_name, version: f.software_version, year: (f.published_date ?? "").slice(0, 4),
      known: f.known_version ?? "", lines: f.newer_lines ?? 0 };
    return f.reason_code === "every_version" ? v(f.known_version ? "everyVersion" : "everyVersionNoKnown", params) : f.reason;
  };
  // One CVE can hit several programs (CVE-2012-4929: Chrome and Firefox): the count is per CVE, the list per finding
  const findings = notCounted.findings.length;
  return (
    <Section title={findings === notCounted.count ? v("title", { count: notCounted.count }) : v("titleFindings", { count: notCounted.count, findings })}
      icon={Archive} testId="not-counted-section">
      <p className="mb-3 text-sm text-muted-foreground">{v("hint")}</p>
      <details>
        <summary className="cursor-pointer text-sm text-muted-foreground hover:text-foreground">
          {v("show", { findings })}
        </summary>
        <Table className="mt-2">
          <TableHeader>
            <TableRow>
              <TableHead>{t("nodes.vulnerabilities.cve")}</TableHead>
              <TableHead>{t("nodes.vulnerabilities.software")}</TableHead>
              <TableHead>{t("nodes.vulnerabilities.severityColumn")}</TableHead>
              <TableHead>{t("nodes.vulnerabilities.published")}</TableHead>
              <TableHead>{v("reason")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {notCounted.findings.map((f) => (
              <TableRow key={`${f.cve_id}|${f.software_name}|${f.software_version}`} data-testid="not-counted-row">
                <TableCell className="font-mono"><CveLink cveId={f.cve_id} source="nvd" title={f.description ?? undefined} /></TableCell>
                <TableCell>{f.software_name} <span className="font-mono text-muted-foreground">{f.software_version}</span></TableCell>
                <TableCell><SeverityText severity={f.severity} /></TableCell>
                <TableCell className="text-muted-foreground">{f.published_date ? formatLocalDate(f.published_date) : "-"}</TableCell>
                <TableCell className="max-w-md whitespace-normal text-xs text-muted-foreground">{reason(f)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </details>
    </Section>
  );
}

/** What the line tabs filter by: the updates, all CVEs or the CVEs of one severity */
type VulnerabilityFilter = "groups" | "ALL" | (typeof SEVERITY_FILTERS)[number];

const SEVERITY_FILTERS = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"] as const;

/** The filter from the URL: ?view=cves (all CVEs), with &severity= one severity; otherwise by update */
function filterFromUrl(): VulnerabilityFilter {
  const params = new URLSearchParams(window.location.search);
  if (params.get("view") !== "cves") return "groups";
  const severity = (params.get("severity") || "").toUpperCase();
  return (SEVERITY_FILTERS as readonly string[]).includes(severity) ? severity as VulnerabilityFilter : "ALL";
}

/** Writes the filter and search to the URL (replaceState with null, so Next's useSearchParams follows) */
function writeFilterToUrl(filter: VulnerabilityFilter, query: string) {
  const url = new URL(window.location.href);
  url.searchParams.delete("unit");
  url.searchParams.delete("unit_version");
  if (filter === "groups") {
    url.searchParams.delete("view");
    url.searchParams.delete("severity");
  } else {
    url.searchParams.set("view", "cves");
    if (filter === "ALL") url.searchParams.delete("severity");
    else url.searchParams.set("severity", filter);
  }
  if (filter !== "groups" && query.trim()) url.searchParams.set("q", query.trim());
  else url.searchParams.delete("q");
  window.history.replaceState(null, "", url.pathname + url.search + url.hash);
}

/** A node's vulnerabilities (node page tab), in the style of docs/UI-STYLE.md: one line on what it
 *  shows and how current it is, line tabs with the counts (by update, all CVEs, each severity),
 *  the shared table, and older kernels as their own section. */
export function NodeVulnerabilities({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const [version, setVersion] = useState(0);
  const reload = () => setVersion((v) => v + 1);
  // Findings change without a scan of this page (the scheduled check of Microsoft's data, inventories):
  // loaded again on focus and every 60 s while the page is visible. Both counters only grow, so their sum is
  // a new version whenever either changes.
  const live = useLiveReload();
  const loaded = version + live;
  const groups = useApi<NodeVulnerabilityGroupsResponse>(`/vulnerabilities/node/${encodeURIComponent(nodeId)}/groups`, { version: loaded, keepWhileLoading: true });
  const data = groups.data;
  // Links open a severity (?view=cves&severity=HIGH) or a CVE (?view=cves&q=CVE-…); the tab renders on the client
  const [filter, setFilterState] = useState<VulnerabilityFilter>(() => (typeof window === "undefined" ? "groups" : filterFromUrl()));
  const urlQuery = () => (typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("q") ?? "");
  const [search, setSearch] = useState(urlQuery);
  const [query, setQuery] = useState(urlQuery);
  const scan = useNodeScan(nodeId, reload);
  const running = data?.scan?.running_scan;
  // A scan started elsewhere (another tab, the fleet page): follow it until it has finished.
  useEffect(() => {
    if (!running || scan.scanning) return;
    const timer = setTimeout(reload, running.node_scan ? NODE_SCAN_POLL_MS : FLEET_SCAN_POLL_MS);
    return () => clearTimeout(timer);
  }, [running, scan.scanning]);
  // ... and when it has, the tab's count follows
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !running) notifyVulnerabilitiesChanged(nodeId);
    wasRunning.current = !!running;
  }, [running, nodeId]);

  const busy = scan.scanning || !!running;
  const unsupported = data?.scan_support?.supported === false;
  // The search goes to the server once typing pauses
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search), 300);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    if (filter !== "groups") writeFilterToUrl(filter, query);
  }, [filter, query]);
  const setFilter = (value: string) => {
    const next = value as VulnerabilityFilter;
    setFilterState(next);
    writeFilterToUrl(next, query);
  };

  const counts = data?.severity_counts;
  const count = (severity: string) => counts?.[severity as keyof typeof counts] ?? 0;

  return (
    <div className="space-y-14">
      <Section title={t("nodes.vulnerabilities.sectionTitle")} icon={Bug}
        action={hasPermission("settings:write") && (
          <Button size="sm" variant="outline" className="shrink-0" onClick={scan.start} disabled={busy}
            aria-busy={busy || undefined} data-busy={busy ? "true" : undefined} title={t("nodes.vulnerabilities.scanNowHint")}>
            <RefreshCw className={busy ? "animate-spin" : ""} aria-hidden="true" />
            {busy ? t("nodes.vulnerabilities.scanning") : t("nodes.vulnerabilities.scanNow")}
          </Button>
        )}>
        <div className="mb-4 space-y-1">
          <p className="text-sm text-muted-foreground">{t("nodes.vulnerabilities.description")}</p>
          <ScanStatusBanner status={data?.scan} inline />
          {/* skipped software next to the count: 0 CVEs is not "secure" when programs were not checked */}
          {!data?.scan?.not_scanned_yet && !data?.scan?.running_scan && <NotCheckedLine nodeId={nodeId} programs={data?.programs} version={loaded} />}
          {scan.message && (
            <p role="status" className={`text-sm ${scan.message.error ? "text-red-500" : "text-muted-foreground"}`}>{scan.message.text}</p>
          )}
          {/* Arch and its derivatives: only key packages are checked, the rest is not */}
          {data?.scan_support?.partial && (
            <p role="status" className="flex items-start gap-2 text-sm text-amber-600 dark:text-amber-500">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              {t("nodes.vulnerabilities.partlyScanned", { os: data.scan_support.os ?? "-" })}
            </p>
          )}
          {/* a release the scan cannot check: no CVEs here would read as a clean node */}
          {unsupported && (
            <p role="status" className="flex items-start gap-2 text-sm text-amber-600 dark:text-amber-500">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              {t("nodes.vulnerabilities.notScanned", { os: data?.scan_support?.os ?? "-" })}
            </p>
          )}
          <WindowsUpdatesNote state={data?.windows_updates} />
          <MicrosoftDataLine data={data?.microsoft_data} />
          {/* a feed this node's findings come from is out of date (NVD down, Microsoft's month missing, ...) */}
          <StaleFeedsLine feeds={data?.stale_feeds} />
          {/* checked: n of m programs, by source; the rest is not checked (the review list) */}
          <CoverageLine coverage={data?.coverage} packages={data?.scan_support?.os ? !/windows/i.test(data.scan_support.os) : false} reviewLink />
        </div>
        {groups.failed ? (
          <p className="text-sm text-muted-foreground">{t("nodes.vulnerabilities.error")}</p>
        ) : !data ? (
          <p className="text-sm text-muted-foreground animate-pulse">{t("nodes.vulnerabilities.loading")}</p>
        ) : data.count === 0 ? (
          unsupported || data.scan?.not_scanned_yet ? null : <p className="text-sm text-muted-foreground">{t("nodes.vulnerabilities.none")}</p>
        ) : (
          <>
            {/* Each count once, in its tab; the tab is the filter. Critical red, high amber when there are any. */}
            <Tabs value={filter} onValueChange={setFilter}>
              <TabsList variant="line" aria-label={t("nodes.vulnerabilities.filterLabel")}
                className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
                <TabsTrigger value="groups">{t("nodes.vulnerabilities.viewGroups")} <span className="text-muted-foreground">{data.groups.length}</span></TabsTrigger>
                <TabsTrigger value="ALL">{t("nodes.vulnerabilities.viewCves")} <span className="text-muted-foreground">{data.count}</span></TabsTrigger>
                {SEVERITY_FILTERS.filter((s) => s !== "UNKNOWN" || count(s) > 0).map((s) => {
                  const tone = count(s) > 0 ? SEVERITY_TAB_TONE[s] ?? "" : "";
                  return (
                    <TabsTrigger key={s} value={s} className={tone}>
                      {t(`nodes.vulnerabilities.severity.${s.toLowerCase()}`)} <span className={tone ? "" : "text-muted-foreground"}>{count(s)}</span>
                    </TabsTrigger>
                  );
                })}
              </TabsList>
            </Tabs>
            {filter === "groups" ? (
              <div className="mt-3"><VulnerabilityGroups nodeId={nodeId} groups={data.groups} /></div>
            ) : (
              <>
                <div className="mt-4 mb-3 flex flex-wrap items-center gap-2">
                  <div className="relative w-full sm:w-64">
                    <input
                      type="search"
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder={t("nodes.vulnerabilities.search")}
                      aria-label={t("nodes.vulnerabilities.search")}
                      className={`h-8 w-full rounded-md border bg-background px-3 pr-8 text-sm ${search ? "border-foreground/40" : ""}`}
                    />
                    {search && (
                      <button type="button" onClick={() => { setSearch(""); setQuery(""); }} aria-label={t("nodes.vulnerabilities.clearSearch")}
                        className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground">
                        <X className="size-3.5" aria-hidden="true" />
                      </button>
                    )}
                  </div>
                </div>
                <CveList nodeId={nodeId} severity={filter} query={query} version={loaded} total={data.count}
                  onShowAll={() => { setSearch(""); setQuery(""); setFilterState("ALL"); writeFilterToUrl("ALL", ""); }} />
              </>
            )}
          </>
        )}
      </Section>
      {(data?.mitigated?.length ?? 0) > 0 && <MitigatedCves items={data!.mitigated!} />}
      {(data?.old_kernels?.length ?? 0) > 0 && <OldKernels kernels={data!.old_kernels!} />}
      {(data?.not_counted?.count ?? 0) > 0 && <NotCountedFindings notCounted={data!.not_counted!} />}
    </div>
  );
}

/** The updates of a node with the most severe CVEs, with a link to the full list (vulnerabilities page, "by node"). */
export function NodeVulnerabilityPreview({ nodeId, limit = 5 }: { nodeId: string; limit?: number }) {
  const { t } = useI18n();
  const { data, failed } = useApi<NodeVulnerabilityGroupsResponse>(`/vulnerabilities/node/${encodeURIComponent(nodeId)}/groups`);

  if (failed) return <p className="text-sm text-muted-foreground">{t("nodes.vulnerabilities.error")}</p>;
  if (!data) return <p className="text-sm text-muted-foreground animate-pulse">{t("nodes.vulnerabilities.loading")}</p>;

  return (
    <div className="space-y-2">
      <div className="text-sm font-medium">{t("nodes.vulnerabilities.topUpdates")}</div>
      <ul className="space-y-1">
        {data.groups.filter((g) => g.kernel_state !== "old").slice(0, limit).map((g) => (
          <li key={`${g.fix_unit}|${g.fix_unit_version}`} className="flex flex-wrap items-center gap-2 text-sm">
            <SeverityBadge severity={g.max_severity} />
            <Link href={nodeVulnerabilitiesHref(nodeId, { unit: g.fix_unit, version: g.fix_unit_version })}
              className="font-medium text-blue-400 hover:underline" title={t("nodes.vulnerabilities.openUpdate")}>
              {g.fix_unit}
            </Link>
            <span className="text-muted-foreground">{g.fix_unit_version}</span>
            <KernelBadge state={g.kernel_state} />
            {(g.exploited_count ?? 0) > 0 && <ExploitedBadge count={g.exploited_count} />}
                  {(g.kev_count ?? 0) > 0 && <KevBadge count={g.kev_count} />}
            <span className="text-muted-foreground">· {t("nodes.vulnerabilities.cveCount", { count: g.cve_count })}:</span>
            <SeverityCounts group={g} />
            <span className="text-muted-foreground">·</span>
            <GroupFix group={g} />
          </li>
        ))}
      </ul>
      <Link href={nodeVulnerabilitiesHref(nodeId)} className="text-sm text-blue-400 hover:underline inline-flex items-center gap-1">
        {t("nodes.vulnerabilities.showAll", { count: data.count })} →
      </Link>
    </div>
  );
}
