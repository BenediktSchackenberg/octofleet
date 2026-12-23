"use client";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Section } from "@/components/ui/facts";
import { Plus, Rocket, CheckCircle, XCircle, Clock, RefreshCw, Pause, Play, Database, Package, ChevronRight, Sparkles } from "lucide-react";
import { CreateDeploymentDialog } from "@/components/create-deployment-dialog";
import { PageHeader } from "@/components/ui/PageHeader";
import { DEPLOYMENT_STATE_TEXT } from "@/components/deployment-state";
import { useTabParam } from "@/hooks/useTabParam";
import { formatDate, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { BusyButton } from "@/components/ui/busy-button";



interface Deployment {
  id: string;
  name: string;
  description: string | null;
  package_name: string;
  package_version: string;
  target_type: string;
  mode: string;
  status: string;
  created_at: string;
  total_nodes: number;
  success_count: number;
  failed_count: number;
  pending_count: number;
  in_progress_count: number;
  /** cluster nodes whose install waits for their maintenance window */
  waiting_count?: number;
}

const MODES = ["required", "available", "uninstall"];
const STATUSES = ["pending", "active", "paused", "completed", "cancelled"];
const TABS = ["all", ...STATUSES] as const;

export default function DeploymentsPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("deployments:write");
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  // the state is the filter: one tab per state with its count, kept in the URL
  const [tab, setTab] = useTabParam<typeof TABS[number]>("all", TABS, "status");

  async function fetchDeployments() {
    try {
      const res = await apiClient.get<Deployment[]>(`/deployments`, { showErrorToast: false });
      if (res) {
        setDeployments(res);
      }
    } catch (e) {
      console.error("Failed to fetch deployments:", e);
    } finally {
      setLoading(false);
    }
  }

  async function toggleStatus(id: string, currentStatus: string) {
    const newStatus = currentStatus === "active" ? "paused" : "active";
    try {
      await apiClient.patch(`/deployments/${id}`, { status: newStatus }, { showErrorToast: false });
      fetchDeployments();
    } catch (e) {
      console.error("Failed to update deployment:", e);
    }
  }

  useEffect(() => {
    fetchDeployments();
  }, []);

  function getProgressBar(d: Deployment) {
    const total = d.total_nodes || 1;
    const successPct = (d.success_count / total) * 100;
    const failedPct = (d.failed_count / total) * 100;
    const inProgressPct = (d.in_progress_count / total) * 100;

    return (
      <div className="w-24 h-1.5 bg-muted rounded-full overflow-hidden flex">
        <div className="bg-green-500 h-full" style={{ width: `${successPct}%` }} />
        <div className="bg-blue-500 h-full" style={{ width: `${inProgressPct}%` }} />
        <div className="bg-red-500 h-full" style={{ width: `${failedPct}%` }} />
      </div>
    );
  }

  const statusLabel = (status: string) => (STATUSES.includes(status) ? t(`deploymentsPage.status.${status}`) : status);
  const count = (status: string) => deployments.filter((d) => d.status === status).length;
  const shown = tab === "all" ? deployments : deployments.filter((d) => d.status === tab);
  // the nodes of all deployments, once: one line below the header (they were tiles)
  const succeededNodes = deployments.reduce((sum, d) => sum + d.success_count, 0);
  const failedNodes = deployments.reduce((sum, d) => sum + d.failed_count, 0);
  const pendingNodes = deployments.reduce((sum, d) => sum + d.pending_count + d.in_progress_count, 0);

  return (
    <div className="p-6">
      <div className="max-w-7xl">
        <PageHeader
          title={t("deploymentsPage.title")}
          description={t("deploymentsPage.description")}
          icon={Rocket}
          actions={
            <>
              <BusyButton size="sm" variant="outline" onAction={fetchDeployments}>
                <RefreshCw aria-hidden="true" />{t("common.refresh")}
              </BusyButton>
              {canWrite && (
                <Button size="sm" onClick={() => setShowCreate(true)}>
                  <Plus aria-hidden="true" />{t("deploymentsPage.newDeployment")}
                </Button>
              )}
            </>
          }
        />

        {!loading && deployments.length > 0 && (
          <p className="-mt-3 mb-5 text-sm text-muted-foreground" data-testid="deployment-node-facts">
            {t("deploymentsPage.columns.nodes")}:{" "}
            <span className="text-green-600 dark:text-green-500">{t("deploymentsPage.nodeFacts.succeeded", { count: formatNumber(succeededNodes) })}</span>
            {" · "}
            <span className={failedNodes > 0 ? "text-red-600 dark:text-red-500" : ""}>{t("deploymentsPage.nodeFacts.failed", { count: formatNumber(failedNodes) })}</span>
            {" · "}
            {t("deploymentsPage.nodeFacts.pending", { count: formatNumber(pendingNodes) })}
          </p>
        )}

        <Tabs value={tab} onValueChange={setTab}>
          <TabsList variant="line" aria-label={t("common.status")}
            className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
            {TABS.map((s) => (
              <TabsTrigger key={s} value={s}>
                {s === "all" ? t("deploymentsPage.tabs.all") : statusLabel(s)}{" "}
                <span className="text-muted-foreground">{s === "all" ? deployments.length : count(s)}</span>
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <div className="mt-4">
          {loading ? (
            <p className="py-6 text-sm text-muted-foreground">{t("common.loading")}</p>
          ) : shown.length === 0 ? (
            // Empty is one line
            <p className="border-t py-3 text-sm text-muted-foreground" data-testid="deployments-empty">
              {tab === "all" ? t("deploymentsPage.empty") : t("deploymentsPage.emptyStatus", { status: statusLabel(tab) })}{" "}
              {tab === "all" && canWrite && (
                <button type="button" className="underline hover:text-foreground" onClick={() => setShowCreate(true)}>
                  {t("deploymentsPage.createFirst")}
                </button>
              )}
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("common.name")}</TableHead>
                  <TableHead>{t("deploymentsPage.columns.package")}</TableHead>
                  <TableHead>{t("deploymentsPage.columns.mode")}</TableHead>
                  <TableHead>{t("common.status")}</TableHead>
                  <TableHead>{t("deploymentsPage.columns.progress")}</TableHead>
                  <TableHead>{t("deploymentsPage.columns.nodes")}</TableHead>
                  <TableHead>{t("deploymentsPage.columns.created")}</TableHead>
                  <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell className="max-w-[320px]">
                      <Link href={`/deployments/${d.id}`} className="block truncate font-medium hover:underline" title={d.name}>
                        {d.name}
                      </Link>
                    </TableCell>
                    <TableCell>
                      {d.package_name} <span className="font-mono text-muted-foreground">{d.package_version}</span>
                    </TableCell>
                    <TableCell>{MODES.includes(d.mode) ? t(`deploymentsPage.mode.${d.mode}`) : d.mode}</TableCell>
                    <TableCell><span className={DEPLOYMENT_STATE_TEXT[d.status] ?? ""}>{statusLabel(d.status)}</span></TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        {getProgressBar(d)}
                        <span className="text-xs tabular-nums text-muted-foreground">
                          {d.success_count}/{d.total_nodes}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-1 text-sm tabular-nums">
                        <CheckCircle className="size-3.5 text-green-600 dark:text-green-500" aria-label={t("deploymentsPage.status.success")} /> {d.success_count}
                        <XCircle className="ml-2 size-3.5 text-red-600 dark:text-red-500" aria-label={t("deploymentsPage.status.failed")} /> {d.failed_count}
                        <Clock className="ml-2 size-3.5 text-muted-foreground" aria-label={t("deploymentsPage.status.pending")} /> {d.pending_count}
                        {(d.waiting_count ?? 0) > 0 && (
                          <span className="ml-2 text-xs text-amber-700 dark:text-amber-400" title={t("clusterWindow.countHint")}
                            data-testid="deployment-waiting-count">{t("clusterWindow.jobWaiting", { count: d.waiting_count ?? 0 })}</span>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {formatDate(d.created_at)}
                    </TableCell>
                    <TableCell className="text-right">
                      {canWrite && (d.status === "active" || d.status === "paused") && (
                        <Button
                          variant="outline"
                          size="icon-sm"
                          onClick={() => toggleStatus(d.id, d.status)}
                          title={d.status === "active" ? t("deploymentDetail.pause") : t("deploymentDetail.resume")}
                          aria-label={d.status === "active" ? t("deploymentDetail.pause") : t("deploymentDetail.resume")}
                        >
                          {d.status === "active" ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>

        {/* Special deployments: SQL Server has its own page; the other two are planned and stay visible as such */}
        <div className="mt-14">
          <Section title={t("deploymentsPage.special.title")} icon={Sparkles} testId="special-deployments">
            <div className="grid gap-x-10 gap-y-4 md:grid-cols-3">
              <Link href="/deployments/mssql" className="group border-t pt-3" data-testid="special-mssql">
                <div className="flex items-center gap-2 font-medium group-hover:underline">
                  <Database className="size-4 text-muted-foreground" aria-hidden="true" />
                  SQL Server{/* i18n-ignore */}
                  <ChevronRight className="size-4 text-muted-foreground" aria-hidden="true" />
                </div>
                <p className="mt-1 text-sm text-muted-foreground">
                  Express, Developer, Standard, Enterprise{/* i18n-ignore */}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">2019 · 2022 · 2025{/* i18n-ignore: product versions */}</p>
              </Link>

              <div className="border-t pt-3" aria-disabled="true" data-testid="special-smart-install">
                <div className="flex items-center gap-2 font-medium text-muted-foreground">
                  <Package className="size-4" aria-hidden="true" />
                  {t("deploymentsPage.special.smartInstall")}
                  <span className="rounded-md border px-1.5 py-0.5 text-xs font-normal">{t("deploymentsPage.special.soon")}</span>
                </div>
                <p className="mt-1 text-sm text-muted-foreground">{t("deploymentsPage.special.smartInstallText")}</p>
              </div>

              <div className="border-t pt-3" aria-disabled="true" data-testid="special-custom-scripts">
                <div className="flex items-center gap-2 font-medium text-muted-foreground">
                  <Rocket className="size-4" aria-hidden="true" />
                  {t("deploymentsPage.special.customScripts")}
                  <span className="rounded-md border px-1.5 py-0.5 text-xs font-normal">{t("deploymentsPage.special.soon")}</span>
                </div>
                <p className="mt-1 text-sm text-muted-foreground">{t("deploymentsPage.special.customScriptsText")}</p>
              </div>
            </div>
          </Section>
        </div>
      </div>

      <CreateDeploymentDialog
        open={showCreate}
        onOpenChange={setShowCreate}
        onCreated={fetchDeployments}
      />
    </div>
  );
}
