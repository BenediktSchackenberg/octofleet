"use client";

import { Fragment } from "react";
import Link from "next/link";
import { ScrollText } from "lucide-react";
import { Section } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import type { DrainState, EventRead } from "@/lib/cluster-runs";
import { HINT_SOURCE, drainWaits, hintText, movesOf, notReadText, unwatched } from "@/lib/run-events";

type T = (k: string, p?: Record<string, string | number>) => string;

/** Why roles did not move: what Hyper-V and the cluster wrote on each node since the step began, with our short hints */
export function MoveEvents({ t, reads }: { t: T; reads: EventRead[] | undefined }) {
  const moves = movesOf(reads);
  if (moves.length === 0) return null;
  const withHint = moves.some((r) => (r.events ?? []).some((e) => e.hint));
  return (
    <Section title={t("clusterRuns.events.title", { step: t(`clusterRuns.step.${moves[0].step}`) })} icon={ScrollText} testId="cluster-run-events">
      <Table>
        <TableHeader><TableRow>
          <TableHead className="w-44">{t("clusterRuns.time")}</TableHead>
          <TableHead className="w-40">{t("clusters.node")}</TableHead>
          <TableHead className="w-24">{t("clusterRuns.events.id")}</TableHead>
          <TableHead>{t("clusterRuns.message")}</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {moves.map((r) => {
            const name = r.nodeId ? <Link href={`/nodes/${r.nodeId}`} className="hover:underline">{r.node}</Link> : r.node;
            return (
              <Fragment key={r.node}>
                {(r.events ?? []).map((e, i) => {
                  const hint = hintText(t, e);
                  return (
                    <TableRow key={`${e.log}-${e.recordId ?? i}`} data-testid="cluster-run-event">
                      <TableCell className="whitespace-nowrap align-top text-muted-foreground">{formatDateTime(e.time)}</TableCell>
                      <TableCell className="align-top wrap-anywhere">{name}</TableCell>
                      <TableCell className="align-top" title={e.log ?? undefined}>{e.id}</TableCell>
                      <TableCell className="whitespace-normal align-top wrap-anywhere">
                        <div className="whitespace-pre-line">{e.text ?? "-"}</div>
                        {hint && <p className="mt-1 font-medium" data-testid="cluster-run-event-hint">{hint.cause} {hint.action}</p>}
                      </TableCell>
                    </TableRow>
                  );
                })}
                {(r.state !== "read" || (r.events ?? []).length === 0) && (
                  <TableRow data-testid="cluster-run-event-none">
                    <TableCell className="text-muted-foreground">{r.at ? formatDateTime(r.at) : "-"}</TableCell>
                    <TableCell className="wrap-anywhere">{name}</TableCell>
                    <TableCell>-</TableCell>
                    <TableCell className="whitespace-normal text-muted-foreground">{r.state === "read" ? t("clusterRuns.events.none") : notReadText(t, r)}</TableCell>
                  </TableRow>
                )}
              </Fragment>
            );
          })}
        </TableBody>
      </Table>
      {moves.some((r) => r.truncated) && <p className="mt-2 text-xs text-muted-foreground">{t("clusterRuns.events.truncated")}</p>}
      {withHint && (
        <p className="mt-2 text-xs text-muted-foreground">{t("clusterRuns.events.hintsFrom")}{" "}
          <a href={HINT_SOURCE} target="_blank" rel="noreferrer" className="hover:underline">{t("clusterRuns.events.microsoft")}</a></p>
      )}
    </Section>
  );
}

/** Nodes whose agent cannot read the cluster events: the run works as before, but a short trouble there may go unseen */
export function UnwatchedNodes({ t, reads }: { t: T; reads: EventRead[] | undefined }) {
  const nodes = unwatched(t, reads);
  if (nodes.length === 0) return null;
  return <p className="mt-1 text-sm text-muted-foreground" data-testid="cluster-run-unwatched">{t("clusterRuns.events.unwatched", { nodes: nodes.join(", ") })}</p>;
}

/** What Windows is waiting for while it drains the node */
export function DrainWait({ t, state }: { t: T; state: DrainState | null | undefined }) {
  if (!state) return null;
  const waits = drainWaits(t, state);
  return (
    <div className="mt-2 text-sm" data-testid="cluster-run-drain-wait">
      {waits.length > 0 && <><p>{t("clusterRuns.drainWait.waits")}</p><ul className="list-disc pl-5 wrap-anywhere">{waits.map((w) => <li key={w}>{w}</li>)}</ul></>}
      <p className="text-muted-foreground wrap-anywhere">{state.roles.length > 0
        ? t("clusterRuns.drainWait.roles", { count: state.roles.length, names: state.roles.map((r) => r.name).join(", ") })
        : t("clusterRuns.drainWait.noRoles")} · {t("clusterRuns.drainWait.at", { time: formatDateTime(state.at) })}</p>
    </div>
  );
}
