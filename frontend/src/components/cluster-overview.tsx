"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { FlaskConical, Server } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { formatDateTime, formatDateTimeMinutes } from "@/lib/format";
import { useLiveReload } from "@/hooks/useLiveReload";
import { Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { AsOf, PartProblem } from "@/components/cluster-parts";
import { NodeRunStatus } from "@/components/cluster-run-node-status";
import { runPlaceText, runStateText } from "@/components/cluster-runs";
import { CLUSTER_STEPS, isActive, outcomeTone, type ClusterRunDetail, type ClusterRunNodes, type ClusterRunSummary } from "@/lib/cluster-runs";
import { runProgressText, stageCounts } from "@/lib/run-node-status";
import { fieldText, type RunTextLocale } from "@/lib/run-text";
import { nodeTone, type ClusterDetail } from "@/lib/clusters";

type T = (k: string, p?: Record<string, string | number>) => string;

/** C9-5 (user 2026-12-20: "shouldn't be the node status the first thing to see? And also close to it the status of
 *  update runs?"): the cluster page opens with its nodes and, next to them, the update run - the newest run, and while
 *  one is active the node and step it is at. Per reload: the newest run, its detail while
 *  active, and what the active or last real run did on each node. */
export interface RunNow { last: ClusterRunSummary | null; active: ClusterRunDetail | null; nodes: ClusterRunNodes | null; loaded: boolean }

export function useClusterRunNow(clusterId: string): RunNow {
  const [now, setNow] = useState<RunNow>({ last: null, active: null, nodes: null, loaded: false });
  // every 15 s while a run is active (its step moves on), else every minute
  const reload = useLiveReload(now.active ? 15_000 : 60_000);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [res, nodes] = await Promise.all([
        apiClient.request<{ runs: ClusterRunSummary[] }>(`/clusters/${clusterId}/runs?limit=1`, { showErrorToast: false }),
        apiClient.request<ClusterRunNodes>(`/clusters/${clusterId}/run-nodes`, { showErrorToast: false }),
      ]);
      const last = res.ok && res.data ? res.data.runs[0] ?? null : null;
      let active: ClusterRunDetail | null = null;
      if (last && isActive(last.state)) {
        const d = await apiClient.request<ClusterRunDetail>(`/cluster-runs/${last.id}`, { showErrorToast: false });
        if (d.ok && d.data) active = d.data;
      }
      if (!cancelled) setNow({ last, active, nodes: nodes.ok && nodes.data?.run ? nodes.data : null, loaded: true });
    })();
    return () => { cancelled = true; };
  }, [clusterId, reload]);
  return now;
}

/** The node the active run is at (null: none) */
export function runNode(run: ClusterRunDetail | null): string | null {
  return run && run.position ? run.plan[run.position - 1]?.name ?? null : null;
}

/** What the active run does now, in the run page's words */
export function runStepLine(t: T, run: ClusterRunDetail): string {
  if (run.currentStep && CLUSTER_STEPS.includes(run.currentStep)) return runPlaceText(t, { ...run, node: null, count: run.plan.length, stage: stageCounts(run.stage) });
  const node = runNode(run);
  if (!node) return t("clusterRuns.state.running");
  const at = { node, position: run.position ?? 0, count: run.plan.length };
  if (run.mode === "pretend" || !run.currentStep) return t("clusterRuns.atNode", at);
  return t(`clusterRuns.atStep.${run.phase ?? "execute"}`, { ...at, step: t(`clusterRuns.step.${run.currentStep}`) });
}

/** The node a drain moves roles to; Windows reports -1 (or nothing) when there is none */
export function drainTarget(value: string | null | undefined): boolean {
  return !!value && value.trim() !== "" && value.trim() !== "-1";
}

/** The nodes first: state and drain, the run's step on its node, roles it owns, its disks, its agent's last report */
export function ClusterNodesStatus({ t, locale, cluster, now }: { t: T; locale: RunTextLocale; cluster: ClusterDetail; now: RunNow }) {
  const { parts } = cluster;
  const runAt = runNode(now.active);
  const roles = parts.roles.state === "read" ? parts.roles.items ?? [] : null;
  const disks = parts.disks.state === "read" ? parts.disks.items ?? [] : null;
  const seen = new Map(cluster.members.map((m) => [m.nodeId, m.seenAt]));
  const same = (a: string | null | undefined, b: string | null | undefined) => !!a && !!b && a.toLowerCase() === b.toLowerCase();
  const run = now.nodes?.run ?? null;
  // by the node's UUID (it may have been renamed since), else by its name
  const statusOf = (n: { name: string; nodeId?: string | null }) =>
    now.nodes?.nodes.find((x) => !!n.nodeId && x.nodeId === n.nodeId) ?? now.nodes?.nodes.find((x) => same(x.name, n.name));
  return (
    <Section title={t("clusters.nodes")} icon={Server} action={<AsOf part={parts.nodes} />} testId="cluster-nodes">
      <PartProblem part={parts.nodes} />
      {run && now.nodes?.progress && (
        <p className="mb-3 text-sm font-medium" data-testid="cluster-nodes-progress">
          <Link href={`/clusters/${cluster.id}/runs/${run.id}`} className="hover:underline">
            {t(isActive(run.state) ? "clusterRuns.nodeStatus.active" : "clusterRuns.nodeStatus.last", {
              time: formatDateTimeMinutes(run.startedAt), progress: runProgressText(t, now.nodes.progress) })}
          </Link>
        </p>
      )}
      {parts.nodes.state === "read" && (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{t("clusters.node")}</TableHead>
            <TableHead>{t("clusters.state")}</TableHead>
            {run && <TableHead>{t("clusterRuns.list.column")}</TableHead>}
            <TableHead>{t("clusters.roles")}</TableHead>
            {cluster.s2d !== false && <TableHead>{t("clusters.overview.disks")}</TableHead>}
            <TableHead>{t("clusters.overview.lastReport")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {(parts.nodes.items ?? []).map((n) => {
              const own = roles?.filter((r) => same(r.ownerNode, n.name)) ?? null;
              const d = disks?.find((x) => same(x.name, n.name));
              const at = n.nodeId ? seen.get(n.nodeId) : null;
              const here = same(runAt, n.name);
              const did = run ? statusOf(n) : undefined;
              return (
                <TableRow key={n.name} data-testid="cluster-node-row" data-run={here ? "yes" : "no"}>
                  <TableCell className="whitespace-nowrap">
                    {n.nodeId ? <Link href={`/nodes/${n.nodeId}`} className="font-medium hover:underline">{n.name}</Link> : <span className="font-medium">{n.name}</span>}
                    {here && now.active?.mode === "pretend" && now.active.currentStep && (
                      <div className="flex items-center gap-1 text-xs text-amber-700 dark:text-amber-400" data-testid="cluster-node-run-step">
                        <FlaskConical className="size-3 shrink-0" aria-hidden="true" />
                        {t(`clusterRuns.step.${now.active.phase === "boot_wait" ? "restart" : now.active.currentStep}`)}
                      </div>
                    )}
                  </TableCell>
                  <TableCell>
                    <StateText tone={nodeTone(n.state)}>{n.stateName ?? "-"}</StateText>
                    {n.drainName && n.drain !== 0 && (
                      <div className="text-xs text-muted-foreground">{`${t("clusters.drain")}: ${n.drainName}${drainTarget(n.drainTarget) ? ` → ${n.drainTarget}` : ""}`}</div>
                    )}
                  </TableCell>
                  {run && (
                    <TableCell className="whitespace-normal" data-testid="cluster-node-run-status">
                      {did ? <NodeRunStatus t={t} lang={locale} status={did.status} detailsHref={`/clusters/${cluster.id}/runs/${run.id}#node-${did.position}`} />
                        : <span className="text-muted-foreground">-</span>}
                    </TableCell>
                  )}
                  <TableCell className="text-muted-foreground" title={own?.map((r) => r.name).join("\n") || undefined} data-testid="cluster-node-roles">
                    {own === null ? "-" : own.length}
                  </TableCell>
                  {cluster.s2d !== false && (
                    <TableCell data-testid="cluster-node-disks">
                      {!d || d.total == null ? "-"
                        : (d.maintenance ?? 0) > 0 ? <StateText tone="warn">{t("clusters.overview.inMaintenance", { count: d.maintenance ?? 0, total: d.total })}</StateText>
                        : <StateText tone={(d.healthy ?? 0) === d.total ? "good" : "warn"}>{t("clusters.overview.healthyOf", { healthy: d.healthy ?? 0, total: d.total })}</StateText>}
                    </TableCell>
                  )}
                  <TableCell className="whitespace-nowrap text-muted-foreground">{at ? formatDateTime(at) : "-"}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </Section>
  );
}

/** Next to the nodes: the update run now - the active one (node, step, waiting, started), else the last one's result */
export function ClusterRunNow({ t, locale, clusterId, now }: { t: T; locale: RunTextLocale; clusterId: string; now: RunNow }) {
  const run = now.active ?? now.last;
  return (
    <Section title={t("clusters.overview.updateRun")} icon={FlaskConical} testId="cluster-run-now">
      {!now.loaded ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        : !run ? <p className="text-sm text-muted-foreground">{t("clusterRuns.none")}</p>
        : (
          <div className="space-y-1.5 text-sm" data-active={now.active ? "yes" : "no"}>
            <p><StateText tone={now.active ? "warn" : outcomeTone(run.outcome ?? run.state)}>{runStateText(t, run)}</StateText></p>
            {now.active
              ? <p data-testid="cluster-run-now-step">{runStepLine(t, now.active)}</p>
              : <p className="text-muted-foreground" data-testid="cluster-run-now-result">{run.reason ? fieldText(locale, run, "reason") : "-"}</p>}
            {now.active?.waiting && (
              <p className="text-amber-700 dark:text-amber-400" data-testid="cluster-run-now-waiting">
                {t("clusterRuns.waitingTitle", { step: t(`clusterRuns.step.${now.active.waiting.step}`), node: now.active.waiting.node })}
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              {t("clusters.overview.startedBy", { time: formatDateTime(run.startedAt), user: run.startedBy })}
              {run.finishedAt ? ` · ${t("clusters.overview.finished", { time: formatDateTime(run.finishedAt) })}` : ""}
            </p>
            <Link href={`/clusters/${clusterId}/runs/${run.id}`} className="inline-block text-primary hover:underline" data-testid="cluster-run-now-link">
              {t("clusterRuns.openRun")}
            </Link>
          </div>
        )}
    </Section>
  );
}
