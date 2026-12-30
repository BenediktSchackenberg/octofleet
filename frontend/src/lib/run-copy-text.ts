/** C7-1: "Copy as text" on the run page - the run as plain text in the reader's language, to compare with the output of
 *  one's own scripts (the server's GET /cluster-runs/{id}/text keeps the English, for scripts; the diagnostics stay
 *  English). The same lines as the server's as_text, each text through the run's codes (lib/run-text.ts). */
import { relatedText, runStateText, touchText } from "@/components/cluster-runs";
import { stageLimitText } from "@/components/cluster-run-stage";
import { formatDateTime } from "@/lib/format";
import type { ClusterRunDetail, RunCheck, RunResult, StateSummary } from "@/lib/cluster-runs";
import { nodeStatusLine, runProgressText } from "@/lib/run-node-status";
import { eventLines } from "@/lib/run-events";
import { fieldText, listText, type RunTextLocale } from "@/lib/run-text";

type T = (k: string, p?: Record<string, string | number>) => string;

const MARK_WIDTH = 5;

/** A key's text, or the raw value when the locales do not know it (a newer agent's step or decision) */
function known(t: T, key: string, raw: string): string {
  const text = t(key);
  return text === key ? raw : text;
}

/** How a staged run installs: every node at the same time, at most so many, or (also a run from before that) one after another */
function stagedHow(t: T, run: ClusterRunDetail): string {
  const limit = run.settings.stage?.limit ?? 1;
  return limit === 1 ? t("clusterRuns.stageLimit.one") : stageLimitText(t, limit);
}

/** The state before or after a step, in the reader's language (the agent's codes; else its English) */
export function stateText(t: T, lang: RunTextLocale, s: StateSummary | null | undefined): string {
  if (!s) return "-";
  return [s.nodes ? fieldText(lang, s, "nodes") : null,
    // the agent sends the roles' names (a string); a result stored with a number shows it as it is
    s.rolesOnTarget != null ? t("clusterRuns.rolesOnNode", {
      count: typeof s.rolesOnTarget === "string" ? fieldText(lang, s, "rolesOnTarget") : String(s.rolesOnTarget) }) : null,
    s.targetDisks ? fieldText(lang, s, "targetDisks") : null, s.storage ? fieldText(lang, s, "storage") : null]
    .filter(Boolean).join(" · ") || "-";
}

/** A result's own text: the step's reason (the agent's code), else the event's message (the server's code) */
export function resultText(lang: RunTextLocale, r: RunResult): string {
  return r.detail?.reason ? fieldText(lang, r.detail, "reason") : r.message ? fieldText(lang, r, "message") : "-";
}

export function runAsText(t: T, locale: RunTextLocale, run: ClusterRunDetail): string {
  const lines: string[] = [];
  lines.push(t("clusterRuns.copy.head", { id: run.id, mode: t(`clusterRuns.mode.${run.mode}`) })
    + (run.mode === "pretend" ? t("clusterRuns.copy.readOnly") : ""));
  lines.push(t("clusterRuns.copy.cluster", { cluster: run.cluster ?? run.clusterId })
    + (run.s2d === true ? t("clusterRuns.copy.s2d") : run.s2d === false ? t("clusterRuns.copy.noS2d") : ""));
  lines.push(t("clusterRuns.copy.started", { time: formatDateTime(run.startedAt), by: run.startedBy }));
  lines.push(t("clusterRuns.copy.state", { state: runStateText(t, run) }) + (run.reason ? ` - ${fieldText(locale, run, "reason")}` : ""));
  if (run.settings.when === "now") lines.push(t("clusterRuns.copy.now", { reason: run.settings.whenReason ?? "-" }));
  if (run.settings.staged) lines.push(t("clusterRuns.copy.staged", { how: stagedHow(t, run) }));
  if (run.stage?.watch.length) lines.push(`${t("clusterRuns.stageWatch")} ${run.stage.watch.map((p) => fieldText(locale, p, "text")).join("; ")}`);
  if (run.held) lines.push(t(`clusterRuns.held.by.${run.held.scope === "global" ? "global" : "cluster"}`, {
    by: run.held.by ?? "-", time: run.held.at ? formatDateTime(run.held.at) : "-" }) + (run.held.reason ? ` ${t("clusterRuns.when.lineReason", { reason: run.held.reason })}` : ""));
  lines.push("", t("clusterRuns.copy.order"));
  for (const n of run.plan) {
    const touch = n.touch && n.touch !== "unknown" ? ` - ${touchText(t, n)}` : "";
    lines.push(`  ${n.position}. ${n.name} - ${fieldText(locale, n, "reason")}${touch}`);
  }
  if (run.progress) {
    lines.push("", t("clusterRuns.nodeStatus.copy", { progress: runProgressText(t, run.progress) }));
    for (const n of run.nodes) if (n.status) lines.push(`  ${n.position}. ${n.name}: ${nodeStatusLine(t, locale, n.status)}`);
  }
  const accepted = run.settings.accept;
  if (accepted && (accepted.vms.length > 0 || accepted.roles.length > 0)) {
    lines.push(t("clusterRuns.accepted", { items: [...accepted.vms.map((vm) => t("clusterRuns.copy.acceptedVm", { vm })),
      ...accepted.roles.map((role) => t("clusterRuns.copy.acceptedRole", { role }))].join(", ") }));
  }
  const related = run.settings.related ?? [];
  if (related.length > 0) {
    lines.push("", t("clusterRuns.copy.related"), ...related.map((r) => `  ${relatedText(t, r)}`));
  }
  for (const node of run.nodes) {
    lines.push("");
    const report = node.report;
    const meta = report?.detail ?? {};
    let head = t("clusterRuns.copy.node", { node: node.name, position: node.position, count: run.plan.length });
    if (report) {
      head += ` - ${t("clusterRuns.nodeCost", {
        time: formatDateTime(meta.readAt ?? report.at), read: meta.readMs ?? "-",
        cpu: (meta.cpuText ?? "-") + (meta.queryCpuText ? t("clusterRuns.nodeCostQueries", { cpu: meta.queryCpuText }) : ""),
        agent: meta.agentVersion ?? "-",
      })}`;
      if (meta.untouched) head += `\n  ${t("clusterRuns.notTouched")}`;
      const parts = Object.entries(meta.partMs ?? {});
      if (parts.length > 0) head += `\n  ${t("clusterRuns.copy.parts", { parts: parts.map(([k, v]) => `${k} ${v} ms`).join(", ") })}`;
      const queries = meta.queries ?? [];
      if (queries.length > 0) {
        const ordered = [...queries].sort((a, b) => (b.cpuMs ?? 0) - (a.cpuMs ?? 0) || (b.ms ?? 0) - (a.ms ?? 0));
        head += `\n  ${t("clusterRuns.copy.queries", { count: queries.length, queries: ordered.map((q) => t("clusterRuns.copy.query", {
          query: q.query, rows: q.rows ?? "-", ms: q.ms ?? "-", cpu: q.cpuMs == null ? "-" : Math.round(q.cpuMs),
        }) + (q.error ? t("clusterRuns.copy.queryFailed") : "")).join(", ") })}`;
      }
    } else if (run.mode === "pretend") {
      head += ` - ${t("clusterRuns.notEvaluated")}`;
    }
    lines.push(head);
    for (const s of node.steps) {
      const decision = s.untouched ? t("clusterRuns.notTouchedStep") : s.decision ? known(t, `clusterRuns.decisionName.${s.decision}`, s.decision) : "-";
      lines.push(`  [${known(t, `clusterRuns.step.${s.step}`, s.step)}] ${decision}${s.untouched ? "" : ` - ${fieldText(locale, s, "action")}`}`);
      if (s.reason) lines.push(`      ${t("clusterRuns.copy.reason", { reason: fieldText(locale, s, "reason") })}`);
      for (const command of (s.command ?? "").split("\n").filter((c) => c.length > 0)) lines.push(`      > ${command}`);
      for (const c of s.checks ?? []) lines.push(`      ${checkLine(t, locale, c)}`);
      for (const d of listText(locale, s.details, s.t?.details)) lines.push(`      - ${d}`);
      if (s.ifTouched) {
        const count = (s.ifTouched.details ?? []).length + (s.ifTouched.checks ?? []).length;
        lines.push(`      ${t("clusterRuns.copy.ifTouched", { count })}`);
      }
    }
    const results = node.results ?? [];
    if (results.length > 0) lines.push(`  ${t("clusterRuns.copy.done")}`);
    for (const r of results) {
      const step = known(t, `clusterRuns.step.${r.step}`, r.step);
      if (r.kind === "confirm") {
        lines.push(`  ${formatDateTime(r.at)} ${step}: ${r.message ? fieldText(locale, r, "message") : "-"}`);
        continue;
      }
      const result = r.result ? known(t, `clusterRuns.resultName.${r.result}`, r.result) : "-";
      lines.push(`  ${formatDateTime(r.at)} ${step}: ${result} - ${resultText(locale, r)}`);
      for (const command of (r.detail?.command ?? "").split("\n").filter((c) => c.length > 0)) lines.push(`      > ${command}`);
      if (r.detail?.before) lines.push(`      ${t("clusterRuns.before")}: ${stateText(t, locale, r.detail.before)}`);
      if (r.detail?.after) lines.push(`      ${t("clusterRuns.after")}: ${stateText(t, locale, r.detail.after)}`);
    }
  }
  lines.push(...eventLines(t, run.eventReads));
  const stop = run.stopDetail;
  if ((run.state === "stopped" || run.state === "failed") && stop && ((stop.manualContinue ?? []).length > 0 || (stop.manualRollback ?? []).length > 0)) {
    lines.push("", t("clusterRuns.copy.stopped", { node: stop.node ?? "-", step: stop.step ? known(t, `clusterRuns.step.${stop.step}`, stop.step) : "-" }));
    lines.push(`${t("clusterRuns.manualContinue")}:`, ...(stop.manualContinue ?? []).map((c) => `  ${c}`));
    lines.push(`${t("clusterRuns.manualRollback")}:`, ...(stop.manualRollback ?? []).map((c) => `  ${c}`));
  }
  return `${lines.join("\n")}\n`;
}

function checkLine(t: T, locale: RunTextLocale, c: RunCheck): string {
  const mark = c.ok === true ? t("clusterRuns.copy.markOk") : c.ok === false ? t("clusterRuns.copy.markFailed") : t("clusterRuns.copy.markInfo");
  return mark.padEnd(MARK_WIDTH) + t("clusterRuns.copy.check", {
    id: c.id, value: fieldText(locale, c, "value"), expected: fieldText(locale, c, "expected"), reads: fieldText(locale, c, "reads"),
  });
}
