"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, not lists: Facts renders each value once in its own row */

import { NodePresenceLine } from "@/components/discovery/agent-presence";
import { useTabParam } from "@/hooks/useTabParam";
import { Fragment, useState, useEffect, useRef, useSyncExternalStore, useMemo } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useNodeDetails, type NodeDetails } from "@/hooks/useNodeDetails";
import { FactGroup, FactGroups, Section, StateText } from "@/components/ui/facts";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { SearchInput } from "@/components/ui/search-input";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import Link from "next/link";
import { diskOk, formatBytes, healthTone, type NodePoolDisks } from "@/lib/clusters";
import { Timeline } from "@/components/timeline";
import { ManageTagsDialog } from "@/components/manage-tags-dialog";
import { PerformanceTab } from "@/components/performance-tab";
import { NodeServices } from "@/components/node-services";
import { NodeAppControl } from "@/components/node-app-control";
import { NodeLaps } from "@/components/node-laps";
import { NodeAuOptions } from "@/components/au-options";
import { NodeUpdateClient } from "@/components/node-update-client";
import { DeviceNotificationSection } from "@/components/device-notification-section";
import { PatchScanStatus, isSearchStale, usePatchScan } from "@/components/patch-scan-status";
import { InstallOutcomes } from "@/components/install-outcomes";
import { explainCode, useErrorCodes } from "@/lib/error-codes";
import { AvailableUpdates, UpdateRebootBadge, installableAll, pickableComparison, relevantUpdateCount, useAvailableUpdates } from "@/components/available-updates";
import { CancelRebootSlot, NodeRebootLines, RebootButton, useNodeRebootStatus } from "@/components/reboot-dialog";
import { NodeClusterRunLine } from "@/components/cluster-runs";
import { UpdateActions, installingUpdates, useLinuxApprovedPackages, useOpenUpdateJobs } from "@/components/node-update-actions";
import { UPDATE_COLS, installedUpdateType, historyUpdateType, hotfixUpdateType, kbCatalogUrl, type RebootBehavior, latestInstallEntry, groupHistory } from "@/lib/update-tables";
import {
  Activity, ArrowLeft, BellRing, Bug, CalendarClock, Check, ChevronDown, ChevronLeft, ChevronRight, ClipboardList, Cog, Copy, Cpu, Crown, Download, Ellipsis, ExternalLink, FolderTree, HeartPulse, History, LayoutDashboard, LoaderCircle, MemoryStick, Monitor, Network, Package, Play, ScrollText, Shield, SquareChevronRight, SquareTerminal, Tag, Trash2,
} from "lucide-react";
import { useFleetTree } from "@/components/fleet/FleetTree";
import { lastNodesList, scopeFromSearch, scopeLabel, ALL_NODES, scopeHref, scopeNodeIds, scopeOfNode } from "@/lib/fleet-scope";
import { MonitoringHealthPanel } from "@/components/monitoring-health-panel";
import { FavoriteButton } from "@/components/FavoriteButton";
import { SearchSelect, groupOptions } from "@/components/search-select";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { hwNumber, hwText, memorySlotNames } from "@/lib/hardware";
import { RECOVERY_MIN_FREE_MB, partitionWarningKey, systemPartitionNotes, systemPartitionRows, volumeRows, winreState } from "@/lib/volumes";
import { adapterRows } from "@/lib/network";
import { useRecentlyOpened } from "@/hooks/useRecentlyOpened";
import { NodeRemovalBanner, RemoveNodeButton, deploymentText, installMethodText, type AgentInstallation } from "@/components/node-removal";
import { NodeVulnerabilities, useNodeVulnerabilitySummary } from "@/components/node-vulnerabilities";
import { NodeAutoFixSkips } from "@/components/autofix-skip";
import { useLiveReload } from "@/hooks/useLiveReload";
import { formatDate, formatDateTime as formatDateTimeIntl, formatLocalDate, formatMonth, formatNumber } from "@/lib/format";
import { copyText } from "@/lib/clipboard";
import { EventSearch } from "@/components/events/event-search";
import { jobToast } from "@/lib/job-toast";
import { agentUpdateHint } from "@/lib/agent-update";
import { bootInstant, formatUptime, uptimeParts } from "@/lib/uptime";
import { NodeClusterAddresses } from "@/components/discovery/node-cluster-addresses";
import { BusyButton } from "@/components/ui/busy-button";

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

// Rows of the Windows Update history shown before "Show all" (a node has up to 2000)
const HISTORY_ROWS = 50;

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
/** Firewall profiles: the agent sends a list of {name, enabled}; older data a map name -> {enabled}. */
function firewallProfiles(profiles: unknown): [string, { enabled?: boolean | null }][] {
  if (Array.isArray(profiles)) return profiles.map((p: any) => [String(p?.name ?? "?"), p]);
  return Object.entries((profiles as Record<string, { enabled?: boolean }>) || {});
}

type SecureBootCerts = {
  kek2023?: boolean | null; windowsUefiCa2023?: boolean | null; pca2011Revoked?: boolean | null;
  uefiCa2023Status?: string | null; bootManager?: { version?: string | null; issuer?: string | null } | null;
} | null | undefined;

/** The 2011 -> 2023 certificate rollout as fact rows: what the firmware holds and Windows' status (rows
 *  without a value are left out by Facts) */
function secureBootCertificateRows(t: (key: string, vars?: Record<string, string | number>) => string, certs: SecureBootCerts): [string, React.ReactNode][] {
  if (!certs) return [];
  const yesNo = (v: boolean | null | undefined) => (v === true ? t("common.yes") : v === false ? t("common.no") : null);
  const bm = certs.bootManager;
  return [
    [t("nodeDetail.secureBoot.kek2023"), yesNo(certs.kek2023)],
    [t("nodeDetail.secureBoot.db2023"), yesNo(certs.windowsUefiCa2023)],
    [t("nodeDetail.secureBoot.pca2011Revoked"), yesNo(certs.pca2011Revoked)],
    [t("nodeDetail.secureBoot.updateStatus"), certs.uefiCa2023Status || null],
    [t("nodeDetail.secureBoot.bootManager"), bm?.issuer ? `${bm.issuer}${bm.version ? ` (${bm.version})` : ""}` : null],
  ];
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

/** The node's last report, read again every 30 s while the page is visible: the Online / Away / Offline
 *  badge and "last report" in the header follow without a reload (one small request per open page) */
function useLiveLastSeen(nodeId: string, initial: string | undefined): string | undefined {
  // the polled value with the node it belongs to; the newer of it and the page's own value is shown
  const [polled, setPolled] = useState<{ nodeId: string; lastSeen: string } | null>(null);
  useEffect(() => {
    let active = true;
    const read = () => {
      if (document.visibilityState !== "visible") return;
      apiClient.get<{ last_seen?: string }>(`/nodes/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
        .then((d) => { if (active && d?.last_seen) setPolled({ nodeId, lastSeen: d.last_seen }); })
        .catch(() => {});
    };
    const timer = setInterval(read, 30_000);
    document.addEventListener("visibilitychange", read);
    return () => { active = false; clearInterval(timer); document.removeEventListener("visibilitychange", read); };
  }, [nodeId]);
  const live = polled?.nodeId === nodeId ? polled.lastSeen : undefined;
  if (!live) return initial;
  if (!initial) return live;
  return new Date(live).getTime() > new Date(initial).getTime() ? live : initial;
}

/** The uptime counted on from the boot, re-rendered once a minute (no request). A node that is not
 *  online (no report for 5 minutes, as the status badge) counts only up to its last report: a PC that
 *  is off does not gain uptime. */
function NodeUptime({ boot, lastSeen, t }: { boot: number; lastSeen?: string; t: Translate }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);
  const seen = lastSeen ? Date.parse(lastSeen) : Number.NaN;
  const away = Number.isFinite(seen) && now - seen >= 5 * 60_000;
  const text = formatUptime(uptimeParts(boot, away ? seen : now), t);
  return <span data-testid="node-uptime">{away ? t("nodeDetail.uptime.untilLastReport", { uptime: text }) : text}</span>;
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

/** Shell and Screen in one menu (they were coloured buttons in the header; the line-based Terminal page
 *  is superseded by the interactive Shell and no longer offered here). Screen stays in the menu for a
 *  node whose agent cannot serve it (the Linux agent), greyed out with the reason, so nobody looks for it. */
function RemoteMenu({ nodeId, screenSupported }: { nodeId: string; screenSupported: boolean }) {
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
          {items.map(({ href, Icon, label }) => href.endsWith("/screen") && !screenSupported ? (
            <div key={href} role="menuitem" aria-disabled="true" data-testid="remote-screen-unavailable"
              className="flex w-72 cursor-not-allowed items-start gap-2 rounded px-2 py-1.5 text-sm text-muted-foreground">
              <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{label}<span className="block text-xs">{t("nodeDetail.screenUnavailableLinux")}</span></span>
            </div>
          ) : (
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

/** The jobs that ran on the node: all of them (Overview, with a link to the list) and the failed ones
 *  of the last 7 days (a badge in the header when there are any) */
function useNodeJobCounts(nodeId: string, changed: string): { total: number | null; failed: number | null } {
  const [counts, setCounts] = useState<{ total: number | null; failed: number | null }>({ total: null, failed: null });
  // loaded again after the page's own jobs (`changed`), on focus and every 60 s while visible
  const live = useLiveReload();
  useEffect(() => {
    let active = true;
    const node = encodeURIComponent(nodeId);
    Promise.all([
      apiClient.get<{ total?: number }>(`/jobs?node=${node}&limit=1`, { showErrorToast: false }).then((d) => d?.total ?? 0).catch(() => null),
      apiClient.get<{ total?: number }>(`/jobs?node=${node}&status=failed&since_hours=168&limit=1`, { showErrorToast: false })
        .then((d) => d?.total ?? 0).catch(() => null),
    ]).then(([total, failed]) => { if (active) setCounts({ total, failed }); });
    return () => { active = false; };
  }, [nodeId, live, changed]);
  return counts;
}

/** The node's less frequent actions behind "…": run a command or script (the jobs dialog with this
 *  node), tags, move to a group (a second view with the groups), remove the node */
/** The header's overflow menu. `onChanged` reloads the page (removal); `onNodeChanged` only the node
 *  record (tags, group), so an open dialog stays open. */
function ActionsMenu({ nodeId, node, canRemove, onChanged, onNodeChanged, installation }: {
  nodeId: string; node: NodeDetails | null; canRemove: boolean; onChanged: () => void; onNodeChanged: () => void;
  installation?: AgentInstallation | null;
}) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canRunJob = hasPermission("jobs:create");
  const canMove = hasPermission("groups:write");
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<"main" | "groups">("main");
  const [groups, setGroups] = useState<{ id: string; name: string; parent_id: string | null; color?: string | null }[] | null>(null);
  const [tagsOpen, setTagsOpen] = useState(false);
  const [removeOpen, setRemoveOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const close = () => { setOpen(false); setView("main"); };
  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as globalThis.Node)) close(); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);
  useEffect(() => {
    if (view !== "groups" || groups !== null) return;
    apiClient.get<any>("/groups")
      .then((d) => setGroups(Array.isArray(d) ? d : d?.groups || []))
      .catch(() => setGroups([]));
  }, [view, groups]);
  const moveTo = async (groupId: string) => {
    try {
      await apiClient.post(`/groups/${groupId}/members`, { nodeIds: [String(node?.id ?? nodeId)] });
      close();
      onNodeChanged();
    } catch {}
  };
  const item = "flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent [&>svg]:h-4 [&>svg]:w-4 [&>svg]:shrink-0";
  return (
    <>
      <div ref={ref} className="relative">
        <Button variant="outline" size="sm" aria-label={t("nodeDetail.moreActions")} title={t("nodeDetail.moreActions")}
          aria-haspopup="menu" aria-expanded={open} onClick={() => (open ? close() : setOpen(true))}>
          <Ellipsis aria-hidden="true" />
        </Button>
        {open && (
          <div role="menu" className={`absolute right-0 z-20 mt-1 rounded-md border bg-popover p-1 shadow-md ${view === "groups" ? "w-80" : "w-64"}`}>
            {view === "main" ? (
              <>
                {canRunJob && (
                  <Link role="menuitem" href={`/jobs?target=${encodeURIComponent(nodeId)}`} className={item} onClick={close}>
                    <Play className="text-muted-foreground" aria-hidden="true" />{t("nodeDetail.actions.runJob")}
                  </Link>
                )}
                {node && (
                  <button type="button" role="menuitem" className={item} onClick={() => { close(); setTagsOpen(true); }}>
                    <Tag className="text-muted-foreground" aria-hidden="true" />{t("tags.manage")}
                  </button>
                )}
                {canMove && (
                  <button type="button" role="menuitem" className={item} onClick={() => setView("groups")}>
                    <FolderTree className="text-muted-foreground" aria-hidden="true" />{t("nodeDetail.moveToGroup")}
                    <ChevronRight className="ml-auto text-muted-foreground" aria-hidden="true" />
                  </button>
                )}
                {canRemove && (
                  <>
                    <div role="none" className="my-1 h-px bg-border" />
                    <button type="button" role="menuitem" className={`${item} text-red-500`} onClick={() => { close(); setRemoveOpen(true); }}>
                      <Trash2 aria-hidden="true" />{t("nodes.removal.button")}
                    </button>
                  </>
                )}
              </>
            ) : (
              <>
                <button type="button" role="menuitem" className={item} onClick={() => setView("main")}>
                  <ChevronLeft className="text-muted-foreground" aria-hidden="true" />{t("nodeDetail.moveToGroup")}
                </button>
                <div role="none" className="my-1 h-px bg-border" />
                {groups === null ? (
                  <p className="p-2 text-sm text-muted-foreground">{t("common.loading")}</p>
                ) : groups.length === 0 ? (
                  <p className="p-2 text-sm text-muted-foreground">{t("nodeDetail.noGroups")}</p>
                ) : (
                  // searchable by path: a list is unusable with hundreds of groups
                  <div className="p-1">
                    <SearchSelect options={groupOptions(groups)} value={null} onChange={(id) => { if (id) moveTo(id); }}
                      label={t("nodeDetail.moveToGroup")} placeholder={t("searchSelect.placeholderGroup")} />
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </div>
      {node && (
        <ManageTagsDialog nodeId={node.id} nodeTags={node.tags} onTagsChanged={onNodeChanged}
          open={tagsOpen} onOpenChange={setTagsOpen} trigger={false} />
      )}
      {node && canRemove && (
        <RemoveNodeButton nodeId={nodeId} hostname={node.hostname || nodeId} removal={node} onChanged={onChanged}
          installation={installation} open={removeOpen} onOpenChange={setRemoveOpen} trigger={false} />
      )}
    </>
  );
}

/** A link speed in Mbit/s as people read it: 20000 -> "20 Gbit/s", 100 -> "100 Mbit/s" */
function formatLinkSpeed(mbps: number | null | undefined): string | null {
  if (!mbps || mbps <= 0) return null;
  if (mbps >= 1000) return `${Number((mbps / 1000).toFixed(1))} Gbit/s`; // i18n-ignore
  return `${mbps} Mbit/s`; // i18n-ignore
}

// in the order of the tab row: the machine, then software and risk
// Views of a Windows node's Updates tab (?updates=…): the updates, the Windows Update history, the client
const UPDATES_VIEWS = ["updates", "history", "client", "notifications"] as const;
const NODE_TABS = ["overview", "performance", "services", "events", "software", "updates", "vulnerabilities", "security", "sensors"] as const;
// tabs folded into others (old links and bookmarks open the tab that holds their content now)
const RETIRED_NODE_TABS = {
  browser: "security", monitoring: "sensors", history: "overview", hardware: "overview", network: "overview",
} as const;

/** A small usage bar with its percentage: green, amber over 70 %, red over 90 % */
function UsageBar({ percent }: { percent: number | null | undefined }) {
  if (percent == null) return <span className="text-muted-foreground">-</span>;
  return (
    <span className="inline-flex items-center gap-2">
      <span className="h-2 w-16 shrink-0 overflow-hidden rounded-full bg-secondary" aria-hidden="true">
        <span className={`block h-full ${percent > 90 ? "bg-red-500" : percent > 70 ? "bg-yellow-500" : "bg-green-500"}`}
          style={{ width: `${Math.min(100, percent)}%` }} />
      </span>
      <span className={percent > 90 ? "text-red-500" : percent > 70 ? "text-amber-500" : undefined}>{percent.toFixed(0)}%</span>
    </span>
  );
}

const NODE_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Node pages live at the node's UUID: an agent ID or hostname can change with a rename, the UUID
 * cannot. An agent ID or hostname in the URL (old links, bookmarks) is resolved once and replaced by
 * the UUID before the page loads anything else, so every request of the page goes by UUID. */
export default function NodeDetailPage() {
  const params = useParams();
  const ref = params.nodeId as string;
  return NODE_UUID.test(ref) ? <NodeDetail nodeId={ref} /> : <ResolveNodeRef nodeRef={ref} />;
}

/** An agent ID or hostname from the URL: one quiet lookup, then the UUID URL (tab, filters and
 * anchor kept); "Node not found" when nothing matches. */
function ResolveNodeRef({ nodeRef }: { nodeRef: string }) {
  const router = useRouter();
  const { t } = useI18n();
  const [missing, setMissing] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    apiClient.get<{ id?: string }>(`/nodes/${encodeURIComponent(nodeRef)}`, { showErrorToast: false })
      .then((d) => {
        if (!active) return;
        if (d?.id) router.replace(`/nodes/${d.id}${window.location.search}${window.location.hash}`);
        else setMissing(nodeRef);
      })
      .catch(() => { if (active) setMissing(nodeRef); });
    return () => { active = false; };
  }, [nodeRef, router]);
  return (
    <main className="min-h-screen bg-background p-6">
      <div className="max-w-7xl">
        {missing === nodeRef ? (
          <>
            <Link href="/" className="text-muted-foreground hover:text-primary">{t("nodeDetail.backToDashboard")}</Link>
            <Card className="mt-8 p-12 text-center">
              <CardContent>
                <p className="text-xl text-muted-foreground">{t("nodeDetail.notFound")}</p>
                <p className="text-sm text-muted-foreground mt-2">ID: {nodeRef}</p>
              </CardContent>
            </Card>
          </>
        ) : (
          <p className="text-muted-foreground">{t("nodeDetail.loadingData")}</p>
        )}
      </div>
    </main>
  );
}

/**
 * Hardware -> Disks: a cluster node's disks in its storage pool (S2D), which Windows' disk list (Win32_DiskDrive) leaves
 * out - from the cluster inventory, marked "in storage pool" with health, media type, size and bus, and a link to the
 * cluster's page (by its UUID).
 */
function poolDiskRows(pool: NodePoolDisks | null | undefined, t: (key: string, params?: Record<string, string | number>) => string): [string, React.ReactNode][] {
  if (!pool?.disks.length) return [];
  return pool.disks.map((disk) => [
    disk.name,
    <span key={disk.serial ?? disk.name} data-testid="pool-disk">
      {[disk.mediaType, disk.size != null ? formatBytes(disk.size) : null, disk.bus].filter(Boolean).join(" · ")}
      {" · "}<StateText tone={diskOk(disk) ? "good" : healthTone(disk.health)}>{disk.healthName ?? t("nodeDetail.poolDisk.unknownHealth")}</StateText>
      {/* a second line that wraps: what is not OK, and the pool with the cluster's page */}
      <span className="block whitespace-normal text-xs text-muted-foreground">
        {(disk.operationalStatus ?? []).filter((s) => s !== "OK").map((s) => <span key={s} className="text-amber-500">{s} · </span>)}
        <Link href={`/clusters/${pool.clusterId}`} className="text-primary hover:underline" data-testid="pool-disk-cluster"
          title={t("nodeDetail.poolDisk.hint")}>
          {pool.cluster ? t("nodeDetail.poolDisk.inPoolOf", { cluster: pool.cluster }) : t("nodeDetail.poolDisk.inPool")}
        </Link>
      </span>
    </span>,
  ]);
}

function NodeDetail({ nodeId }: { nodeId: string }) {
  const { hasPermission } = useAuth();
  const { t } = useI18n();
  const errorCodes = useErrorCodes();
  
  const { loading, node, history, hardware, software, hotfixes, system, events, refreshing, collecting, collectInventory, linuxData, linuxUpdates, hwData, sysData, secData, netData, ramData, gpuList, nicsList, totalUpdatesCount, refreshInventory, refreshUpdateState, fetchNodeDetails, refreshNode } = useNodeDetails(nodeId);
  const memoryModules = ramData.modules ?? [];
  const memorySlots = memorySlotNames(memoryModules);
  const nicRows = adapterRows(nicsList, (netData as { adapters?: any[] }).adapters);
  // Linux nodes get the Linux agent's cards even without data (with a notice): a missing card
  // would look like a node with nothing to report, not like a collection problem.
  const nodeOsName = sysData.osName || node?.os_name || "";
  const isLinuxNode = !!linuxData || (nodeOsName !== "" && !/windows/i.test(nodeOsName));
  const bootAt = bootInstant(sysData, isLinuxNode);
  const volumes = volumeRows(hwData.disks?.volumes, isLinuxNode);
  const systemPartitions = systemPartitionRows(hwData.disks);
  const winre = winreState(hwData.disks);
  // Reloads the last update search after a search or installation from the Updates tab
  const [updateSearchKey, setUpdateSearchKey] = useState(0);
  // Linux packages selected on the Updates tab for "Install selected"
  const [selectedPackages, setSelectedPackages] = useState<string[]>([]);
  // Windows KB IDs selected on the Updates tab
  const [selectedKbs, setSelectedKbs] = useState<string[]>([]);
  // Updates ticked in the "Not offered by WSUS" block: "Install selected" installs them with the list's ticked ones
  const [selectedMu, setSelectedMu] = useState<string[]>([]);
  // The Windows Update history: the newest rows, all on request (a node has hundreds); searchable
  const [showAllHistory, setShowAllHistory] = useState(false);
  const [showAllProductUpdates, setShowAllProductUpdates] = useState(false);
  const [historyQuery, setHistoryQuery] = useState("");
  // The Updates tab in color: amber with pending updates (Linux: the package list; Windows: the
  // available updates without Defender signature updates - the tab's count there is the installed
  // updates), red if the last update search failed
  const patchScan = usePatchScan(nodeId, updateSearchKey);
  const availableUpdates = useAvailableUpdates(nodeId, updateSearchKey);
  // Linux: which pending updates the approval rules approve (the Updates tab says it before an install)
  const linuxApproved = useLinuxApprovedPackages(node ? String(node.id) : undefined, updateSearchKey);
  // pacman installs all updates at once (Arch supports no partial upgrades): no package selection
  const canSelectPackages = hasPermission("jobs:create") && linuxUpdates?.packageManager !== "pacman";
  // Phased updates (Ubuntu releases them to a share of machines; apt holds them back here for now)
  // stay listed but are not pending: nothing can install them until apt does by itself
  const phasedPackages = (linuxUpdates?.updates ?? []).filter((p) => p.phased).map((p) => p.name);
  const installablePackages = (linuxUpdates?.updates ?? []).filter((p) => !p.phased).map((p) => p.name);
  const pendingUpdates = linuxUpdates
    ? Math.max(0, (linuxUpdates.totalUpdates ?? linuxUpdates.updates?.length ?? 0) - phasedPackages.length)
    : relevantUpdateCount(availableUpdates);
  const rebootRequired = linuxUpdates ? linuxUpdates.rebootRequired === true : patchScan?.reboot_pending === true;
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
  // A UUID-shaped agent ID or hostname reached the page as if it were a UUID: move to the real one.
  const router = useRouter();
  useEffect(() => {
    if (!node?.id || String(node.id) === nodeId) return;
    router.replace(`/nodes/${node.id}${window.location.search}${window.location.hash}`);
  }, [node?.id, nodeId, router]);
  // "Recently opened" and the breadcrumb show the hostname instead of the id
  const { nameRecent } = useRecentlyOpened();
  useEffect(() => {
    if (node?.hostname) nameRecent(`/nodes/${nodeId}`, node.hostname);
  }, [node?.hostname, nodeId, nameRecent]);
  // The open tab is kept in ?tab=… (reload, links such as a node's vulnerabilities)
  const searchParams = useSearchParams();
  const [activeTab, setActiveTab] = useTabParam("overview", NODE_TABS, "tab", RETIRED_NODE_TABS);
  const [updatesView, setUpdatesView] = useTabParam("updates", UPDATES_VIEWS, "updates");
  // The node's unfinished update searches and installations (from the server, whoever started them),
  // read while the Updates tab is open: the buttons and the rows being installed show them
  const [openJobsKey, setOpenJobsKey] = useState(0);
  const openUpdateJobs = useOpenUpdateJobs(node ? String(node.id) : undefined,
    activeTab === "updates" && hasPermission("jobs:read"), openJobsKey);
  const installing = installingUpdates(openUpdateJobs);
  // The Updates tab's view only while that tab is open: no ?updates=… left in the URL of another tab
  useEffect(() => {
    if (activeTab !== "updates" && updatesView !== "updates") setUpdatesView("updates");
  }, [activeTab, updatesView, setUpdatesView]);
  useEffect(() => {
    const tab = searchParams.get("tab");
    if (tab) setActiveTab(tab);
  }, [searchParams]);
  const { count: vulnerabilityCount, worst: worstVulnerability, notChecked, notScanned } = useNodeVulnerabilitySummary(nodeId);
  // the CVE count never alone when it says nothing: not scanned yet, or software the scan skipped
  const vulnerabilityTabLabel = typeof vulnerabilityCount === "number" && notScanned
    ? (vulnerabilityCount > 0 ? t("nodes.vulnerabilities.tabCountNotScanned", { count: vulnerabilityCount })
      : t("nodes.vulnerabilities.tabNotScanned"))
    : typeof vulnerabilityCount === "number" && notChecked
      ? t("nodes.vulnerabilities.tabNotChecked", { count: vulnerabilityCount, notChecked })
      : t("nodes.vulnerabilities.tab", { count: vulnerabilityCount ?? "…" });
  // the Jobs count follows the page's searches, installations and inventories (their jobs start and end)
  const { total: jobsTotal, failed: failedJobs } = useNodeJobCounts(nodeId, `${openJobsKey}|${updateSearchKey}|${collecting}`);
  const lastSeen = useLiveLastSeen(nodeId, node?.last_seen);
  // Software tab: search by name, version or publisher
  const [softwareQuery, setSoftwareQuery] = useState("");
  const shownSoftware = useMemo(() => {
    const needle = softwareQuery.trim().toLowerCase();
    if (!needle) return software;
    return software.filter((sw: any) => [sw.name, sw.version, sw.publisher].some((v) => String(v ?? "").toLowerCase().includes(needle)));
  }, [software, softwareQuery]);
  // Windows Update history: grouped (repeated Store updates as one row), searched by title, KB, type and result
  const historyRows = useMemo(() => {
    const rows = groupHistory<any>(hotfixes.updateHistory ?? []);
    const needle = historyQuery.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter(({ entry }) => {
      const result = UPDATE_RESULTS[String(entry.resultCode ?? "")];
      return [entry.title, entry.kbId, entry.kb, t(`nodeDetail.installedUpdateType.${historyUpdateType(entry)}`),
        result ? t(`nodeDetail.updateResult.${result.key === "inProgress" && rebootRequired ? "waitingRestart" : result.key}`) : entry.resultCode]
        .some((v) => String(v ?? "").toLowerCase().includes(needle));
    });
  }, [hotfixes.updateHistory, historyQuery, rebootRequired, t]);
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
        <BackToNodes nodeId={node?.id ?? null} />
        {/* Header: two columns - name and state, the facts, groups and the status lines on the left (they wrap);
            one action bar top right in a fixed order (Remote, Collect inventory, Reboot, Cancel reboot's slot, "...")
            that never wraps below them. Narrow: the bar under the name block. A container query, so the
            sidebar's width counts. */}
        <div className="@container mt-2 mb-4">
        <div className="grid grid-cols-1 gap-3 @4xl:grid-cols-[minmax(0,1fr)_auto] @4xl:gap-x-6" data-testid="node-header">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <h1 className="text-2xl font-semibold min-w-0 wrap-break-word">{node?.hostname || nodeId}</h1>
              {node && <FavoriteButton type="node" id={String(node.id)} label={node.hostname || nodeId} href={`/nodes/${node.id}`} />}
              {node && (node.removalState === "uninstalled"
                // The last report is recent right after an uninstall, but the agent is gone
                ? <Badge variant="secondary">{t("nodes.removal.badgeUninstalled")}</Badge>
                : getStatusBadge(lastSeen ?? node.last_seen, t))}
              {/* what needs attention - only when true (the facts are not repeated elsewhere on the page) */}
              {/* the one place that says so (Windows: last update search, Linux: update list); a planned
                  reboot shows as a status line under the groups, Cancel reboot in the action bar */}
              {rebootRequired && (
                <button type="button" onClick={() => setActiveTab("updates")}
                  title={linuxUpdates?.rebootPackages?.join(", ") || undefined}>
                  <Badge variant="destructive">{t("nodes.updates.rebootRequired")}</Badge>
                </button>
              )}
              {!!failedJobs && (
                <Link href={`/jobs?node=${encodeURIComponent(nodeId)}&status=failed`}>
                  <Badge variant="outline" className="border-red-500/50 text-red-500">{t("nodeDetail.badges.failedJobs", { count: failedJobs })}</Badge>
                </Link>
              )}
            </div>
            {node && <NodePresenceLine nodeId={String(node.id)} />}
            {node && (
              <p className="mt-1 text-sm text-muted-foreground" data-testid="node-facts">
                {[nodeOsName || null,
                  node.agent_version ? (node.agent_update?.outdated && node.agent_update.latest
                    // behind what this server serves: amber, the reason it has not updated in the hover text
                    ? <span key="agent" className="text-amber-500" data-testid="agent-outdated"
                        title={agentUpdateHint(t, node.agent_update, sysData.agentInstallation)}>
                        {t("nodeDetail.facts.agentOutdated", { version: node.agent_version, latest: node.agent_update.latest })}
                      </span>
                    : t("nodeDetail.facts.agent", { version: node.agent_version })) : null,
                  lastSeen ? t("nodeDetail.facts.lastSeen", { time: formatDateTime(lastSeen) }) : null,
                ].filter(Boolean).map((part, i) => <Fragment key={i}>{i > 0 && " · "}<span className="whitespace-nowrap" data-testid="node-fact">{part}</span></Fragment>)}
              </p>
            )}
            {/* Groups and tags, each labelled: they looked alike as coloured badges. A group opens its page,
                a tag the nodes that have it. */}
            {node && (node.groups?.length > 0 || node.tags?.length > 0) && (
              <div className="mt-2 flex flex-wrap items-center gap-x-6 gap-y-1 text-sm">
                {node.groups?.length > 0 && (
                  <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="inline-flex items-center gap-1 text-muted-foreground">
                      <FolderTree className="size-3.5" aria-hidden="true" />{t("nodeDetail.headerGroups")}
                    </span>
                    {node.groups.map((group) => (
                      <Link key={group.id} href={`/groups/${group.id}`} className="inline-flex items-center gap-1.5 hover:underline">
                        <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: group.color || "#3b82f6" }} aria-hidden="true" />
                        {group.name}
                      </Link>
                    ))}
                  </span>
                )}
                {node.tags?.length > 0 && (
                  <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span className="inline-flex items-center gap-1 text-muted-foreground">
                      <Tag className="size-3.5" aria-hidden="true" />{t("nodeDetail.headerTags")}
                    </span>
                    {node.tags.map((tag) => (
                      <Link key={tag.id} href={`/nodes?tag=${encodeURIComponent(String(tag.id))}`} className="hover:underline"
                        style={tag.color ? { color: tag.color } : undefined}>
                        {tag.name}
                      </Link>
                    ))}
                  </span>
                )}
              </div>
            )}
            {/* Status lines (warning tone where they warn): the cluster line, the install-window line, a planned or
                failed reboot - and any future note - each on its own line under the groups, never in the action
                bar */}
            {node && !node.removalState && (
              <div className="mt-2 flex flex-col items-start gap-1 empty:hidden" data-testid="node-header-notes">
                <NodeRebootLines nodeId={String(node.id)} hostname={node.hostname || nodeId} />
                <NodeClusterRunLine nodeId={String(node.id)} />
                <NodeClusterAddresses nodeId={String(node.id)} />
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2 self-start @4xl:flex-nowrap @4xl:justify-end" data-testid="node-actions">
            {/* shell and screen sessions need terminal:write - the server refuses them without it */}
            {hasPermission("terminal:write") && <RemoteMenu nodeId={nodeId} screenSupported={node?.remote?.screen !== false} />}
            <BusyButton
              variant="outline"
              size="sm"
              onAction={async () => {
                if (!node) return;
                const result = await collectInventory(String(node.id));
                // The popup names the node: it can outlive this page
                const target = { nodeUuid: String(node.id), nodeName: node.hostname || undefined, jobId: result.jobId };
                if (result.status === "collected") jobToast(t, "success", t("nodeDetail.collect.collected"), target);
                else if (result.status === "failed") jobToast(t, "error", t("nodeDetail.collect.failed"), target, { description: result.detail });
                else if (result.status === "timeout") jobToast(t, "warning", t("nodeDetail.collect.timeout"), target);
                else jobToast(t, "info", t("nodeDetail.collect.notRequested"), target);
              }}
              disabled={refreshing || collecting || !node}
              title={t("nodeDetail.collect.hint")}
            >
              {collecting || refreshing ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <ClipboardList aria-hidden="true" />}
              {collecting ? t("nodeDetail.collect.waiting") : refreshing ? t("common.loading") : t("nodeDetail.collectInventory")}
            </BusyButton>
            {node && !node.removalState && <RebootButton size="sm" nodeId={String(node.id)} hostname={node.hostname || nodeId} />}
            {node && !node.removalState && <CancelRebootSlot nodeId={String(node.id)} hostname={node.hostname || nodeId} />}
            <ActionsMenu nodeId={nodeId} node={node} canRemove={!!node && !node.removalState && hasPermission("nodes:delete")}
              onChanged={fetchNodeDetails} onNodeChanged={refreshNode} installation={sysData.agentInstallation} />
          </div>
        </div>
        </div>

        {node && (
          <NodeRemovalBanner nodeId={nodeId} hostname={node.hostname || nodeId} removal={node} onChanged={fetchNodeDetails} />
        )}


        {/* Main Tabs - each with its icon (as on the page's sub-pages and the dashboard) */}
        <Tabs value={activeTab} onValueChange={setActiveTab}
          className="space-y-4 [&_[data-slot=card]:not([class*='border-'])]:rounded-none [&_[data-slot=card]:not([class*='border-'])]:border-x-0 [&_[data-slot=card]:not([class*='border-'])]:border-b-0 [&_[data-slot=card]:not([class*='border-'])]:border-t [&_[data-slot=card]:not([class*='border-'])]:border-foreground/25 [&_[data-slot=card]:not([class*='border-'])]:bg-transparent [&_[data-slot=card]:not([class*='border-'])]:shadow-none [&_[data-slot=card]:not([class*='border-'])]:pt-6 [&_[data-slot=card]:not([class*='border-'])]:pb-0 [&_[data-slot=card]:not([class*='border-'])]:gap-3 [&_[data-slot=card]:not([class*='border-'])_[data-slot=card-header]]:px-0 [&_[data-slot=card]:not([class*='border-'])_[data-slot=card-content]]:px-0 [&_[data-slot=card]:not([class*='border-'])_[data-slot=card-footer]]:px-0 [&_[data-slot=card-title]]:text-base [&_[data-slot=card][class*='border-']]:gap-3 [&_[data-slot=card][class*='border-']]:py-4 [&_[data-slot=card][class*='border-']_[data-slot=card-header]]:px-4 [&_[data-slot=card][class*='border-']_[data-slot=card-content]]:px-4">
          {/* Inside the tabs, the remaining cards are drawn like Overview's sections: no frame, the stronger
              line above the title, space before it; cards with a coloured frame (warnings, critical findings)
              keep it */}
          {/* One row: the machine, then software and risk (Hardware and Network are sections of
              Overview). No box - the line variant underlines the open tab; the list grows if it wraps on
              narrow screens (not the fixed h-9), tabs keep their width (no flex-1). */}
          <TabsList variant="line" className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
            <TabsTrigger value="overview"><LayoutDashboard aria-hidden="true" />{t("nodeDetail.tabs.overview")}</TabsTrigger>
            <TabsTrigger value="performance"><Activity aria-hidden="true" />{t("nodeDetail.tabs.performance")}</TabsTrigger>
            <TabsTrigger value="services"><Cog aria-hidden="true" />{t("nodeServices.tab")}</TabsTrigger>
            {/* the Windows event log: Linux nodes have none (unless entries came in) */}
            {(!isLinuxNode || events.length > 0) && (
              <TabsTrigger value="events"><ScrollText aria-hidden="true" />{t("nodes.events")}</TabsTrigger>
            )}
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
            <TabsTrigger value="vulnerabilities"
              className={worstVulnerability === "CRITICAL"
                ? "text-red-500 data-[state=active]:text-red-500 dark:text-red-500 dark:data-[state=active]:text-red-500"
                : worstVulnerability === "HIGH"
                  ? "text-amber-500 data-[state=active]:text-amber-500 dark:text-amber-500 dark:data-[state=active]:text-amber-500"
                  : undefined}><Bug aria-hidden="true" />{vulnerabilityTabLabel}</TabsTrigger>
            <TabsTrigger value="security"><Shield aria-hidden="true" />{t("nodes.security")}</TabsTrigger>
            <TabsTrigger value="sensors"><HeartPulse aria-hidden="true" />{t("nodeDetail.tabs.sensors")}</TabsTrigger>
          </TabsList>

          {/* Overview Tab */}
          <TabsContent value="overview" className="space-y-14">
            <Section title={t("nodeDetail.systemInfo")}>
              <FactGroups>
                <FactGroup title={t("nodeDetail.groups.os")} items={[
                  [t("nodes.os"), [sysData.osName || node?.os_name, sysData.osVersion || node?.os_version].filter(Boolean).join(" ") || null],
                  [t("nodeDetail.version"), (sysData.osBuild || node?.os_build)
                    ? (/windows/i.test(sysData.osName || node?.os_name || "")
                      ? t("nodes.osBuild", { build: sysData.osBuild || node?.os_build || "" })
                      : t("nodes.kernel", { kernel: sysData.osBuild || node?.os_build || "" }))
                    : null],
                  // counted from the boot time; the agent's text of its last inventory when that is unknown
                  [t("nodes.uptime"), bootAt !== null
                    ? <NodeUptime boot={bootAt} lastSeen={lastSeen ?? node?.last_seen} t={t} />
                    : sysData.uptimeFormatted || null],
                  // Linux agents report the boot time in UTC, Windows agents the node's local time (both without offset)
                  [t("nodeDetail.lastBoot"), sysData.lastBootTime
                    ? formatDateTime(isLinuxNode && !/(Z|[+-]\d\d:?\d\d)$/i.test(sysData.lastBootTime) ? `${sysData.lastBootTime}Z` : sysData.lastBootTime)
                    : null],
                ]} />
                <FactGroup title={t("nodeDetail.groups.firmware")} items={[
                  [t("nodeDetail.mainboard"), hwData.mainboard?.product ? `${hwData.mainboard.manufacturer} ${hwData.mainboard.product}` : null],
                  // Windows reports the BIOS version as smbiosVersion (WMI SMBIOSBIOSVersion); older Linux agents put the SMBIOS spec version there, the BIOS version is in version
                  [t("nodeDetail.biosVersion"), (linuxData ? hwData.bios?.version : hwData.bios?.smbiosVersion) || hwData.bios?.name || null],
                  [t("nodeDetail.biosDate"), hwData.bios?.releaseDate || null],
                  [t("nodeDetail.bootMode"), hwData.bios?.isUefi === undefined ? null : hwData.bios.isUefi ? "UEFI" : "Legacy BIOS"], // i18n-ignore
                  ["Secure Boot", hwData.bios?.secureBootState || null], // i18n-ignore
                  ["System UUID", hwData.bios?.uuid ? <span className="font-mono text-xs">{hwData.bios.uuid}</span> : null], // i18n-ignore
                ]} />
              </FactGroups>
            </Section>

            {/* Hardware (was a tab with cards), grouped: processor, memory, graphics, disks, volumes, disk health */}
            <Section id="hardware" title={t("nodes.hardware")} icon={Cpu}>
              <FactGroups>
                <FactGroup title={t("nodeDetail.processor")} items={[
                  [t("common.name"), hwData.cpu?.name || node?.cpuName || null],
                  // several sockets (the server joins them): cores, threads and caches are the machine's totals
                  [t("nodeDetail.sockets"), hwNumber(hwData.cpu?.sockets, 1) ? String(hwData.cpu.sockets) : null],
                  [t("nodeDetail.cores"), hwData.cpu?.cores?.toString() || null],
                  [t("nodeDetail.threads"), hwData.cpu?.logicalProcessors?.toString() || null],
                  [t("nodeDetail.maxClock"), hwData.cpu?.maxClockSpeedMHz ? `${hwData.cpu.maxClockSpeedMHz} MHz` : null],
                  ["L2 Cache", hwData.cpu?.l2CacheKB ? `${(hwData.cpu.l2CacheKB / 1024).toFixed(0)} MB` : null], // i18n-ignore
                  ["L3 Cache", hwData.cpu?.l3CacheKB ? `${(hwData.cpu.l3CacheKB / 1024).toFixed(0)} MB` : null], // i18n-ignore
                  [t("nodeDetail.architecture"), hwData.cpu?.architecture || null],
                  ["Socket", hwText(hwData.cpu?.socketDesignation) || null], // i18n-ignore
                ]} />
                <div className="space-y-4">
                  <div data-testid="node-memory">
                    <FactGroup title={t("nodes.memory")} items={[
                      [t("nodeDetail.total"), (ramData.totalGB || node?.totalMemoryGb) ? `${(ramData.totalGB || node?.totalMemoryGb || 0).toFixed(1)} GB` : null],
                      [t("nodeDetail.groups.source"), hwData.virtualization?.isVirtual
                        ? t("nodeDetail.memoryAssigned", { hypervisor: hwData.virtualization.hypervisor || t("nodeDetail.virtualMachine") })
                        : (hwNumber(ramData.usableGB) && hwNumber(ramData.usableGB) !== ramData.totalGB
                          ? t("nodeDetail.memoryUsable", { value: (hwNumber(ramData.usableGB) as number).toFixed(1) }) : null)],
                      // a virtual machine's "modules" are how the hypervisor presents its memory: no slots, type or speed
                      // short, distinct slot names (dmidecode's "Not Specified" is none), the full locator on hover
                      ...(hwData.virtualization?.isVirtual ? [] : memoryModules.map((mod: any, i: number): [string, React.ReactNode, string?] => [
                        `${t("nodeDetail.slot")} ${memorySlots[i].name ?? ""}`.trim(),
                        [`${mod.capacityGB} GB`, hwText(mod.memoryType), hwNumber(mod.speedMHz) ? `${mod.speedMHz} MHz` : null].filter(Boolean).join(" · "), // i18n-ignore
                        memorySlots[i].full ?? undefined,
                      ])),
                    ]} />
                  </div>
                  {gpuList.map((gpu: any, i: number) => (
                    <FactGroup key={i} title={gpuList.length > 1 ? `${t("nodeDetail.gpu")} ${i + 1}` : t("nodeDetail.gpu")} items={[
                      [t("common.name"), gpu.name || null],
                      ["VRAM", gpu.videoMemoryGB ? `${gpu.videoMemoryGB} GB` : null], // i18n-ignore
                      [t("nodeDetail.driver"), [gpu.driverName, gpu.driverVersion].filter(Boolean).join(" ") || null],
                      [t("nodeDetail.resolution"), gpu.currentResolution
                        ? `${gpu.currentResolution}${hwNumber(gpu.refreshRate, 1) ? ` @ ${gpu.refreshRate} Hz` : ""}` : null], // i18n-ignore
                    ]} />
                  ))}
                </div>
                <FactGroup title={t("nodeDetail.disks")} items={(hwData.disks?.physical ?? []).map((disk: any, i: number): [string, React.ReactNode] => [
                  // as Windows numbers them (Disk 0, as in Disk Management and the partition notes); Linux: the device name
                  /PHYSICALDRIVE(\d+)$/i.exec(disk.deviceId ?? "")?.[1] != null
                    ? `${t("nodeDetail.disk")} ${/PHYSICALDRIVE(\d+)$/i.exec(disk.deviceId)![1]}`
                    : disk.deviceId ? String(disk.deviceId).replace(/^\/dev\//, "") : `${t("nodeDetail.disk")} ${i + 1}`,
                  [disk.model, disk.sizeGB ? `${disk.sizeGB.toFixed(0)} GB` : null, disk.interfaceType].filter(Boolean).join(" · "),
                ]).concat(poolDiskRows(hwData.poolDisks, t))} />
                {/* volumes (usage bar, free of total), then Windows' EFI, MSR, System Reserved and recovery
                    partitions (no drive letter, in MB) and where WinRE is */}
                <FactGroup title={t("nodeDetail.volumes")} items={[
                  ...volumes.map((vol): [string, React.ReactNode] => {
                    const extra = [vol.detail, vol.alsoMounted.length ? t("nodeDetail.volumeAlso", { paths: vol.alsoMounted.join(", ") }) : null].filter(Boolean).join(" · ");
                    return [vol.label, <>
                      <span className="inline-flex items-center gap-2">
                        <UsageBar percent={vol.usedPercent} />
                        <span className="text-muted-foreground">{t("nodeDetail.volumeFree", { free: vol.freeGB?.toFixed(0) ?? "-", total: vol.sizeGB?.toFixed(0) ?? "-" })}</span>
                      </span>
                      {extra && <span className="block whitespace-normal break-all text-xs text-muted-foreground">{extra}</span>}
                    </>];
                  }),
                  ...systemPartitions.map((part): [string, React.ReactNode, string?] => [
                    t(part.role === "msr" ? "nodeDetail.partition.msrShort" : `nodeDetail.partition.${part.role}`),
                    <>
                      {/* a partition without a file system (the MSR) has no free space: only its size */}
                      {part.freeMB != null ? (
                        <span className="inline-flex items-center gap-2">
                          <UsageBar percent={part.usedPercent} />
                          <span className={part.warning ? "text-amber-500" : undefined}>{`${part.freeMB.toFixed(0)} MB`}</span>
                          <span className="text-muted-foreground">{t("nodeDetail.partitionFreeOf", { total: part.sizeMB.toFixed(0) })}</span>
                        </span>
                      ) : (
                        <span>{t("nodeDetail.partitionSize", { total: part.sizeMB.toFixed(0) })}</span>
                      )}
                      <span className="block text-xs text-muted-foreground">
                        {[part.fileSystem ?? (part.freeMB == null ? t("nodeDetail.partitionNoFileSystem") : null), part.holdsWinre ? "WinRE" : null].filter(Boolean).join(" · ")}{/* i18n-ignore */}
                      </span>
                      {part.warning && (
                        <span className="block whitespace-normal text-xs text-amber-500">
                          {t(partitionWarningKey(part.warning) ?? "", { min: RECOVERY_MIN_FREE_MB, disk: part.diskNumber ?? 0 })}
                        </span>
                      )}
                    </>,
                    part.role === "msr" ? t("nodeDetail.partition.msr") : undefined,
                  ]),
                  [t("nodeDetail.winre.title"), !winre ? null : winre.enabled === false
                    ? <StateText tone="warn">{t("nodeDetail.winre.disabled")}</StateText>
                    : winre.enabled === true
                      ? `${t("nodeDetail.winre.enabled")}${winre.location ? ` ${t(`nodeDetail.winre.on.${winre.location}`)}` : ""}`
                      : t("nodeDetail.winre.unknown")],
                ]} />
                {/* Linux: SMART per disk, or why there is none (virtual disk, no smartctl, not reported) */}
                {isLinuxNode && (
                  <FactGroup title={t("nodeDetail.diskHealth")} items={linuxData?.diskHealth?.smartctlAvailable && (linuxData.diskHealth.disks?.length || 0) > 0
                    ? (linuxData.diskHealth.disks ?? []).map((disk): [string, React.ReactNode] => [
                        disk.device,
                        <span className={disk.healthStatus === "PASSED" ? undefined : "text-red-500"}>
                          {[disk.model, disk.healthStatus, disk.temperature != null ? `${disk.temperature} °C` : null, // i18n-ignore
                            disk.powerOnHours != null ? `${formatNumber(disk.powerOnHours)} h` : null].filter(Boolean).join(" · ")}
                        </span>,
                      ])
                    : [[t("common.status"), hwData.virtualization?.isVirtual
                        ? t("nodeDetail.smart.virtual")
                        : !linuxData?.diskHealth
                          ? t("nodeDetail.smart.notReported")
                          : !linuxData.diskHealth.smartctlAvailable
                            ? t("nodeDetail.smart.noSmartctl")
                            : t("nodeDetail.smart.noDisks")]]} />
                )}
              </FactGroups>
              {systemPartitionNotes(hwData.disks, hwData.bios).map((note) => (
                <p key={`${note.kind}${note.diskNumber ?? ""}`} className="mt-3 text-sm text-amber-500">
                  {t(`nodeDetail.partition.${note.kind}`, { disk: note.diskNumber ?? 0 })}
                </p>
              ))}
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
            </Section>

            <Section title={t("nodeDetail.virtualizationDomain")}>
              <FactGroups>
                <FactGroup title={t("nodeDetail.groups.virtualization")} items={[
                  [t("nodeDetail.type"), hwData.virtualization
                    ? hwData.virtualization.hypervisor || (hwData.virtualization.isVirtual ? t("nodeDetail.virtual") : t("nodeDetail.physical"))
                    : null],
                  [t("nodeDetail.manufacturer"), hwData.virtualization?.manufacturer || null],
                ]} />
                <FactGroup title={t("nodeDetail.domain")} items={[
                  [t("nodeDetail.computerName"), sysData.computerName || node?.hostname || null],
                  [t("nodeDetail.domain"), sysData.domain || null],
                  [t("nodeDetail.workgroup"), sysData.workgroup || null],
                  [t("nodeDetail.domainRole"), sysData.domainRole || null],
                ]} />
              </FactGroups>
            </Section>

            {/* Network (was a tab with cards): one group per adapter, read top to bottom */}
            <Section id="network" title={t("nodes.network")} icon={Network}>
              <FactGroups>
                {nicRows.map((nic, i) => (
                  <FactGroup key={i} title={nic.name || `${t("nodeDetail.networkAdapters")} ${i + 1}`} items={[
                    [t("common.status"), nic.status ? <StateText tone={nic.connected ? "good" : undefined}>{nic.status}</StateText> : null],
                    [t("nodeDetail.speed"), formatLinkSpeed(nic.speedMbps)],
                    ["MTU", nic.mtu != null ? String(nic.mtu) : null], // i18n-ignore
                    ["IPv4", nic.ips.filter((ip) => !ip.includes(":")).join(", ") || null], // i18n-ignore
                    ["IPv6", nic.ips.filter((ip) => ip.includes(":")).join(", ") || null], // i18n-ignore
                    ["MAC", nic.mac ? <span className="font-mono text-xs">{nic.mac}</span> : null], // i18n-ignore
                    [t("nodeDetail.gateway"), nic.gateways.join(", ") || null],
                    ["DNS", nic.dns.join(", ") || null], // i18n-ignore
                    ["DHCP", nic.dhcp == null ? null : nic.dhcp ? t("common.yes") : t("common.no")], // i18n-ignore
                  ]} />
                ))}
              </FactGroups>
              {nicRows.length === 0 && <p className="py-1.5 text-sm text-muted-foreground">{t("nodeDetail.noData")}</p>}
            </Section>

            {/* Active connections: a long list, collapsed until opened */}
            {(netData.connections?.length ?? 0) > 0 && (
              <details className="group">
                <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold [&::-webkit-details-marker]:hidden">
                  <ChevronRight className="h-4 w-4 text-muted-foreground transition-transform group-open:rotate-90" aria-hidden="true" />
                  {t("nodeDetail.activeConnections", { count: netData.connections?.length ?? 0 })}
                </summary>
                <div className="mt-2 max-h-[480px] overflow-auto border-t">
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
                      {netData.connections?.slice(0, 500).map((conn: any, i: number) => (
                        <TableRow key={i}>
                          <TableCell className="font-mono text-xs">{conn.localAddress}:{conn.localPort}</TableCell>
                          <TableCell className="font-mono text-xs">{conn.remoteAddress}:{conn.remotePort}</TableCell>
                          <TableCell className="text-xs">{conn.state}</TableCell>
                          <TableCell className="text-xs">{conn.processName || conn.owningProcess}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </details>
            )}


            {node && (
              <Section title={t("nodeDetail.timestamps")} icon={CalendarClock}>
                <FactGroups>
                  <FactGroup title={t("nodeDetail.groups.identification")} items={[
                    [t("nodeDetail.nodeId"), <span className="inline-flex items-center gap-1">{node.node_id}<CopyButton text={node.node_id} /></span>],
                    [t("nodeDetail.agentVersion"), node.agent_version || null],
                    // how the Windows agent was installed and what deploys it (MSI or install script; Group Policy, Intune)
                    [t("nodeDetail.installedBy"), sysData.agentInstallation ? (
                      <span data-testid="agent-installed-by" title={(sysData.agentInstallation.evidence ?? []).join("\n")}>
                        {installMethodText(t, sysData.agentInstallation)}
                        {sysData.agentInstallation.deployedBy.length > 0 && (
                          <span className="text-muted-foreground"> - {t("agentInstallation.deployedBy", { list: sysData.agentInstallation.deployedBy.map((d) => deploymentText(t, d)).join("; ") })}</span>
                        )}
                      </span>
                    ) : null],
                    // MSI installs update themselves from this server's MSI unless a deployment owns the version
                    [t("agentInstallation.selfUpdate.label"), sysData.agentInstallation?.selfUpdate ? (() => {
                      const su = sysData.agentInstallation.selfUpdate;
                      return (
                        <span data-testid="agent-self-update">
                          {t(`agentInstallation.selfUpdate.mode.${su.mode}`)}
                          {su.mode === "off" && (() => {
                            // the deployments that install new versions, in the page's language (the agent's reason as a tooltip)
                            const owners = sysData.agentInstallation.deployedBy.filter((d) => d.comesBack !== false);
                            return owners.length > 0 ? (
                              <span className="text-muted-foreground" title={su.offReason ?? undefined}>
                                {" - "}{t("agentInstallation.selfUpdate.offBy", { list: owners.map((d) => deploymentText(t, d)).join("; ") })}
                              </span>
                            ) : su.offReason ? <span className="text-muted-foreground"> - {su.offReason}</span> : null;
                          })()}
                          {su.version && su.result && (
                            <span className={su.result === "failed" ? "text-destructive" : "text-muted-foreground"}
                            title={su.message ?? undefined /* the fact column clips long text: the full reason on hover */}>
                              {" · "}{t(`agentInstallation.selfUpdate.result.${su.result}`, { version: su.version, date: su.at ? formatDateTime(su.at) : "-" })}
                              {su.result === "failed" && su.message ? `: ${su.message}` : ""}
                            </span>
                          )}
                        </span>
                      );
                    })() : null],
                  ]} />
                  <FactGroup title={t("nodeDetail.groups.activity")} items={[
                    [t("nodeDetail.firstSeen"), formatDateTime(node.first_seen)],
                    [t("nodeDetail.lastSeen"), formatDateTime(lastSeen ?? node.last_seen)],
                    [t("nodeDetail.changesRecorded"), String(history.length)],
                    [t("nodeDetail.links.jobs"), <Link href={`/jobs?node=${nodeId}&range=all`} className="text-primary hover:underline">{jobsTotal ?? "…"}</Link>],
                  ]} />
                </FactGroups>
              </Section>
            )}
          </TabsContent>

          {/* Performance Tab */}
          <TabsContent value="performance" className="space-y-14">
            {/* Linux agent: values from the last inventory (load, swap, logical CPUs, memory) - under the
                Overview sub-tab only, not under Logs, Processes, Network and Agent */}
            {node && <PerformanceTab nodeId={node.node_id} highlight={searchParams.get("highlight")} eventLog={!isLinuxNode} overviewExtra={
              isLinuxNode ? (<div className="space-y-4">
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
              </div>) : undefined} />}
          </TabsContent>

          {/* Software Tab */}
          <TabsContent value="software" className="space-y-14">
            <Card>
              <CardHeader>
                <CardTitle>{t("nodeDetail.installedSoftware", { count: software.length })}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <SearchInput value={softwareQuery} onChange={setSoftwareQuery} label={t("nodeDetail.softwareSearch")} testId="software-search" />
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
                    {shownSoftware.slice(0, 500).map((sw: any, i: number) => (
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
                {shownSoftware.length > 500 && (
                  <p className="text-sm text-muted-foreground mt-2">{t("nodeDetail.showingFirst", { count: shownSoftware.length })}</p>
                )}
                {softwareQuery && shownSoftware.length === 0 && (
                  <p className="text-sm text-muted-foreground">{t("nodeDetail.softwareNoMatch")}</p>
                )}
              </CardContent>
            </Card>
          </TabsContent>

          {/* Services Tab - Windows (system inventory) and Linux (systemd units) */}
          <TabsContent value="services" className="space-y-14">
            <NodeServices windows={(system as { services?: unknown } | null)?.services} linux={linuxData?.services} node={node?.hostname || nodeId} />
          </TabsContent>

          {/* Updates Tab */}
          <TabsContent value="updates">
            {/* Windows: four views - the updates, the Windows Update history (hundreds of entries,
                searchable), how the Windows Update client is configured and the device notifications; Linux:
                the updates and the device notifications (the restart notice); in the URL as ?updates=… */}
            {!linuxUpdates && !isLinuxNode && <NodeAuOptions nodeId={nodeId} canEdit={hasPermission("packages:write")} />}
            <Tabs value={!linuxUpdates && !isLinuxNode ? updatesView : updatesView === "notifications" ? "notifications" : "updates"}
              onValueChange={setUpdatesView}>
              <TabsList variant="line" aria-label={t("nodeDetail.updatesViews.label")}
                className="mb-8 flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
                <TabsTrigger value="updates">{t("nodeDetail.updatesViews.updates")}</TabsTrigger>
                {!linuxUpdates && !isLinuxNode && (
                  <>
                    <TabsTrigger value="history">
                      {t("nodeDetail.updatesViews.history")} <span className="text-muted-foreground">{hotfixes.updateHistory.length}</span>
                    </TabsTrigger>
                    <TabsTrigger value="client">{t("nodeDetail.updatesViews.client")}</TabsTrigger>
                  </>
                )}
                <TabsTrigger value="notifications">{t("nodeDetail.updatesViews.notifications")}</TabsTrigger>
              </TabsList>
            <TabsContent value="updates" className="space-y-14">
            {/* The agent's last update search: WSUS / Windows Update, or the package lists on Linux */}
            <PatchScanStatus scan={patchScan} pending={pendingUpdates} muOffers={pickableComparison(availableUpdates?.comparison).length}
              definitions={linuxUpdates ? 0 : (availableUpdates ?? []).filter((u) => u.definition).length} />
            {/* Windows: the pending updates of the last search */}
            {!linuxUpdates && !isLinuxNode && (
              <AvailableUpdates updates={availableUpdates} nodeUuid={node ? String(node.id) : undefined}
                canEditSetting={hasPermission("packages:write")} canClearDrivers={hasPermission("packages:deploy")}
                onDriversChanged={() => { setSelectedKbs([]); setSelectedMu([]); setUpdateSearchKey((k) => k + 1); }}
                selected={selectedKbs} onSelectedChange={hasPermission("jobs:create") ? setSelectedKbs : undefined}
                comparisonPicking={hasPermission("jobs:create") ? { selected: selectedMu, onSelectedChange: setSelectedMu } : undefined}
                actions={hasPermission("jobs:create") ? (
                  <UpdateActions os="windows" nodeUuid={node ? String(node.id) : undefined} nodeName={node?.hostname || undefined}
                    updateCount={installableAll(availableUpdates).length}
                    allIds={installableAll(availableUpdates).map((u) => u.kb_id as string)}
                    driverIds={(availableUpdates ?? []).filter((u) => u.kb_id && u.category === "driver").map((u) => u.kb_id as string)}
                    driversExcluded={availableUpdates?.drivers?.excluded === true}
                    searchBlocked={availableUpdates?.drivers?.blocked === true}
                    accessPolicy={availableUpdates?.drivers?.access_policy === true}
                    wsusSource={patchScan?.source === "wsus"}
                    muSearchSupported={availableUpdates?.agent?.mu_search === true}
                    installIgnoreSupported={availableUpdates?.agent?.install_ignore_policy === true}
                    definitionCount={(availableUpdates ?? []).filter((u) => u.kb_id && u.definition).length}
                    updateIds={Object.fromEntries((availableUpdates ?? []).filter((u) => u.kb_id && u.update_id)
                      .map((u) => [u.kb_id as string, u.update_id as string]))}
                    titles={Object.fromEntries((availableUpdates ?? []).filter((u) => u.kb_id).map((u) => [u.kb_id as string, u.title]))}
                    staleSearch={isSearchStale(patchScan)}
                    rebootBehavior={Object.fromEntries((availableUpdates ?? []).filter((u) => u.kb_id)
                      .map((u) => [u.kb_id as string, (u.reboot_behavior ?? "unknown") as RebootBehavior]))}
                    rebootPending={patchScan?.reboot_pending === true}
                    approvedIds={availableUpdates ? availableUpdates.filter((u) => u.kb_id && u.approved).map((u) => u.kb_id as string) : undefined}
                    canApprove={hasPermission("packages:write")}
                    selected={selectedKbs}
                    microsoftUpdate={{
                      // only what can still be picked (a newer search may have dropped a ticked one)
                      selected: selectedMu.filter((kb) => pickableComparison(availableUpdates?.comparison).some((u) => u.kb_id === kb)),
                      supported: availableUpdates?.comparison?.install?.supported === true,
                      combined: availableUpdates?.comparison?.install?.combined === true,
                      updateIds: Object.fromEntries(pickableComparison(availableUpdates?.comparison).map((u) => [u.kb_id, u.update_id as string])),
                      titles: Object.fromEntries((availableUpdates?.comparison?.updates ?? []).map((u) => [u.kb_id, u.title])),
                      rebootBehavior: Object.fromEntries((availableUpdates?.comparison?.updates ?? [])
                        .map((u) => [u.kb_id, (u.reboot_behavior ?? "unknown") as RebootBehavior])),
                      approvedIds: (availableUpdates?.comparison?.updates ?? []).filter((u) => u.approved).map((u) => u.kb_id),
                      policyOverridden: availableUpdates?.comparison?.policy_overridden === true,
                    }}
                    openJobs={openUpdateJobs} onJobCreated={() => setOpenJobsKey((k) => k + 1)}
                    onChanged={async () => { await refreshInventory(); setSelectedKbs([]); setSelectedMu([]); setUpdateSearchKey((k) => k + 1); }} />
                ) : undefined} installing={installing} />
            )}
            {linuxUpdates ? (
            <Section title={t("nodes.updates.packageUpdates", { count: totalUpdatesCount })} icon={Download}
              action={hasPermission("jobs:create") ? (
                  <UpdateActions os="linux" nodeUuid={node ? String(node.id) : undefined} nodeName={node?.hostname || undefined}
                    updateCount={Math.max(0, totalUpdatesCount - phasedPackages.length)}
                    packageManager={linuxUpdates.packageManager} selected={selectedPackages}
                    allIds={installablePackages}
                    rebootBehavior={Object.fromEntries((linuxUpdates.updates ?? []).map((p) => [p.name, p.reboot_behavior ?? "unknown"]))}
                    rebootPending={linuxUpdates.rebootRequired === true}
                    approvedIds={linuxApproved} canApprove={hasPermission("packages:write")}
                    openJobs={openUpdateJobs} onJobCreated={() => setOpenJobsKey((k) => k + 1)}
                    onChanged={async () => { await refreshInventory(); setSelectedPackages([]); setUpdateSearchKey((k) => k + 1); }} />
                ) : undefined}>
              {/* one line of facts: package manager and security updates, a reboot the node waits for */}
              <div className="mb-4 space-y-1 text-sm text-muted-foreground">
                <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  {t("nodes.updates.summary", { manager: linuxUpdates.packageManager ?? "", security: linuxUpdates.securityUpdates || 0 })}
                </p>
                {phasedPackages.length > 0 && <p>{t(phasedPackages.length === 1 ? "nodes.updates.phasedNoteOne" : "nodes.updates.phasedNote", { count: phasedPackages.length })}</p>}
                {linuxUpdates.packageManager === "pacman" && (
                  <p>
                    {t("nodes.updates.pacmanAllAtOnce")}{" "}
                    {t(linuxUpdates.securitySource === "arch-audit" ? "nodes.updates.pacmanSecurityArchAudit" : "nodes.updates.pacmanNoSecurity")}
                  </p>
                )}
              </div>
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
                        <TableHead className={UPDATE_COLS.date}>{t("nodeDetail.availableUpdateFound")}</TableHead>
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
                              {pkg.security && <span className="font-sans text-xs"><StateText tone="bad">{t("nodes.updates.securityBadge")}</StateText></span>}
                              {pkg.phased && (
                                <span className="font-sans text-xs text-muted-foreground" title={t("nodes.updates.phasedHint")}>
                                  {pkg.phasedPercent != null
                                    ? t("nodes.updates.phasedBadgePercent", { percent: pkg.phasedPercent })
                                    : t("nodes.updates.phasedBadge")}
                                </span>
                              )}
                              <UpdateRebootBadge behavior={pkg.reboot_behavior} />
                              {/* an open installation includes it (all updates: those apt does not hold back) */}
                              {(installing.items.has(pkg.name) || (installing.all && !pkg.phased)) && (
                                <span className="font-sans text-xs text-muted-foreground" data-testid="update-installing">{t("nodes.updates.rowInstalling")}</span>
                              )}
                            </span>
                          </TableCell>
                          <TableCell className="font-mono">{pkg.newVersion}</TableCell>
                          {/* several archives ("resolute-updates,resolute-security"): one per line inside the column, not over the next one */}
                          <TableCell className="whitespace-normal break-words text-muted-foreground">{pkg.repository ? pkg.repository.split(",").join(", ") : '-'}</TableCell>
                          {/* when the node first reported this version (as the Windows list's "Found on"); "-" when unknown */}
                          <TableCell>{formatDate(pkg.first_seen_at)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                ) : (
                  <p className="text-sm text-muted-foreground">{t("nodes.updates.none")}</p>
                )}
            </Section>
            ) : (
            <Section title={t("nodeDetail.windowsUpdateHistory")} icon={History}>
                {hotfixes.hotfixes.length === 0 && (
                  <p className="text-sm text-muted-foreground">{t("nodeDetail.noUpdateHistory")}</p>
                )}
                {hotfixes.hotfixes.length > 0 && (
                  <>
                    <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("nodeDetail.hotfixes", { count: hotfixes.hotfixes.length })}</h3>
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
                              <TableCell className="font-mono">{hf.hotfixId}</TableCell>
                              {/* The title from the update history (server: same KB); Windows reports only
                                  "Update" / "Security Update" for a hotfix without a history entry */}
                              {hf.titleSource && !entry?.title
                                // no source on a device names it: the name the server looked up at Microsoft (the Update
                                // Catalog's row for this node's build, or the support article), muted, with where it is
                                // from; the catalog link stays
                                ? <TableCell className="truncate text-muted-foreground" data-testid="hotfix-looked-up"
                                    title={`${hf.title}\n${t(`nodeDetail.kbLookedUp.${hf.titleSource}`)}`}>
                                    {/* the name is cut, the catalog link stays visible */}
                                    <span className="flex min-w-0 items-center">
                                      <span className="truncate">{hf.title}</span>
                                      {kbCatalogUrl(hf.hotfixId) && (
                                        <a href={kbCatalogUrl(hf.hotfixId)!} target="_blank" rel="noopener noreferrer"
                                          className="ml-2 inline-flex shrink-0 items-center gap-1 text-primary hover:underline">
                                          {t("nodeDetail.kbCatalog")}<ExternalLink className="h-3 w-3" aria-hidden="true" />
                                        </a>
                                      )}
                                    </span>
                                  </TableCell>
                                : hf.title || entry?.title
                                ? <TableCell className="truncate" title={hf.title || entry?.title}>{hf.title || entry?.title}</TableCell>
                                // no source names it, but Microsoft's Security Update Guide knows the KB: its month,
                                // release and the CVEs it fixes for the node's release
                                : hf.msrc ? <TableCell className="truncate" data-testid="hotfix-msrc"
                                    title={t("nodeDetail.msrcHotfix.hint", { date: formatDate(hf.msrc.released), count: hf.msrc.cves })}>
                                    {t("nodeDetail.msrcHotfix.title", { month: formatMonth(hf.msrc.month), product: hf.msrc.product })}
                                    <span className="text-muted-foreground"> · {t("nodeDetail.msrcHotfix.cves", { count: hf.msrc.cves })}</span>
                                  </TableCell>
                                : <TableCell className="truncate text-muted-foreground" title={t("nodeDetail.hotfixNoTitle")}>
                                    {hf.description || '-'}
                                    {kbCatalogUrl(hf.hotfixId) && (
                                      <a href={kbCatalogUrl(hf.hotfixId)!} target="_blank" rel="noopener noreferrer"
                                        className="ml-2 inline-flex items-center gap-1 text-primary hover:underline">
                                        {t("nodeDetail.kbCatalog")}<ExternalLink className="h-3 w-3" aria-hidden="true" />
                                      </a>
                                    )}
                                  </TableCell>}
                              <TableCell>{t(`nodeDetail.installedUpdateType.${hotfixUpdateType(hf.kind ?? (hf.msrc && !(hf.title || entry?.title) ? "cumulative" : null), hf.title || entry?.title, hf.description)}`)}</TableCell>
                              <TableCell>{formatLocalDate(hf.installedOn)}</TableCell>
                              <TableCell>
                                {/* The KB's servicing package says what it is (as DISM shows it): installed, or waiting for
                                    the restart. Windows lists the KB as installed: a failed attempt in the history (Windows'
                                    own client, a cancelled download) does not make it "Failed" - shown as a note */}
                                {hf.state === "installPending" || hf.state === "uninstallPending" || hf.state === "partiallyInstalled" ? (
                                  <span data-testid="hotfix-package-state"><StateText>{t(`nodeDetail.packageState.${hf.state}`)}</StateText></span>
                                ) : result && !result.ok && result.key !== "inProgress" ? (
                                  <span data-testid="hotfix-later-failed">
                                    <StateText>{t("nodeDetail.installedUpdateInstalled")}</StateText>
                                    <span className="ml-2 text-xs text-muted-foreground" title={t("nodeDetail.packageState.laterFailedHint")}>
                                      {t("nodeDetail.packageState.laterFailed", { result: t(`nodeDetail.updateResult.${result.key}`) })}
                                    </span>
                                  </span>
                                ) : (
                                  <StateText>
                                    {result && !(hf.state && result.key === "inProgress")
                                      ? t(`nodeDetail.updateResult.${result.key === "inProgress" && rebootRequired ? "waitingRestart" : result.key}`)
                                      : t("nodeDetail.installedUpdateInstalled")}
                                  </StateText>
                                )}
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </>
                )}
                
                {/* Updates of products with their own setup (SQL Server, Exchange): Windows and DISM do not list them,
                    their installed program does - installed while it is there */}
                {(hotfixes.productUpdates?.length ?? 0) > 0 && (
                  <div className="mt-6" data-testid="product-updates">
                    <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground" title={t("nodeDetail.productUpdates.hint")}>
                      {t("nodeDetail.productUpdates.title", { count: hotfixes.productUpdates!.length })}
                    </h3>
                    <Table className="table-fixed">
                      <TableHeader>
                        <TableRow>
                          <TableHead className={UPDATE_COLS.select} />
                          <TableHead className={UPDATE_COLS.kb}>KB</TableHead>
                          <TableHead>{t("nodeDetail.title")}</TableHead>
                          <TableHead className={UPDATE_COLS.type}>{t("nodeDetail.productUpdates.version")}</TableHead>
                          <TableHead className={UPDATE_COLS.date}>{t("nodeDetail.installedOn")}</TableHead>
                          <TableHead className={UPDATE_COLS.status}>{t("common.status")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {hotfixes.productUpdates!.slice(0, showAllProductUpdates ? undefined : 10).map((u) => (
                          <TableRow key={u.kbId}>
                            <TableCell />
                            <TableCell className="font-mono">{u.kbId}</TableCell>
                            <TableCell className="truncate" title={u.title}>{u.title}</TableCell>
                            <TableCell className="font-mono text-xs">{u.version || "-"}</TableCell>
                            <TableCell>{u.installedOn ? formatLocalDate(u.installedOn) : "-"}</TableCell>
                            <TableCell><StateText>{t("nodeDetail.installedUpdateInstalled")}</StateText></TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                    {hotfixes.productUpdates!.length > 10 && !showAllProductUpdates && (
                      <Button variant="link" size="sm" className="mt-1 px-0" onClick={() => setShowAllProductUpdates(true)}>
                        {t("nodeDetail.productUpdates.all", { count: hotfixes.productUpdates!.length })}
                      </Button>
                    )}
                  </div>
                )}

                {/* What Octofleet's installations did per KB: also "already installed" / "replaced",
                    which the Windows Update history cannot show */}
                <InstallOutcomes nodeId={nodeId} refreshKey={updateSearchKey} />
            </Section>
            )}
            </TabsContent>
            {/* Windows Update history: every entry the agent sent, searchable */}
            <TabsContent value="history">
              <section aria-label={t("nodeDetail.updatesViews.history")}>
                {hotfixes.updateHistory.length === 0 ? (
                  <p className="text-muted-foreground">{t("nodeDetail.historyNone")}</p>
                ) : (
                  <>
                    <SearchInput value={historyQuery} onChange={(value) => { setHistoryQuery(value); setShowAllHistory(false); }}
                      label={t("nodeDetail.historySearch")} className="mb-4" testId="history-search" />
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
                        {/* Entries without a KB that repeat with the same title, day and result (Store app
                            updates) are one row with a count */}
                        {historyRows.slice(0, showAllHistory ? undefined : HISTORY_ROWS).map(({ entry: upd, count }, i: number) => (
                          <TableRow key={i}>
                            <TableCell />
                            <TableCell className="font-mono">{upd.kbId || upd.kb || '-'}</TableCell>
                            <TableCell className="truncate" title={upd.title}>
                              {upd.title || '-'}
                              {count > 1 && <span className="ml-2 text-muted-foreground" title={t("nodeDetail.historyRepeatedHint")}>{t("nodeDetail.historyRepeated", { count })}</span>}
                            </TableCell>
                            <TableCell>{t(`nodeDetail.installedUpdateType.${historyUpdateType(upd)}`)}</TableCell>
                            <TableCell>{formatDate(upd.installedOn ?? upd.installedDate)}</TableCell>
                            <TableCell>
                              {(() => {
                                const result = UPDATE_RESULTS[String(upd.resultCode ?? "")];
                                // a failed entry's code with what it means (agents that send the code)
                                const code = result?.ok === false ? explainCode(errorCodes, upd.hresult, t, upd.hresultText) : null;
                                return (
                                  <>
                                    <StateText tone={result?.key === "inProgress" ? undefined : result?.ok === false ? "bad" : undefined}>
                                      {result ? t(`nodeDetail.updateResult.${result.key === "inProgress" && rebootRequired ? "waitingRestart" : result.key}`) : (upd.resultCode ?? "-")}
                                    </StateText>
                                    {code && (
                                      <span className="block truncate text-xs text-muted-foreground" data-testid="history-code"
                                        title={[code.symbol, code.text].filter(Boolean).join(": ")}>
                                        <span className="font-mono">{code.code}</span>{code.text && ` ${code.text}`}
                                      </span>
                                    )}
                                  </>
                                );
                              })()}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                    {historyQuery.trim() !== "" && historyRows.length === 0 && (
                      <p className="mt-3 text-muted-foreground">{t("nodeDetail.historyNoMatch")}</p>
                    )}
                    {historyRows.length > HISTORY_ROWS && (
                      <Button variant="ghost" size="sm" className="mt-2" onClick={() => setShowAllHistory((v) => !v)}>
                        {showAllHistory ? t("nodeDetail.historyShowLess")
                          : t("nodeDetail.historyShowAll", { count: historyRows.length })}
                      </Button>
                    )}
                  </>
                )}
              </section>
            </TabsContent>
            {/* Windows: how the Windows Update client is configured (policies with their origin, services, state) */}
            <TabsContent value="client">
              {!linuxUpdates && !isLinuxNode && <NodeUpdateClient nodeId={nodeId} />}
            </TabsContent>
            {/* Windows and Linux: the restart notice and other notices for the signed-on user - the node's own
                values and what is in effect, with where it comes from (fleet default, a group, the node) */}
            <TabsContent value="notifications">
              {node && (
                <Section title={t("nodeDetail.updatesViews.notifications")} icon={BellRing} testId="node-device-notifications">
                  <DeviceNotificationSection scope="node" id={String(node.id)} canEdit={hasPermission("settings:write")} />
                </Section>
              )}
            </TabsContent>
            </Tabs>
          </TabsContent>

          {/* Security Tab */}
          <TabsContent value="security" className="space-y-14">
            {/* Protection, as grouped rows like Overview: Linux - firewall, SSH, mandatory access control,
                administrators; Windows - Defender, firewall, TPM, BitLocker, UAC */}
            <Section title={t("nodeDetail.groups.protection")} icon={Shield}
              action={<Link href={`/security/findings?node=${encodeURIComponent(String(node?.id ?? nodeId))}`} className="text-xs text-primary hover:underline">{t("nodeDetail.showAllFindings")} →</Link>}>
              {secData.linux ? (
                <FactGroups>
                  <FactGroup title={t("nodeDetail.linuxSecurity.firewall")} items={[
                    [t("common.status"), <StateText tone={secData.linux.firewall?.status === "active" ? "good" : secData.linux.firewall?.status === "inactive" ? "bad" : undefined}>
                      {secData.linux.firewall?.status === "active" ? t("common.active") : secData.linux.firewall?.status === "inactive" ? t("common.inactive") : t("nodeDetail.linuxSecurity.unknown")}
                    </StateText>],
                    [t("nodeDetail.linuxSecurity.firewallTool"), secData.linux.firewall?.type && secData.linux.firewall.type !== "none" ? secData.linux.firewall.type : t("common.none")],
                  ]} />
                  <FactGroup title="SSH" items={secData.linux.ssh?.port || secData.linux.ssh?.permitRootLogin || secData.linux.ssh?.passwordAuthentication ? [ // i18n-ignore
                    [t("nodeDetail.linuxSecurity.port"), secData.linux.ssh.port ? String(secData.linux.ssh.port) : null],
                    [t("nodeDetail.linuxSecurity.rootLogin"), secData.linux.ssh.permitRootLogin
                      ? <StateText tone={secData.linux.ssh.permitRootLogin === "yes" ? "bad" : undefined}><span className="font-mono text-xs" title="PermitRootLogin">{secData.linux.ssh.permitRootLogin}</span></StateText> : null], // i18n-ignore
                    [t("nodeDetail.linuxSecurity.passwordLogin"), secData.linux.ssh.passwordAuthentication
                      ? <StateText tone={secData.linux.ssh.passwordAuthentication === "yes" ? "warn" : undefined}><span className="font-mono text-xs" title="PasswordAuthentication">{secData.linux.ssh.passwordAuthentication}</span></StateText> : null], // i18n-ignore
                  ] : [[t("common.status"), t("nodeDetail.linuxSecurity.notReported")]]} />
                  <FactGroup title="SELinux / AppArmor" items={(() => { // i18n-ignore
                    const [module, mode] = String(secData.linux.mandatoryAccessControl || "none").split(":");
                    if (module === "none") return [[t("common.status"), t("nodeDetail.linuxSecurity.noMac")]] as [string, React.ReactNode][];
                    const enforcing = ["enabled", "enforcing"].includes((mode || "").toLowerCase());
                    return [[module === "selinux" ? "SELinux" : module === "apparmor" ? "AppArmor" : module, // i18n-ignore
                      <StateText tone={enforcing ? "good" : "warn"}>{mode || "-"}</StateText>]] as [string, React.ReactNode][];
                  })()} />
                  <FactGroup title={t("nodeDetail.linuxSecurity.administrators")} items={[
                    ["sudo", (secData.linux.sudoUsers || []).join(", ") || t("common.none")], // i18n-ignore
                    [t("nodeDetail.linuxSecurity.loginUsers"), (secData.linux.loginUsers || []).join(", ") || null],
                  ]} />
                </FactGroups>
              ) : (
                <FactGroups>
                  <FactGroup title="Microsoft Defender" items={secData.defender?.available ? [ // i18n-ignore
                    [t("nodeDetail.defender.realTime"), <StateText tone={secData.defender.realTimeProtectionEnabled ? "good" : "bad"}>
                      {secData.defender.realTimeProtectionEnabled ? t("common.active") : t("common.inactive")}</StateText>],
                    [t("nodeDetail.defender.antivirus"), <StateText tone={secData.defender.antivirusEnabled ? "good" : "bad"}>
                      {secData.defender.antivirusEnabled ? t("common.active") : t("common.inactive")}</StateText>],
                    [t("nodeDetail.defender.signatureVersion"), secData.defender.signatureVersion || null],
                    [t("nodeDetail.defender.signatureUpdated"), formatDateTimeIntl(agentDate(secData.defender.signatureLastUpdated), undefined, "") || null],
                    [t("nodeDetail.defender.engineVersion"), secData.defender.engineVersion || null],
                    [t("nodeDetail.defender.lastQuickScan"), formatDateTimeIntl(agentDate(secData.defender.lastQuickScan), undefined, "") || null],
                    [t("nodeDetail.defender.lastFullScan"), formatDateTimeIntl(agentDate(secData.defender.lastFullScan), undefined, "") || null],
                    ...(secData.antivirusProducts ?? []).map((av: any): [string, React.ReactNode] => [av.name,
                      <StateText tone={av.enabled ? "good" : undefined}>{av.enabled ? t("common.active") : t("common.inactive")}</StateText>]),
                  ] : [[t("common.status"), secData.defender ? (secData.defender.error || t("nodeDetail.defender.notAvailable")) : t("nodeDetail.noData")]]} />
                  <div className="space-y-4">
                    <FactGroup title="Windows Firewall" items={secData.firewall?.profiles // i18n-ignore
                      ? firewallProfiles(secData.firewall.profiles).map(([profile, data]): [string, React.ReactNode] => [profile,
                          // null: the agent could not read the profile's state - unknown, not off
                          <StateText tone={data?.enabled === true ? "good" : data?.enabled === false ? "bad" : undefined}>
                            {data?.enabled === true ? t("common.active") : data?.enabled === false ? t("common.inactive") : t("common.unknown")}</StateText>])
                      : [[t("common.status"), t("nodeDetail.noData")]]} />
                    <FactGroup title="TPM" items={secData.tpm ? [ // i18n-ignore
                      [t("common.status"), <StateText tone={(secData.tpm.present ?? secData.tpm.isPresent) ? "good" : undefined}>
                        {(secData.tpm.present ?? secData.tpm.isPresent) ? t("nodeDetail.present") : t("nodeDetail.notPresent")}</StateText>],
                      [t("nodeDetail.version"), secData.tpm.specVersion ? `TPM ${String(secData.tpm.specVersion).split(",")[0].trim()}` : null], // i18n-ignore
                      [t("nodeDetail.manufacturer"), tpmManufacturer(secData.tpm) || null],
                      [t("nodeDetail.security.firmware"), secData.tpm.manufacturerVersion || null],
                    ] : [[t("common.status"), t("nodeDetail.noData")]]} />
                  </div>
                  <div data-testid="secure-boot-card" className="min-w-0">
                    <FactGroup title="Secure Boot" items={secData.secureBoot == null && !secData.secureBootCertificates // i18n-ignore
                      ? [[t("common.status"), t("nodeDetail.noData")]]
                      : [
                          [t("common.status"), <StateText tone={secData.secureBoot ? "good" : undefined}>
                            {secData.secureBoot ? t("nodeDetail.secureBoot.on") : t("nodeDetail.secureBoot.off")}</StateText>],
                          ...secureBootCertificateRows(t, secData.secureBootCertificates),
                          ...(secData.secureBootIssues ?? []).map((issue: { kind: string; status?: string; error?: string }): [string, React.ReactNode] => [
                            t("nodeDetail.secureBoot.issue"),
                            <span className="whitespace-normal text-amber-500" data-testid="secure-boot-issue">{secureBootIssueText(t, issue)}</span>,
                          ]),
                        ]} />
                  </div>
                  <FactGroup title="BitLocker" items={secData.bitlocker?.volumes?.length > 0 // i18n-ignore
                    ? secData.bitlocker.volumes.map((vol: any): [string, React.ReactNode] => [String(vol.driveLetter ?? vol.mountPoint),
                        <StateText tone={["On", "1"].includes(String(vol.protectionStatus)) ? "good" : "warn"}>{String(vol.protectionStatus)}</StateText>])
                    : [[t("common.status"), secData.bitlocker?.available === false
                        ? <span title={secData.bitlocker.reason}>{t("nodeDetail.security.bitlockerNotInstalled")}</span>
                        : t("nodeDetail.noData")]]} />
                  <FactGroup title="UAC" items={secData.uac ? [ // i18n-ignore
                    [t("nodeDetail.enabled"), <StateText tone={secData.uac.enabled ? "good" : "bad"}>{secData.uac.enabled ? t("common.yes") : t("common.no")}</StateText>],
                    [t("nodeDetail.consentPrompt"), (() => {
                      const consent = secData.uac.consentPromptBehaviorAdmin ?? secData.uac.consentPromptBehavior;
                      if (consent === undefined || consent === null) return null;
                      const known = [0, 1, 2, 3, 4, 5].includes(Number(consent));
                      return (
                        <StateText tone={Number(consent) === 0 ? "bad" : undefined}>
                          <span title={`ConsentPromptBehaviorAdmin = ${consent}`}>{/* i18n-ignore */}
                            {known ? `${consent} – ${t(`nodeDetail.security.uacConsent.${Number(consent)}`)}` : String(consent)}
                          </span>
                        </StateText>
                      );
                    })()],
                  ] : [[t("common.status"), t("nodeDetail.noData")]]} />
                  <NodeLaps laps={secData.laps} />
                </FactGroups>
              )}
            </Section>

            {!secData.linux && (
              <>
              <Section title={t("nodeDetail.groups.applicationControl")}>
                <NodeAppControl appControl={secData.appControl} appLocker={secData.appLocker} vbs={secData.vbs} audit={secData.audit} />
              </Section>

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
          </TabsContent>

          <TabsContent value="vulnerabilities" className="space-y-14">
            <NodeAutoFixSkips nodeId={nodeId} />
            <NodeVulnerabilities nodeId={nodeId} />
          </TabsContent>

          {/* Events Tab */}
          <TabsContent value="events" className="space-y-14">
            {/* The Events page's search for this node: security events, the Windows event log and file
                audit, with filters, paging, copy (one event, the rows shown) and export */}
            <Section title={t("nodeDetail.eventsAll")} icon={ScrollText}>
              <EventSearch fixedNode={String(node?.id ?? nodeId)} />
            </Section>
          </TabsContent>

          {/* History/Timeline Tab */}

          {/* The agent's event sensors: are they working on this node? (configured in the monitoring profiles) */}
          <TabsContent value="sensors" className="space-y-14">
            <Section id="sensors" title={t("nodeDetail.sections.sensors")} icon={HeartPulse}
              action={<Link href="/security/profiles" className="text-xs text-primary hover:underline">{t("nodeDetail.sensorsConfigure")}</Link>}>
              <MonitoringHealthPanel nodeId={nodeId} linux={isLinuxNode} />
            </Section>
          </TabsContent>
        </Tabs>
      </div>
    </main>
  );
}

/** "← Not in a group › Linux › Ubuntu 24.04 LTS": back to the Nodes list as the user left it (the list
 * remembers its query per browser tab) - when this node is in that list. A node opened another way (by
 * URL, search, a link elsewhere) that is not in the remembered list links to its own place in the tree
 * instead of a list it was never in ("Windows Server 2025" above a Windows 11 workstation); "← All nodes"
 * when nothing is remembered. */
function BackToNodes({ nodeId }: { nodeId: string | null }) {
  const { t } = useI18n();
  const { tree } = useFleetTree();
  // read after hydration: the server renders the fallback, so the first client render matches it
  const query = useSyncExternalStore(() => () => {}, lastNodesList, () => "");
  const remembered = scopeFromSearch(query);
  const inList = scopeNodeIds(tree, remembered);  // null: all nodes, or the tree not loaded yet
  const own = nodeId && inList && !inList.has(nodeId) ? scopeOfNode(tree, nodeId) : null;
  const scope = own ?? (nodeId && inList && !inList.has(nodeId) ? ALL_NODES : remembered);
  const href = own ? scopeHref(own) : scope === ALL_NODES ? "/nodes" : query ? `/nodes?${query}` : "/nodes";
  const label = scopeLabel(tree, scope, { unassigned: t("fleetTree.unassigned"), unknownGroup: t("fleetTree.unknownGroup") })
    ?? t("fleetTree.allNodes");
  return (
    <Link href={href}
      className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4" aria-hidden="true" />{label}
    </Link>
  );
}
