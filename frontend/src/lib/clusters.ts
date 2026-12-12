/** Failover clusters (read-only): what the clusters' nodes report (GET /api/v1/clusters, /api/v1/clusters/{id}) */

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

export interface ClusterResource { name: string; type: string | null; state: number | null; stateName: string | null }

export interface ClusterRole {
  name: string; id: string | null; type: number | null; typeName: string | null; isCore: boolean | null;
  state: number | null; stateName: string | null; ownerNode: string | null;
  /** in order; null: not readable */
  preferredOwners: string[] | null;
  autoFailback: boolean | null; failbackWindowStart: number | null; failbackWindowEnd: number | null;
  priority: number | null; antiAffinityClassNames: string[] | null; resources: ClusterResource[] | null;
  /** runs on another node than its first preferred owner */
  offPreferred?: boolean;
}

export interface ClusterCsv {
  name: string; volumeName: string | null; faultState: number | null; faultStateName: string | null;
  backupState: number | null; ownerNode: string | null; state: number | null; stateName: string | null;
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
}

/** The pool's disks of one storage node (name null: disks no node could be told for); `disks` only those not
 *  Healthy and OK */
export interface StorageNodeDisks {
  name: string | null; total: number | null; healthy: number | null; warning: number | null; unhealthy: number | null;
  unknownHealth: number | null; maintenance: number | null; disks: PhysicalDisk[] | null; nodeId?: string | null;
}

export interface StorageJob {
  name: string; state: number | null; stateName: string | null; running: boolean | null; percent: number | null;
  bytesProcessed: number | null; bytesTotal: number | null;
}

export interface ClusterParts {
  nodes: ClusterPart<ClusterNodeItem>;
  roles: ClusterPart<ClusterRole>;
  csvs: ClusterPart<ClusterCsv>;
  pools: ClusterPart<StoragePool>;
  virtualDisks: ClusterPart<VirtualDisk>;
  disks: ClusterPart<StorageNodeDisks>;
  jobs: ClusterPart<StorageJob>;
}

export interface ClusterSummary {
  id: string; name: string | null; fqdn: string | null; s2d: boolean | null; idSource: string | null;
  reportedAt: string | null; firstSeen: string | null; members: number;
  parts: ClusterParts;
}

export interface ClusterDetail extends Omit<ClusterSummary, "members"> {
  members: { nodeId: string; hostname: string | null; seenAt: string | null }[];
}

/** Storage HealthStatus 0 Healthy, 1 Warning, 2 Unhealthy, 5 Unknown -> state tone */
export function healthTone(health: number | null | undefined): "good" | "warn" | "bad" {
  return health === 0 ? "good" : health === 2 ? "bad" : "warn";
}

/** Cluster node State 0 Up, 1 Down, 2 Paused, 3 Joining, -1 Unknown */
export function nodeTone(state: number | null | undefined): "good" | "warn" | "bad" {
  return state === 0 ? "good" : state === 1 ? "bad" : "warn";
}

/** Group State 0 Online, 1 Offline, 2 Failed, 3 Partial online, 4 Pending */
export function roleTone(state: number | null | undefined): "good" | "warn" | "bad" {
  return state === 0 ? "good" : state === 2 ? "bad" : "warn";
}

export function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "-";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let v = value, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}
