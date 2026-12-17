"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { AlertTriangle, FlaskConical, Link2, ListOrdered, PlayCircle, X } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { useLiveReload } from "@/hooks/useLiveReload";
import { Section, StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fitTone, isActive, outcomeTone, type ClusterRunSummary, type Refusal, type RelatedCluster, type RunPlan } from "@/lib/cluster-runs";

type T = (k: string, p?: Record<string, string | number>) => string;
/** the newest runs on the cluster page; all of them on /clusters/<id>/runs */
const SECTION_RUNS = 5;

/** "Pretend run · finished · would stop" - the run's mode, state and outcome in words */
export function runStateText(t: T, run: { mode: string; state: string; outcome: string | null }): string {
  const parts = [t(`clusterRuns.mode.${run.mode}`), t(`clusterRuns.state.${run.state}`)];
  if (run.outcome && run.outcome !== run.state) parts.push(t(`clusterRuns.outcome.${run.outcome}`));
  return parts.join(" · ");
}

/** A refusal in the reader's language (the server's English message as its hover text) */
export function refusalText(t: T, r: Refusal): string {
  const values: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(r)) if (typeof v === "string" || typeof v === "number") values[k] = v;
  if (Array.isArray(r.roles)) values.roles = (r.roles as string[]).join(", ");
  const key = `clusterRuns.refusal.${r.code}`;
  const text = t(key, values);
  return text === key ? r.message : text;
}

/** The clusters that run on this one or this one on them: a guest cluster's nodes move live while its host is drained */
export function RelatedClusters({ t, related }: { t: T; related: RelatedCluster[] | undefined }) {
  if (!related || related.length === 0) return null;
  return (
    <ul className="space-y-1 text-sm" data-testid="cluster-run-related">
      {related.map((r) => (
        <li key={`${r.relation}-${r.clusterId}`} className="flex items-start gap-1.5">
          <Link2 className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span>
            <Link href={`/clusters/${r.clusterId}`} className="font-medium hover:underline">{r.name ?? "-"}</Link>
            {": "}{t(`clusterRuns.related.${r.relation}`, { nodes: (r.nodes ?? []).join(", ") || "-" })}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** The cluster page's "Cluster runs" section: the newest runs, and a pretend run - the plan (order and why) and what
 *  stands in the way are shown before it starts. Nothing changes on the cluster in a pretend run. */
export function ClusterRunsSection({ clusterId }: { clusterId: string }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const router = useRouter();
  const reload = useLiveReload();
  const canRun = hasPermission("clusters:run");
  const [runs, setRuns] = useState<ClusterRunSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [plan, setPlan] = useState<RunPlan | null>(null);
  const [planOpen, setPlanOpen] = useState(false);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    apiClient.request<{ runs: ClusterRunSummary[]; total: number }>(`/clusters/${clusterId}/runs?limit=${SECTION_RUNS}`, { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      setRuns(res.ok && res.data ? res.data.runs : []);
      setTotal(res.ok && res.data ? res.data.total : 0);
    });
    return () => { cancelled = true; };
  }, [clusterId, reload]);

  const loadPlan = useCallback(async () => {
    const res = await apiClient.request<RunPlan>(`/clusters/${clusterId}/run-plan?mode=pretend`);
    if (res.ok && res.data) setPlan(res.data);
  }, [clusterId]);

  const open = async () => {
    setPlanOpen(true);
    await loadPlan();
  };

  const start = async () => {
    setStarting(true);
    const res = await apiClient.request<{ id: string }>(`/clusters/${clusterId}/runs`, {
      method: "POST", body: JSON.stringify({ mode: "pretend" }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setStarting(false);
    if (res.ok && res.data) {
      toast.success(t("clusterRuns.startedToast"));
      router.push(`/clusters/${clusterId}/runs/${res.data.id}`);
    } else {
      toast.error(t("clusterRuns.startFailed"), { description: res.error ?? undefined });
      await loadPlan();
    }
  };

  const active = runs?.find((r) => isActive(r.state));
  return (
    <Section title={t("clusterRuns.title")} icon={FlaskConical} testId="cluster-runs"
      action={canRun && !planOpen
        ? <Button size="sm" variant="outline" onClick={open} disabled={!!active} data-testid="cluster-run-pretend">
            <FlaskConical aria-hidden="true" />{t("clusterRuns.pretendRun")}
          </Button>
        : undefined}>
      <p className="mb-3 text-sm text-muted-foreground">{t("clusterRuns.intro")}</p>
      {planOpen && <PlanPanel t={t} plan={plan} starting={starting} onStart={start} onClose={() => setPlanOpen(false)} />}
      {runs === null ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        : runs.length === 0 ? <p className="text-sm text-muted-foreground" data-testid="cluster-runs-none">{t("clusterRuns.none")}</p>
        : <RunsTable t={t} clusterId={clusterId} runs={runs} />}
      {total > SECTION_RUNS && (
        <Link href={`/clusters/${clusterId}/runs`} className="mt-2 inline-block text-sm text-primary hover:underline" data-testid="cluster-runs-all">
          {t("clusterRuns.allRuns", { count: total })}
        </Link>
      )}
    </Section>
  );
}

/** The runs of a cluster, newest first: when, kind and state, who, the result */
export function RunsTable({ t, clusterId, runs }: { t: T; clusterId: string; runs: ClusterRunSummary[] }) {
  return (
    <Table data-testid="cluster-runs-table">
      <TableHeader><TableRow>
        <TableHead>{t("clusterRuns.started")}</TableHead>
        <TableHead>{t("clusterRuns.run")}</TableHead>
        <TableHead>{t("clusterRuns.by")}</TableHead>
        <TableHead>{t("clusterRuns.result")}</TableHead>
      </TableRow></TableHeader>
      <TableBody>
        {runs.map((r) => (
          <TableRow key={r.id}>
            <TableCell className="whitespace-nowrap"><Link href={`/clusters/${clusterId}/runs/${r.id}`} className="hover:underline">{formatDateTime(r.startedAt)}</Link></TableCell>
            <TableCell>{runStateText(t, r)}</TableCell>
            <TableCell className="text-muted-foreground">{r.startedBy}</TableCell>
            <TableCell className="max-w-xl truncate" title={r.reason ?? undefined}>
              <StateText tone={outcomeTone(r.outcome ?? r.state)}>{r.reason ?? "-"}</StateText>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** The plan of a pretend run before it starts: the order with the reason per node, what stands in the way, Start */
function PlanPanel({ t, plan, starting, onStart, onClose }: {
  t: T; plan: RunPlan | null; starting: boolean; onStart: () => void; onClose: () => void;
}) {
  return (
    <div className="mb-6 space-y-3 border-l-2 border-foreground/25 pl-4" data-testid="cluster-run-plan">
      <div className="flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold"><ListOrdered className="size-4" aria-hidden="true" />{t("clusterRuns.planTitle")}</h3>
        <Button size="sm" variant="ghost" onClick={onClose} aria-label={t("common.close")}><X aria-hidden="true" /></Button>
      </div>
      <p className="text-sm text-muted-foreground">{t("clusterRuns.planPretend")}</p>
      {!plan ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p> : (
        <>
          {plan.inventoryAt && <p className="text-xs text-muted-foreground">{t("clusterRuns.planAsOf", { time: formatDateTime(plan.inventoryAt) })}</p>}
          {plan.order.length > 0 && (
            <Table data-testid="cluster-run-order">
              <TableHeader><TableRow>
                <TableHead className="w-12">#</TableHead>
                <TableHead>{t("clusters.node")}</TableHead>
                <TableHead>{t("clusterRuns.why")}</TableHead>
                <TableHead>{t("clusterRuns.capacity")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {plan.order.map((n) => {
                  const fit = plan.capacity?.find((c) => c.node === n.name);
                  return (
                    <TableRow key={n.name}>
                      <TableCell>{n.position}</TableCell>
                      <TableCell>{n.nodeId ? <Link href={`/nodes/${n.nodeId}`} className="hover:underline">{n.name}</Link> : n.name}</TableCell>
                      <TableCell className="text-muted-foreground">{n.reason}</TableCell>
                      <TableCell className="max-w-md whitespace-normal text-xs" data-testid="cluster-run-capacity">
                        {fit ? <StateText tone={fitTone(fit.ok)}>{fit.value.startsWith(`${n.name}: `) ? fit.value.slice(n.name.length + 2) : fit.value}</StateText> : "-"}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
          <RelatedClusters t={t} related={plan.related} />
          {plan.refusals.length > 0 && (
            <ul className="space-y-1 text-sm text-amber-700 dark:text-amber-400" role="status" data-testid="cluster-run-refusals">
              {plan.refusals.map((r, i) => (
                <li key={`${r.code}-${i}`} className="flex items-start gap-1.5" title={r.message}>
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />{refusalText(t, r)}
                  {r.code === "run_active" && r.runId && plan.activeRun && (
                    <Link href={`/clusters/${plan.clusterId}/runs/${r.runId}`} className="ml-1 underline">{t("clusterRuns.openRun")}</Link>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className="text-xs text-muted-foreground">
            {t("clusterRuns.planSettings", { minutes: plan.settings.nodeMinutes, seconds: plan.settings.maintenanceWaitSeconds, wait: plan.settings.healthWaitMinutes })}
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={onStart} disabled={!plan.canStart || starting} data-testid="cluster-run-start">
              <PlayCircle aria-hidden="true" />{starting ? t("common.loading") : t("clusterRuns.startPretend")}
            </Button>
            <Button size="sm" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
          </div>
        </>
      )}
    </div>
  );
}

/** The node page's line: the newest run of the node's cluster, linked to its page (nothing for a node in no cluster) */
export function NodeClusterRunLine({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const reload = useLiveReload();
  const [value, setValue] = useState<{ clusterId: string | null; cluster: string | null;
    run: { id: string; mode: string; state: string; outcome: string | null; startedAt: string } | null } | null>(null);
  useEffect(() => {
    let cancelled = false;
    apiClient.request<typeof value>(`/nodes/${nodeId}/cluster-run`, { showErrorToast: false }).then((res) => {
      if (!cancelled && res.ok) setValue(res.data);
    });
    return () => { cancelled = true; };
  }, [nodeId, reload]);
  if (!value?.clusterId || !value.run) return null;
  const run = value.run;
  return (
    <span className="inline-flex items-center gap-1 text-xs text-muted-foreground" data-testid="node-cluster-run">
      <FlaskConical className="size-3.5 shrink-0" aria-hidden="true" />
      <Link href={`/clusters/${value.clusterId}/runs/${run.id}`} className="hover:underline">
        {t("clusterRuns.nodeLine", { cluster: value.cluster ?? "-", time: formatDateTime(run.startedAt) })}
      </Link>
      <StateText tone={outcomeTone(run.outcome ?? run.state)}>{runStateText(t, run)}</StateText>
    </span>
  );
}
