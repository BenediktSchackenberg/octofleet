/** What the nodes' own event logs say about a run (server: cluster_run_watch.py): why a role did not move, and which
 *  nodes could not be asked. The run page and "Copy as text" use the same words. */
import { formatDateTime } from "@/lib/format";
import { PENDING, OFFLINE_PENDING, ONLINE_PENDING } from "@/lib/cim-codes/mscluster-resource";
import type { DrainState, EventRead, NodeEvent } from "@/lib/cluster-runs";

type T = (k: string, p?: Record<string, string | number>) => string;

/** Microsoft's page the hints are taken from (CC BY 4.0: the source is named wherever a hint is shown) */
export const HINT_SOURCE = "https://learn.microsoft.com/en-us/troubleshoot/windows-server/virtualization/troubleshoot-live-migration-issues";
const REASONS = ["no_agent", "agent_too_old", "not_seen", "no_answer"];

export const movesOf = (reads: EventRead[] | undefined) => (reads ?? []).filter((r) => r.purpose === "moves");

/** The nodes whose cluster events were not read between the steps, each once, with the reason */
export function unwatched(t: T, reads: EventRead[] | undefined): string[] {
  const found = new Map<string, string>();
  for (const r of reads ?? []) if (r.purpose === "watch" && (r.state === "skipped" || r.state === "failed")) found.set(r.node, `${r.node} (${notReadText(t, r)})`);
  return [...found.values()];
}

export function notReadText(t: T, r: EventRead): string {
  if (r.state === "waiting") return t("clusterRuns.events.reading");
  return r.reasonCode && REASONS.includes(r.reasonCode) ? t(`clusterRuns.events.why.${r.reasonCode}`) : r.reason ?? t("clusterRuns.events.notRead");
}

export function hintText(t: T, e: NodeEvent): { cause: string; action: string } | null {
  return e.hint ? { cause: t(`clusterRuns.moveHints.${e.hint}.cause`), action: t(`clusterRuns.moveHints.${e.hint}.action`) } : null;
}

/** "Health (SDDC Group): going offline": what Windows is working on while it drains the node */
export function drainWaits(t: T, state: DrainState): string[] {
  const words: Record<number, string> = { [PENDING]: "pending", [ONLINE_PENDING]: "online", [OFFLINE_PENDING]: "offline" };
  return state.resources.map((r) => t("clusterRuns.drainWait.resource", {
    name: r.name, role: r.role ?? "-", state: t(`clusterRuns.drainWait.state.${words[r.state] ?? "pending"}`) }));
}

/** The lines for "Copy as text", in the same order as the server's as_lines */
export function eventLines(t: T, reads: EventRead[] | undefined): string[] {
  const lines: string[] = [];
  const blind = unwatched(t, reads);
  if (blind.length > 0) lines.push("", t("clusterRuns.events.unwatched", { nodes: blind.join(", ") }));
  const moves = movesOf(reads);
  if (moves.length > 0) lines.push("", `${t("clusterRuns.events.title", { step: t(`clusterRuns.step.${moves[0].step}`) })}:`);
  for (const r of moves) {
    if (r.state !== "read") lines.push(`  ${r.node}: ${notReadText(t, r)}`);
    else if ((r.events ?? []).length === 0) lines.push(`  ${r.node}: ${t("clusterRuns.events.none")}`);
    for (const e of r.events ?? []) {
      lines.push(`  ${r.node} ${formatDateTime(e.time)} ${t("clusterRuns.events.event", { id: e.id })}: ${e.text ?? "-"}`);
      const hint = hintText(t, e);
      if (hint) lines.push(`      ${hint.cause} ${hint.action} (${t("clusterRuns.events.source")}: ${HINT_SOURCE})`);
    }
  }
  return lines;
}
