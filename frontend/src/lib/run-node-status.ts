/** The status of a node in a cluster run in words - the same on the run's page, the cluster's page and in "Copy as text". What
 *  it is comes from the server (backend/cluster_run_nodes.py, whose English text has the same words in the same order). */
import type { RunNodeStatus, RunProgress, RunStage } from "@/lib/cluster-runs";
import { formatDateTimeMinutes } from "@/lib/format";
import { namedFieldText, type RunTextLocale } from "@/lib/run-text";

type T = (k: string, p?: Record<string, string | number>) => string;
const KEY = "clusterRuns.nodeStatus";

/** R3-4: a duration as "6 h 25 min" / "45 min" / "< 1 min" (the units are the same in en, de and es) */
export function minutesText(seconds: number): string {
  if (seconds > 0 && seconds < 30) return "< 1 min";
  const minutes = Math.round(seconds / 60);
  return minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`;
}

/** How many nodes install now and how many are through, while a staged run installs on several at once */
export function stageCounts(stage: RunStage | null | undefined): { total: number; installing: number; ended: number } | null {
  if (!stage) return null;
  const count = (...states: string[]) => stage.nodes.filter((n) => states.includes(n.state)).length;
  return { total: stage.nodes.length, installing: count("installing"), ended: count("installed", "failed", "nothing") };
}

/** "1 of 3 nodes installed, 1 failed" */
export function runProgressText(t: T, p: RunProgress): string {
  const more = (["nothing", "failed"] as const).filter((k) => p[k] > 0).map((k) => t(`${KEY}.progress.${k}`, { count: p[k] }));
  return [t(`${KEY}.progress.${p.part}`, { done: p.done, count: p.count }), ...more].join(", ");
}

function headText(t: T, s: RunNodeStatus): string {
  if (s.code === "working") {
    if (s.phase === "storage_wait") return t(`${KEY}.storageWait`);
    return s.phase === "execute" && s.step ? t(`${KEY}.doing.${s.step}`) : t(`${KEY}.checksBefore`);
  }
  const head = t(`${KEY}.${s.code === "staged" && s.ended ? "stagedEnded" : s.code}`);
  const named = ["waiting_for_you", "on_hold", "window", "failed", "stopped"].includes(s.code) && s.step;
  return named ? `${head}: ${t(`clusterRuns.step.${s.step}`)}` : head;
}

/** The status in parts: what it is, its facts (since when, updates, build, end, duration) and the reason */
export function nodeStatusParts(t: T, lang: RunTextLocale, s: RunNodeStatus): { head: string; facts: string[]; reason: string | null } {
  const facts: string[] = [];
  if (s.held && s.code === "waiting_for_you") facts.push(t(`${KEY}.letGoOn`));
  if (s.since) facts.push(t(`${KEY}.since`, { time: formatDateTimeMinutes(s.since) }));
  if (s.updates?.length) facts.push(t(`${KEY}.updates`, { count: s.updates.length }));
  else if (s.nothingInstalled && s.code !== "failed" && s.code !== "stopped") facts.push(t(`${KEY}.${s.restarted ? "restartedOnly" : "nothingInstalled"}`));
  if (s.build) facts.push(t(`${KEY}.build`, { build: s.build }));
  if (s.endedAt) facts.push(t(`${KEY}.ended`, { time: formatDateTimeMinutes(s.endedAt) }));
  if (s.seconds != null) facts.push(t(`${KEY}.took`, { duration: minutesText(Math.max(s.seconds, 1)) }));
  if (s.wentOn) facts.push(t(`${KEY}.wentOn`));
  return { head: headText(t, s), facts, reason: s.reason ? namedFieldText(lang, s, "reason") : null };
}

export function nodeStatusLine(t: T, lang: RunTextLocale, s: RunNodeStatus): string {
  const { head, facts, reason } = nodeStatusParts(t, lang, s);
  return head + (facts.length > 0 ? ` (${facts.join(", ")})` : "") + (reason ? ` - ${reason}` : "");
}
