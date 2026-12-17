/** Cluster-aware runs (GET /api/v1/clusters/{id}/run-plan, /runs, /api/v1/cluster-runs/{id}[/timeline|/text|/diagnostics]) */

export type RunMode = "pretend" | "confirm" | "auto";
export type RunState = "running" | "waiting" | "stopping" | "finished" | "stopped" | "failed";

/** One node in the planned order, with why it is there */
export interface PlannedNode {
  position: number;
  name: string;
  nodeId?: string | null;
  reason: string;
  owned?: string[];
  preferredOf?: string[];
  tier?: number;
  state?: number | null;
  stateName?: string | null;
}

/** Why a run may not start: code (texts in the locales: clusterRuns.refusal.<code>), message (English, from the server) */
export interface Refusal { code: string; message: string; node?: string; runId?: string; [key: string]: unknown }

/** A cluster that runs on this one (guest: its nodes are VMs here) or this one on it (host) */
export interface RelatedCluster {
  relation: "guest" | "host"; clusterId: string; name: string | null; nodes: string[] | null; note?: string;
  activeRun?: { id: string; mode: RunMode; state: RunState } | null;
}

/** Whether a node's running VMs fit on the others when it is drained (true fits, false does not, null unknown) */
export interface NodeCapacity { node: string; ok: boolean | null; value: string }

export interface RunPlan {
  clusterId: string; cluster: string | null; s2d: boolean | null; mode: RunMode;
  order: PlannedNode[]; refusals: Refusal[]; canStart: boolean;
  activeRun: { id: string; mode: RunMode; state: RunState; startedAt: string; startedBy: string } | null;
  inventoryAt: string | null;
  settings: { nodeMinutes: number; maintenanceWaitSeconds: number; healthWaitMinutes: number };
  related: RelatedCluster[]; capacity: NodeCapacity[];
}

export interface RunCheck { id: string; label: string; reads: string; value: string; expected: string; ok: boolean | null }

export interface RunStep {
  step: string; attempt?: number; at?: string;
  action?: string; command?: string | null; checks?: RunCheck[]; decision?: string; reason?: string; details?: string[] | null;
}

export interface NodeReport {
  at: string; result: string; message: string; durationMs: number | null;
  detail: { readAt?: string; readMs?: number; planMs?: number; cpuMs?: number; partMs?: Record<string, number>;
            agentVersion?: string | null; stopStep?: string | null; stopReason?: string | null };
}

export interface RunNode extends PlannedNode { report: NodeReport | null; steps: RunStep[] }

export interface ClusterRunSummary {
  id: string; clusterId: string; cluster: string | null; mode: RunMode; state: RunState; outcome: string | null;
  reason: string | null; startedBy: string; startedAt: string; finishedAt: string | null; position: number | null;
  stopRequestedAt: string | null; stopRequestedBy: string | null; nodes?: number;
}

export interface ClusterRun extends ClusterRunSummary {
  s2d: boolean | null; plan: PlannedNode[]; nodes: never; eventCount: number; currentStep: string | null;
  stepDeadline: string | null; stopReason: string | null;
  wouldStop: { node: string; position: number; step: string; reason: string | null }[];
  settings: Record<string, number> & { related?: RelatedCluster[] };
}

export type ClusterRunDetail = Omit<ClusterRun, "nodes"> & { nodes: RunNode[] };

export interface TimelineEvent {
  id: number; at: string; nodeId: string | null; node: string | null; position: number | null; step: string | null;
  attempt: number; kind: string; result: string | null; message: string | null; durationMs: number | null; by: string | null;
}

/** ok / failed / unknown as a tone: unknown is never fine */
export function fitTone(ok: boolean | null | undefined): "good" | "bad" | "warn" {
  return ok === true ? "good" : ok === false ? "bad" : "warn";
}

export const ACTIVE: RunState[] = ["running", "waiting", "stopping"];

export function isActive(state: RunState | string | null | undefined): boolean {
  return ACTIVE.includes(state as RunState);
}

/** The colour of a run's end or a step's decision: green fine, amber would stop / stopped, red failed */
export function outcomeTone(value: string | null | undefined): "good" | "bad" | "warn" | undefined {
  if (!value) return undefined;
  if (["would_complete", "would_do", "completed", "ok", "finished"].includes(value)) return "good";
  if (["failed", "timeout"].includes(value)) return "bad";
  if (["would_stop", "stopped", "stopping"].includes(value)) return "warn";
  return undefined;
}

export const STEP_KEYS = ["precheck", "drain", "maintenance_on", "install", "restart", "maintenance_off", "resume",
  "wait_healthy", "failback", "rebalance"] as const;
