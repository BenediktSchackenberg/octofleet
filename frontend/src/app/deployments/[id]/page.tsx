"use client";
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, use } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { FavoriteButton } from "@/components/FavoriteButton";
import { DEPLOYMENT_STATE_TEXT } from "@/components/deployment-state";
import {
  CLUSTER_WAIT_REASON, canInstallNow, ClusterInstallWaitLine, ForcedInstallNote, InstallNowButton, forcedOf, type ClusterInstallWait,
} from "@/components/cluster-install-wait";
import { CheckCircle, XCircle, Clock, RefreshCw, Pause, Play, Trash2, ArrowLeft, Download, Package, Rocket, Server } from "lucide-react";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { explainExitCode, useErrorCodes } from "@/lib/error-codes";
import { useAuth } from "@/lib/auth-context";
import { BusyButton } from "@/components/ui/busy-button";



interface NodeStatus {
  id: string;
  node_id: string;
  node_name: string;
  hostname: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  exit_code: number | null;
  error_message: string | null;
  attempts: number;
  /** cluster_maintenance_window: the node is a cluster node whose install waits for its maintenance window */
  waiting_reason?: string | null;
  waiting_detail?: ClusterInstallWait | null;
  /** an admin started it outside a maintenance window */
  forced_by?: string | null;
  forced_reason?: string | null;
}

interface Deployment {
  id: string;
  name: string;
  description: string | null;
  package_name: string;
  package_version: string;
  target_type: string;
  target_id: string | null;
  mode: string;
  status: string;
  scheduled_start: string | null;
  scheduled_end: string | null;
  maintenance_window_only: boolean;
  created_at: string;
  updated_at: string;
  nodes: NodeStatus[];
}

/** The states with a name (deploymentsPage.status.<state>); others are shown as the server sends them */
const STATES = ["pending", "downloading", "installing", "success", "failed", "skipped", "active", "paused", "completed", "cancelled"];
const MODES = ["required", "available", "uninstall"];
const TARGETS: Record<string, string> = { all: "createDeployment.targetAll", group: "createDeployment.targetGroup", node: "createDeployment.targetNode" };

const statusIcons: Record<string, any> = {
  pending: Clock,
  downloading: Download,
  installing: Package,
  success: CheckCircle,
  failed: XCircle,
  skipped: Clock,
};

export default function DeploymentDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const codes = useErrorCodes();
  const { id } = use(params);
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("deployments:write");
  // Deployment and node states; unknown values are shown as sent by the server
  const statusLabel = (status: string) => (STATES.includes(status) ? t(`deploymentsPage.status.${status}`) : status);
  const router = useRouter();
  const [deployment, setDeployment] = useState<Deployment | null>(null);
  const [loading, setLoading] = useState(true);
  const [autoRefresh, setAutoRefresh] = useState(true);

  async function fetchDeployment() {
    try {
      const res = await apiClient.get<Deployment>(`/deployments/${id}`, { showErrorToast: false });
      if (res) {
        setDeployment(res);
      }
    } catch (e) {
      console.error("Failed to fetch deployment:", e);
    } finally {
      setLoading(false);
    }
  }

  async function toggleStatus() {
    if (!deployment) return;
    const newStatus = deployment.status === "active" ? "paused" : "active";
    await apiClient.patch(`/deployments/${id}`, { status: newStatus }, { showErrorToast: false });
    fetchDeployment();
  }

  async function cancelDeployment() {
    await apiClient.patch(`/deployments/${id}`, { status: "cancelled" }, { showErrorToast: false });
    fetchDeployment();
  }

  async function deleteDeployment() {
    if (!(await confirm({ title: t("deploymentDetail.deleteConfirm", { name: deployment?.name ?? id }),
      confirmLabel: t("common.delete"), tone: "danger", testId: "deployment-delete-confirm" }))) return;
    await apiClient.delete(`/deployments/${id}`, { showErrorToast: false });
    router.push("/deployments");
  }

  useEffect(() => {
    fetchDeployment();
  }, [id]);

  useEffect(() => {
    if (!autoRefresh || !deployment || deployment.status === "completed" || deployment.status === "cancelled") return;
    const interval = setInterval(fetchDeployment, 10000);
    return () => clearInterval(interval);
  }, [autoRefresh, deployment?.status]);

  const backLink = (
    <Link href="/deployments" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("deploymentsPage.title")}
    </Link>
  );

  if (loading) {
    return <div className="p-6 space-y-2">{backLink}<p className="text-sm text-muted-foreground">{t("common.loading")}</p></div>;
  }

  if (!deployment) {
    return (
      <div className="p-6 space-y-2">
        {backLink}
        <h1 className="text-2xl font-semibold">{t("deploymentDetail.notFound")}</h1>
      </div>
    );
  }

  const successCount = deployment.nodes.filter((n) => n.status === "success").length;
  const failedCount = deployment.nodes.filter((n) => n.status === "failed").length;
  const pendingCount = deployment.nodes.filter((n) => n.status === "pending").length;
  const inProgressCount = deployment.nodes.filter((n) => ["downloading", "installing"].includes(n.status)).length;

  return (
    <div className="p-6">
      {dialog}
      <div className="max-w-7xl space-y-10">
        <div>
          {backLink}
          {/* Header: name, favourite and state on one line; the actions on the right, Delete in red and last */}
          <div className="mt-2 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <h1 className="text-2xl font-semibold min-w-0 wrap-break-word">{deployment.name}</h1>
                <FavoriteButton
                  type="deployment"
                  id={deployment.id}
                  label={deployment.name}
                  href={`/deployments/${deployment.id}`}
                />
                <span className={`text-sm font-medium ${DEPLOYMENT_STATE_TEXT[deployment.status] ?? ""}`} data-testid="deployment-state">
                  {statusLabel(deployment.status)}
                </span>
              </div>
              <p className="mt-1 text-sm text-muted-foreground">
                {[`${deployment.package_name} ${deployment.package_version}`, deployment.description].filter(Boolean).join(" · ")}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <BusyButton variant="outline" size="sm" onAction={fetchDeployment}>
                <RefreshCw aria-hidden="true" />{t("common.refresh")}
              </BusyButton>
              {canWrite && (deployment.status === "active" || deployment.status === "paused") && (
                <Button variant="outline" size="sm" onClick={toggleStatus}>
                  {deployment.status === "active" ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
                  {deployment.status === "active" ? t("deploymentDetail.pause") : t("deploymentDetail.resume")}
                </Button>
              )}
              {canWrite && deployment.status === "active" && (
                <BusyButton variant="outline" size="sm" onAction={cancelDeployment}>
                  <XCircle aria-hidden="true" />{t("deploymentDetail.cancel")}
                </BusyButton>
              )}
              {canWrite && (
                <BusyButton variant="outline" size="sm" className="text-red-600 dark:text-red-500" onAction={deleteDeployment}>
                  <Trash2 aria-hidden="true" />{t("common.delete")}
                </BusyButton>
              )}
            </div>
          </div>
        </div>

        {/* The deployment's facts and its node counts, each once (they were tiles) */}
        <Section title={t("deploymentDetail.details")} icon={Rocket}>
          <FactGroups>
            <FactGroup title={t("deploymentDetail.groups.deployment")} items={[
              [t("deploymentsPage.columns.package"), deployment.package_name],
              [t("deploymentDetail.facts.version"), <span className="font-mono">{deployment.package_version}</span>],
              [t("deploymentsPage.columns.mode"), MODES.includes(deployment.mode) ? t(`deploymentsPage.mode.${deployment.mode}`) : deployment.mode],
              [t("deploymentDetail.facts.target"), TARGETS[deployment.target_type] ? t(TARGETS[deployment.target_type]) : deployment.target_type],
              [t("deploymentDetail.facts.scheduledStart"), deployment.scheduled_start ? formatDateTime(deployment.scheduled_start) : null],
              [t("deploymentDetail.facts.scheduledEnd"), deployment.scheduled_end ? formatDateTime(deployment.scheduled_end) : null],
              [t("deploymentDetail.facts.maintenanceWindowOnly"), deployment.maintenance_window_only ? t("common.yes") : t("common.no")],
              [t("deploymentsPage.columns.created"), formatDateTime(deployment.created_at)],
              [t("deploymentDetail.facts.updated"), deployment.updated_at ? formatDateTime(deployment.updated_at) : null],
            ]} />
            <FactGroup title={t("deploymentDetail.groups.nodes")} items={[
              [t("deploymentDetail.facts.total"), String(deployment.nodes.length)],
              [t("deploymentDetail.succeeded"), <span className={successCount > 0 ? "text-green-600 dark:text-green-500" : ""}>{successCount}</span>],
              [t("deploymentsPage.cards.failed"), <span className={failedCount > 0 ? "text-red-600 dark:text-red-500" : ""}>{failedCount}</span>],
              [t("deploymentsPage.cards.pending"), String(pendingCount)],
              [t("deploymentDetail.facts.inProgress"), <span className={inProgressCount > 0 ? "text-blue-600 dark:text-blue-400" : ""}>{inProgressCount}</span>],
            ]} />
          </FactGroups>
        </Section>

        <Section title={t("deploymentDetail.nodeStatus")} icon={Server}>
          <p className="-mt-1 mb-3 text-sm text-muted-foreground">{t("deploymentDetail.nodeStatusText")}</p>
          {deployment.nodes.length === 0 ? (
            <p className="border-t py-3 text-sm text-muted-foreground">{t("deploymentDetail.noNodes")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("deploymentDetail.columns.hostname")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                  <TableHead className="text-right">{t("deploymentDetail.columns.attempts")}</TableHead>
                  <TableHead>{t("deploymentDetail.columns.started")}</TableHead>
                  <TableHead>{t("deploymentDetail.columns.completed")}</TableHead>
                  <TableHead className="text-right">{t("deploymentDetail.columns.exitCode")}</TableHead>
                  <TableHead>{t("deploymentDetail.columns.error")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {deployment.nodes.map((n) => {
                  const Icon = statusIcons[n.status] || Clock;
                  return (
                    <TableRow key={n.id}>
                      <TableCell>
                        <Link href={`/nodes/${n.node_id}`} className="hover:underline">
                          {n.hostname || n.node_name}
                        </Link>
                      </TableCell>
                      <TableCell>
                        <span className={`inline-flex items-center gap-1 ${DEPLOYMENT_STATE_TEXT[n.status] ?? ""}`}>
                          <Icon className="size-3.5" aria-hidden="true" />
                          {statusLabel(n.status)}
                        </span>
                        {n.waiting_reason === CLUSTER_WAIT_REASON && n.waiting_detail && (
                          <div className="mt-0.5 flex flex-wrap items-center gap-2">
                            <ClusterInstallWaitLine detail={n.waiting_detail} />
                            {!forcedOf(n) && canInstallNow(n.waiting_detail) && (
                              <InstallNowButton nodeId={n.node_id} hostname={n.hostname} kind="deployment"
                                id={deployment.id} onDone={fetchDeployment} compact />
                            )}
                          </div>
                        )}
                        {forcedOf(n) && <div className="mt-0.5"><ForcedInstallNote forced={forcedOf(n)!} /></div>}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{n.attempts}</TableCell>
                      <TableCell className="text-muted-foreground">
                        {n.started_at ? formatDateTime(n.started_at) : "-"}
                      </TableCell>
                      <TableCell className="text-muted-foreground">
                        {n.completed_at ? formatDateTime(n.completed_at) : "-"}
                      </TableCell>
                      {/* an installer's exit code with what it means (1603, 1618, 3010, ...) */}
                      <TableCell className="text-right tabular-nums"
                        title={(() => { const e = n.exit_code ? explainExitCode(codes, n.exit_code) : null; return e ? `${e.symbol}: ${e.meaning}` : undefined; })()}>
                        {n.exit_code ?? "-"}
                      </TableCell>
                      <TableCell className={`max-w-xs truncate ${n.error_message ? "text-red-600 dark:text-red-500" : "text-muted-foreground"}`} title={n.error_message ?? undefined}>
                        {n.error_message || "-"}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </Section>
      </div>
    </div>
  );
}
