// Whether a node's agent is behind what this server serves (backend agent_outdated.py), and why it has not
// updated yet - the node header's hint and its hover text.
import type { AgentInstallation } from "@/components/node-removal";
import { formatDateTime } from "@/lib/format";

export interface AgentUpdate {
  outdated: boolean;
  /** the newer version (the server's package for this agent, or a newer ZIP / GitHub release) */
  latest: string | null;
  package: "zip" | "msi" | "linux";
  /** "no_newer_msi": installed by MSI, and this server has no newer MSI */
  reason: "no_newer_msi" | null;
  /** when the server began serving the newer package */
  since: string | null;
}

type T = (key: string, vars?: Record<string, string | number>) => string;

/** Agents ask the server for a newer version every 6 hours (Windows and Linux) */
export const AGENT_CHECK_HOURS = 6;

/** Why the agent has not updated: one line per known reason, newest facts first. */
export function agentUpdateHint(t: T, update: AgentUpdate, installation?: AgentInstallation | null, now = Date.now()): string {
  const su = installation?.selfUpdate;
  const lines: string[] = [];
  if (update.reason === "no_newer_msi") {
    lines.push(t("agentUpdate.why.noNewerMsi"));
  } else if (su?.mode === "off") {
    lines.push(su.offReason ? t("agentUpdate.why.offBecause", { reason: su.offReason }) : t("agentUpdate.why.off"));
  } else if (su?.result === "failed") {
    lines.push(t("agentUpdate.why.failed", { version: su.version ?? "?", date: su.at ? formatDateTime(su.at) : "-" }));
    if (su.message) lines.push(su.message);
  } else {
    const by = update.since ? new Date(update.since).getTime() + AGENT_CHECK_HOURS * 3600_000 : null;
    lines.push(by && by > now
      ? t("agentUpdate.why.waitingUntil", { hours: AGENT_CHECK_HOURS, time: formatDateTime(new Date(by)) })
      : by
        ? t("agentUpdate.why.overdue", { hours: AGENT_CHECK_HOURS, time: formatDateTime(new Date(by)) })
        : t("agentUpdate.why.waiting", { hours: AGENT_CHECK_HOURS }));
  }
  return lines.join("\n");
}
