"use client";

import { CheckCircle2, Hourglass, Loader2 } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { Section } from "@/components/ui/facts";
import { BusyButton } from "@/components/ui/busy-button";
import { formatDateTime } from "@/lib/format";
import { fieldText } from "@/lib/run-text";
import type { RestartWait } from "@/lib/cluster-runs";

type T = (k: string, p?: Record<string, string | number>) => string;

/** What nodes that wait for their restart mean for the cluster: short sentences, in the start dialog and while the run waits */
export function StagedRisks({ t }: { t: T }) {
  return (
    <div className="text-xs text-muted-foreground" data-testid="cluster-run-staged-risks">
      <p>{t("clusterRuns.stagedRisk.title")}</p>
      <ul className="mt-0.5 list-disc space-y-0.5 pl-5">
        {["short", "failure", "quorum", "others"].map((key) => <li key={key}>{t(`clusterRuns.stagedRisk.${key}`)}</li>)}
      </ul>
    </div>
  );
}

/** A staged run whose updates are installed on every node: it waits for a person's OK to restart (or reads the nodes once
 *  more after it, or waits for the window with the OK given). What the last checks found stands above the button. */
export function RestartWaitPanel({ t, wait, now, canRun, onOk }: {
  t: T; wait: RestartWait; now: boolean; canRun: boolean; onOk: () => Promise<void>;
}) {
  const { locale } = useI18n();
  return (
    <Section title={t(wait.waiting ? "clusterRuns.restartWait.title" : "clusterRuns.restartWait.titleOk")} icon={Hourglass} testId="cluster-run-restart-wait">
      <div className="space-y-2 text-sm">
        <p role="status">{t("clusterRuns.restartWait.since", { nodes: wait.nodes.join(", ") || "-", time: wait.since ? formatDateTime(wait.since) : "-" })}</p>
        {wait.ok && <p data-testid="cluster-run-restart-ok-by">{t("clusterRuns.restartWait.okBy", { by: wait.ok.by ?? "-", time: formatDateTime(wait.ok.at) })}</p>}
        {wait.checking && (
          <p className="flex items-center gap-1.5" data-testid="cluster-run-restart-checking">
            <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden="true" />{t("clusterRuns.restartWait.checking", { node: wait.checking })}
          </p>
        )}
        {wait.problems.length > 0 && (
          <div className="text-amber-700 dark:text-amber-400" data-testid="cluster-run-restart-problems">
            <p>{t("clusterRuns.restartWait.problems")}</p>
            <ul className="list-disc space-y-0.5 pl-5">
              {wait.problems.map((p, i) => <li key={`${p.node}-${i}`} className="wrap-anywhere">{p.node}: {fieldText(locale, p, "text")}</li>)}
            </ul>
            <p className="mt-1">{t("clusterRuns.restartWait.problemsNext")}</p>
          </div>
        )}
        {wait.waiting && (
          <>
            <StagedRisks t={t} />
            <p>{t(now ? "clusterRuns.restartWait.nextNow" : "clusterRuns.restartWait.nextWindow")}</p>
            {canRun
              ? <BusyButton size="sm" onAction={onOk} data-testid="cluster-run-restart-ok"><CheckCircle2 aria-hidden="true" />{t("clusterRuns.restartWait.ok")}</BusyButton>
              : <p className="text-xs text-muted-foreground">{t("clusterRuns.restartWait.needsPermission")}</p>}
          </>
        )}
      </div>
    </Section>
  );
}
