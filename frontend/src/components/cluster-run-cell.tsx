"use client";

import Link from "next/link";
import { StateText } from "@/components/ui/facts";
import { runPlaceText } from "@/components/cluster-runs";
import { runModeSuffix } from "@/components/cluster-run-mode";
import { formatDateTime } from "@/lib/format";
import { outcomeTone } from "@/lib/cluster-runs";
import type { ClusterListRun, ClusterSummary } from "@/lib/clusters";

type T = (k: string, p?: Record<string, string | number>) => string;

/** The cluster list's "Cluster run": what the active run does now or what it waits for, a kill switch that is on, or that the
 *  last real run failed or was stopped - each run linked to its page, in the words of the run's own page */
export function ClusterRunCell({ t, cluster }: { t: T; cluster: ClusterSummary }) {
  const { run, kill } = cluster;
  const killText = kill && t(`clusterRuns.kill.${kill.scope}`);
  const killTitle = kill ? t("clusterRuns.killOn", { by: kill.by ?? "-", time: kill.at ? formatDateTime(kill.at) : "-" }) : undefined;
  if (!run && !kill) return <span className="text-muted-foreground">-</span>;
  return (
    <div className="space-y-1" data-testid="cluster-list-run" data-status={run?.status ?? "on_hold"}>
      {kill && run?.status !== "on_hold" && (
        <div title={killTitle}>
          <StateText tone="bad">{t("clusterRuns.list.onHold")}</StateText>
          <span className="block text-xs text-muted-foreground">{killText}</span>
        </div>
      )}
      {run && (
        <div>
          <Link href={`/clusters/${cluster.id}/runs/${run.id}`} className="hover:underline" onClick={(e) => e.stopPropagation()}
            title={run.status === "on_hold" ? killTitle : undefined}>
            <Headline t={t} run={run} />
          </Link>
          {details(t, run, killText).map((line) => <span key={line} className="block text-xs text-muted-foreground">{line}</span>)}
        </div>
      )}
    </div>
  );
}

function place(t: T, run: ClusterListRun): string {
  return runPlaceText(t, { ...run, currentStep: run.step, count: run.nodes, stage: run.stage });
}

function Headline({ t, run }: { t: T; run: ClusterListRun }) {
  if (run.status === "waiting_for_you") return <StateText tone="warn">{t("clusterRuns.list.waitingForYou")}</StateText>;
  if (run.status === "on_hold") return <StateText tone="bad">{t("clusterRuns.list.onHold")}</StateText>;
  if (run.status === "failed" || run.status === "stopped")
    return <StateText tone={outcomeTone(run.status)}>{t(run.status === "failed" ? "clusterRuns.list.lastFailed" : "clusterRuns.list.lastStopped")}</StateText>;
  return <>{place(t, run)}</>;
}

function details(t: T, run: ClusterListRun, killText: string | null): string[] {
  const mode = t(`clusterRuns.mode.${run.mode}`) + runModeSuffix(t, run.settings);
  const since = run.since ? t("clusterRuns.list.since", { time: formatDateTime(run.since) }) : null;
  const lines = run.status === "failed" || run.status === "stopped" ? [run.finishedAt ? formatDateTime(run.finishedAt) : null]
    : run.status === "waiting_for_you" ? [run.phase === "restart_ok" ? t("clusterRuns.restartWait.state") : place(t, run), since]
    : run.status === "on_hold" ? [killText, place(t, run)]
    : [run.status === "window" ? since : null];
  return [...lines, mode].filter((line): line is string => !!line);
}
