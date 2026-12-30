"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Clock, LoaderCircle, Zap } from "lucide-react";
import { toast } from "sonner";
import type { ClusterNode } from "@/components/reboot-dialog";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { BusyButton } from "@/components/ui/busy-button";

/** Installs on a failover cluster node happen only in one of its maintenance windows, one node of the cluster at a
 *  time (backend cluster_window). An install, uninstall or update that waits carries `waiting_reason`
 *  "cluster_maintenance_window" and this detail. */
export interface ClusterInstallWait {
  reason?: "cluster_maintenance_window";
  /** no_window: none applies to the node; window_closed: windows apply, none is open; cluster_busy: another node of
   *  the cluster installs; cluster_run: a cluster run is active (any mode) - only its node at its install step installs;
   *  cluster_run_node: a job that changes a node waits while a run of its cluster is active (R3-5: the whole cluster) */
  wait: "no_window" | "window_closed" | "cluster_busy" | "cluster_run" | "cluster_run_node" | "cluster_not_healthy" | "cluster_runs_only"
    /** every Windows node (backend pending_restart): no cumulative update while Windows waits for a restart, one Windows
     *  Update installation of a node at a time */
    | "restart_pending" | "install_running";
  /** cluster_not_healthy (C8-14): why - a node Paused/Down/draining, disks in maintenance, a storage job, a virtual
   *  disk not Healthy/OK, a part not read, or the last run failed/stopped after touching a node; as of the last read */
  problems?: ClusterHoldProblem[];
  as_of?: string | null;
  /** cluster_run_node: the run's current step */
  step?: string;
  cluster?: string | null;
  cluster_state?: "member" | "unknown";
  windows?: { id: string; name: string }[];
  busy_node?: string | null;
  run_id?: string | null;
}

/** C8-14: one reason the cluster's installs are held (backend cluster_window.health_problems) */
export interface ClusterHoldProblem {
  c: "unknown" | "s2d_unknown" | "node" | "draining" | "maintenance" | "jobs" | "virtual_disks" | "health_service" | "health_faults" | "run_left";
  part?: string; node?: string; state?: string; count?: number; jobs?: string; disks?: string; faults?: string;
  run_id?: string; step?: string | null; nodes?: string; at?: string | null;
}

/** "node LABN3 is Paused; 4 disks in maintenance; ..." - every problem in the user's language */
export function clusterHoldText(t: (key: string, params?: Record<string, string | number>) => string,
                                problems: ClusterHoldProblem[] | undefined): string {
  return (problems ?? []).map((p) => t(`clusterWindow.problem.${p.c}`, {
    part: p.part ?? "", node: p.node ?? "", state: p.state ?? "", count: p.count ?? 0, jobs: p.jobs ?? "",
    disks: p.disks ?? "", step: p.step ?? "", nodes: p.nodes ?? "", faults: p.faults ?? "",
    run: p.state === "stopped" ? t("clusterWindow.problem.stopped") : t("clusterWindow.problem.failed"),
  })).join("; ");
}

/** GET /nodes/{id}/reboot `install_window`: a cluster node's windows, whether one is open, its waiting installs */
export interface NodeInstallWindow {
  windows: { id: string; name: string; open: boolean }[];
  open: boolean;
  waiting: number;
}

export const CLUSTER_WAIT_REASON = "cluster_maintenance_window";

/** "Install now" skips a maintenance window only: it does not lift a pending restart or another installation of the node */
export const canInstallNow = (detail: ClusterInstallWait | null | undefined): boolean =>
  detail?.wait !== "restart_pending" && detail?.wait !== "install_running";

/** Where a window for a node is added (Settings -> Maintenance windows) */
export const MAINTENANCE_WINDOWS_PAGE = "/settings/maintenance-windows";

const tone = "text-amber-700 dark:text-amber-400";

function AddWindowLink() {
  const { t } = useI18n();
  return (
    <Link href={MAINTENANCE_WINDOWS_PAGE} className="font-medium underline underline-offset-2"
      data-testid="cluster-install-add-window">
      {t("clusterWindow.addWindow")}
    </Link>
  );
}

/** "Waiting: cluster node - installs only in a maintenance window, none applies to this node" (with the link to add
 *  one), "... none is open now (Night)" or "Waiting: another node of cluster X is installing (NODE-B) - one node at a
 *  time". `compact`: without the link, for a table cell (the text is the title). */
export function ClusterInstallWaitLine({ detail, compact = false }: { detail: ClusterInstallWait; compact?: boolean }) {
  const { t } = useI18n();
  const names = (detail.windows ?? []).map((w) => w.name).join(", ");
  const text = detail.wait === "restart_pending" ? t("clusterWindow.wait.restartPending")
    : detail.wait === "install_running" ? t("clusterWindow.wait.installRunning")
    : detail.wait === "cluster_runs_only"
    ? t("clusterWindow.wait.runsOnly", { cluster: detail.cluster ?? "" })
    : detail.wait === "cluster_not_healthy"
    ? t("clusterWindow.wait.notHealthy", { cluster: detail.cluster ?? "", problems: clusterHoldText(t, detail.problems) })
    : detail.wait === "cluster_run_node"
    ? t("clusterWindow.wait.runNode", { cluster: detail.cluster ?? "" })
    : detail.wait === "cluster_run"
    ? t("clusterWindow.wait.run", { cluster: detail.cluster ?? "" })
    : detail.wait === "cluster_busy"
    ? t("clusterWindow.wait.busy", { cluster: detail.cluster ?? "", node: detail.busy_node ?? "" })
    : detail.wait === "window_closed"
      ? t("clusterWindow.wait.closed", { windows: names })
      : t("clusterWindow.wait.none");
  return (
    <span className={`${compact ? "flex max-w-full" : "inline-flex flex-wrap"} min-w-0 items-center gap-x-1 text-xs ${tone}`}
      role="status" title={text} data-testid="cluster-install-wait" data-wait={detail.wait}>
      <Clock className="size-3.5 shrink-0" aria-hidden="true" />
      <span className={compact ? "min-w-0 truncate" : undefined}>{text}</span>
      {!compact && detail.wait === "no_window" && <> - <AddWindowLink /></>}
    </span>
  );
}

/** The node page's line under the cluster line: no window applies (the waiting text and the link), or the windows the
 *  node's installs wait for, and how many wait */
export function NodeInstallWindowLine({ state, nodeId, hostname, onDone }: {
  state: NodeInstallWindow;
  /** with the node: "Install now" for an admin while installs wait (all waiting installs of the node) */
  nodeId?: string;
  hostname?: string;
  onDone?: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const installNow = nodeId && state.waiting > 0
    ? <InstallNowButton nodeId={nodeId} hostname={hostname} onDone={onDone} compact /> : null;
  if (!state.windows.length) {
    return (
      <span className={`inline-flex items-start gap-x-1 text-xs font-medium ${tone}`} role="status"
        data-testid="cluster-install-window" data-state="none">
        {/* the icon beside the text, which wraps as one paragraph (Install now at its end) */}
        <Clock className="mt-px size-3.5 shrink-0" aria-hidden="true" />
        <span>
          {state.waiting > 0 ? t("clusterWindow.wait.none") : t("clusterWindow.node.none")}
          {state.waiting > 0 && <> ({t("clusterWindow.node.waiting", { count: state.waiting })})</>}
          {" - "}<AddWindowLink />
          {installNow && <> {installNow}</>}
        </span>
      </span>
    );
  }
  const names = state.windows.map((w) => w.name + (w.open ? ` (${t("clusterWindow.node.openNow")})` : "")).join(", ");
  return (
    <span className="inline-flex items-start gap-x-1 text-xs text-muted-foreground" role="status"
      data-testid="cluster-install-window" data-state={state.open ? "open" : "closed"}>
      <Clock className="mt-px size-3.5 shrink-0" aria-hidden="true" />
      <span>
        {t("clusterWindow.node.windows", { windows: names })}
        {state.waiting > 0 && <> <span className={tone}>({t("clusterWindow.node.waiting", { count: state.waiting })})</span></>}
        {installNow && <> {installNow}</>}
      </span>
    </span>
  );
}

/** An admin started the install outside a maintenance window (POST /nodes/{id}/install-window/force): the run's,
 *  Auto-Fix job's or deployment status's `forced_by` / `forced_reason`, the fleet installation's `forced` */
export interface InstallForced {
  by: string;
  reason?: string | null;
  at?: string | null;
}

/** "Started outside a maintenance window by admin: <reason>" */
export function ForcedInstallNote({ forced }: { forced: InstallForced }) {
  const { t } = useI18n();
  const text = t("clusterWindow.force.started", { user: forced.by, reason: forced.reason ?? "" });
  return (
    <span className="inline-flex min-w-0 items-center gap-x-1 text-xs text-muted-foreground" title={text}
      data-testid="cluster-install-forced">
      <Zap className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="min-w-0">{text}</span>
    </span>
  );
}

/** The forced fields of an item as the API returns them (null when nobody started it outside a window) */
export function forcedOf(item: { forced_by?: string | null; forced_reason?: string | null; forced_at?: string | null }): InstallForced | null {
  return item.forced_by ? { by: item.forced_by, reason: item.forced_reason ?? null, at: item.forced_at ?? null } : null;
}

interface ForceResult {
  cluster: { name: string | null; nodes: number; s2d: boolean | null };
  busy_node: string | null;
  forced: { kind: string; id: string }[];
  unchanged: { kind: string; id: string; status: string }[];
}

/** Admins only: "Install now" on a waiting install of a cluster node - one install (`kind` and `id`: a job run or job,
 *  an Auto-Fix job, a deployment) or, without them, every waiting install of the node. The dialog names the node and its
 *  cluster, says that the node is not restarted and that it still waits for another node of the cluster that installs,
 *  and asks for a reason (audited). Others do not see it (the server answers 403). */
export function InstallNowButton({ nodeId, hostname, kind, id, onDone, compact = false }: {
  /** the node's UUID or agent ID */
  nodeId: string;
  hostname?: string | null;
  kind?: "job_instance" | "remediation_job" | "deployment";
  id?: string | number;
  onDone?: () => void | Promise<void>;
  compact?: boolean;
}) {
  const { t } = useI18n();
  const { isAdmin } = useAuth();
  const [open, setOpen] = useState(false);
  const [cluster, setCluster] = useState<ClusterNode | null>(null);
  const [name, setName] = useState<string | null>(hostname ?? null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    apiClient.get<{ cluster?: ClusterNode | null }>(`/nodes/${encodeURIComponent(nodeId)}/reboot`, { showErrorToast: false })
      .then((res) => { if (alive) setCluster(res?.cluster ?? null); });
    if (!hostname) {
      apiClient.get<{ hostname?: string }>(`/nodes/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
        .then((res) => { if (alive && res?.hostname) setName(res.hostname); });
    }
    return () => { alive = false; };
  }, [open, nodeId, hostname]);

  if (!isAdmin()) return null;

  const node = name ?? hostname ?? nodeId;
  const s2d = cluster?.s2d === true ? t("clusterWindow.force.yes") : cluster?.s2d === false ? t("clusterWindow.force.no")
    : t("clusterWindow.force.unknown");
  const intro = cluster?.name
    ? t("clusterWindow.force.intro", { node, cluster: cluster.name, count: cluster.nodes.length, s2d })
    : t("clusterWindow.force.introUnknown", { node });

  async function submit() {
    setBusy(true);
    try {
      const res = await apiClient.request<ForceResult>(`/nodes/${encodeURIComponent(nodeId)}/install-window/force`, {
        method: "POST", headers: { "Content-Type": "application/json" }, showErrorToast: false,
        body: JSON.stringify({ reason: reason.trim(), ...(kind && id != null ? { kind, id: String(id) } : {}) }),
      });
      if (!res.ok || !res.data) {
        toast.error(t("clusterWindow.force.failed"), { description: res.error ?? undefined });
        return;
      }
      if (!res.data.forced.length) {
        toast.info(t("clusterWindow.force.nothing", { node }));
      } else {
        toast.success(t("clusterWindow.force.done", { node, count: res.data.forced.length }), {
          description: res.data.busy_node ? t("clusterWindow.force.waitsFor", { node: res.data.busy_node }) : undefined,
        });
      }
      setOpen(false);
      setReason("");
      await onDone?.();
    } finally {
      setBusy(false);
    }
  }

  const label = kind ? t("clusterWindow.force.button") : t("clusterWindow.force.buttonAll");
  return (
    <>
      <Button size="sm" variant="outline" className={compact ? "h-6 px-2 text-xs" : "h-7 text-xs"}
        onClick={(e) => { e.stopPropagation(); setOpen(true); }} data-testid="cluster-install-now"
        title={t("clusterWindow.force.hint")}>
        <Zap aria-hidden="true" />{label}
      </Button>
      <Dialog open={open} onOpenChange={(v) => { if (!busy) setOpen(v); }}>
        <DialogContent onClick={(e) => e.stopPropagation()} data-testid="cluster-install-now-dialog">
          <DialogHeader>
            <DialogTitle>{kind ? t("clusterWindow.force.title", { node }) : t("clusterWindow.force.titleAll", { node })}</DialogTitle>
            <DialogDescription>{intro}</DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-sm">
            <p>{t("clusterWindow.force.body")}</p>
            <p className="text-muted-foreground">{t("clusterWindow.force.oneAtATime")}</p>
            <div className="space-y-1">
              <Label htmlFor="cluster-install-now-reason">{t("clusterWindow.force.reason")}</Label>
              <Textarea id="cluster-install-now-reason" value={reason} maxLength={500} rows={2}
                placeholder={t("clusterWindow.force.reasonPlaceholder")} onChange={(e) => setReason(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)} disabled={busy}>{t("common.cancel")}</Button>
            <BusyButton onAction={submit} disabled={busy || !reason.trim()} data-testid="cluster-install-now-confirm">
              {busy ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <Zap aria-hidden="true" />}
              {t("clusterWindow.force.confirm")}
            </BusyButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
