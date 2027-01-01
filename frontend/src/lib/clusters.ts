/** Failover clusters (read-only): what the clusters' nodes report (GET /api/v1/clusters, /api/v1/clusters/{id}) */

import * as Group from "@/lib/cim-codes/mscluster-resource-group";
import * as Node from "@/lib/cim-codes/mscluster-node";
import * as DiskStatus from "@/lib/cim-codes/msft-physical-disk";
import * as Health from "@/lib/cim-codes/storage-health";
import type { RunMode, RunWhen } from "@/lib/cluster-runs";
import { formatNumber } from "@/lib/format";

/** A part's state: read; unknown (the node could not read it - the reason in `error`); missing (never reported);
 *  not_s2d (a storage part of a cluster without Storage Spaces Direct) */
export type PartState = "read" | "unknown" | "missing" | "not_s2d";

export interface ClusterPart<T = unknown> {
  state: PartState;
  error?: string | null;
  notes?: string[] | null;
  /** when the node read it (ISO) and which node */
  at?: string | null;
  nodeId?: string | null;
  node?: string | null;
  ms?: number | null;
  summary?: Record<string, number | null> | null;
  items?: T[];
}

export interface ClusterNodeItem {
  name: string; id: string | null; state: number | null; stateName: string | null;
  drain: number | null; drainName: string | null; drainTarget: string | null;
  /** the Octofleet node of this cluster node (its agent reported the cluster) */
  nodeId?: string | null;
}

/** size: a disk resource's partitions in bytes (null: not a disk, or not readable). What the type adds: an IP address
 *  (address, prefixLength, subnetMask, dhcp, ipv6), a network name (dnsName), a disk's model and whether it is a Hyper-V
 *  virtual disk (virtualDisk: inside a guest cluster, a shared VHDX) */
export interface ClusterResource {
  name: string; type: string | null; state: number | null; stateName: string | null; size?: number | null;
  address?: string | null; prefixLength?: number | null; subnetMask?: string | null; dhcp?: boolean | null; ipv6?: boolean | null;
  dnsName?: string | null; model?: string | null; virtualDisk?: boolean | null;
}

export interface AccessAddress {
  address: string; prefixLength: number | null; subnetMask: string | null; dhcp: boolean | null; ipv6: boolean | null;
  state: number | null; stateName: string | null;
}

/** A role's client access point (its network names and IP addresses); the core cluster group's is the cluster's own */
export interface AccessPoint { names: string[]; addresses: AccessAddress[] }

/** "10.0.0.10/24", "fd00::10/64"; without a prefix length the address alone */
export function formatAddress(a: AccessAddress): string {
  return a.prefixLength === null || a.prefixLength === undefined ? a.address : `${a.address}/${a.prefixLength}`;
}

export interface ClusterRole {
  name: string; id: string | null; type: number | null; typeName: string | null; isCore: boolean | null;
  state: number | null; stateName: string | null; ownerNode: string | null;
  /** in order; null: not readable */
  preferredOwners: string[] | null;
  autoFailback: boolean | null; failbackWindowStart: number | null; failbackWindowEnd: number | null;
  priority: number | null; antiAffinityClassNames: string[] | null; resources: ClusterResource[] | null;
  /** runs on another node than its first preferred owner */
  offPreferred?: boolean;
  /** null for VM roles and roles without a network name or address */
  accessPoint?: AccessPoint | null;
}

export interface ClusterCsv {
  name: string; volumeName: string | null; faultState: number | null; faultStateName: string | null;
  backupState: number | null; ownerNode: string | null; state: number | null; stateName: string | null;
  /** the CSV's cluster resource ("Cluster Virtual Disk (Volume1)") */
  resource?: string | null;
}

export interface StoragePool {
  name: string; health: number | null; healthName: string | null; operationalStatus: string[] | null;
  readOnly: boolean | null; size: number | null; allocated: number | null;
}

export interface VirtualDisk {
  name: string; health: number | null; healthName: string | null; operationalStatus: string[] | null;
  resiliency: string | null; size: number | null; footprint: number | null;
}

export interface PhysicalDisk {
  name: string; serial: string | null; health: number | null; healthName: string | null;
  operationalStatus: string[] | null; usage: string | null; mediaType: string | null; maintenance: boolean | null;
  bus?: string | null; size?: number | null; enclosure?: number | null; slot?: number | null;
  /** MSFT_PhysicalDisk.OperationalStatus codes - what is decided by (lib/cim-codes/msft-physical-disk.ts) */
  statusCodes?: number[] | null;
}

/** GET /inventory/hardware/{node}'s `poolDisks`: the node's own disks in its failover cluster's storage pool (S2D), from
 *  the stored cluster inventory - Win32_DiskDrive does not list disks a pool claimed. The cluster by its UUID. */
export interface NodePoolDisks {
  clusterId: string; cluster: string | null; readAt: string | null; total: number | null; disks: PhysicalDisk[];
}

/** The pool's disks of one storage node (name null: disks no node could be told for); `disks` every disk, those not
 *  Healthy and OK or in maintenance first (an older agent listed only those) */
export interface StorageNodeDisks {
  name: string | null; total: number | null; healthy: number | null; warning: number | null; unhealthy: number | null;
  unknownHealth: number | null; maintenance: number | null; disks: PhysicalDisk[] | null; nodeId?: string | null;
}

export interface StorageJob {
  name: string; state: number | null; stateName: string | null; running: boolean | null; percent: number | null;
  bytesProcessed: number | null; bytesTotal: number | null;
}

/** Q1: a Health Service fault (MSFT_StorageDiagnoseResult); `blocks` decided by the server from PerceivedSeverity
 *  (Error/Critical, Fatal, unknown: the cluster's installs are held; Information..Major / Warning: shown only) */
export interface HealthFault {
  name: string; faultId: string | null; severity: number | null; severityName: string | null; blocks: boolean | null;
  reason: string | null; description: string | null; location: string | null; recommendedActions: string[] | null;
}

export interface ClusterParts {
  nodes: ClusterPart<ClusterNodeItem>;
  roles: ClusterPart<ClusterRole>;
  csvs: ClusterPart<ClusterCsv>;
  pools: ClusterPart<StoragePool>;
  virtualDisks: ClusterPart<VirtualDisk>;
  disks: ClusterPart<StorageNodeDisks>;
  jobs: ClusterPart<StorageJob>;
  faults: ClusterPart<HealthFault>;
}

/** A cluster's run in the list: the active one, or the newest real one when it failed or was stopped. status: what the
 *  list says of it; since: since when it waits (for a click, the OK to restart, the window) */
export interface ClusterListRun {
  id: string; status: "running" | "waiting_for_you" | "window" | "on_hold" | "failed" | "stopped";
  mode: RunMode; state: string; phase: string | null; step: string | null; node: string | null; position: number | null; nodes: number;
  startedAt: string; finishedAt: string | null; since: string | null; settings: { when?: RunWhen; staged?: boolean };
  /** a staged run while its nodes install at the same time: how many install now, how many are through */
  stage?: { total: number; installing: number; ended: number } | null;
}

export interface ClusterSummary {
  id: string; name: string | null; fqdn: string | null; s2d: boolean | null; idSource: string | null;
  reportedAt: string | null; firstSeen: string | null; members: number;
  parts: ClusterParts;
  run: ClusterListRun | null;
  /** the kill switch that is on (the one of all clusters first) */
  kill: { scope: "cluster" | "global"; by: string | null; at: string | null } | null;
}

/** A guest cluster link: per guest node (an Octofleet node) the host cluster's node its VM runs on */
export interface GuestLink {
  clusterId: string; name: string | null;
  nodes: { nodeId: string; hostname: string | null; host: string | null; hostNodeId: string | null }[];
}

export type ReadinessReason =
  | { code: "notRead"; part: string }
  | { code: "nodeNotUp" | "virtualDiskNotHealthy" | "storageJob"; name: string | null; state: string | null; percent?: number | null }
  | { code: "healthFault"; name: string | null; state: string | null; description: string | null }
  | { code: "disksInMaintenance" | "disksNotHealthy"; count: number };

export interface ClusterDetail extends Omit<ClusterSummary, "members"> {
  members: { nodeId: string; hostname: string | null; seenAt: string | null }[];
  /** S2D only: ready for the next node of a cluster-aware run (shown, nothing acts on it) */
  readiness?: { ready: boolean; reasons: ReadinessReason[] } | null;
  /** this cluster's nodes run as VMs on these clusters */
  hostClusters?: GuestLink[];
  /** these clusters' nodes run as VMs on this cluster */
  guestClusters?: GuestLink[];
  /** the cluster's own network name and IP addresses (core cluster group); null: not reported */
  access?: AccessPoint | null;
}

/** Healthy, only OK, not in maintenance - by the codes (lib/cim-codes), never by the names, which a German Windows gives in
 *  German; without codes not OK (C9-4) */
export function diskOk(d: PhysicalDisk): boolean {
  return d.health === Health.HEALTHY && d.statusCodes?.length === 1 && d.statusCodes[0] === DiskStatus.OK && !d.maintenance;
}

/** Windows keeps the core group "Available Storage" (type 2) offline while it holds no unassigned disk: its normal
 *  state, not a warning */
export function quietOffline(role: { isCore: boolean | null; type: number | null; state: number | null }): boolean {
  return !!role.isCore && role.type === Group.AVAILABLE_STORAGE && role.state === Group.OFFLINE;
}

/** Storage HealthStatus 0 Healthy, 1 Warning, 2 Unhealthy, 5 Unknown -> state tone */
export function healthTone(health: number | null | undefined): "good" | "warn" | "bad" {
  return health === Health.HEALTHY ? "good" : health === Health.UNHEALTHY ? "bad" : "warn";
}

/** Cluster node State 0 Up, 1 Down, 2 Paused, 3 Joining, -1 Unknown */
export function nodeTone(state: number | null | undefined): "good" | "warn" | "bad" {
  return state === Node.UP ? "good" : state === Node.DOWN ? "bad" : "warn";
}

/** Group State 0 Online, 1 Offline, 2 Failed, 3 Partial online, 4 Pending */
export function roleTone(state: number | null | undefined): "good" | "warn" | "bad" {
  return state === Group.ONLINE ? "good" : state === Group.FAILED ? "bad" : "warn";
}

export function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "-";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let v = value, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  // C9-1: in the reader's number format ("20,0 GB" in German), as the run texts (C8-2)
  const digits = v >= 100 || i === 0 ? 0 : 1;
  return `${formatNumber(v, { minimumFractionDigits: digits, maximumFractionDigits: digits })} ${units[i]}`;
}
