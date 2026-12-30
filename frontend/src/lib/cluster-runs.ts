/** Cluster-aware runs (GET /api/v1/clusters/{id}/run-plan, /runs, /api/v1/cluster-runs/{id}[/timeline|/text|/diagnostics]).
 *  C7-1: an item's `t` holds its texts as codes (lib/run-text.ts renders them in the reader's language). */
import type { RunTexts } from "@/lib/run-text";

export type RunMode = "pretend" | "confirm" | "auto";
/** in the nodes' maintenance windows, or now (an ad hoc run, with a reason) */
export type RunWhen = "window" | "now";
export type RunState = "running" | "waiting" | "stopping" | "finished" | "stopped" | "failed";

/** One node in the planned order, with why it is there */
export interface PlannedNode {
  position: number;
  name: string;
  nodeId?: string | null;
  reason: string;
  t?: RunTexts;
  owned?: string[];
  preferredOf?: string[];
  tier?: number;
  state?: number | null;
  stateName?: string | null;
  /** the node's roles by kind (VM, File Server, ...) */
  kinds?: { label: string; count: number; t?: RunTexts }[];
  /** set by an admin's fixed order for the cluster */
  fixed?: boolean;
  /** what a run does with the node: install, restart only, not touched (nothing to install, no restart pending), unknown */
  touch?: "install" | "restart_only" | "untouched" | "unknown";
  /** whether the run may restart the node: false only when known not to (not touched, values fresh) */
  restarts?: boolean;
  updates?: string[] | null;
  /** C8-10: the node's waiting installations the run would let through, where each comes from (its job, its patch
   *  deployment), what it installs and what its hand-out leaves out on the node */
  installs?: PlannedInstall[] | null;
  /** C8-10: approved updates no installation waits for - no run installs them */
  approvedNotWaiting?: string[] | null;
  /** updates that are installed and only wait for the node's restart: no run and no deployment installs them again */
  installedWaiting?: string[] | null;
  /** Windows waits for a restart on the node: no cumulative update goes in before it */
  restartFirst?: boolean | null;
  restartPending?: boolean | null;
  build?: string | null;
  /** R3-4 (confirmed plans): how long the node's turn takes at most and how long its windows stay open from now */
  turn?: PlannedTurn;
}

/** C8-10: one waiting installation of a node */
export interface PlannedInstall {
  instance: string; status: string; kind: string; job: string; jobId: string;
  deployment: { id: string; name: string } | null; updates: string[]; leftOut: string[];
  /** it stays waiting: the node must restart before a cumulative update goes in */
  afterRestart?: boolean;
}

/** R3-4: the estimate of a node's turn - measured (longest turn on this cluster + max(25 %, 5 min)) or limits (none
 *  measured yet: the sum of the steps' time limits); windowLeft: seconds its windows stay open from now (null: closed) */
export interface PlannedTurn {
  seconds: number; source: "measured" | "limits"; measured: number | null; margin: number; limits: number; text: string;
  /** in seconds, part of the time: the scripts' limits (0: none); after the last node the roles to their first preferred owner */
  scripts?: number; rebalance?: number | null;
  windowLeft: number | null; fitsNow: boolean;
}

/** Why a run may not start: code (texts in the locales: clusterRuns.refusal.<code>), message (English, from the server) */
export interface Refusal { code: string; message: string; node?: string; runId?: string; t?: RunTexts; [key: string]: unknown }

/** A cluster that runs on this one (guest: its nodes are VMs here) or this one on it (host) */
export interface RelatedCluster {
  relation: "guest" | "host"; clusterId: string; name: string | null; nodes: string[] | null; note?: string;
  /** a guest cluster's nodes that move live during the run (their host is drained) and those that do not (C6-2);
   *  both missing: a run stored before round 6 (every node moves) */
  moving?: string[]; staying?: string[]; hosts?: Record<string, string | null>;
  activeRun?: { id: string; mode: RunMode; state: RunState } | null;
}

/** Whether a node's running VMs fit on the others when it is drained (true fits, false does not, null unknown) */
export interface NodeCapacity {
  node: string; ok: boolean | null; value: string; t?: RunTexts;
  /** where each running VM role would go (the click on the capacity) */
  moves?: { vm: string; mb: number; to: string | null; estimated?: boolean }[];
  /** the free memory each other node keeps after taking them */
  keeps?: { node: string; freeMb: number }[];
  /** running VMs that are no cluster role: not moved, down with the restart */
  down?: { vm: string; stopAction: string; mb: number | null }[];
}

/** A kind of role and how it moves when its node is drained */
export interface RoleType {
  key: string; label: string; move: string; how: string; checks: string; needsOk: boolean; count: number; roles: string[];
  t?: RunTexts;
}

/** A running VM that is no cluster role: the restart stops it (its stop action). `affected` false: its node is known not
 *  to restart (nothing to install, no restart pending) - no OK is needed; missing (an older server): affected */
export interface LocalVm {
  node: string; vm: string; stopAction: number | null; stopActionName: string; mb: number | null;
  affected?: boolean; note?: string | null;
}

/** The admin's OK given at the start: "node/vm" (short node name, lower case) and role names (lower case) */
/** drivers (R3-3): the nodes whose driver, firmware or unknown-kind updates the admin OKs */
export interface RunAccept { vms: string[]; roles: string[]; drivers: string[] }

/** R3-3: a node's updates that need the admin's OK in a confirmed run */
export interface DriverOk {
  node: string; accept: string; updates: { kb: string; title: string | null; kind: "driver" | "firmware" | "unknown" }[];
}

/** Q2: a role that needs the admin's OK and what this run can do to it: drained - its node may be drained (it moves off
 *  and back); rebalance - its node is not touched, the last step would move it to `first`; stays - no step moves it */
export interface RoleOk {
  role: string; kind: string; how: string; owner: string; fate: "drained" | "rebalance" | "stays"; first: string | null; accept: string;
  t?: RunTexts;
}

export interface RunPlan {
  clusterId: string; cluster: string | null; s2d: boolean | null; mode: RunMode;
  order: PlannedNode[]; refusals: Refusal[]; canStart: boolean;
  activeRun: { id: string; mode: RunMode; state: RunState; startedAt: string; startedBy: string } | null;
  inventoryAt: string | null;
  settings: { nodeMinutes: number; maintenanceWaitSeconds: number; healthWaitMinutes: number };
  related: RelatedCluster[]; capacity: NodeCapacity[];
  hyperV?: boolean; hyperVState?: "yes" | "no" | "unknown"; roleTypes?: RoleType[]; localVms?: LocalVm[]; accept?: RunAccept; driverOks?: DriverOk[]; fixedOrder?: string[] | null;
  /** missing: a server before round 7 (the roles are listed by kind) */
  roleOks?: RoleOk[];
  nothingToDo?: boolean;
  /** a staged run: how many nodes install at the same time */
  stage?: StageLimit | null;
}

/** The key the server expects for a VM's OK: short node name / VM name, lower case */
export function acceptKey(node: string, vm: string): string {
  return `${node.split(".")[0].toLowerCase()}/${vm.trim().toLowerCase()}`;
}

export interface RunCheck { id: string; label: string; reads: string; value: string; expected: string; ok: boolean | null; t?: RunTexts }

export interface RunStep {
  step: string; attempt?: number; at?: string;
  action?: string; command?: string | null; checks?: RunCheck[]; decision?: string; reason?: string; details?: string[] | null;
  /** the node is not touched (nothing to install, no restart pending): the step is skipped */
  untouched?: boolean | null;
  t?: RunTexts;
  /** C6-3: what the skipped step would move were the node touched (drain moves, failback) - shown collapsed */
  ifTouched?: { details?: string[] | null; checks?: RunCheck[] | null; t?: RunTexts } | null;
}

export interface NodeReport {
  at: string; result: string; message: string; durationMs: number | null; t?: RunTexts;
  detail: { readAt?: string; readMs?: number; planMs?: number; cpuMs?: number; partMs?: Record<string, number>;
            /** the agent's CPU time as shown ("<16 ms" below one Windows clock tick); untouched: not touched at all */
            cpuText?: string; untouched?: boolean | null;
            /** C5-4: the read's own queries' CPU (cpuText counts the whole agent process) and each query's cost */
            queryCpuMs?: number | null; queryCpuText?: string | null;
            queries?: { query: string; rows: number | null; ms: number | null; cpuMs: number | null; error: string | null }[] | null;
            agentVersion?: string | null; stopStep?: string | null; stopReason?: string | null; t?: RunTexts };
}

/** What a step of a confirmed run found and did (agent: cluster_step_result) */
export interface StateSummary {
  nodes?: string; rolesOnTarget?: string | number | null; targetDisks?: string | null; storage?: string | null; readAt?: string;
  /** C7-1: the codes of nodes, rolesOnTarget, targetDisks, storage */
  t?: RunTexts;
}

export interface StepDone {
  result?: string; reason?: string; command?: string | null; exitCode?: number | null; output?: string | null;
  checks?: RunCheck[]; doneValue?: string | null; before?: StateSummary | null; after?: StateSummary | null;
  manualContinue?: string[]; manualRollback?: string[]; durationMs?: number | null;
  /** the command's error output (stderr), apart from its output */
  error?: string | null;
  /** wait_healthy: each read with its value */
  reads?: string[] | null;
  /** update_check: each value before -> after (build, installed, pending restart, the scan) */
  updateValues?: string[] | null;
  /** a node with nothing to install and no restart pending: none of its steps ran */
  untouched?: boolean | null;
  /** drain: the roles it moved off the node (the failback moves exactly these back); null: not known */
  drained?: { name: string; type: number; core: boolean; state: number | null }[] | null;
  /** install: what it let through (KB IDs, else the job's name) */
  updates?: string[];
  /** C7-1: the codes of reason, doneValue, reads, updateValues */
  t?: RunTexts;
}

/** A guest cluster's nodes as its agents last reported them (its nodes are VMs on the run's cluster) */
export interface GuestNodes {
  clusterId: string; name: string | null; readAt: string | null; ok: boolean;
  nodes: { name: string; state: number | null; stateName: string | null }[];
}

/** A confirmed run's record per node: each click (kind confirm) and each step's result (kind step_result) */
export interface RunResult {
  kind: "confirm" | "step_result" | "install" | "outage"; step: string; attempt?: number; at: string; result: string | null;
  message: string | null; by: string | null; durationMs: number | null; detail?: StepDone; t?: RunTexts;
}

/** What the server says of a node in a confirmed or automatic run (backend/cluster_run_nodes.py: the only place that works it
 *  out); shown by lib/run-node-status.ts */
export interface RunNodeStatus {
  code: "waiting" | "working" | "waiting_for_you" | "on_hold" | "window" | "staged" | "done" | "nothing_to_do" | "failed" | "stopped"
    | "skipped" | "not_reached";
  step?: string | null; phase?: string | null; since?: string | null; endedAt?: string | null;
  /** how long the run worked on the node, without its waits */
  seconds?: number | null;
  updates?: string[]; build?: string | null; restarted?: boolean; nothingInstalled?: boolean;
  /** the kill switch is off again, the run waits for a person (waiting_for_you) */
  held?: boolean;
  /** staged: the run ended before the restart; failed: the run went on with the next node */
  ended?: boolean; wentOn?: boolean;
  reason?: string | null; t?: RunTexts;
}

/** How many nodes are through: installed (a staged run's first part), restarted (its second), or done */
export interface RunProgress { part: "install" | "restart" | "turn"; count: number; done: number; nothing: number; failed: number }

/** GET /clusters/{id}/run-nodes: the active run, else the newest one (never a pretend run) */
export interface ClusterRunNodes {
  run: { id: string; mode: RunMode; state: RunState; outcome: string | null; startedAt: string; finishedAt: string | null } | null;
  progress: RunProgress | null; nodes: { position: number; name: string; nodeId: string | null; status: RunNodeStatus }[];
}

export interface RunNode extends PlannedNode { report: NodeReport | null; steps: RunStep[]; results?: RunResult[]; status?: RunNodeStatus | null }

/** The step a confirmed run waits for, with the fresh check the agent just made */
/** How many nodes of a staged run install at the same time: limit (0: all) is what counts, from the cluster's own number, else
 *  the global one; why: SQL Server, always one */
export interface StageLimit { limit: number; cluster: number | null; global: number; why?: "sql_role" | "sql_update" }

/** A node before the one click for all nodes: what would be installed (state waiting), or what became of it already */
export interface StageListed { nodeId: string; name: string; position: number; state: "waiting" | "installing" | "installed" | "failed" | "nothing"; updates: string[] }

/** A staged run in which the nodes install at the same time: every node's part, and what holds further installations now */
export interface RunStage {
  limit: number; why: "sql_role" | "sql_update" | null; nodes: (StageListed & { reason: string | null })[]; watch: { text: string; t?: RunTexts }[];
}

/** The steps of the whole cluster (no single node) */
export const CLUSTER_STEPS = ["stage_install_all", "stage_health_all"];

export interface RunWaiting { position: number; node: string; step: string; at: string; preview: (RunStep & { nodes?: StageListed[]; limitWhy?: StageLimit["why"] | null }) | null }

export interface StopDetail { node?: string; nodeId?: string; position?: number; step?: string | null;
  manualContinue?: string[]; manualRollback?: string[] }

/** A run the kill switch asked to wait: who, when, why; since: since when it waits (null: after its running step); the
 *  emptied node (its roles run on the others); whether a switch is still on (only with GET /cluster-runs/{id}) */
export interface RunHeld {
  by: string | null; at: string | null; reason: string | null; scope: "cluster" | "global" | null; since: string | null;
  emptied: string | null; switchOn?: boolean; switchScope?: "cluster" | "global";
}

/** A staged run between its installations and its first restart: since when, the OK, what the last checks found (each with
 *  its code in t), the node being checked now, the nodes that need their restart */
export interface RestartWait {
  since: string | null; ok: { by: string | null; at: string } | null; waiting: boolean; checkedAt?: string | null; checking: string | null;
  problems: { node: string; text: string; t?: RunTexts }[]; nodes: string[];
}

/** PUT .../kill-switch: the runs it holds (held false: after the step that runs now) */
export interface KillAnswer { on: boolean; runsHeld: { id: string; cluster: string | null; held: boolean; node: string | null; emptied: string | null }[] }

/** GET /clusters/{id}/run-settings: the kill switches */
export interface KillState { on: boolean; reason: string | null; by: string | null; at: string | null }

/** A script's length and SHA-256 (the text only through GET /clusters/{id}/scripts, for settings:write) */
export interface ScriptDigest { length: number; sha256: string }

/** GET /clusters/{id}/run-settings: kill switches, automatic runs and the scripts */
export interface ClusterRunSettings {
  global: KillState; cluster: KillState;
  auto: { on: boolean; by: string | null; at: string | null; offReason: string | null; t?: RunTexts;
    /** the kill switch paused them: none starts by itself until someone lets them */
    paused?: { by: string | null; at: string | null; reason: string | null } | null;
    /** they install first and wait for an OK to restart */
    staged?: boolean;
    /** due in the last hour, but not started: why */
    blocked?: { at: string | null; refusals: Refusal[] } | null };
  confirmedRuns: number; confirmedRunsRequired: number;
  stageLimit?: StageLimit;
  scripts: { pre: ScriptDigest | null; post: ScriptDigest | null; by: string | null; at: string | null };
}

/** GET /settings/cluster-runs */
export interface RunAdminSettings {
  confirmedRunsRequired: number; stageLimit?: number; timeouts: Record<string, number>; healthWait: Record<string, number>;
  defaults: { confirmedRunsRequired: number; timeouts: Record<string, number>; healthWait: Record<string, number> };
  effectiveTimeouts: Record<string, number>; effectiveHealthWait: Record<string, number>;
}

/** "Wait until the cluster is healthy": its settings with their limits (as the server checks them) */
export const HEALTH_WAIT_KEYS: { key: string; min: number; max: number }[] = [
  { key: "minWaitSeconds", min: 0, max: 3600 }, { key: "healthyReads", min: 1, max: 20 },
  { key: "readIntervalSeconds", min: 5, max: 600 }, { key: "stuckMinutes", min: 1, max: 600 },
];

/** The time limits in the order of a run */
export const TIMEOUT_KEYS = ["preview", "confirm", "pre_script", "drain", "maintenance_on", "install", "restart", "maintenance_off",
  "resume", "wait_healthy", "update_check", "failback", "post_script", "rebalance"] as const;

export interface ClusterRunSummary {
  id: string; clusterId: string; cluster: string | null; mode: RunMode; state: RunState; outcome: string | null;
  reason: string | null; startedBy: string; startedAt: string; finishedAt: string | null; position: number | null;
  stopRequestedAt: string | null; stopRequestedBy: string | null; nodes?: number;
  settings?: { when?: RunWhen; whenReason?: string; staged?: boolean };
  held?: RunHeld | null;
  restartWait?: RestartWait | null;
  /** the reason's code (null: English only) */
  t?: RunTexts;
}

export interface ClusterRun extends ClusterRunSummary {
  s2d: boolean | null; plan: PlannedNode[]; nodes: never; eventCount: number; currentStep: string | null;
  stepDeadline: string | null; stopReason: string | null;
  /** refusal: what a staged run would refuse before it starts (a pretend run records it) */
  wouldStop: { node: string; position: number; step: string; reason: string | null; t?: RunTexts; refusal?: Refusal }[];
  settings: Record<string, unknown> & { when?: RunWhen; whenReason?: string; staged?: boolean; stage?: { limit: number }; related?: RelatedCluster[]; accept?: RunAccept };
  phase: "preview" | "confirm" | "execute" | "boot_wait" | "storage_wait" | "window" | "held" | "restart_ok" | "restart_check" | "stage_read" | null;
  stage?: RunStage | null;
  confirmedBy: string | null; stopDetail: StopDetail | null; waiting?: RunWaiting | null;
  /** R3-4: paused for the node's maintenance window - why (English, from the server) */
  windowWait?: { position: number | null; node: string | null; step: string | null; at: string | null; message: string | null;
    t?: RunTexts } | null;
  guests?: GuestNodes[];
  eventReads?: EventRead[];
  drainState?: DrainState | null;
}

/** An event of a node's own log; hint: a key of clusterRuns.moveHints */
export interface NodeEvent {
  id: number; time: string; log?: string | null; provider?: string | null; recordId?: number | null; level?: number | null;
  text: string | null; about?: string | null; hint?: string | null;
}

/** What one node's logs said: "moves" after a role did not move, "watch" between the steps (only what matters) */
export interface EventRead {
  purpose: "watch" | "moves"; position: number | null; step: string; node: string; nodeId: string | null;
  state: "waiting" | "read" | "failed" | "skipped"; reasonCode: string | null; reason: string | null; at: string | null;
  truncated: boolean | null; events: NodeEvent[] | null;
}

/** What is still on the node while Windows drains it, as its agent saw it last */
export interface DrainState {
  at: string; roles: { name: string; type: number | null }[];
  resources: { name: string; type: string | null; role: string | null; state: number }[];
}

export type ClusterRunDetail = Omit<ClusterRun, "nodes"> & { nodes: RunNode[]; progress?: RunProgress | null };

export interface TimelineEvent {
  id: number; at: string; nodeId: string | null; node: string | null; position: number | null; step: string | null;
  attempt: number; kind: string; result: string | null; message: string | null; durationMs: number | null; by: string | null;
  t?: RunTexts;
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
  if (["would_complete", "would_do", "completed", "ok", "finished", "done", "confirmed", "nothing_to_do"].includes(value)) return "good";
  if (["failed", "timeout", "refused"].includes(value)) return "bad";
  if (["would_stop", "stopped", "stopping", "waiting_for_confirmation", "retry"].includes(value)) return "warn";
  return undefined;
}

export const STEP_KEYS = ["precheck", "stage_install", "stage_health", "stage_install_all", "stage_health_all", "pre_script", "drain", "maintenance_on", "install", "restart",
  "maintenance_off", "resume", "wait_healthy", "update_check", "failback", "post_script", "rebalance"] as const;
