"use client";

import Link from "next/link";
import { Clock } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";

/** Installs on a failover cluster node happen only in one of its maintenance windows, one node of the cluster at a
 *  time (backend cluster_window). An install, uninstall or update that waits carries `waiting_reason`
 *  "cluster_maintenance_window" and this detail. */
export interface ClusterInstallWait {
  reason?: "cluster_maintenance_window";
  /** no_window: none applies to the node; window_closed: windows apply, none is open; cluster_busy: another node of
   *  the cluster installs */
  wait: "no_window" | "window_closed" | "cluster_busy";
  cluster?: string | null;
  cluster_state?: "member" | "unknown";
  windows?: { id: string; name: string }[];
  busy_node?: string | null;
}

/** GET /nodes/{id}/reboot `install_window`: a cluster node's windows, whether one is open, its waiting installs */
export interface NodeInstallWindow {
  windows: { id: string; name: string; open: boolean }[];
  open: boolean;
  waiting: number;
}

export const CLUSTER_WAIT_REASON = "cluster_maintenance_window";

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
  const text = detail.wait === "cluster_busy"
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
export function NodeInstallWindowLine({ state }: { state: NodeInstallWindow }) {
  const { t } = useI18n();
  if (!state.windows.length) {
    return (
      <span className={`inline-flex flex-wrap items-center gap-x-1 text-xs font-medium ${tone}`} role="status"
        data-testid="cluster-install-window" data-state="none">
        <Clock className="size-3.5 shrink-0" aria-hidden="true" />
        {state.waiting > 0 ? t("clusterWindow.wait.none") : t("clusterWindow.node.none")}
        {state.waiting > 0 && <span>({t("clusterWindow.node.waiting", { count: state.waiting })})</span>}
        <> - <AddWindowLink /></>
      </span>
    );
  }
  const names = state.windows.map((w) => w.name + (w.open ? ` (${t("clusterWindow.node.openNow")})` : "")).join(", ");
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1 text-xs text-muted-foreground" role="status"
      data-testid="cluster-install-window" data-state={state.open ? "open" : "closed"}>
      <Clock className="size-3.5 shrink-0" aria-hidden="true" />
      {t("clusterWindow.node.windows", { windows: names })}
      {state.waiting > 0 && <span className={tone}>({t("clusterWindow.node.waiting", { count: state.waiting })})</span>}
    </span>
  );
}
