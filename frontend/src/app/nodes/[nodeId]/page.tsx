"use client";

import { useTabParam } from "@/hooks/useTabParam";
import { useState, useEffect, useRef, useSyncExternalStore } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { useNodeDetails } from "@/hooks/useNodeDetails";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import Link from "next/link";
import { Timeline } from "@/components/timeline";
import { ManageTagsDialog } from "@/components/manage-tags-dialog";
import { PerformanceTab } from "@/components/performance-tab";
import { NodeServices } from "@/components/node-services";
import { NodeAppControl } from "@/components/node-app-control";
import { PatchScanStatus, usePatchScan } from "@/components/patch-scan-status";
import { AvailableUpdates, UpdateRebootBadge, relevantUpdateCount, useAvailableUpdates } from "@/components/available-updates";
import { RebootButton, useNodeRebootStatus } from "@/components/reboot-dialog";
import { UpdateActions } from "@/components/node-update-actions";
import { UPDATE_COLS, installedUpdateType, resultVariant, type RebootBehavior, latestInstallEntry } from "@/lib/update-tables";
import {
  Activity, ArrowLeft, Bell, Bookmark, BrickWall, Briefcase, Bug, CalendarClock, Check, ChevronDown, ClipboardList, Cog, Cookie, Copy, Cpu, Crown, Download, ExternalLink, FileText, FolderTree, Globe, Gpu, HardDrive, HeartPulse, History, KeyRound, LayoutDashboard, LoaderCircle, Lock, LockKeyhole, MemoryStick, Monitor, Network, Package, Puzzle, ScrollText, Shield, ShieldAlert, ShieldCheck, SquareChevronRight, SquareTerminal, Stethoscope, TriangleAlert, User, UserCheck, Zap,
} from "lucide-react";
import { useFleetTree } from "@/components/fleet/FleetTree";
import { lastNodesList, scopeFromSearch, scopeLabel } from "@/lib/fleet-scope";
import { MonitoringHealthPanel } from "@/components/monitoring-health-panel";
import { FavoriteButton } from "@/components/FavoriteButton";
import { SearchSelect, groupOptions } from "@/components/search-select";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { hwNumber, hwText } from "@/lib/hardware";
import { RECOVERY_MIN_FREE_MB, partitionWarningKey, systemPartitionNotes, systemPartitionRows, volumeRows, winreState } from "@/lib/volumes";
import { adapterRows } from "@/lib/network";
import { useRecentlyOpened } from "@/hooks/useRecentlyOpened";
import { NodeRemovalBanner, RemoveNodeButton } from "@/components/node-removal";
import { NodeVulnerabilities, nodeVulnerabilitiesHref, useNodeVulnerabilityCount } from "@/components/node-vulnerabilities";
import { formatDate, formatDateTime as formatDateTimeIntl, formatLocalDate, formatNumber } from "@/lib/format";
import { copyText } from "@/lib/clipboard";
import { toast } from "sonner";

type Translate = ReturnType<typeof useI18n>["t"];

/** Windows Update result as reported by the agent ("Succeeded", …) or as the numeric WUA code. */
const UPDATE_RESULTS: Record<string, { key: string; ok: boolean }> = {
  "0": { key: "notStarted", ok: false }, NotStarted: { key: "notStarted", ok: false },
  "1": { key: "inProgress", ok: false }, InProgress: { key: "inProgress", ok: false },
  "2": { key: "succeeded", ok: true }, Succeeded: { key: "succeeded", ok: true },
  "3": { key: "succeededWithErrors", ok: false }, SucceededWithErrors: { key: "succeededWithErrors", ok: false },
  "4": { key: "failed", ok: false }, Failed: { key: "failed", ok: false },
  "5": { key: "aborted", ok: false }, Aborted: { key: "aborted", ok: false },
};

/**
 * What kind of Windows update an installed KB is, from its history title (e.g. "2026-10 Cumulative
 * Update for Microsoft server operating system ... (KB5128646)") or, without one, from the
 * Win32_QuickFixEngineering description ("Security Update", "Update").
 */
// Copy to clipboard component

// Card title icons: one size and colour on the whole page (they replace emojis)
const TITLE_ICON = "h-4 w-4 shrink-0 text-muted-foreground";

function CopyButton({ text, className = "" }: { text: string; className?: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  
  const handleCopy = async () => {
    // copyText falls back to execCommand: navigator.clipboard is missing over plain HTTP
    if (await copyText(text)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } else {
      console.error("Failed to copy");
    }
  };
  
  return (
    <button
      onClick={handleCopy}
      className={`inline-flex items-center gap-1 px-2 py-1 text-xs rounded hover:bg-muted transition-colors ${className}`}
      title={copied ? t("nodeDetail.copy.copied") : t("nodeDetail.copy.title")}
    >
      {copied ? (
        <><Check className="h-3 w-3 text-green-500" /> {t("nodeDetail.copy.copied")}</>
      ) : (
        <><Copy className="h-3 w-3" /> {t("nodeDetail.copy.copy")}</>
      )}
    </button>
  );
}

/** Dates from the agent: ISO strings, or "/Date(1731234567000)/" from Windows PowerShell's ConvertTo-Json. */
function agentDate(value: unknown): Date | null {
  if (typeof value !== "string" || !value) return null;
  const ms = /\/Date\((-?\d+)\)\//.exec(value);
  const date = ms ? new Date(Number(ms[1])) : new Date(value);
  return Number.isNaN(date.getTime()) || date.getFullYear() < 2000 ? null : date;
}

/** TPM manufacturer: the readable id ("MSFT"), or the numeric id decoded to its four ASCII letters. */
function tpmManufacturer(tpm: any): string | null {
  if (tpm?.manufacturerIdTxt?.trim()) return tpm.manufacturerIdTxt.trim();
  const id = Number(tpm?.manufacturerId);
  if (!Number.isInteger(id) || id <= 0) return tpm?.manufacturer ?? null;
  const text = [24, 16, 8, 0].map((shift) => String.fromCharCode((id >> shift) & 0xff)).join("").replace(/\0/g, "").trim();
  return /^[\x20-\x7e]+$/.test(text) ? text : String(id);
}

/** Cookie categories as the API names them -> translation keys. */
const COOKIE_CATEGORIES: Record<string, string> = {
  "Banking/Finance": "banking", "Password Manager": "passwordManager", "Cloud Provider": "cloud",
  "Email": "email", "Auth Provider": "authProvider", "Communication": "communication", "Sensitive": "sensitive",
};

/** Firewall profiles: the agent sends a list of {name, enabled}; older data a map name -> {enabled}. */
function firewallProfiles(profiles: unknown): [string, { enabled?: boolean | null }][] {
  if (Array.isArray(profiles)) return profiles.map((p: any) => [String(p?.name ?? "?"), p]);
  return Object.entries((profiles as Record<string, { enabled?: boolean }>) || {});
}

type SecureBootCerts = {
  kek2023?: boolean | null; windowsUefiCa2023?: boolean | null; pca2011Revoked?: boolean | null;
  uefiCa2023Status?: string | null; bootManager?: { version?: string | null; issuer?: string | null } | null;
} | null | undefined;

/** The 2011 -> 2023 certificate rollout: what the firmware holds and Windows' status (unknown rows are left out) */
function SecureBootCertificateRows({ t, certs }: { t: (key: string, vars?: Record<string, string | number>) => string; certs: SecureBootCerts }) {
  if (!certs) return null;
  const yesNo = (v: boolean | null | undefined) => (v === true ? t("common.yes") : v === false ? t("common.no") : null);
  const bm = certs.bootManager;
  return (
    <>
      <InfoRow label={t("nodeDetail.secureBoot.kek2023")} value={yesNo(certs.kek2023)} />
      <InfoRow label={t("nodeDetail.secureBoot.db2023")} value={yesNo(certs.windowsUefiCa2023)} />
      <InfoRow label={t("nodeDetail.secureBoot.pca2011Revoked")} value={yesNo(certs.pca2011Revoked)} />
      <InfoRow label={t("nodeDetail.secureBoot.updateStatus")} value={certs.uefiCa2023Status} />
      <InfoRow label={t("nodeDetail.secureBoot.bootManager")} value={bm?.issuer ? `${bm.issuer}${bm.version ? ` (${bm.version})` : ""}` : null} />
    </>
  );
}

function secureBootIssueText(t: (key: string, vars?: Record<string, string | number>) => string, issue: { kind: string; status?: string; error?: string }): string {
  switch (issue.kind) {
    case "secureBootCerts2011": return t("hardwareFleet.issueSecureBootCerts2011");
    case "secureBootUpdatePending": return t("hardwareFleet.issueSecureBootUpdatePending", { status: issue.status ?? "?" });
    case "secureBootUpdateError": return t("hardwareFleet.issueSecureBootUpdateError", { error: issue.error ?? "?" });
    case "bootManager2011": return t("hardwareFleet.issueBootManager2011");
    default: return issue.kind;
  }
}

function InfoRow({ label, value }: { label: string; value: string | null | undefined }) {
  if (!value) return null;
  return (
    <div className="flex justify-between text-sm">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-mono text-xs max-w-[60%] truncate" title={value}>{value}</span>
    </div>
  );
}

function getStatusBadge(lastSeen: string, t: Translate) {
  const lastSeenDate = new Date(lastSeen);
  const now = new Date();
  const diffMinutes = (now.getTime() - lastSeenDate.getTime()) / 1000 / 60;
  
  if (diffMinutes < 5) {
    return <Badge className="bg-green-600 text-white">{t("common.online")}</Badge>;
  } else if (diffMinutes < 60) {
    return <Badge className="bg-yellow-600 text-white">{t("nodeDetail.away")}</Badge>;
  } else {
    return <Badge variant="secondary">{t("common.offline")}</Badge>;
  }
}

function formatDateTime(dateStr: string) {
  const date = new Date(dateStr);
  return formatDateTimeIntl(date, {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  });
}

// Move to Group dropdown button
function MoveToGroupButton({ nodeId, onMoved }: { nodeId: string; onMoved?: () => void }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [groups, setGroups] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open && groups.length === 0) {
      setLoading(true);
      apiClient.get<any>("/groups")
        .then((data) => setGroups(Array.isArray(data) ? data : data?.groups || []))
        .catch(() => {})
        .finally(() => setLoading(false));
    }
  }, [open]);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  const moveToGroup = async (groupId: string) => {
    try {
      await apiClient.post(`/groups/${groupId}/members`, { nodeIds: [nodeId] });
      setOpen(false);
      onMoved?.();
    } catch {}
  };

  return (
    <div className="relative" ref={ref}>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setOpen(!open)}
      >
        <FolderTree className="h-4 w-4 mr-1" /> {t("nodeDetail.moveToGroup")}
      </Button>
      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 w-80 rounded-md border bg-popover p-2 shadow-md">
          {loading ? (
            <p className="text-sm text-muted-foreground p-2">{t("common.loading")}</p>
          ) : groups.length === 0 ? (
            <p className="text-sm text-muted-foreground p-2">{t("nodeDetail.noGroups")}</p>
          ) : (
            // searchable by path: a dropdown is unusable with hundreds of groups
            <SearchSelect options={groupOptions(groups)} value={null} onChange={(id) => { if (id) moveToGroup(id); }}
              label={t("nodeDetail.moveToGroup")} placeholder={t("searchSelect.placeholderGroup")} />
          )}
        </div>
      )}
    </div>
  );
}

/** Terminal, Shell and Screen in one menu (they were three coloured buttons in the header) */
function RemoteMenu({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as globalThis.Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);
  const items = [
    { href: `/nodes/${nodeId}/terminal`, Icon: SquareTerminal, label: "Terminal" }, // i18n-ignore
    { href: `/nodes/${nodeId}/shell`, Icon: SquareChevronRight, label: "Shell" }, // i18n-ignore
    { href: `/nodes/${nodeId}/screen`, Icon: Monitor, label: t("nodeDetail.screen") },
  ];
  return (
    <div ref={ref} className="relative">
      <Button variant="outline" size="sm" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <SquareTerminal aria-hidden="true" />{t("nodeDetail.remote")}<ChevronDown aria-hidden="true" />
      </Button>
      {open && (
        <div role="menu" className="absolute left-0 z-20 mt-1 min-w-40 rounded-md border bg-popover p-1 shadow-md">
          {items.map(({ href, Icon, label }) => (
            <Link key={href} href={href} role="menuitem" onClick={() => setOpen(false)}
              className="flex items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-accent">
              <Icon className="h-4 w-4 text-muted-foreground" aria-hidden="true" />{label}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

/** The node at a glance: pending updates, vulnerabilities, reboot and jobs; each tile opens its tab
 *  (jobs: the jobs page). Replaces the quick links, which showed only the non-zero counts. */
function NodeStatusStrip({ nodeId, pendingUpdates, rebootRequired, onTab }: {
  nodeId: string; pendingUpdates: number; rebootRequired: boolean; onTab: (tab: string) => void;
}) {
  const { t } = useI18n();
  const [vulnerabilities, setVulnerabilities] = useState<number | null>(null);
  const [jobs, setJobs] = useState<number | null>(null);
  useEffect(() => {
    apiClient.get<{ count?: number }>(`/vulnerabilities/node/${encodeURIComponent(nodeId)}?limit=1`, { showErrorToast: false })
      .then((d) => setVulnerabilities(d?.count ?? 0)).catch(() => setVulnerabilities(null));
    // total: all jobs that run on this node
    apiClient.get<{ total?: number }>(`/jobs?node=${encodeURIComponent(nodeId)}&limit=1`, { showErrorToast: false })
      .then((d) => setJobs(d?.total ?? 0)).catch(() => setJobs(null));
  }, [nodeId]);
  const tile = "rounded-lg bg-muted/40 px-3 py-2 text-left transition-colors hover:bg-muted";
  const label = "text-xs text-muted-foreground";
  return (
    <div className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-4">
      <button type="button" className={tile} onClick={() => onTab("updates")}>
        <div className={label}>{t("nodeDetail.strip.updates")}</div>
        <div className={`text-sm font-medium ${pendingUpdates > 0 ? "text-amber-500" : ""}`}>{t("nodeDetail.strip.pending", { count: pendingUpdates })}</div>
      </button>
      <button type="button" className={tile} onClick={() => onTab("vulnerabilities")}>
        <div className={label}>{t("nodeDetail.links.vulnerabilities")}</div>
        <div className={`text-sm font-medium ${vulnerabilities ? "text-red-500" : ""}`}>{vulnerabilities ?? "…"}</div>
      </button>
      <button type="button" className={tile} onClick={() => onTab("updates")}>
        <div className={label}>{t("nodeDetail.strip.reboot")}</div>
        <div className={`text-sm font-medium ${rebootRequired ? "text-amber-500" : ""}`}>
          {rebootRequired ? t("nodeDetail.strip.rebootRequired") : t("nodeDetail.strip.rebootNotNeeded")}
        </div>
      </button>
      <Link href={`/jobs?node=${nodeId}&range=all`} className={tile}>
        <div className={label}>{t("nodeDetail.links.jobs")}</div>
        <div className="text-sm font-medium">{jobs ?? "…"}</div>
      </Link>
    </div>
  );
}

// in the order of the tab rows: the machine, then software and risk
const NODE_TABS = ["overview", "performance", "hardware", "network", "services", "events",
  "software", "updates", "vulnerabilities", "security"] as const;
// tabs folded into others (old links and bookmarks open the tab that holds their content now)
const RETIRED_NODE_TABS = { browser: "security", monitoring: "security", history: "hardware" } as const;
// a section heading inside a tab (Security: sensors, browsers)
const SECTION_TITLE = "flex items-center gap-2 pt-4 text-lg font-semibold";

/** A small usage bar with its percentage: green, amber over 70 %, red over 90 % */
function UsageBar({ percent }: { percent: number | null | undefined }) {
  if (percent == null) return <span className="text-muted-foreground">-</span>;
  return (
    <div className="flex items-center gap-2">
      <div className="w-16 h-2 bg-secondary rounded-full overflow-hidden">
        <div className={`h-full ${percent > 90 ? "bg-red-500" : percent > 70 ? "bg-yellow-500" : "bg-green-500"}`}
          style={{ width: `${Math.min(100, percent)}%` }} />
      </div>
      <span className="text-xs">{percent.toFixed(0)}%</span>
    </div>
  );
}

export default function NodeDetailPage() {
  const params = useParams();
  const nodeId = params.nodeId as string;
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  
  const { loading, node, history, hardware, software, hotfixes, system, security, network, browser, criticalCookies, events, eventsLoading, refreshing, collecting, collectInventory, linuxData, linuxUpdates, hwData, sysData, secData, netData, browserData, ramData, gpuList, nicsList, totalUpdatesCount, refreshInventory, refreshUpdateState, fetchNodeDetails, refreshNode } = useNodeDetails(nodeId);
  const nicRows = adapterRows(nicsList, (netData as { adapters?: any[] }).adapters);
  // Linux nodes get the Linux agent's cards even without data (with a notice): a missing card
  // would look like a node with nothing to report, not like a collection problem.
  const nodeOsName = sysData.osName || node?.os_name || "";
  const isLinuxNode = !!linuxData || (nodeOsName !== "" && !/windows/i.test(nodeOsName));
  const volumes = volumeRows(hwData.disks?.volumes, isLinuxNode);
  const systemPartitions = systemPartitionRows(hwData.disks);
  const winre = winreState(hwData.disks);
  // browser data that holds something (users, cookies or the legacy format), not just empty containers
  const hasBrowserData = Object.values(browserData).some((v) => (v && typeof v === "object" ? Object.keys(v).length > 0 : !!v));
  // Reloads the last update search after a search or installation from the Updates tab
  const [updateSearchKey, setUpdateSearchKey] = useState(0);
  // Linux packages selected on the Updates tab for "Install selected"
  const [selectedPackages, setSelectedPackages] = useState<string[]>([]);
  // Windows KB IDs selected on the Updates tab
  const [selectedKbs, setSelectedKbs] = useState<string[]>([]);
  // The Updates tab in color: amber with pending updates (Linux: the package list; Windows: the
  // available updates without Defender signature updates - the tab's count there is the installed
  // updates), red if the last update search failed
  const patchScan = usePatchScan(nodeId, updateSearchKey);
  const availableUpdates = useAvailableUpdates(nodeId, updateSearchKey);
  // pacman installs all updates at once (Arch supports no partial upgrades): no package selection
  const canSelectPackages = hasPermission("jobs:create") && linuxUpdates?.packageManager !== "pacman";
  // Phased updates (Ubuntu releases them to a share of machines; apt holds them back here for now)
  // stay listed but are not pending: nothing can install them until apt does by itself
  const phasedPackages = (linuxUpdates?.updates ?? []).filter((p) => p.phased).map((p) => p.name);
  const installablePackages = (linuxUpdates?.updates ?? []).filter((p) => !p.phased).map((p) => p.name);
  const pendingUpdates = linuxUpdates
    ? Math.max(0, (linuxUpdates.totalUpdates ?? linuxUpdates.updates?.length ?? 0) - phasedPackages.length)
    : relevantUpdateCount(availableUpdates);
  const updatesTabState = patchScan?.status === "failed" ? "failed" : pendingUpdates > 0 ? "pending" : null;
  // The node reported its updates again or booted while the page is open (e.g. after an
  // installation with reboot): reload the update data, so "Reboot required" does not stay until a
  // manual reload. The reboot state poll of the Reboot buttons says so - no request of its own.
  const { status: rebootStatus } = useNodeRebootStatus(node ? String(node.id) : undefined, hasPermission("nodes:read"));
  const reportSeen = useRef<string | null>(null);
  useEffect(() => {
    if (!rebootStatus) return;
    const marker = `${rebootStatus.reported_at ?? ""}|${rebootStatus.last_boot_time ?? ""}`;
    const previous = reportSeen.current;
    reportSeen.current = marker;
    if (previous === null || previous === marker) return;
    refreshUpdateState();
    setUpdateSearchKey((k) => k + 1);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rebootStatus]);
  // "Recently opened" and the breadcrumb show the hostname instead of the id
  const { nameRecent } = useRecentlyOpened();
  useEffect(() => {
    if (node?.hostname) nameRecent(`/nodes/${nodeId}`, node.hostname);
  }, [node?.hostname, nodeId, nameRecent]);
  // The open tab is kept in ?tab=… (reload, links such as a node's vulnerabilities)
  const searchParams = useSearchParams();
  const [activeTab, setActiveTab] = useTabParam("overview", NODE_TABS, "tab", RETIRED_NODE_TABS);
  useEffect(() => {
    const tab = searchParams.get("tab");
    if (tab) setActiveTab(tab);
  }, [searchParams]);
  const vulnerabilityCount = useNodeVulnerabilityCount(nodeId);
  // Linux packages have no publisher or install date: only show columns some entry fills
  const showPublisher = software.some((sw: any) => sw.publisher);
  const showInstallDate = software.some((sw: any) => sw.installDate);

  if (loading) {
    return (
      <main className="min-h-screen bg-background p-6">
        <div className="max-w-7xl">
          <p className="text-muted-foreground">{t("nodeDetail.loadingData")}</p>
        </div>
      </main>
    );
  }

  if (!node && !hardware) {
    return (
      <main className="min-h-screen bg-background p-6">
        <div className="max-w-7xl">
          <Link href="/" className="text-muted-foreground hover:text-primary">
            {t("nodeDetail.backToDashboard")}
          </Link>
          <Card className="mt-8 p-12 text-center">
            <CardContent>
              <p className="text-xl text-muted-foreground">{t("nodeDetail.notFound")}</p>
              <p className="text-sm text-muted-foreground mt-2">ID: {nodeId}</p>
            </CardContent>
          </Card>
        </div>
      </main>
    );
  }


  return (
    <main className="min-h-screen bg-background p-6">
      <div className="max-w-7xl">
        {/* Back to the Nodes list the user came from, with its branch, status and sort */}
        <BackToNodes />
        {/* Header: name and state, the facts in one line; the actions in one bar (remote tools in a menu) */}
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 mt-2 mb-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <h1 className="text-2xl font-semibold min-w-0 wrap-break-word">{node?.hostname || nodeId}</h1>
              {node && <FavoriteButton type="node" id={nodeId} label={node.hostname || nodeId} href={`/nodes/${nodeId}`} />}
              {node && (node.removalState === "uninstalled"
                // The last report is recent right after an uninstall, but the agent is gone
                ? <Badge variant="secondary">{t("nodes.removal.badgeUninstalled")}</Badge>
                : getStatusBadge(node.last_seen, t))}
            </div>
            {node && (
              <p className="mt-1 text-sm text-muted-foreground">
                {[nodeOsName || null,
                  node.agent_version ? t("nodeDetail.facts.agent", { version: node.agent_version }) : null,
                  node.last_seen ? t("nodeDetail.facts.lastSeen", { time: formatDateTime(node.last_seen) }) : null,
                ].filter(Boolean).join(" · ")}
              </p>
            )}
            {/* Groups and Tags */}
            {node && (node.groups?.length > 0 || node.tags?.length > 0) && (
              <div className="flex flex-wrap gap-2 mt-2">
                {node.groups?.map(group => (
                  <Badge key={group.id} style={{ backgroundColor: group.color, color: 'white' }}>
                    {group.icon && `${group.icon} `}{group.name}
                  </Badge>
                ))}
                {node.tags?.map(tag => (
                  <Badge key={tag.id} variant="outline" style={{ borderColor: tag.color, color: tag.color }}>
                    {tag.name}
                  </Badge>
                ))}
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <RemoteMenu nodeId={nodeId} />
            <Button
              variant="outline"
              size="sm"
              onClick={async () => {
                if (!node) return;
                const result = await collectInventory(String(node.id));
                if (result.status === "collected") toast.success(t("nodeDetail.collect.collected"));
                else if (result.status === "failed") toast.error(t("nodeDetail.collect.failed"), { description: result.detail });
                else if (result.status === "timeout") toast.warning(t("nodeDetail.collect.timeout"));
                else toast.info(t("nodeDetail.collect.notRequested"));
              }}
              disabled={refreshing || collecting || !node}
              title={t("nodeDetail.collect.hint")}
            >
              {collecting || refreshing ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <ClipboardList aria-hidden="true" />}
              {collecting ? t("nodeDetail.collect.waiting") : refreshing ? t("common.loading") : t("nodeDetail.collectInventory")}
            </Button>
            <Link href={`/jobs?target=${nodeId}`}>
              <Button variant="outline" size="sm"><Zap aria-hidden="true" />{t("nodeDetail.startJob")}</Button>
            </Link>
            <span aria-hidden="true" className="mx-1 h-5 w-px bg-border" />
            {node && (
              <ManageTagsDialog
                nodeId={node.id}
                nodeTags={node.tags}
                onTagsChanged={refreshNode}
              />
            )}
            {node && <MoveToGroupButton nodeId={String(node.id)} onMoved={refreshNode} />}
            <Link href={`/reports?node=${nodeId}`}>
              <Button variant="outline" size="sm"><FileText aria-hidden="true" />{t("nodeDetail.generateReport")}</Button>
            </Link>
            {node && !node.removalState && (
              <>
                <span aria-hidden="true" className="mx-1 h-5 w-px bg-border" />
                <RebootButton size="sm" nodeId={String(node.id)} hostname={node.hostname || nodeId} />
                {hasPermission("nodes:delete") && (
                  <RemoveNodeButton nodeId={nodeId} hostname={node.hostname || nodeId} removal={node} onChanged={fetchNodeDetails} />
                )}
              </>
            )}
          </div>
        </div>

        {node && (
          <NodeRemovalBanner nodeId={nodeId} hostname={node.hostname || nodeId} removal={node} onChanged={fetchNodeDetails} />
        )}

        {/* The node at a glance; each tile leads to its tab or page */}
        <NodeStatusStrip nodeId={nodeId} pendingUpdates={pendingUpdates}
          rebootRequired={linuxUpdates ? linuxUpdates.rebootRequired === true : patchScan?.reboot_pending === true}
          onTab={setActiveTab} />

        {/* Main Tabs - each with its icon (as on the page's sub-pages and the dashboard) */}
        <Tabs value={activeTab} onValueChange={setActiveTab}
          className="space-y-4 [&_[data-slot=card]]:gap-3 [&_[data-slot=card]]:py-4 [&_[data-slot=card-header]]:px-4 [&_[data-slot=card-content]]:px-4 [&_[data-slot=card-footer]]:px-4">
          {/* Two rows on purpose, split by a hairline: the machine, then software and risk. No box (the
              line variant underlines the open tab); the list grows with its rows (not the fixed h-9), tabs
              keep their width (no flex-1) and wrap within their row on narrow screens. One tablist, so the
              arrow keys move across both rows. Cards inside the tabs are compact (less padding). */}
          <TabsList variant="line" className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
            {/* the machine */}
            <TabsTrigger value="overview"><LayoutDashboard aria-hidden="true" />{t("nodeDetail.tabs.overview")}</TabsTrigger>
            <TabsTrigger value="performance"><Activity aria-hidden="true" />{t("nodeDetail.tabs.performance")}</TabsTrigger>
            <TabsTrigger value="hardware"><Cpu aria-hidden="true" />{t("nodes.hardware")}</TabsTrigger>
            <TabsTrigger value="network"><Network aria-hidden="true" />{t("nodes.network")}</TabsTrigger>
            <TabsTrigger value="services"><Cog aria-hidden="true" />{t("nodeServices.tab")}</TabsTrigger>
            <TabsTrigger value="events"><ScrollText aria-hidden="true" />{t("nodes.events")} ({events.length})</TabsTrigger>
            {/* software and risk: always a row of its own */}
            <div role="none" className="my-0.5 h-px basis-full bg-border" />
            <TabsTrigger value="software"><Package aria-hidden="true" />{t("nodes.software")} ({software.length})</TabsTrigger>
            <TabsTrigger value="updates"
              // dark: too - the tab's own dark-mode text colors would win otherwise
              className={updatesTabState === "failed"
                ? "text-red-500 data-[state=active]:text-red-500 dark:text-red-500 dark:data-[state=active]:text-red-500"
                : updatesTabState === "pending"
                  ? "text-amber-500 data-[state=active]:text-amber-500 dark:text-amber-500 dark:data-[state=active]:text-amber-500"
                  : undefined}
              title={updatesTabState === "failed" ? t("nodeDetail.updatesTab.failed")
                : updatesTabState === "pending" ? t("patchScan.updates", { count: pendingUpdates }) : undefined}>
              {/* the pending updates on both systems (Windows: not the installed ones and the history) */}
              <Download aria-hidden="true" />{t("nodeDetail.tabs.updates")} ({pendingUpdates})
            </TabsTrigger>
            <TabsTrigger value="vulnerabilities"><Bug aria-hidden="true" />{t("nodes.vulnerabilities.tab", { count: vulnerabilityCount ?? "…" })}</TabsTrigger>
            <TabsTrigger value="security"><Shield aria-hidden="true" />{t("nodes.security")}</TabsTrigger>
          </TabsList>

          {/* Overview Tab */}
          <TabsContent value="overview" className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>{t("nodes.os")}</CardDescription>
                  <CardTitle className="text-lg">{sysData.osName || node?.os_name || '-'}</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="text-sm text-muted-foreground">{sysData.osVersion || node?.os_version}</p>
                  {(sysData.osBuild || node?.os_build) && (
                    <p className="text-sm text-muted-foreground font-mono">
                      {/windows/i.test(sysData.osName || node?.os_name || "")
                        ? t("nodes.osBuild", { build: sysData.osBuild || node?.os_build || "" })
                        : t("nodes.kernel", { kernel: sysData.osBuild || node?.os_build || "" })}
                    </p>
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>CPU</CardDescription>{/* i18n-ignore */}
                  <CardTitle className="text-lg truncate">{hwData.cpu?.name || node?.cpuName || '-'}</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="text-sm text-muted-foreground">{t("nodeDetail.coresThreads", { cores: hwData.cpu?.cores || '-', threads: hwData.cpu?.logicalProcessors || '-' })}</p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>RAM</CardDescription>{/* i18n-ignore */}
                  <CardTitle className="text-lg">{ramData.totalGB?.toFixed(1) || node?.totalMemoryGb?.toFixed(1) || '-'} GB</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="text-sm text-muted-foreground">
                    {hwData.virtualization?.isVirtual
                      ? t("nodeDetail.virtualMachine")
                      : t("nodeDetail.modules", { count: ramData.modules?.length || 0 })}
                  </p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardDescription>{t("nodeDetail.gpu")}</CardDescription>
                  <CardTitle className="text-lg truncate">{String(gpuList[0]?.name || '-')}</CardTitle>
                </CardHeader>
                <CardContent>
                  {hwNumber(gpuList[0]?.videoMemoryGB) && (
                    <p className="text-sm text-muted-foreground">{String(gpuList[0]?.videoMemoryGB)} GB VRAM</p>/* i18n-ignore */
                  )}
                </CardContent>
              </Card>
            </div>

            <div className="grid gap-4 md:grid-cols-2">
              <Card>
                <CardHeader><CardTitle>{t("nodeDetail.systemInfo")}</CardTitle></CardHeader>
                <CardContent className="space-y-2">
                  <InfoRow label={t("nodeDetail.mainboard")} value={hwData.mainboard?.product ? `${hwData.mainboard.manufacturer} ${hwData.mainboard.product}` : null} />
                  {/* Windows reports the BIOS version as smbiosVersion (WMI SMBIOSBIOSVersion); older Linux agents put the SMBIOS spec version there, the BIOS version is in version */}
                  <InfoRow label={t("nodeDetail.biosVersion")} value={(linuxData ? hwData.bios?.version : hwData.bios?.smbiosVersion) || hwData.bios?.name} />
                  <InfoRow label={t("nodeDetail.biosDate")} value={hwData.bios?.releaseDate} />
                  <InfoRow label="System UUID" value={hwData.bios?.uuid} />{/* i18n-ignore */}
                  {sysData.uptimeFormatted && (
                    <div className="flex justify-between text-sm">
                      <span className="text-muted-foreground">{t("nodes.uptime")}</span>
                      <span className="font-mono">{sysData.uptimeFormatted}</span>
                    </div>
                  )}
                  {/* Linux agents report the boot time in UTC, Windows agents the node's local time (both without offset) */}
                  <InfoRow label={t("nodeDetail.lastBoot")} value={sysData.lastBootTime
                    ? formatDateTime(isLinuxNode && !/(Z|[+-]\d\d:?\d\d)$/i.test(sysData.lastBootTime) ? `${sysData.lastBootTime}Z` : sysData.lastBootTime)
                    : null} />
                  {hwData.bios?.isUefi !== undefined && (
                    <div className="flex justify-between text-sm">
                      <span className="text-muted-foreground">{t("nodeDetail.bootMode")}</span>
                      <Badge variant={hwData.bios?.isUefi ? "default" : "secondary"}>
                        {hwData.bios?.isUefi ? "UEFI" : "Legacy BIOS" /* i18n-ignore */}
                      </Badge>
                    </div>
                  )}
                  {hwData.bios?.secureBootState && (
                    <div className="flex justify-between text-sm">
                      <span className="text-muted-foreground">Secure Boot</span>{/* i18n-ignore */}
                      <Badge variant={hwData.bios?.secureBootState === "Enabled" ? "default" : "secondary"}>
                        {hwData.bios?.secureBootState}
                      </Badge>
                    </div>
                  )}
                </CardContent>
              </Card>
              
              <Card>
                <CardHeader><CardTitle>{t("nodeDetail.virtualizationDomain")}</CardTitle></CardHeader>
                <CardContent className="space-y-2">
                  {hwData.virtualization ? (
                    <>
                      <div className="flex justify-between text-sm">
                        <span className="text-muted-foreground">{t("nodeDetail.type")}</span>
                        <Badge variant={hwData.virtualization.isVirtual ? "secondary" : "default"}>
                          {hwData.virtualization.hypervisor || (hwData.virtualization.isVirtual ? t("nodeDetail.virtual") : t("nodeDetail.physical"))}
                        </Badge>
                      </div>
                      <InfoRow label={t("nodeDetail.manufacturer")} value={hwData.virtualization.manufacturer} />
                    </>
                  ) : (
                    <div className="text-sm text-muted-foreground">{t("nodeDetail.noData")}</div>
                  )}
                  <InfoRow label={t("nodeDetail.computerName")} value={sysData.computerName || node?.hostname} />
                  <InfoRow label={t("nodeDetail.domain")} value={sysData.domain} />
                  <InfoRow label={t("nodeDetail.workgroup")} value={sysData.workgroup} />
                  <InfoRow label={t("nodeDetail.domainRole")} value={sysData.domainRole} />
                </CardContent>
              </Card>
            </div>

            {/* Timestamps & IDs */}
            {node && (
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><CalendarClock className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.timestamps")}</CardTitle></CardHeader>
                {/* one value style for the whole row: same font and size (Node ID was small monospace, the agent version spaced out) */}
                <CardContent className="grid gap-4 md:grid-cols-5">
                  <div>
                    <p className="text-sm text-muted-foreground">{t("nodeDetail.nodeId")}</p>
                    <div className="flex items-start gap-2">
                      <p className="font-medium break-all">{node.node_id}</p>
                      <CopyButton text={node.node_id} />
                    </div>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">{t("nodeDetail.firstSeen")}</p>
                    <p className="font-medium">{formatDateTime(node.first_seen)}</p>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">{t("nodeDetail.lastSeen")}</p>
                    <p className="font-medium">{formatDateTime(node.last_seen)}</p>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">{t("nodeDetail.changesRecorded")}</p>
                    <p className="font-medium">{history.length}</p>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">{t("nodeDetail.agentVersion")}</p>
                    <p className="font-medium">{node.agent_version || '-'}</p>
                  </div>
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Performance Tab */}
          <TabsContent value="performance" className="space-y-4">
            {node && <PerformanceTab nodeId={node.node_id} highlight={searchParams.get("highlight")} />}
            {/* Linux agent: values from the last inventory (load, swap, logical CPUs, memory) */}
            {isLinuxNode && (
              <>
                <p className="text-sm text-muted-foreground">{t("nodeDetail.lastInventorySnapshot")}</p>
              {linuxData?.performance ? (
              <>
              <div className="grid gap-4 md:grid-cols-2">
                {/* Load Average Card */}
                <Card>
                  <CardHeader className="pb-2">
                    <CardDescription>Load Average</CardDescription>{/* i18n-ignore */}
                    <CardTitle className="text-lg">
                      {linuxData.performance?.loadAverage?.load1?.toFixed(2) || '-'}
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-muted-foreground">
                      5m: {linuxData.performance?.loadAverage?.load5?.toFixed(2)} / 15m: {linuxData.performance?.loadAverage?.load15?.toFixed(2)}
                    </p>
                  </CardContent>
                </Card>

                {/* Swap Usage Card */}
                <Card>
                  <CardHeader className="pb-2">
                    <CardDescription>Swap</CardDescription>{/* i18n-ignore */}
                    <CardTitle className="text-lg">
                      {linuxData.performance?.swap?.usedBytes
                        ? ((linuxData.performance.swap.usedBytes / 1024 / 1024 / 1024).toFixed(1) + ' GB')
                        : '0 GB'}
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-muted-foreground">
                      {t("nodeDetail.of")} {linuxData.performance?.swap?.totalBytes
                        ? ((linuxData.performance.swap.totalBytes / 1024 / 1024 / 1024).toFixed(1) + ' GB')
                        : '0 GB'}
                    </p>
                  </CardContent>
                </Card>
              </div>
              <div className="grid gap-4 md:grid-cols-2">
                {/* CPU Cores */}
                <Card>
                  <CardHeader><CardTitle className="flex items-center gap-2"><Cpu className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.cpuCores")}</CardTitle></CardHeader>
                  <CardContent>
                    <div className="grid grid-cols-4 gap-2">
                      {linuxData.performance?.cpuCores?.slice(0, 32).map((core) => (
                        <div key={core.core} className="text-center p-2 border rounded">
                          <p className="text-xs text-muted-foreground">{t("nodeDetail.core", { number: core.core })}</p>
                          <p className={`font-bold ${core.usagePercent > 80 ? 'text-red-500' : core.usagePercent > 50 ? 'text-yellow-500' : 'text-green-500'}`}>
                            {core.usagePercent?.toFixed(0)}%
                          </p>
                        </div>
                      )) || <p className="col-span-4 text-muted-foreground">{t("nodeDetail.noData")}</p>}
                    </div>
                    {(linuxData.performance?.cpuCores?.length || 0) > 32 && (
                      <p className="text-sm text-muted-foreground mt-2">
                        {t("nodeDetail.moreCores", { count: (linuxData.performance?.cpuCores?.length || 0) - 32 })}
                      </p>
                    )}
                  </CardContent>
                </Card>

                {/* Memory Details */}
                <Card>
                  <CardHeader><CardTitle className="flex items-center gap-2"><MemoryStick className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.memoryDetails")}</CardTitle></CardHeader>
                  <CardContent className="space-y-2">
                    <InfoRow label={t("nodeDetail.usable")} value={linuxData.performance?.memory?.totalBytes
                      ? ((linuxData.performance.memory.totalBytes / 1024 / 1024 / 1024).toFixed(1) + ' GB') : null} />
                    <InfoRow label={t("nodeDetail.available")} value={linuxData.performance?.memory?.availableBytes
                      ? ((linuxData.performance.memory.availableBytes / 1024 / 1024 / 1024).toFixed(1) + ' GB') : null} />
                    <InfoRow label={t("nodeDetail.buffers")} value={linuxData.performance?.memory?.buffersBytes
                      ? ((linuxData.performance.memory.buffersBytes / 1024 / 1024 / 1024).toFixed(2) + ' GB') : null} />
                    <InfoRow label={t("nodeDetail.cached")} value={linuxData.performance?.memory?.cachedBytes
                      ? ((linuxData.performance.memory.cachedBytes / 1024 / 1024 / 1024).toFixed(1) + ' GB') : null} />
                  </CardContent>
                </Card>
              </div>
              </>
              ) : (
                <Card>
                  <CardContent className="pt-6">
                    <p className="text-muted-foreground">{t("nodeDetail.linuxValuesNotReported")}</p>
                  </CardContent>
                </Card>
              )}
              </>
            )}
          </TabsContent>

          {/* Hardware Tab */}
          <TabsContent value="hardware" className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              {/* CPU */}
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><Cpu className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.processor")}</CardTitle></CardHeader>
                <CardContent className="space-y-2">
                  <InfoRow label={t("common.name")} value={hwData.cpu?.name} />
                  <InfoRow label={t("nodeDetail.cores")} value={hwData.cpu?.cores?.toString()} />
                  <InfoRow label={t("nodeDetail.threads")} value={hwData.cpu?.logicalProcessors?.toString()} />
                  <InfoRow label={t("nodeDetail.maxClock")} value={hwData.cpu?.maxClockSpeedMHz ? `${hwData.cpu.maxClockSpeedMHz} MHz` : null} />
                  <InfoRow label="L2 Cache" value={hwData.cpu?.l2CacheKB ? `${(hwData.cpu.l2CacheKB / 1024).toFixed(0)} MB` : null} />{/* i18n-ignore */}
                  <InfoRow label="L3 Cache" value={hwData.cpu?.l3CacheKB ? `${(hwData.cpu.l3CacheKB / 1024).toFixed(0)} MB` : null} />{/* i18n-ignore */}
                  <InfoRow label={t("nodeDetail.architecture")} value={hwData.cpu?.architecture} />
                  <InfoRow label="Socket" value={hwText(hwData.cpu?.socketDesignation)} />{/* i18n-ignore */}
                </CardContent>
              </Card>

              {/* RAM */}
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><MemoryStick className={TITLE_ICON} aria-hidden="true" />{t("nodes.memory")}</CardTitle></CardHeader>
                <CardContent>
                  <p className="text-2xl font-bold">{t("nodeDetail.totalGb", { value: ramData.totalGB?.toFixed(0) || '-' })}</p>
                  <div className="text-sm text-muted-foreground mb-4 space-y-1">
                    {hwData.virtualization?.isVirtual && (
                      <p>{t("nodeDetail.memoryAssigned", { hypervisor: hwData.virtualization.hypervisor || t("nodeDetail.virtualMachine") })}</p>
                    )}
                    {(() => {
                      const usable = hwNumber(ramData.usableGB);
                      return usable && usable !== ramData.totalGB ? <p>{t("nodeDetail.memoryUsable", { value: usable.toFixed(1) })}</p> : null;
                    })()}
                  </div>
                  {/* On a virtual machine the "modules" are how the hypervisor presents the memory (e.g. Hyper-V: two with dynamic memory) - no slots, type or speed */}
                  {!hwData.virtualization?.isVirtual && (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t("nodeDetail.slot")}</TableHead>
                        <TableHead>{t("nodeDetail.size")}</TableHead>
                        <TableHead>{t("nodeDetail.type")}</TableHead>
                        <TableHead>{t("nodeDetail.speed")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {ramData.modules?.map((mod: any, i: number) => (
                        <TableRow key={i}>
                          <TableCell>{mod.deviceLocator || mod.bankLabel}</TableCell>
                          <TableCell>{mod.capacityGB} GB</TableCell>
                          <TableCell>{hwText(mod.memoryType) ?? "-"}</TableCell>
                          <TableCell>{hwNumber(mod.speedMHz) ? `${mod.speedMHz} MHz` : "-"}</TableCell>{/* i18n-ignore */}
                        </TableRow>
                      )) || (
                        <TableRow>
                          <TableCell colSpan={4} className="text-muted-foreground">{t("nodeDetail.noData")}</TableCell>
                        </TableRow>
                      )}
                    </TableBody>
                  </Table>
                  )}
                </CardContent>
              </Card>

              {/* GPU */}
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><Gpu className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.gpus")}</CardTitle></CardHeader>
                <CardContent>
                  {gpuList.length === 0 ? (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  ) : (
                    <div className="space-y-4">
                      {gpuList.map((gpu: any, i: number) => (
                        <div key={i} className="p-3 border rounded-lg">
                          <p className="font-medium">{gpu.name}</p>
                          <div className="grid grid-cols-2 gap-2 mt-2 text-sm">
                            <InfoRow label="VRAM" value={gpu.videoMemoryGB ? `${gpu.videoMemoryGB} GB` : null} />{/* i18n-ignore */}
                            <InfoRow label={t("nodeDetail.driver")} value={[gpu.driverName, gpu.driverVersion].filter(Boolean).join(" ") || null} />
                            <InfoRow label={t("nodeDetail.resolution")} value={gpu.currentResolution} />
                            <InfoRow label={t("nodeDetail.refreshRate")} value={hwNumber(gpu.refreshRate, 1) ? `${gpu.refreshRate} Hz` : null} />
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>

              {/* Disks */}
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><HardDrive className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.disks")}</CardTitle></CardHeader>
                <CardContent>
                  {hwData.disks?.physical?.length > 0 ? (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>{t("nodeDetail.model")}</TableHead>
                          <TableHead>{t("nodeDetail.size")}</TableHead>
                          <TableHead>{t("nodeDetail.type")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {hwData.disks?.physical?.map((disk: any, i: number) => (
                          <TableRow key={i}>
                            <TableCell className="truncate max-w-[200px]">{disk.model}</TableCell>
                            <TableCell>{disk.sizeGB?.toFixed(0)} GB</TableCell>
                            <TableCell>{disk.interfaceType}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  )}
                  
                  {(volumes.length > 0 || systemPartitions.length > 0) && (
                    <>
                      <p className="font-medium mt-4 mb-2">{t("nodeDetail.volumes")}</p>
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>{t("nodeDetail.drive")}</TableHead>
                            <TableHead>{t("nodeDetail.free")}</TableHead>
                            <TableHead>{t("nodeDetail.total")}</TableHead>
                            <TableHead>{t("nodeDetail.used")}</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {volumes.map((vol, i) => {
                            const extra = [vol.detail, vol.alsoMounted.length ? t("nodeDetail.volumeAlso", { paths: vol.alsoMounted.join(", ") }) : null].filter(Boolean).join(" · ");
                            return (
                              <TableRow key={`v${i}`}>
                                <TableCell>
                                  <span className="block">{vol.label}</span>
                                  {extra && <span className="block text-xs text-muted-foreground break-all">{extra}</span>}
                                </TableCell>
                                <TableCell>{vol.freeGB?.toFixed(0)} GB</TableCell>
                                <TableCell>{vol.sizeGB?.toFixed(0)} GB</TableCell>
                                <TableCell><UsageBar percent={vol.usedPercent} /></TableCell>
                              </TableRow>
                            );
                          })}
                          {/* Windows: EFI, System Reserved and recovery partitions (no drive letter), in MB */}
                          {systemPartitions.map((part, i) => (
                            <TableRow key={`p${i}`}>
                              <TableCell>
                                <span className="block" title={part.role === "msr" ? t("nodeDetail.partition.msr") : undefined}>
                                  {t(part.role === "msr" ? "nodeDetail.partition.msrShort" : `nodeDetail.partition.${part.role}`)}
                                </span>
                                <span className="block text-xs text-muted-foreground">
                                  {[part.fileSystem, part.holdsWinre ? "WinRE" : null].filter(Boolean).join(" · ")}{/* i18n-ignore */}
                                </span>
                                {part.warning && (
                                  <span className="block text-xs text-amber-500">
                                    {t(partitionWarningKey(part.warning) ?? "", { min: RECOVERY_MIN_FREE_MB, disk: part.diskNumber ?? 0 })}
                                  </span>
                                )}
                              </TableCell>
                              <TableCell className={part.warning ? "text-amber-500" : undefined}>{part.freeMB != null ? `${part.freeMB.toFixed(0)} MB` : "-"}</TableCell>
                              <TableCell>{part.sizeMB.toFixed(0)} MB</TableCell>
                              <TableCell><UsageBar percent={part.usedPercent} /></TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                      {systemPartitionNotes(hwData.disks, hwData.bios).map((note) => (
                        <p key={`${note.kind}${note.diskNumber ?? ""}`} className="mt-3 text-sm text-amber-500">
                          {t(`nodeDetail.partition.${note.kind}`, { disk: note.diskNumber ?? 0 })}
                        </p>
                      ))}
                      {winre && (
                        <p className="mt-3 text-sm">
                          <span className="text-muted-foreground">{t("nodeDetail.winre.title")}: </span>
                          {winre.enabled === false
                            ? <span className="text-amber-500">{t("nodeDetail.winre.disabled")}</span>
                            : winre.enabled === true
                              ? `${t("nodeDetail.winre.enabled")}${winre.location ? ` ${t(`nodeDetail.winre.on.${winre.location}`)}` : ""}`
                              : t("nodeDetail.winre.unknown")}
                        </p>
                      )}
                    </>
                  )}
                </CardContent>
              </Card>
            </div>
              {/* Disk Health */}
              {isLinuxNode && (
                <Card>
                  <CardHeader><CardTitle className="flex items-center gap-2"><Stethoscope className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.diskHealth")}</CardTitle></CardHeader>
                  <CardContent>
                    {linuxData?.diskHealth?.smartctlAvailable && (linuxData.diskHealth.disks?.length || 0) > 0 ? (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>{t("nodeDetail.device")}</TableHead>
                          <TableHead>{t("nodeDetail.model")}</TableHead>
                          <TableHead>{t("common.status")}</TableHead>
                          <TableHead>Temp</TableHead>{/* i18n-ignore */}
                          <TableHead>{t("nodeDetail.powerOnHours")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {linuxData.diskHealth?.disks?.map((disk, i) => (
                          <TableRow key={i}>
                            <TableCell className="font-mono">{disk.device}</TableCell>
                            <TableCell>{disk.model}</TableCell>
                            <TableCell>
                              <Badge className={disk.healthStatus === 'PASSED' ? 'bg-green-600' : 'bg-red-600'}>
                                {disk.healthStatus}
                              </Badge>
                            </TableCell>
                            <TableCell>{disk.temperature}°C</TableCell>
                            <TableCell>{disk.powerOnHours != null ? `${formatNumber(disk.powerOnHours)} h` : "-"}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                    ) : (
                      <p className="text-sm text-muted-foreground">
                        {hwData.virtualization?.isVirtual
                          ? t("nodeDetail.smart.virtual")
                          : !linuxData?.diskHealth
                            ? t("nodeDetail.smart.notReported")
                            : !linuxData.diskHealth.smartctlAvailable
                              ? t("nodeDetail.smart.noSmartctl")
                              : t("nodeDetail.smart.noDisks")}
                      </p>
                    )}
                  </CardContent>
                </Card>
              )}

            {/* Hardware change history (was the Timeline tab) - shown when there is one */}
            {history.length > 0 && (
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2"><History className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.changeHistory")}</CardTitle>
                  <CardDescription>{t("nodeDetail.changeHistoryDescription")}</CardDescription>
                </CardHeader>
                <CardContent>
                  <Timeline changes={history} />
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Software Tab */}
          <TabsContent value="software">
            <Card>
              <CardHeader>
                <CardTitle>{t("nodeDetail.installedSoftware", { count: software.length })}</CardTitle>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("common.name")}</TableHead>
                      <TableHead>{t("nodeDetail.version")}</TableHead>
                      {showPublisher && <TableHead>{t("nodeDetail.publisher")}</TableHead>}
                      {showInstallDate && <TableHead>{t("nodeDetail.installedOn")}</TableHead>}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {software.slice(0, 100).map((sw: any, i: number) => (
                      <TableRow key={i}>
                        <TableCell className="truncate max-w-[300px]">
                          {sw.id ? (
                            <Link href={`/packages/${sw.id}`} className="text-blue-500 hover:underline">{sw.name}</Link>
                          ) : sw.name}
                        </TableCell>
                        <TableCell>{sw.version || '-'}</TableCell>
                        {showPublisher && <TableCell className="truncate max-w-[200px]">{sw.publisher || '-'}</TableCell>}
                        {showInstallDate && <TableCell>{formatLocalDate(sw.installDate)}</TableCell>}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {software.length > 100 && (
                  <p className="text-sm text-muted-foreground mt-2">{t("nodeDetail.showingFirst", { count: software.length })}</p>
                )}
              </CardContent>
            </Card>
          </TabsContent>

          {/* Services Tab - Windows (system inventory) and Linux (systemd units) */}
          <TabsContent value="services">
            <NodeServices windows={(system as { services?: unknown } | null)?.services} linux={linuxData?.services} node={nodeId} />
          </TabsContent>

          {/* Updates Tab */}
          <TabsContent value="updates" className="space-y-4">
            {/* The agent's last update search: WSUS / Windows Update, or the package lists on Linux */}
            <PatchScanStatus scan={patchScan} pending={pendingUpdates}
              definitions={linuxUpdates ? 0 : (availableUpdates ?? []).filter((u) => u.definition).length} />
            {/* Windows waits for a reboot (last update search): reboot from here */}
            {!linuxUpdates && !isLinuxNode && patchScan?.reboot_pending === true && node && (
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="destructive">{t("nodes.updates.rebootRequired")}</Badge>
                <RebootButton size="sm" nodeId={String(node.id)} hostname={node.hostname || nodeId} />
              </div>
            )}
            {/* Windows: the pending updates of the last search */}
            {!linuxUpdates && !isLinuxNode && (
              <AvailableUpdates updates={availableUpdates}
                selected={selectedKbs} onSelectedChange={hasPermission("jobs:create") ? setSelectedKbs : undefined}
                actions={hasPermission("jobs:create") ? (
                  <UpdateActions os="windows" nodeUuid={node ? String(node.id) : undefined}
                    updateCount={(availableUpdates ?? []).filter((u) => u.kb_id).length}
                    allIds={(availableUpdates ?? []).map((u) => u.kb_id).filter((kb): kb is string => !!kb)}
                    rebootBehavior={Object.fromEntries((availableUpdates ?? []).filter((u) => u.kb_id)
                      .map((u) => [u.kb_id as string, (u.reboot_behavior ?? "unknown") as RebootBehavior]))}
                    rebootPending={patchScan?.reboot_pending === true}
                    selected={selectedKbs}
                    onChanged={async () => { await refreshInventory(); setSelectedKbs([]); setUpdateSearchKey((k) => k + 1); }} />
                ) : undefined} />
            )}
            {linuxUpdates ? (
            <Card>
              <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
                <div className="space-y-1.5">
                  <CardTitle className="flex flex-wrap items-center gap-2">
                    {t("nodes.updates.packageUpdates", { count: totalUpdatesCount })}
                    {linuxUpdates.rebootRequired && (
                      <Badge variant="destructive" title={linuxUpdates.rebootPackages?.join(", ") || undefined}>
                        {t("nodes.updates.rebootRequired")}
                      </Badge>
                    )}
                    {linuxUpdates.rebootRequired && node && (
                      <RebootButton size="sm" nodeId={String(node.id)} hostname={node.hostname || nodeId} />
                    )}
                  </CardTitle>
                  <CardDescription>
                    {t("nodes.updates.summary", { manager: linuxUpdates.packageManager ?? "", security: linuxUpdates.securityUpdates || 0 })}
                    {phasedPackages.length > 0 && (
                      <span className="block">{t("nodes.updates.phasedNote", { count: phasedPackages.length })}</span>
                    )}
                    {linuxUpdates.packageManager === "pacman" && (
                      <span className="block">
                        {t("nodes.updates.pacmanAllAtOnce")}{" "}
                        {t(linuxUpdates.securitySource === "arch-audit" ? "nodes.updates.pacmanSecurityArchAudit" : "nodes.updates.pacmanNoSecurity")}
                      </span>
                    )}
                  </CardDescription>
                </div>
                {hasPermission("jobs:create") && (
                  <UpdateActions os="linux" nodeUuid={node ? String(node.id) : undefined}
                    updateCount={Math.max(0, totalUpdatesCount - phasedPackages.length)}
                    packageManager={linuxUpdates.packageManager} selected={selectedPackages}
                    allIds={installablePackages}
                    rebootBehavior={Object.fromEntries((linuxUpdates.updates ?? []).map((p) => [p.name, p.reboot_behavior ?? "unknown"]))}
                    rebootPending={linuxUpdates.rebootRequired === true}
                    onChanged={async () => { await refreshInventory(); setSelectedPackages([]); setUpdateSearchKey((k) => k + 1); }} />
                )}
              </CardHeader>
              <CardContent>
                {(linuxUpdates.updates?.length || 0) > 0 ? (
                  <Table className="table-fixed">
                    <TableHeader>
                      <TableRow>
                        {canSelectPackages && (
                          <TableHead className={UPDATE_COLS.select}>
                            <Checkbox aria-label={t("nodes.updates.selectAll")}
                              checked={selectedPackages.length > 0 && selectedPackages.length === installablePackages.length}
                              disabled={installablePackages.length === 0}
                              onCheckedChange={(checked) => setSelectedPackages(checked ? installablePackages : [])} />
                          </TableHead>
                        )}
                        <TableHead>{t("nodes.updates.package")}</TableHead>
                        <TableHead className={UPDATE_COLS.version}>{t("nodes.updates.newVersion")}</TableHead>
                        <TableHead className={UPDATE_COLS.source}>{t("nodes.updates.source")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {linuxUpdates.updates?.map((pkg, i) => (
                        <TableRow key={i}>
                          {canSelectPackages && (
                            <TableCell>
                              <Checkbox aria-label={t("nodes.updates.selectPackage", { name: pkg.name })}
                                disabled={pkg.phased === true} title={pkg.phased ? t("nodes.updates.phasedHint") : undefined}
                                checked={selectedPackages.includes(pkg.name)}
                                onCheckedChange={(checked) => setSelectedPackages((current) =>
                                  checked ? [...current.filter((n) => n !== pkg.name), pkg.name] : current.filter((n) => n !== pkg.name))} />
                            </TableCell>
                          )}
                          <TableCell className="font-mono">
                            <span className="inline-flex flex-wrap items-center gap-2">
                              {pkg.name}
                              {pkg.security && <Badge variant="destructive">{t("nodes.updates.securityBadge")}</Badge>}
                              {pkg.phased && (
                                <Badge variant="outline" className="border-sky-500/40 text-sky-400" title={t("nodes.updates.phasedHint")}>
                                  {pkg.phasedPercent != null
                                    ? t("nodes.updates.phasedBadgePercent", { percent: pkg.phasedPercent })
                                    : t("nodes.updates.phasedBadge")}
                                </Badge>
                              )}
                              <UpdateRebootBadge behavior={pkg.reboot_behavior} />
                            </span>
                          </TableCell>
                          <TableCell className="font-mono">{pkg.newVersion}</TableCell>
                          <TableCell className="text-muted-foreground">{pkg.repository || '-'}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                ) : (
                  <p className="text-muted-foreground">{t("nodes.updates.none")}</p>
                )}
              </CardContent>
            </Card>
            ) : (
            <Card>
              <CardHeader><CardTitle>{t("nodeDetail.windowsUpdateHistory")}</CardTitle></CardHeader>
              <CardContent>
                {hotfixes.hotfixes.length > 0 && (
                  <>
                    <p className="font-medium mb-2">{t("nodeDetail.hotfixes", { count: hotfixes.hotfixes.length })}</p>
                    <Table className="table-fixed">
                      <TableHeader>
                        <TableRow>
                          <TableHead className={UPDATE_COLS.select} />
                          <TableHead className={UPDATE_COLS.kb}>KB</TableHead>
                          <TableHead>{t("nodeDetail.title")}</TableHead>
                          <TableHead className={UPDATE_COLS.type}>{t("nodeDetail.type")}</TableHead>
                          <TableHead className={UPDATE_COLS.date}>{t("nodeDetail.installedOn")}</TableHead>
                          <TableHead className={UPDATE_COLS.status}>{t("common.status")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {hotfixes.hotfixes?.slice(0, 20).map((hf: any, i: number) => {
                          // The Windows Update history has the title and the result of the installation;
                          // Win32_QuickFixEngineering only the KB and "Update" / "Security Update"
                          // the newest attempt: a failed one followed by a successful one shows the success
                          const entry = latestInstallEntry<any>(hotfixes.updateHistory, hf.hotfixId);
                          const result = entry ? UPDATE_RESULTS[String(entry.resultCode ?? "")] : undefined;
                          return (
                            <TableRow key={i}>
                              <TableCell />
                              <TableCell><Badge variant="outline">{hf.hotfixId}</Badge></TableCell>
                              <TableCell className="truncate" title={entry?.title}>{entry?.title || hf.description || '-'}</TableCell>
                              <TableCell><Badge variant="secondary">{t(`nodeDetail.installedUpdateType.${installedUpdateType(entry?.title, hf.description)}`)}</Badge></TableCell>
                              <TableCell>{formatLocalDate(hf.installedOn)}</TableCell>
                              <TableCell>
                                <Badge variant={resultVariant(result ? result.ok : true)}>
                                  {result ? t(`nodeDetail.updateResult.${result.key}`) : t("nodeDetail.installedUpdateInstalled")}
                                </Badge>
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </>
                )}
                
                {hotfixes.updateHistory.length > 0 && (
                  <>
                    <p className="font-medium mb-2 mt-6">{t("nodeDetail.updateHistory", { count: hotfixes.updateHistory.length })}</p>
                    <Table className="table-fixed">
                      <TableHeader>
                        <TableRow>
                          <TableHead className={UPDATE_COLS.select} />
                          <TableHead className={UPDATE_COLS.kb}>KB</TableHead>
                          <TableHead>{t("nodeDetail.title")}</TableHead>
                          <TableHead className={UPDATE_COLS.type}>{t("nodeDetail.type")}</TableHead>
                          <TableHead className={UPDATE_COLS.date}>{t("nodeDetail.date")}</TableHead>
                          <TableHead className={UPDATE_COLS.status}>{t("common.status")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {hotfixes.updateHistory?.slice(0, 50).map((upd: any, i: number) => (
                          <TableRow key={i}>
                            <TableCell />
                            <TableCell><Badge variant="outline">{upd.kbId || upd.kb || '-'}</Badge></TableCell>
                            <TableCell className="truncate" title={upd.title}>{upd.title || '-'}</TableCell>
                            <TableCell><Badge variant="secondary">{t(`nodeDetail.installedUpdateType.${installedUpdateType(upd.title)}`)}</Badge></TableCell>
                            <TableCell>{formatDate(upd.installedOn ?? upd.installedDate)}</TableCell>
                            <TableCell>
                              {(() => {
                                const result = UPDATE_RESULTS[String(upd.resultCode ?? "")];
                                return (
                                  <Badge variant={resultVariant(result?.ok)}>
                                    {result ? t(`nodeDetail.updateResult.${result.key}`) : (upd.resultCode ?? "-")}
                                  </Badge>
                                );
                              })()}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </>
                )}
              </CardContent>
            </Card>
            )}
          </TabsContent>

          {/* Network Tab */}
          <TabsContent value="network" className="space-y-4">
            <Card>
              <CardHeader><CardTitle>{t("nodeDetail.networkAdapters")}</CardTitle></CardHeader>
              <CardContent>
                {nicRows.length > 0 ? (
                  <div className="space-y-4">
                    {nicRows.map((nic, i) => (
                        <div key={i} className="p-4 border rounded-lg">
                          <div className="flex items-center justify-between mb-2">
                            <p className="font-medium">{nic.name}</p>
                            {nic.status && (
                              <Badge variant={nic.connected ? "default" : "secondary"}>
                                {nic.status}
                              </Badge>
                            )}
                          </div>
                          <div className="grid grid-cols-2 gap-2 text-sm">
                            <InfoRow label="MAC" value={nic.mac} />{/* i18n-ignore */}
                            {nic.mtu != null ? (
                              <><InfoRow label="MTU" value={String(nic.mtu)} />{/* i18n-ignore */}</>
                            ) : (
                              <InfoRow label={t("nodeDetail.speed")} value={nic.speedMbps ? `${nic.speedMbps} Mbps` : null} />
                            )}
                            <InfoRow label="IP" value={nic.ips.join(", ")} />
                            <InfoRow label={t("nodeDetail.gateway")} value={nic.gateways.join(", ")} />
                            <InfoRow label="DNS" value={nic.dns.join(", ")} />{/* i18n-ignore */}
                            {nic.dhcp != null && (
                              <><InfoRow label="DHCP" value={nic.dhcp ? t("common.yes") : t("common.no")} />{/* i18n-ignore */}</>
                            )}
                          </div>
                        </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                )}
              </CardContent>
            </Card>

            {(netData.connections?.length ?? 0) > 0 && (
              <Card>
                <CardHeader><CardTitle>{t("nodeDetail.activeConnections", { count: netData.connections?.length ?? 0 })}</CardTitle></CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t("nodeDetail.local")}</TableHead>
                        <TableHead>{t("nodeDetail.remote")}</TableHead>
                        <TableHead>{t("common.status")}</TableHead>
                        <TableHead>{t("nodeDetail.process")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {netData.connections?.slice(0, 30).map((conn: any, i: number) => (
                        <TableRow key={i}>
                          <TableCell className="font-mono text-xs">{conn.localAddress}:{conn.localPort}</TableCell>
                          <TableCell className="font-mono text-xs">{conn.remoteAddress}:{conn.remotePort}</TableCell>
                          <TableCell><Badge variant="outline">{conn.state}</Badge></TableCell>
                          <TableCell>{conn.processName || conn.owningProcess}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Security Tab */}
          <TabsContent value="security" className="space-y-4">
            {secData.linux ? (
            <div className="grid gap-4 md:grid-cols-2">
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><BrickWall className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.linuxSecurity.firewall")}</CardTitle></CardHeader>
                <CardContent className="space-y-2">
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">{t("common.status")}</span>
                    <Badge variant={secData.linux.firewall?.status === "active" ? "default" : secData.linux.firewall?.status === "inactive" ? "destructive" : "secondary"}>
                      {secData.linux.firewall?.status === "active" ? t("common.active") : secData.linux.firewall?.status === "inactive" ? t("common.inactive") : t("nodeDetail.linuxSecurity.unknown")}
                    </Badge>
                  </div>
                  <InfoRow label={t("nodeDetail.linuxSecurity.firewallTool")} value={secData.linux.firewall?.type && secData.linux.firewall.type !== "none" ? secData.linux.firewall.type : t("common.none")} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><KeyRound className={TITLE_ICON} aria-hidden="true" />SSH</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent className="space-y-2">
                  {secData.linux.ssh?.port || secData.linux.ssh?.permitRootLogin || secData.linux.ssh?.passwordAuthentication ? (
                    <>
                      <InfoRow label={t("nodeDetail.linuxSecurity.port")} value={secData.linux.ssh.port} />
                      <div className="flex justify-between gap-4">
                        <span className="text-muted-foreground">{t("nodeDetail.linuxSecurity.rootLogin")}</span>
                        <span className={`font-mono text-sm ${secData.linux.ssh.permitRootLogin === "yes" ? "text-destructive" : ""}`} title="PermitRootLogin">{secData.linux.ssh.permitRootLogin || "-"}</span>{/* i18n-ignore */}
                      </div>
                      <div className="flex justify-between gap-4">
                        <span className="text-muted-foreground">{t("nodeDetail.linuxSecurity.passwordLogin")}</span>
                        <span className={`font-mono text-sm ${secData.linux.ssh.passwordAuthentication === "yes" ? "text-amber-500" : ""}`} title="PasswordAuthentication">{secData.linux.ssh.passwordAuthentication || "-"}</span>{/* i18n-ignore */}
                      </div>
                    </>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.linuxSecurity.notReported")}</p>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><ShieldCheck className={TITLE_ICON} aria-hidden="true" />SELinux / AppArmor</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent className="space-y-2">
                  {(() => {
                    const [module, mode] = String(secData.linux.mandatoryAccessControl || "none").split(":");
                    if (module === "none") return <p className="text-muted-foreground">{t("nodeDetail.linuxSecurity.noMac")}</p>;
                    const enforcing = ["enabled", "enforcing"].includes((mode || "").toLowerCase());
                    return (
                      <div className="flex justify-between">
                        <span>{module === "selinux" ? "SELinux" : module === "apparmor" ? "AppArmor" : module}</span>{/* i18n-ignore */}
                        <Badge variant={enforcing ? "default" : "secondary"}>{mode || "-"}</Badge>
                      </div>
                    );
                  })()}
                </CardContent>
              </Card>

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><Crown className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.linuxSecurity.administrators")}</CardTitle></CardHeader>
                <CardContent className="space-y-3">
                  <div className="flex flex-wrap gap-2">
                    {(secData.linux.sudoUsers || []).length > 0
                      ? secData.linux.sudoUsers.map((user: string) => <Badge key={user} variant="outline">{user}</Badge>)
                      : <span className="text-muted-foreground">{t("common.none")}</span>}
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground mb-1">{t("nodeDetail.linuxSecurity.loginUsers")}</p>
                    <div className="flex flex-wrap gap-2">
                      {(secData.linux.loginUsers || []).map((user: string) => <Badge key={user} variant="secondary">{user}</Badge>)}
                    </div>
                  </div>
                </CardContent>
              </Card>
            </div>
            ) : (
            <>
            <div className="grid gap-4 md:grid-cols-2">
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><Shield className={TITLE_ICON} aria-hidden="true" />Microsoft Defender</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent className="space-y-2">
                  {secData.defender?.available ? (
                    <>
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">{t("nodeDetail.defender.realTime")}</span>
                        <Badge variant={secData.defender.realTimeProtectionEnabled ? "default" : "destructive"}>
                          {secData.defender.realTimeProtectionEnabled ? t("common.active") : t("common.inactive")}
                        </Badge>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">{t("nodeDetail.defender.antivirus")}</span>
                        <Badge variant={secData.defender.antivirusEnabled ? "default" : "destructive"}>
                          {secData.defender.antivirusEnabled ? t("common.active") : t("common.inactive")}
                        </Badge>
                      </div>
                      <InfoRow label={t("nodeDetail.defender.signatureVersion")} value={secData.defender.signatureVersion} />
                      <InfoRow label={t("nodeDetail.defender.signatureUpdated")} value={formatDateTimeIntl(agentDate(secData.defender.signatureLastUpdated), undefined, "")} />
                      <InfoRow label={t("nodeDetail.defender.engineVersion")} value={secData.defender.engineVersion} />
                      <InfoRow label={t("nodeDetail.defender.lastQuickScan")} value={formatDateTimeIntl(agentDate(secData.defender.lastQuickScan), undefined, "")} />
                      <InfoRow label={t("nodeDetail.defender.lastFullScan")} value={formatDateTimeIntl(agentDate(secData.defender.lastFullScan), undefined, "")} />
                    </>
                  ) : secData.defender ? (
                    <p className="text-muted-foreground">{secData.defender.error || t("nodeDetail.defender.notAvailable")}</p>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  )}
                  {(secData.antivirusProducts?.length ?? 0) > 0 && (
                    <div className="pt-2 space-y-1">
                      {secData.antivirusProducts?.map((av: any, i: number) => (
                        <div key={i} className="flex justify-between text-sm">
                          <span>{av.name}</span>
                          <Badge variant={av.enabled ? "default" : "secondary"}>{av.enabled ? t("common.active") : t("common.inactive")}</Badge>
                        </div>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><BrickWall className={TITLE_ICON} aria-hidden="true" />Windows Firewall</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent>
                  {secData.firewall?.profiles ? (
                    <div className="space-y-2">
                      {firewallProfiles(secData.firewall?.profiles).map(([profile, data]) => (
                        <div key={profile} className="flex justify-between items-center">
                          <span>{profile}</span>
                          {/* null: the agent could not read the profile's state - unknown, not off */}
                          <Badge variant={data?.enabled === true ? "default" : data?.enabled === false ? "destructive" : "outline"}>
                            {data?.enabled === true ? t("common.active") : data?.enabled === false ? t("common.inactive") : t("common.unknown")}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><LockKeyhole className={TITLE_ICON} aria-hidden="true" />TPM</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent className="space-y-2">
                  {secData.tpm ? (
                    <>
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">{t("common.status")}</span>
                        <Badge variant={(secData.tpm.present ?? secData.tpm.isPresent) ? "default" : "secondary"}>
                          {(secData.tpm.present ?? secData.tpm.isPresent) ? t("nodeDetail.present") : t("nodeDetail.notPresent")}
                        </Badge>
                      </div>
                      <InfoRow label={t("nodeDetail.version")} value={secData.tpm.specVersion ? `TPM ${String(secData.tpm.specVersion).split(",")[0].trim()}` : null} />
                      <InfoRow label={t("nodeDetail.manufacturer")} value={tpmManufacturer(secData.tpm)} />
                      <InfoRow label={t("nodeDetail.security.firmware")} value={secData.tpm.manufacturerVersion} />
                    </>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  )}
                </CardContent>
              </Card>

              <Card data-testid="secure-boot-card">
                <CardHeader><CardTitle className="flex items-center gap-2"><ShieldCheck className={TITLE_ICON} aria-hidden="true" />Secure Boot</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent className="space-y-2">
                  {secData.secureBoot == null && !secData.secureBootCertificates ? (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  ) : (
                    <>
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">{t("common.status")}</span>
                        <Badge variant={secData.secureBoot ? "default" : "secondary"}>
                          {secData.secureBoot ? t("nodeDetail.secureBoot.on") : t("nodeDetail.secureBoot.off")}
                        </Badge>
                      </div>
                      <SecureBootCertificateRows t={t} certs={secData.secureBootCertificates} />
                      {(secData.secureBootIssues ?? []).map((issue: { kind: string; status?: string; error?: string }) => (
                        <p key={issue.kind} className="text-sm text-amber-500" data-testid="secure-boot-issue">
                          {secureBootIssueText(t, issue)}
                        </p>
                      ))}
                    </>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><Lock className={TITLE_ICON} aria-hidden="true" />BitLocker</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent>
                  {secData.bitlocker?.volumes?.length > 0 ? (
                    <div className="space-y-2">
                      {secData.bitlocker?.volumes?.map((vol: any, i: number) => (
                        <div key={i} className="flex justify-between items-center">
                          <span>{vol.driveLetter ?? vol.mountPoint}</span>
                          <Badge variant={["On", "1"].includes(String(vol.protectionStatus)) ? "default" : "secondary"}>
                            {vol.protectionStatus}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  ) : secData.bitlocker?.available === false ? (
                    <p className="text-muted-foreground" title={secData.bitlocker.reason}>{t("nodeDetail.security.bitlockerNotInstalled")}</p>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><UserCheck className={TITLE_ICON} aria-hidden="true" />UAC</CardTitle></CardHeader>{/* i18n-ignore */}
                <CardContent className="space-y-2">
                  {secData.uac ? (
                    <>
                      <div className="flex justify-between">
                        <span className="text-muted-foreground">{t("nodeDetail.enabled")}</span>
                        <Badge variant={secData.uac.enabled ? "default" : "destructive"}>
                          {secData.uac.enabled ? t("common.yes") : t("common.no")}
                        </Badge>
                      </div>
                      {(() => {
                        const consent = secData.uac.consentPromptBehaviorAdmin ?? secData.uac.consentPromptBehavior;
                        if (consent === undefined || consent === null) return null;
                        const known = [0, 1, 2, 3, 4, 5].includes(Number(consent));
                        return (
                          <div className="flex justify-between gap-4">
                            <span className="text-muted-foreground">{t("nodeDetail.consentPrompt")}</span>
                            <span className={`text-right text-sm ${Number(consent) === 0 ? "text-destructive" : ""}`} title={`ConsentPromptBehaviorAdmin = ${consent}`}>{/* i18n-ignore */}
                              {known ? `${consent} – ${t(`nodeDetail.security.uacConsent.${Number(consent)}`)}` : String(consent)}
                            </span>
                          </div>
                        );
                      })()}
                    </>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  )}
                </CardContent>
              </Card>
            </div>

            <NodeAppControl appControl={secData.appControl} appLocker={secData.appLocker} vbs={secData.vbs} audit={secData.audit} />

            {/* Local Admins - E1-07 */}
            {secData.localAdmins && (
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Crown className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.localAdmins")}
                    <Badge variant="outline">{secData.localAdmins.count || secData.localAdmins.members?.length || 0}</Badge>
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  {secData.localAdmins.members?.length > 0 ? (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>{t("common.name")}</TableHead>
                          <TableHead>{t("nodeDetail.domain")}</TableHead>
                          <TableHead>{t("nodeDetail.type")}</TableHead>
                          <TableHead>{t("common.status")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {secData.localAdmins?.members?.map((admin: any, i: number) => (
                          <TableRow key={i}>
                            <TableCell className="font-medium">{admin.name}</TableCell>
                            <TableCell className="text-muted-foreground">{admin.domain || '-'}</TableCell>
                            <TableCell>
                              <Badge variant="outline">{admin.accountType || t("nodeDetail.userAccount")}</Badge>
                            </TableCell>
                            <TableCell>
                              {admin.isBuiltIn && (
                                <Badge variant="secondary">{t("nodeDetail.builtIn")}</Badge>
                              )}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  ) : secData.localAdmins.error ? (
                    <p className="text-sm text-destructive">{secData.localAdmins.error}</p>
                  ) : (
                    <p className="text-muted-foreground">{t("nodeDetail.noData")}</p>
                  )}
                </CardContent>
              </Card>
            )}
            </>
            )}

            {/* Deep Links to Security modules */}
            <div className="flex flex-wrap gap-3 mt-2">
              <Link href={`/security/findings?node=${nodeId}`}>
                <Button variant="outline" size="sm" className="gap-2">
                  <ShieldAlert className="h-4 w-4" /> {t("nodeDetail.showAllFindings")} <ExternalLink className="h-3 w-3" />
                </Button>
              </Link>
              <Button variant="outline" size="sm" className="gap-2" onClick={() => setActiveTab("vulnerabilities")}>
                <Bug className="h-4 w-4" /> {t("nodes.vulnerabilities.showInTab")}
              </Button>
            </div>

            {/* The agent's security sensors (was the Monitoring tab): which are on, queues, drops, overhead */}
            <h3 id="sensors" className={SECTION_TITLE}><HeartPulse className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.sections.sensors")}</h3>
            <MonitoringHealthPanel nodeId={nodeId} />

            {/* Browsers per user, their cookies and the critical ones (was the Browser tab). Windows agents
                collect them; on Linux nodes the section is left out unless data came in (the API answers
                {users: {}, cookies: {}} for a node without any) */}
            {(!isLinuxNode || hasBrowserData) && (
              <>
                <h3 id="browsers" className={SECTION_TITLE}><Globe className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.sections.browsers")}</h3>
                {/* Security Warnings */}
                {criticalCookies && (criticalCookies.warningCodes?.length ?? 0) > 0 && (
                  <Card className="border-yellow-500 bg-yellow-500/10">
                    <CardHeader>
                      <CardTitle className="flex items-center gap-2 text-yellow-600 dark:text-yellow-400"><TriangleAlert className="h-4 w-4" aria-hidden="true" />{t("nodeDetail.securityNotices")}</CardTitle>
                    </CardHeader>
                    <CardContent>
                      <ul className="space-y-2">
                        {(criticalCookies.warningCodes ?? []).map((code) => (
                          <li key={code} className="text-sm">{t(`nodeDetail.cookieWarnings.${code}`)}</li>
                        ))}
                      </ul>
                    </CardContent>
                  </Card>
                )}

                {/* Critical Cookies Summary */}
                {criticalCookies && criticalCookies.count > 0 && (
                  <Card className="border-red-500/50">
                    <CardHeader>
                      <CardTitle className="flex items-center gap-2">
                        <Cookie className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.criticalCookies")} <Badge variant="destructive">{criticalCookies.count}</Badge>
                      </CardTitle>
                      <CardDescription>
                        {t("nodeDetail.criticalCookiesHint")}
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      {/* Category Summary */}
                      <div className="grid gap-4 md:grid-cols-3 mb-6">
                        {Object.entries(criticalCookies?.summary || {}).map(([category, data]) => (
                          <div key={category} className="p-3 border rounded-lg">
                            <div className="flex items-center justify-between mb-2">
                              <span className="font-medium text-sm">{COOKIE_CATEGORIES[category] ? t(`nodeDetail.cookieCategory.${COOKIE_CATEGORIES[category]}`) : category}</span>
                              <Badge variant="outline">{data.count}</Badge>
                            </div>
                            <div className="flex flex-wrap gap-1">
                              {data.domains.slice(0, 5).map(domain => (
                                <Badge key={domain} variant="secondary" className="text-xs">
                                  {domain}
                                </Badge>
                              ))}
                              {data.domains?.length > 5 && (
                                <Badge variant="secondary" className="text-xs">+{data.domains?.length - 5}</Badge>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>

                      {/* Critical Cookies Table */}
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>{t("nodeDetail.domain")}</TableHead>
                            <TableHead>Cookie</TableHead>{/* i18n-ignore */}
                            <TableHead>{t("nodeDetail.category")}</TableHead>
                            <TableHead>{t("nodeDetail.tabs.browser")}</TableHead>
                            <TableHead>Flags</TableHead>{/* i18n-ignore */}
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {criticalCookies.criticalCookies?.slice(0, 20).map((cookie, i) => (
                            <TableRow key={i}>
                              <TableCell className="font-mono text-xs">{cookie.domain}</TableCell>
                              <TableCell className="font-mono text-xs max-w-[150px] truncate" title={cookie.name}>
                                {cookie.name}
                              </TableCell>
                              <TableCell>
                                <Badge variant="outline" className="text-xs">{COOKIE_CATEGORIES[cookie.category] ? t(`nodeDetail.cookieCategory.${COOKIE_CATEGORIES[cookie.category]}`) : cookie.category}</Badge>
                              </TableCell>
                              <TableCell className="text-xs">{cookie.browser}</TableCell>
                              <TableCell className="space-x-1">
                                {cookie.isSecure ? (
                                  <Badge className="bg-green-600 text-xs">Secure{/* i18n-ignore */}</Badge>
                                ) : (
                                  <Badge variant="destructive" className="text-xs">!Secure{/* i18n-ignore */}</Badge>
                                )}
                                {cookie.isHttpOnly ? (
                                  <Badge className="bg-green-600 text-xs">HttpOnly{/* i18n-ignore */}</Badge>
                                ) : (
                                  <Badge variant="destructive" className="text-xs">!HttpOnly{/* i18n-ignore */}</Badge>
                                )}
                                {cookie.isSession && (
                                  <Badge variant="secondary" className="text-xs">Session{/* i18n-ignore */}</Badge>
                                )}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                      {criticalCookies.criticalCookies?.length > 20 && (
                        <p className="text-sm text-muted-foreground mt-2">
                          {t("nodeDetail.moreCriticalCookies", { count: (criticalCookies.criticalCookies?.length ?? 0) - 20 })}
                        </p>
                      )}
                    </CardContent>
                  </Card>
                )}

                {/* Browser Stats per User */}
                {browserData.users && Object.keys(browserData?.users || {}).length > 0 ? (
                  Object.entries(browserData?.users || {}).map(([username, browsers]: [string, any]) => (
                    <Card key={username}>
                      <CardHeader>
                        <CardTitle className="flex items-center gap-2">
                          <User className={TITLE_ICON} aria-hidden="true" />{username}
                        </CardTitle>
                      </CardHeader>
                      <CardContent>
                        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                          {Object.entries(browsers || {}).map(([browserName, data]: [string, any]) => {
                            const profile = data.profiles?.[0];
                            const cookiesCount = profile?.cookiesCount || 0;
                            return (
                              <div key={browserName} className="p-4 border rounded-lg">
                                <div className="flex items-center gap-2 mb-3">
                                  <Globe className="h-5 w-5 text-muted-foreground" aria-hidden="true" />
                                  <span className="font-medium">{browserName}</span>
                                </div>
                                <div className="grid grid-cols-2 gap-2 text-sm">
                                  <div className="flex items-center gap-1">
                                    <History className={TITLE_ICON} aria-hidden="true" />
                                    <span className="text-muted-foreground">{t("nodeDetail.history")}</span>
                                  </div>
                                  <span className="font-mono text-right">{formatNumber(profile?.historyCount || 0)}</span>
                                
                                  <div className="flex items-center gap-1">
                                    <Bookmark className={TITLE_ICON} aria-hidden="true" />
                                    <span className="text-muted-foreground">{t("nodeDetail.bookmarks")}</span>
                                  </div>
                                  <span className="font-mono text-right">{formatNumber(profile?.bookmarkCount || 0)}</span>
                                
                                  <div className="flex items-center gap-1">
                                    <Cookie className={TITLE_ICON} aria-hidden="true" />
                                    <span className="text-muted-foreground">Cookies</span>{/* i18n-ignore */}
                                  </div>
                                  <span className="font-mono text-right">
                                    {cookiesCount === -1 ? (
                                      <Badge variant="destructive" className="text-xs">{t("nodeDetail.locked")}</Badge>
                                    ) : (
                                      formatNumber(cookiesCount)
                                    )}
                                  </span>
                                
                                  <div className="flex items-center gap-1">
                                    <Puzzle className={TITLE_ICON} aria-hidden="true" />
                                    <span className="text-muted-foreground">{t("nodeDetail.extensions")}</span>
                                  </div>
                                  <span className="font-mono text-right">{data.extensionCount || 0}</span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </CardContent>
                    </Card>
                  ))
                ) : Object.keys(browserData || {}).length > 0 && !browserData.users ? (
                  // Legacy format fallback
                  <Card>
                    <CardHeader><CardTitle>{t("nodeDetail.browserData")}</CardTitle></CardHeader>
                    <CardContent>
                      <p className="text-muted-foreground">{t("nodeDetail.legacyFormat")}</p>
                    </CardContent>
                  </Card>
                ) : (
                  <Card>
                    <CardContent className="py-8 text-center text-muted-foreground">
                      <p>{t("nodeDetail.noBrowserData")}</p>
                      <p className="text-sm mt-2">{t("nodeDetail.browserDataHint")}</p>
                    </CardContent>
                  </Card>
                )}

                {/* Cookies Summary by Domain */}
                {browserData.cookies && Object.keys(browserData.cookies).length > 0 && (
                  <Card>
                    <CardHeader>
                      <CardTitle className="flex items-center gap-2"><Cookie className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.cookiesByDomain")}</CardTitle>
                      <CardDescription>{t("nodeDetail.topDomains")}</CardDescription>
                    </CardHeader>
                    <CardContent>
                      {Object.entries(browserData?.cookies || {}).map(([username, cookieList]: [string, any]) => (
                        <div key={username} className="mb-6">
                          <p className="font-medium mb-2 flex items-center gap-2"><User className={TITLE_ICON} aria-hidden="true" />{username}</p>
                          <Table>
                            <TableHeader>
                              <TableRow>
                                <TableHead>{t("nodeDetail.tabs.browser")}</TableHead>
                                <TableHead>{t("nodeDetail.profile")}</TableHead>
                                <TableHead>{t("nodeDetail.domain")}</TableHead>
                                <TableHead className="text-right">{t("nodeDetail.count")}</TableHead>
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {Array.isArray(cookieList) && cookieList.slice(0, 15).map((cookie: any, i: number) => (
                                <TableRow key={i}>
                                  <TableCell>{cookie.browser}</TableCell>
                                  <TableCell>{cookie.profile}</TableCell>
                                  <TableCell className="font-mono text-xs">{cookie.domain}</TableCell>
                                  <TableCell className="text-right font-mono">{cookie.count}</TableCell>
                                </TableRow>
                              ))}
                            </TableBody>
                          </Table>
                          {Array.isArray(cookieList) && cookieList.length > 15 && (
                            <p className="text-sm text-muted-foreground mt-2">
                              {t("nodeDetail.moreDomains", { count: cookieList.length - 15 })}
                            </p>
                          )}
                        </div>
                      ))}
                    </CardContent>
                  </Card>
                )}
              </>
            )}
          </TabsContent>

          <TabsContent value="vulnerabilities">
            <NodeVulnerabilities nodeId={nodeId} />
          </TabsContent>


          {/* Events Tab */}
          <TabsContent value="events">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2"><ScrollText className={TITLE_ICON} aria-hidden="true" />{t("nodeDetail.eventlog")}</CardTitle>
                <CardDescription>{t("nodeDetail.eventlogDescription")}</CardDescription>
              </CardHeader>
              <CardContent>
                {events.length === 0 ? (
                  <div className="text-center py-8 text-muted-foreground">
                    <p>{t("nodeDetail.noEvents")}</p>
                    <p className="text-sm mt-2">{t("nodeDetail.noEventsHint")}</p>
                  </div>
                ) : (
                  <div className="space-y-4">
                    {/* Summary */}
                    <div className="grid grid-cols-4 gap-4">
                      <div className="bg-red-500/10 rounded-lg p-3 text-center">
                        <div className="text-2xl font-bold text-red-400">
                          {events.filter(e => e.level <= 2).length}
                        </div>
                        <div className="text-xs text-muted-foreground">{t("nodeDetail.criticalError")}</div>
                      </div>
                      <div className="bg-yellow-500/10 rounded-lg p-3 text-center">
                        <div className="text-2xl font-bold text-yellow-400">
                          {events.filter(e => e.level === 3).length}
                        </div>
                        <div className="text-xs text-muted-foreground">{t("nodeDetail.warnings")}</div>
                      </div>
                      <div className="bg-blue-500/10 rounded-lg p-3 text-center">
                        <div className="text-2xl font-bold text-blue-400">
                          {events.filter(e => e.logName === 'Security').length}
                        </div>
                        <div className="text-xs text-muted-foreground">{t("nodes.security")}</div>
                      </div>
                      <div className="bg-zinc-500/10 rounded-lg p-3 text-center">
                        <div className="text-2xl font-bold text-zinc-400">
                          {events.length}
                        </div>
                        <div className="text-xs text-muted-foreground">{t("nodeDetail.total")}</div>
                      </div>
                    </div>
                    
                    {/* Events Table */}
                    <div className="max-h-[500px] overflow-y-auto">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead className="w-[100px]">{t("nodeDetail.time")}</TableHead>
                            <TableHead className="w-[80px]">{t("nodeDetail.level")}</TableHead>
                            <TableHead className="w-[80px]">Log</TableHead>{/* i18n-ignore */}
                            <TableHead className="w-[80px]">{t("nodeDetail.eventId")}</TableHead>
                            <TableHead>{t("nodeDetail.source")}</TableHead>
                            <TableHead>{t("nodeDetail.message")}</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {events.slice(0, 100).map((event) => (
                            <TableRow key={event.id}>
                              <TableCell className="text-xs font-mono">
                                {formatDateTimeIntl(event.eventTime, {
                                  month: '2-digit', day: '2-digit',
                                  hour: '2-digit', minute: '2-digit'
                                })}
                              </TableCell>
                              <TableCell>
                                <Badge className={
                                  event.level <= 1 ? 'bg-red-600' :
                                  event.level === 2 ? 'bg-red-500' :
                                  event.level === 3 ? 'bg-yellow-500' :
                                  'bg-zinc-600'
                                }>
                                  {event.levelName || `L${event.level}`}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-xs">{event.logName}</TableCell>
                              <TableCell>
                                <code className="text-xs bg-zinc-800 px-1 rounded">{event.eventId}</code>
                              </TableCell>
                              <TableCell className="text-xs max-w-[150px] truncate" title={event.source}>
                                {event.source}
                              </TableCell>
                              <TableCell className="text-xs max-w-[300px] truncate" title={event.message}>
                                {event.message}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          </TabsContent>

          {/* History/Timeline Tab */}

        </Tabs>
      </div>
    </main>
  );
}

/** "← Not in a group › Linux › Ubuntu 24.04 LTS": back to the Nodes list as the user left it (the list
 * remembers its query per browser tab); "← All nodes" when the page was opened directly. */
function BackToNodes() {
  const { t } = useI18n();
  const { tree } = useFleetTree();
  // read after hydration: the server renders the fallback, so the first client render matches it
  const query = useSyncExternalStore(() => () => {}, lastNodesList, () => "");
  const label = scopeLabel(tree, scopeFromSearch(query), { unassigned: t("fleetTree.unassigned"), unknownGroup: t("fleetTree.unknownGroup") })
    ?? t("fleetTree.allNodes");
  return (
    <Link href={query ? `/nodes?${query}` : "/nodes"}
      className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4" aria-hidden="true" />{label}
    </Link>
  );
}
