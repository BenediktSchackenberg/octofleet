"use client";

import Link from "next/link";
import { OctagonX, PlayCircle } from "lucide-react";
import { Section } from "@/components/ui/facts";
import { BusyButton } from "@/components/ui/busy-button";
import { formatDateTime } from "@/lib/format";
import type { RunHeld } from "@/lib/cluster-runs";

type T = (k: string, p?: Record<string, string | number>) => string;

/** A run the kill switch holds: who switched it, when and why, which node is emptied, and the way on. Nothing happens
 *  until someone lets it go on (or stops it) - switching the switch off alone does not. */
export function HeldPanel({ t, held, clusterId, step, node, canRun, onContinue }: {
  t: T; held: RunHeld; clusterId: string; step: string | null; node: string | null; canRun: boolean; onContinue: () => Promise<void>;
}) {
  // the switch that is on now: not always the one that held the run
  const on = held.switchScope ?? held.scope;
  const place = { step: step ? t(`clusterRuns.step.${step}`) : "-", node: node ?? "-" };
  return (
    <Section title={t(held.since ? "clusterRuns.held.title" : "clusterRuns.held.titleSoon")} icon={OctagonX} testId="cluster-run-held">
      <div className="space-y-2 text-sm">
        <p className="text-amber-700 dark:text-amber-400" role="status">
          {held.since ? t("clusterRuns.held.waits", { ...place, time: formatDateTime(held.since) }) : t("clusterRuns.held.waitsSoon", place)}
        </p>
        <p className="wrap-anywhere" data-testid="cluster-run-held-by">
          {t(`clusterRuns.held.by.${held.scope === "global" ? "global" : "cluster"}`, { by: held.by ?? "-", time: held.at ? formatDateTime(held.at) : "-" })}
          {held.reason ? ` ${t("clusterRuns.when.lineReason", { reason: held.reason })}` : ""}
        </p>
        {held.emptied && (
          <p className="text-amber-700 dark:text-amber-400" data-testid="cluster-run-held-emptied">{t("clusterRuns.held.emptied", { node: held.emptied })}</p>
        )}
        {held.switchOn ? (
          <p data-testid="cluster-run-held-switch-on">
            {t("clusterRuns.held.switchOn")}{" "}
            <Link className="text-primary hover:underline" href={on === "global" ? "/settings/failover-clusters" : `/clusters/${clusterId}`}>
              {t(on === "global" ? "clusterRuns.kill.global" : "clusterRuns.kill.cluster")}
            </Link>
          </p>
        ) : canRun ? (
          <>
            <p className="text-muted-foreground">{t("clusterRuns.held.next")}</p>
            <BusyButton size="sm" onAction={onContinue} data-testid="cluster-run-continue">
              <PlayCircle aria-hidden="true" />{t("clusterRuns.held.continue")}
            </BusyButton>
          </>
        ) : <p className="text-xs text-muted-foreground">{t("clusterRuns.held.needsPermission")}</p>}
      </div>
    </Section>
  );
}
