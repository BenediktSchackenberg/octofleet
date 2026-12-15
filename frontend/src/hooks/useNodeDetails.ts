"use client";

import type { NodePoolDisks } from "@/lib/clusters";
import type { AgentInstallation } from "@/components/node-removal";
import type { AgentUpdate } from "@/lib/agent-update";
import type { AppControlData, AppLockerData, AuditData, VbsData } from "@/components/node-app-control";
import type { LapsData } from "@/components/node-laps";
import type { NodeRemovalInfo } from "@/components/node-removal";
import type { RebootBehavior } from "@/lib/update-tables";
import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { runNodeJob } from "@/lib/node-jobs";

// ─── Types ───────────────────────────────────────────────────────────

export interface NodeDetails extends NodeRemovalInfo {
  id: string;
  node_id: string;
  hostname: string;
  os_name: string;
  os_version: string;
  os_build: string;
  last_seen: string;
  first_seen: string;
  is_online: boolean;
  agent_version: string | null;
  /** Whether the agent is behind what this server serves (absent from older servers) */
  agent_update?: AgentUpdate | null;
  /** The remote tools its agent can serve; absent from servers before this field (then all are offered) */
  remote?: { screen: boolean };
  cpuName: string | null;
  totalMemoryGb: number | null;
  softwareCount: number;
  hardwareUpdatedAt: string | null;
  groups: { id: string; name: string; color: string; icon: string | null }[];
  tags: { id: string; name: string; color: string }[];
}

export interface InventoryChange {
  id: number;
  category: string;
  changeType: string;
  fieldName: string | null;
  oldValue: string | null;
  newValue: string | null;
  detectedAt: string;
}

export interface CriticalCookiesData {
  nodeId: string;
  criticalCookies: {
    username: string;
    browser: string;
    profile: string;
    domain: string;
    name: string;
    category: string;
    isSecure: boolean;
    isHttpOnly: boolean;
    isSession: boolean;
    isExpired: boolean;
    expiresUtc: string | null;
  }[];
  count: number;
  summary: Record<string, { count: number; domains: string[] }>;
  warnings: string[];
  warningCodes?: string[];
}

export interface HardwareData {
  data?: {
    cpu?: { name?: string; cores?: number; threads?: number; speed?: string };
    memory?: { totalGb?: number; usedGb?: number; slots?: { capacity?: string; type?: string }[] };
    disks?: { name?: string; size?: string; type?: string; partitions?: { name?: string; size?: string; freeSpace?: string }[] }[];
    gpus?: { name?: string; memory?: string; driver?: string }[];
    motherboard?: { manufacturer?: string; product?: string };
    bios?: { manufacturer?: string; version?: string; releaseDate?: string };
    network?: { name?: string; mac?: string; speed?: string }[];
  };
  cpu?: any;
  mainboard?: any;
  bios?: any;
  virtualization?: any;
  disks?: any;
  ram?: unknown;
  gpu?: unknown[];
  nics?: unknown;
  /** a cluster node's disks in its storage pool (S2D); null otherwise */
  poolDisks?: NodePoolDisks | null;
}

export interface SoftwareItem {
  name: string;
  version: string;
  publisher?: string;
  installDate?: string;
  installSource?: string;
  productCode?: string;
}

export interface HotfixData {
  hotfixes: { hotfixId: string; description?: string; installedOn?: string }[];
  /** Windows Update history (title, operation, result code per entry) */
  updateHistory: { kbId?: string; kb?: string; title?: string; date?: string; result?: string; resultCode?: string | number; operation?: string; installedOn?: string; installedDate?: string;
    /** Windows' code of the entry ("0x8024000B") and its message in the node's language (agents with error texts) */
    hresult?: string | null; hresultText?: string | null }[];
  /** Updates of products with their own setup (SQL Server, Exchange) from the installed programs: Windows does not list them */
  productUpdates?: { kbId: string; title: string; version?: string | null; installedOn?: string | null }[];
}

export interface SystemData {
  osName?: string;
  osVersion?: string;
  osBuild?: string;
  uptimeFormatted?: string;
  uptimeHours?: number | null;
  /** As the agent reported it, without offset: Windows the node's local time, Linux UTC */
  lastBootTime?: string | null;
  /** When the server stored the report (with offset): the page counts the uptime on from the boot */
  reportedAt?: string | null;
  computerName?: string;
  domain?: string;
  workgroup?: string;
  domainRole?: string;
  /** Windows: how the agent was installed and what deploys it (agents from 0.9.54) */
  agentInstallation?: AgentInstallation | null;
  data?: {
    users?: { name?: string; enabled?: boolean; lastLogon?: string }[];
    services?: { name?: string; displayName?: string; status?: string; startType?: string }[];
    scheduledTasks?: { name?: string; status?: string; nextRunTime?: string; lastRunResult?: string }[];
    startupItems?: { name?: string; command?: string; location?: string }[];
  };
}

export interface SecurityData {
  defender?: any;
  antivirusProducts?: any[];
  secureBoot?: boolean | null;
  updatedAt?: string | null;
  firewall?: any;
  tpm?: any;
  bitlocker?: any;
  uac?: any;
  localAdmins?: any;
  /** Linux agent: login and sudo users, SSH, firewall, SELinux/AppArmor (as sent) */
  linux?: any;
  /** Windows agent: App Control for Business (WDAC), AppLocker, VBS (normalised by the backend) */
  appControl?: AppControlData | null;
  appLocker?: AppLockerData | null;
  vbs?: VbsData | null;
  audit?: AuditData | null;
  /** Windows agent: the Secure Boot certificate rollout (2011 -> 2023) and the issues the backend finds in it */
  /** Windows agent: the LAPS policy (registry only, never a password) */
  laps?: LapsData | null;
  secureBootCertificates?: {
    kek2023?: boolean | null; windowsUefiCa2023?: boolean | null; microsoftUefiCa2023?: boolean | null;
    pca2011Revoked?: boolean | null; uefiCa2023Status?: string | null; uefiCa2023Error?: number | null;
    availableUpdates?: number | null; bootManager?: { version?: string | null; issuer?: string | null; signed2011?: boolean | null } | null;
    certificates?: { store: string; name: string; owner: string; notAfter?: string | null }[];
    errors?: string[];
  } | null;
  secureBootIssues?: { kind: string; severity: string; status?: string; error?: string }[];
  data?: {
    antivirus?: { name?: string; enabled?: boolean; upToDate?: boolean };
    firewall?: { enabled?: boolean; profiles?: Record<string, boolean> };
    uac?: { enabled?: boolean; level?: string };
    bitlocker?: { drives?: { drive?: string; status?: string; protectionStatus?: string }[] };
    secureboot?: { enabled?: boolean };
    tpm?: { present?: boolean; version?: string };
  };
}

export interface NetworkData {
  connections?: any[];
  data?: {
    adapters?: { name?: string; mac?: string; ipv4?: string[]; ipv6?: string[]; dhcpEnabled?: boolean }[];
    dns?: string[];
    routes?: { destination?: string; gateway?: string; metric?: number }[];
    shares?: { name?: string; path?: string; description?: string }[];
  };
}

export interface BrowserData {
  users?: any;
  cookies?: any;
  data?: {
    browsers?: { name?: string; version?: string; isDefault?: boolean; profileCount?: number }[];
    extensions?: { browser?: string; name?: string; version?: string; enabled?: boolean }[];
  };
}

export interface EventlogEntry {
  id: number;
  logName: string;
  eventId: number;
  level: number;
  levelName: string;
  source: string;
  message: string;
  eventTime: string;
}

export interface LinuxData {
  performance?: {
    loadAverage?: { load1: number; load5: number; load15: number };
    cpuCores?: { core: number; usagePercent: number }[];
    memory?: { totalBytes: number; freeBytes: number; availableBytes: number; buffersBytes: number; cachedBytes: number };
    swap?: { totalBytes: number; usedBytes: number; freeBytes: number };
    diskIo?: { device: string; readsCompleted: number; writesCompleted: number; readBytes: number; writeBytes: number }[];
    diskSpace?: { mount: string; device: string; totalBytes: number; usedBytes: number; availableBytes: number; usedPercent: number }[];
    networkIo?: { interface: string; rxBytes: number; txBytes: number; rxPackets: number; txPackets: number }[];
  };
  services?: {
    services?: { name: string; loadState: string; activeState: string; subState: string; description: string }[];
    summary?: { total: number; active: number; failed: number; inactive: number };
    enabledServices?: string[];
  };
  updates?: {
    packageManager?: string;
    totalUpdates?: number;
    securityUpdates?: number;
    /** apt: updates Ubuntu phases in and apt holds back on this machine for now (in totalUpdates) */
    phasedUpdates?: number;
    lastCheckTime?: string;
    rebootRequired?: boolean | null;
    rebootPackages?: string[];
    /** pacman: "arch-audit" when the security flags come from Arch's advisories, else none */
    securitySource?: string | null;
    /** reboot_behavior: the server's estimate from the package name (always / can / never) */
    /** phased: held back by apt while Ubuntu phases it in (phasedPercent: the share already getting it) */
    /** first_seen_at: the server's - when the node first reported this version (null when unknown) */
    updates?: { name: string; newVersion: string; repository?: string; security: boolean; reboot_behavior?: RebootBehavior;
      phased?: boolean; phasedPercent?: number | null; first_seen_at?: string | null }[];
  };
  diskHealth?: {
    smartctlAvailable?: boolean;
    disks?: { device: string; model: string; healthStatus: string; temperature: number; powerOnHours: number }[];
  };
}

export type CollectResult = (
  | { status: "collected" }
  | { status: "failed"; detail?: string }
  | { status: "timeout" }
  | { status: "notRequested" }
) & { jobId?: string };

// ─── Hook ────────────────────────────────────────────────────────────

export function useNodeDetails(nodeId: string) {
  const [loading, setLoading] = useState(true);
  const [node, setNode] = useState<NodeDetails | null>(null);
  const [history, setHistory] = useState<InventoryChange[]>([]);
  const [hardware, setHardware] = useState<HardwareData | null>(null);
  const [software, setSoftware] = useState<SoftwareItem[]>([]);
  const [hotfixes, setHotfixes] = useState<HotfixData>({ hotfixes: [], updateHistory: [] });
  const [system, setSystem] = useState<SystemData | null>(null);
  const [security, setSecurity] = useState<SecurityData | null>(null);
  const [network, setNetwork] = useState<NetworkData | null>(null);
  const [events, setEvents] = useState<EventlogEntry[]>([]);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [collecting, setCollecting] = useState(false);
  const [linuxData, setLinuxData] = useState<LinuxData | null>(null);

  async function refreshInventory() {
    setRefreshing(true);
    try {
      const [hwRes, swRes, hfRes, sysRes, secRes, netRes] = await Promise.all([
        apiClient.richGet(`/inventory/hardware/${nodeId}`),
        apiClient.richGet(`/inventory/software/${nodeId}`),
        apiClient.richGet(`/inventory/hotfixes/${nodeId}`),
        apiClient.richGet(`/inventory/system/${nodeId}`),
        apiClient.richGet(`/inventory/security/${nodeId}`),
        apiClient.richGet(`/inventory/network/${nodeId}`),
      ]);

      if (hwRes.ok && hwRes.data) { const d = (hwRes.data as any).data || hwRes.data; setHardware(d as HardwareData); }
      if (swRes.ok && swRes.data) { const d = (swRes.data as any).data || swRes.data; setSoftware(d?.installedPrograms || d?.software || (Array.isArray(d) ? d : []) as SoftwareItem[]); }
      if (hfRes.ok && hfRes.data) { const d = (hfRes.data as any).data || hfRes.data; setHotfixes({ hotfixes: (d?.hotfixes || []) as HotfixData["hotfixes"], updateHistory: (d?.updateHistory || []) as HotfixData["updateHistory"], productUpdates: (d?.productUpdates || []) as HotfixData["productUpdates"] }); }
      if (sysRes.ok && sysRes.data) { const d = (sysRes.data as any).data || sysRes.data; setSystem(d as SystemData); }
      if (secRes.ok && secRes.data) { const d = (secRes.data as any).data || secRes.data; setSecurity(d as SecurityData); }
      if (netRes.ok && netRes.data) { const d = (netRes.data as any).data || netRes.data; setNetwork(d as NetworkData); }
      const linuxRes = await apiClient.richGet<any>(`/inventory/linux/${nodeId}`);
      if (linuxRes.ok && linuxRes.data) { const d = 'data' in linuxRes.data ? linuxRes.data.data : linuxRes.data; setLinuxData(d || null); }
    } catch (err) {
      console.error("Failed to refresh inventory:", err);
    } finally {
      setRefreshing(false);
    }
  }

  /**
   * Reload only what a reboot changes: the Linux update data (reboot required) and the system data
   * (boot time, uptime) - when the node reported again while the page is open.
   */
  async function refreshUpdateState() {
    try {
      const [linuxRes, sysRes] = await Promise.all([
        apiClient.richGet<any>(`/inventory/linux/${nodeId}`),
        apiClient.richGet(`/inventory/system/${nodeId}`),
      ]);
      if (linuxRes.ok && linuxRes.data) { const d = 'data' in linuxRes.data ? linuxRes.data.data : linuxRes.data; setLinuxData(d || null); }
      if (sysRes.ok && sysRes.data) { const d = (sysRes.data as any).data || sysRes.data; setSystem(d as SystemData); }
    } catch (err) {
      console.error("Failed to reload the update state:", err);
    }
  }

  /**
   * "Collect inventory": ask the node's agent for a fresh inventory (an `inventory` job), wait until
   * it reports back (up to 3 minutes; agents poll for jobs about once a minute), then reload the
   * data. Without the jobs:create permission or when the job cannot be created, only the stored data
   * is reloaded.
   */
  async function collectInventory(nodeUuid: string): Promise<CollectResult> {
    setCollecting(true);
    try {
      const result = await runNodeJob(nodeUuid, { name: "Collect inventory", commandType: "inventory" }, 180_000);
      if (result.status === "timeout") return { status: "timeout", jobId: result.jobId };
      await refreshInventory();
      if (result.status === "success") return { status: "collected", jobId: result.jobId };
      if (result.status === "failed") return { status: "failed", detail: result.detail, jobId: result.jobId };
      return { status: "notRequested" };
    } finally {
      setCollecting(false);
    }
  }

  /** Reload only the node record (tags, group, removal state) - without the page's loading state,
   *  which unmounts the page and would close an open dialog such as Manage tags. */
  async function refreshNode() {
    const res = await apiClient.richGet<NodeDetails>(`/nodes/${nodeId}`);
    if (res.ok && res.data) setNode(res.data);
  }

  async function fetchNodeDetails() {
    setLoading(true);
    try {
      const [nodeRes, historyRes, hwRes, swRes, hfRes, sysRes, secRes, netRes] = await Promise.all([
        apiClient.richGet<NodeDetails>(`/nodes/${nodeId}`),
        apiClient.richGet<{ changes?: InventoryChange[] }>(`/nodes/${nodeId}/history?limit=50`),
        apiClient.richGet(`/inventory/hardware/${nodeId}`),
        apiClient.richGet(`/inventory/software/${nodeId}`),
        apiClient.richGet(`/inventory/hotfixes/${nodeId}`),
        apiClient.richGet(`/inventory/system/${nodeId}`),
        apiClient.richGet(`/inventory/security/${nodeId}`),
        apiClient.richGet(`/inventory/network/${nodeId}`),
      ]);

      if (nodeRes.ok && nodeRes.data) setNode(nodeRes.data);
      if (historyRes.ok && historyRes.data) { setHistory(historyRes.data.changes || []); }
      if (hwRes.ok && hwRes.data) { const d = (hwRes.data as any).data || hwRes.data; setHardware(d as HardwareData); }
      if (swRes.ok && swRes.data) { const d = (swRes.data as any).data || swRes.data; setSoftware(d?.installedPrograms || d?.software || (Array.isArray(d) ? d : []) as SoftwareItem[]); }
      if (hfRes.ok && hfRes.data) { const d = (hfRes.data as any).data || hfRes.data; setHotfixes({ hotfixes: (d?.hotfixes || []) as HotfixData["hotfixes"], updateHistory: (d?.updateHistory || []) as HotfixData["updateHistory"], productUpdates: (d?.productUpdates || []) as HotfixData["productUpdates"] }); }
      if (sysRes.ok && sysRes.data) { const d = (sysRes.data as any).data || sysRes.data; setSystem(d as SystemData); }
      if (secRes.ok && secRes.data) { const d = (secRes.data as any).data || secRes.data; setSecurity(d as SecurityData); }
      if (netRes.ok && netRes.data) { const d = (netRes.data as any).data || netRes.data; setNetwork(d as NetworkData); }

      // Fetch Linux-specific data
      const linuxRes = await apiClient.richGet<any>(`/inventory/linux/${nodeId}`);
      if (linuxRes.ok && linuxRes.data) { const d = 'data' in linuxRes.data ? linuxRes.data.data : linuxRes.data; setLinuxData(d || null); }

      // Fetch eventlog separately
      const eventsRes = await apiClient.richGet<{ events?: EventlogEntry[] }>(`/nodes/${nodeId}/eventlog?limit=100`);
      if (eventsRes.ok && eventsRes.data) { setEvents(eventsRes.data.events || []); }
    } catch (err) {
      console.error("Failed to fetch data:", err);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchNodeDetails();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeId]);

  // Derived data with proper types
  const hwData: HardwareData = (hardware || {}) as HardwareData;
  const sysData: SystemData = (system || {}) as SystemData;
  const secData: SecurityData = (security || {}) as SecurityData;
  const netData: NetworkData = (network || {}) as NetworkData;
  const ramData: { totalGB?: number; usableGB?: number; modules?: any[] } = ((hwData as Record<string, unknown>).ram || ((hwData as Record<string, unknown>).data as Record<string, unknown>)?.memory || {}) as { totalGB?: number; usableGB?: number; modules?: any[] };
  const gpuList: Array<Record<string, unknown>> = ((hwData as Record<string, unknown>).gpu || ((hwData as Record<string, unknown>).data as Record<string, unknown>)?.gpus || []) as Array<Record<string, unknown>>;
  const nicsList: { adapters?: any[]; configurations?: any } = ((hwData as Record<string, unknown>).nics || ((hwData as Record<string, unknown>).data as Record<string, unknown>)?.network || {}) as { adapters?: any[]; configurations?: any };
  const linuxUpdates = linuxData?.updates?.packageManager ? linuxData.updates : null;
  const totalUpdatesCount = linuxUpdates
    ? linuxUpdates.totalUpdates ?? linuxUpdates.updates?.length ?? 0
    : hotfixes.hotfixes.length + hotfixes.updateHistory.length;

  return {
    loading, node, history, hardware, software, hotfixes, system, security,
    network, events, eventsLoading, refreshing,
    linuxData,
    // Derived
    hwData, sysData, secData, netData, ramData, gpuList, nicsList,
    linuxUpdates, totalUpdatesCount,
    // Actions
    refreshInventory, refreshUpdateState, collectInventory, collecting, fetchNodeDetails, refreshNode,
  };
}
