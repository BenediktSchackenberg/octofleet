"use client";

import { Fragment, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { toast } from "sonner";
import { CheckCircle2, ClipboardCopy, Download, FlaskConical, Hand, History, ListChecks, ListOrdered, OctagonAlert, Server, Square } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { copyText as copyToClipboard } from "@/lib/clipboard";
import { API_BASE } from "@/lib/api-config";
import { getAuthHeader, useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { Section, StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { GuestClusterNodes, RelatedClusters, refusalText, runPlaceText, runStateText } from "@/components/cluster-runs";
import { RunOutline } from "@/components/cluster-run-mode";
import { StageLimitWhy, StageNodes, StageWatch } from "@/components/cluster-run-stage";
import { RestartWaitPanel } from "@/components/cluster-run-restart-wait";
import { HeldPanel } from "@/components/cluster-run-held";
import { NodeRunStatus } from "@/components/cluster-run-node-status";
import { stageCounts, runProgressText } from "@/lib/run-node-status";
import { DrainWait, MoveEvents, UnwatchedNodes } from "@/components/cluster-run-events";
import { ClusterRunLogsSection } from "@/components/cluster-run-logs";
import { CLUSTER_STEPS, isActive, outcomeTone, type ClusterRunDetail, type RunCheck, type RunNode, type RunResult, type RunWaiting,
  type StopDetail, type TimelineEvent } from "@/lib/cluster-runs";
import { fieldText, listText, runText, type RunTextLocale, type RunTextNode } from "@/lib/run-text";
import { resultText, runAsText, stateText } from "@/lib/run-copy-text";
import { BusyButton } from "@/components/ui/busy-button";

type T = (k: string, p?: Record<string, string | number>) => string;
type L = RunTextLocale;
const PAGE = 100;
const ACTIVE_POLL_MS = 5000;

/** One cluster run (Windows CAU's Get-CauReport -Detailed, for Octofleet's own run): the planned order with the reason,
 *  every node's steps with each check, the value read and the decision, the timeline, the text to compare with one's
 *  own scripts and the diagnostics download. A pretend run changed nothing: the page says so. */
export default function ClusterRunPage() {
  const { t, locale } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const { id, runId } = useParams<{ id: string; runId: string }>();
  const [run, setRun] = useState<ClusterRunDetail | null>(null);
  const [error, setError] = useState<"missing" | "failed" | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    apiClient.request<ClusterRunDetail>(`/cluster-runs/${encodeURIComponent(runId)}`, { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      if (res.ok && res.data) { setRun(res.data); setError(null); }
      else setError(res.status === 404 ? "missing" : "failed"); // i18n-ignore: states, not texts
    });
    return () => { cancelled = true; };
  }, [runId, tick]);

  // an active run follows the agents' answers; a finished one does not change
  const active = isActive(run?.state);
  const reading = (run?.eventReads ?? []).some((r) => r.state === "waiting"); // after the end the nodes still tell why
  useEffect(() => {
    if (!active && !reading) return;
    const timer = setInterval(() => { if (document.visibilityState === "visible") setTick((n) => n + 1); }, ACTIVE_POLL_MS);
    return () => clearInterval(timer);
  }, [active, reading]);

  // a link to a node of the run (#node-2, from the cluster's page): it is there only once the run is loaded
  const loaded = run !== null;
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (loaded && /^(node-\d+|stopped)$/.test(id)) (document.getElementById(id) ?? document.getElementById("stopped"))?.scrollIntoView();
  }, [loaded]);

  // C7-1: the text in the reader's language, from the run as loaded (the server's /text stays English, for scripts)
  const copyText = async () => {
    if (!run) return;
    // lib/clipboard: also over plain HTTP, where navigator.clipboard does not exist
    if (await copyToClipboard(runAsText(t, locale, run))) toast.success(t("clusterRuns.copied"));
    else toast.error(t("clusterRuns.copyFailed"));
  };

  const download = async () => {
    const res = await fetch(`${API_BASE}/cluster-runs/${runId}/diagnostics`, { headers: getAuthHeader() });
    if (!res.ok) { toast.error(t("clusterRuns.downloadFailed")); return; }
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = `cluster-run-${runId}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const [confirming, setConfirming] = useState(false);
  const confirmStep = async (w: RunWaiting) => {
    setConfirming(true);
    const res = await apiClient.request<{ outcome: string }>(`/cluster-runs/${runId}/confirm`, {
      method: "POST", body: JSON.stringify({ step: w.step, position: w.position }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setConfirming(false);
    if (res.ok) toast.success(w.step === "stage_install_all" ? t("clusterRuns.stageConfirm.toast") : t("clusterRuns.confirmedToast", { step: t(`clusterRuns.step.${w.step}`), node: w.node }));
    else toast.error(t("clusterRuns.confirmFailed"), { description: res.error ?? undefined });
    setTick((n) => n + 1);
  };

  const letGoOn = async () => {
    const res = await apiClient.request(`/cluster-runs/${runId}/continue`, {
      method: "POST", body: "{}", headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) toast.success(t("clusterRuns.held.continued"));
    else toast.error(t("clusterRuns.held.failed"), { description: res.error ?? undefined });
    setTick((n) => n + 1);
  };

  const restartOk = async () => {
    const res = await apiClient.request(`/cluster-runs/${runId}/restart-ok`, {
      method: "POST", body: "{}", headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) toast.success(t("clusterRuns.restartWait.okToast"));
    else toast.error(t("clusterRuns.restartWait.okFailed"), { description: res.error ?? undefined });
    setTick((n) => n + 1);
  };

  const stop = async () => {
    if (!(await confirm({ title: t("clusterRuns.stopTitle"), body: t("clusterRuns.stopBody"), confirmLabel: t("clusterRuns.stop"),
      tone: "danger", testId: "cluster-run-stop-confirm" }))) return;
    const res = await apiClient.request<{ outcome: string; state?: string; alreadyEnded?: boolean }>(`/cluster-runs/${runId}/stop`, { method: "POST", body: "{}", headers: { "Content-Type": "application/json" } });
    if (!res.ok) return;
    // the run may have ended between the page's last read and the click: nothing was stopped - say so
    if (res.data?.alreadyEnded) toast.info(t("clusterRuns.stopAlreadyEnded", { state: t(`clusterRuns.state.${res.data.state ?? "finished"}`) }));
    else toast.success(t("clusterRuns.stopAsked"));
    setTick((n) => n + 1);
  };

  if (error) return <div className="p-6"><p role="alert" className="text-sm text-red-500">{t(error === "missing" ? "clusterRuns.notFound" : "clusterRuns.loadError")}</p></div>;
  if (!run) return <div className="p-6"><p className="text-sm text-muted-foreground">{t("common.loading")}</p></div>;

  const together = !!run.currentStep && CLUSTER_STEPS.includes(run.currentStep);
  const current = !active || !run.position ? null : together ? t("clusterRuns.allNodes", { count: run.plan.length }) : run.plan[run.position - 1]?.name;
  return (
    <div className="space-y-6 p-6" data-testid="cluster-run-page">
      {dialog}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <Link href={`/clusters/${id}`} className="text-sm text-muted-foreground hover:underline">← {run.cluster ?? t("clusters.title")}</Link>
          <h1 className="flex items-center gap-2 text-2xl font-semibold">
            {run.mode === "pretend"
              ? <FlaskConical className="size-6 shrink-0 text-muted-foreground" aria-hidden="true" />
              : <ListChecks className="size-6 shrink-0 text-muted-foreground" aria-hidden="true" />}
            {t(`clusterRuns.pageTitle.${run.mode}`)}
            <span className="text-base font-normal"><StateText tone={outcomeTone(run.outcome ?? run.state)}>{runStateText(t, run)}</StateText></span>
          </h1>
          <p className="text-sm text-muted-foreground">
            {[t("clusterRuns.startedBy", { by: run.startedBy, time: formatDateTime(run.startedAt) }),
              run.finishedAt ? t("clusterRuns.finishedAt", { time: formatDateTime(run.finishedAt) }) : null,
              run.s2d === true ? t("clusters.s2dOn") : run.s2d === false ? t("clusters.s2dOff") : null,
              t("clusterRuns.nodeCount", { count: run.plan.length })].filter(Boolean).join(" · ")}
          </p>
          {run.settings.when === "now" && (
            <p className="text-sm text-amber-700 wrap-anywhere dark:text-amber-400" data-testid="cluster-run-now">
              {t("clusterRuns.when.line")}{run.settings.whenReason ? ` ${t("clusterRuns.when.lineReason", { reason: run.settings.whenReason })}` : ""}
            </p>
          )}
          <RelatedClusters t={t} related={run.settings.related} />
          {(run.settings.accept?.vms.length || run.settings.accept?.roles.length) ? (
            <p className="text-xs text-muted-foreground" data-testid="cluster-run-accepted">
              {t("clusterRuns.accepted", { items: [...(run.settings.accept?.vms ?? []), ...(run.settings.accept?.roles ?? [])].join(", ") })}
            </p>
          ) : null}
          {run.mode !== "pretend" && <GuestClusterNodes t={t} guests={run.guests} />}
          {run.mode === "pretend" && <p className="text-sm font-medium text-green-700 dark:text-green-400" data-testid="cluster-run-pretend-line">{t("clusterRuns.pretendLine")}</p>}
          {run.mode === "confirm" && <p className="text-sm text-muted-foreground" data-testid="cluster-run-confirm-line">{t("clusterRuns.confirmLine")}</p>}
          {run.mode === "auto" && <p className="text-sm text-muted-foreground" data-testid="cluster-run-auto-line">{t(run.settings.staged ? "clusterRuns.autoStaged.line" : "clusterRuns.autoLine")}</p>}
        </div>
        <div className="flex flex-wrap gap-2" data-testid="cluster-run-actions">
          <Button size="sm" variant="outline" onClick={copyText} data-testid="cluster-run-copy"><ClipboardCopy aria-hidden="true" />{t("clusterRuns.copyText")}</Button>
          <BusyButton size="sm" variant="outline" onAction={download} data-testid="cluster-run-diagnostics"><Download aria-hidden="true" />{t("clusterRuns.diagnostics")}</BusyButton>
          {active && hasPermission("clusters:run") && !run.stopRequestedAt && (
            <Button size="sm" variant="outline" className="text-red-600 dark:text-red-400" onClick={stop} data-testid="cluster-run-stop">
              <Square aria-hidden="true" />{t("clusterRuns.stop")}
            </Button>
          )}
        </div>
      </div>

      <div className="space-y-14">
        {active && run.held && <HeldPanel t={t} held={run.held} clusterId={id} step={run.currentStep} node={current}
          canRun={hasPermission("clusters:run") && !run.stopRequestedAt} onContinue={letGoOn} />}
        {active && run.restartWait && !run.held && <RestartWaitPanel t={t} wait={run.restartWait} now={run.settings.when === "now"}
          canRun={hasPermission("clusters:run") && !run.stopRequestedAt} onOk={restartOk} />}
        {run.waiting && <WaitingPanel t={t} lang={locale} waiting={run.waiting} canConfirm={hasPermission("clusters:run") && !run.stopRequestedAt}
          busy={confirming} onConfirm={confirmStep} />}
        {/* a completed run keeps its last step's manual commands: nothing to continue or roll back there */}
        {(run.state === "stopped" || run.state === "failed") && run.stopDetail && <StoppedPanel t={t} reason={run.reason ? fieldText(locale, run, "reason") : null} detail={run.stopDetail} />}
        <MoveEvents t={t} reads={run.eventReads} />
        {/* C8-18: a confirmed or automatic run that failed or stopped - its cluster logs */}
        {run.mode !== "pretend" && <ClusterRunLogsSection t={t} runId={runId} runActive={active} />}
        <Section title={t("clusterRuns.resultTitle")} icon={History} testId="cluster-run-result">
          <p className="text-sm" data-testid="cluster-run-reason">
            {active
              ? runPlaceText(t, { ...run, node: current ?? null, count: run.plan.length, stage: stageCounts(run.stage) })
              : run.wouldStop.length > 0 ? null : <StateText tone={outcomeTone(run.outcome)}>{run.reason ? fieldText(locale, run, "reason") : "-"}</StateText>}
          </p>
          {active && <DrainWait t={t} state={run.drainState} />}
          {active && <StageWatch t={t} stage={run.stage} />}
          <UnwatchedNodes t={t} reads={run.eventReads} />
          {run.windowWait?.message && (
            // R3-4: paused until a maintenance window where the step (a node's whole turn) fits
            <p className="mt-1 text-sm text-amber-700 dark:text-amber-400" data-testid="cluster-run-window-wait">{fieldText(locale, run.windowWait, "message")}</p>
          )}
          {run.stopRequestedAt && (
            <p className="mt-1 text-sm text-amber-700 dark:text-amber-400">
              {t("clusterRuns.stopRequested", { by: run.stopRequestedBy ?? "-", time: formatDateTime(run.stopRequestedAt) })}
              {run.stopReason ? `: ${fieldText(locale, run, "stopReason")}` : ""}
            </p>
          )}
          {run.wouldStop.length > 0 && (
            <ul className="mt-2 space-y-0.5 text-sm text-amber-700 dark:text-amber-400" data-testid="cluster-run-would-stop">
              {run.wouldStop.map((w, i) => (
                <li key={`${w.node}-${w.step}-${i}`}>{t("clusterRuns.wouldStopAt", { node: w.node, step: t(`clusterRuns.step.${w.step}`), reason: w.refusal ? refusalText(t, locale, w.refusal) : w.reason ? fieldText(locale, w, "reason") : "-" })}</li>
              ))}
            </ul>
          )}
          {run.mode === "pretend" && <div className="mt-4 text-sm"><RunOutline t={t} mode="pretend" choice={{ when: run.settings.when ?? "window", staged: !!run.settings.staged, limit: run.settings.stage?.limit ?? 1 }} />
            {run.stage?.why && <StageLimitWhy t={t} why={run.stage.why} />}</div>}
        </Section>

        <Section title={t("clusterRuns.orderTitle")} icon={ListOrdered} testId="cluster-run-plan-order">
          {run.progress && <p className="mb-3 text-sm font-medium" data-testid="cluster-run-progress">{runProgressText(t, run.progress)}</p>}
          <Table>
            <TableHeader><TableRow>
              <TableHead className="w-12">#</TableHead>
              <TableHead>{t("clusters.node")}</TableHead>
              <TableHead>{t("clusterRuns.why")}</TableHead>
              <TableHead>{t("clusterRuns.result")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {run.nodes.map((n) => (
                <TableRow key={n.position}>
                  <TableCell>{n.position}</TableCell>
                  <TableCell>{n.nodeId ? <Link href={`/nodes/${n.nodeId}`} className="hover:underline">{n.name}</Link> : n.name}</TableCell>
                  <TableCell className="whitespace-normal text-muted-foreground">{fieldText(locale, n, "reason")}</TableCell>
                  <TableCell>{run.mode !== "pretend"
                    ? n.status && <NodeRunStatus t={t} lang={locale} status={n.status} detailsHref={(n.results ?? []).length > 0 ? `#node-${n.position}` : "#stopped"} />
                    : n.report
                    ? <StateText tone={outcomeTone(n.report.result)}>{t(`clusterRuns.outcome.${n.report.result}`)}</StateText>
                    : <span className="text-muted-foreground">{t("clusterRuns.notEvaluated")}</span>}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Section>

        {run.mode === "pretend"
          ? run.nodes.filter((n) => n.report || n.steps.length > 0).map((n) => <NodeSteps key={n.position} t={t} lang={locale} node={n} count={run.plan.length} />)
          : run.nodes.filter((n) => (n.results ?? []).length > 0).map((n) => <NodeDone key={n.position} t={t} lang={locale} node={n} count={run.plan.length} />)}

        <Timeline t={t} lang={locale} runId={runId} total={run.eventCount} tick={tick} />
      </div>
    </div>
  );
}

/** The step the run waits for: the agent's fresh read-only check of exactly that step (the same preconditions it checks
 *  again right before it acts), the command it would run, and Confirm */
function WaitingPanel({ t, lang, waiting, canConfirm, busy, onConfirm }: {
  t: T; lang: L; waiting: RunWaiting; canConfirm: boolean; busy: boolean; onConfirm: (w: RunWaiting) => void;
}) {
  const p = waiting.preview;
  // one click for every node: named with its updates
  const all = waiting.step === "stage_install_all" ? { count: (p?.nodes ?? []).filter((n) => n.state === "waiting" && n.updates.length > 0).length } : null;
  return (
    <Section title={all ? t("clusterRuns.stageConfirm.title", all) : t("clusterRuns.waitingTitle", { step: t(`clusterRuns.step.${waiting.step}`), node: waiting.node })} icon={Hand} testId="cluster-run-waiting">
      <div className="space-y-3 text-sm">
        <p className="text-amber-700 dark:text-amber-400" role="status">{t(waiting.step === "stage_install" ? "clusterRuns.waitingTextStaged" : "clusterRuns.waitingText", { time: formatDateTime(waiting.at) })}</p>
        {p?.action && <p className="font-medium">{fieldText(lang, p, "action")}</p>}
        {p?.reason && <p className="text-muted-foreground">{fieldText(lang, p, "reason")}</p>}
        {all && p?.nodes && <StageNodes t={t} nodes={p.nodes} />}
        {all && p?.limitWhy && <StageLimitWhy t={t} why={p.limitWhy} />}
        {p?.command && <CommandBlock t={t} lines={p.command.split("\n")} testId="cluster-run-waiting-command" />}
        {(p?.checks ?? []).length > 0 && <ChecksTable t={t} lang={lang} checks={p?.checks ?? []} />}
        {canConfirm
          ? <Button size="sm" onClick={() => onConfirm(waiting)} disabled={busy} data-testid="cluster-run-confirm-step">
              <CheckCircle2 aria-hidden="true" />{all ? t("clusterRuns.stageConfirm.button", all) : t("clusterRuns.confirmStep", { step: t(`clusterRuns.step.${waiting.step}`), node: waiting.node })}
            </Button>
          : <p className="text-xs text-muted-foreground">{t("clusterRuns.confirmNeedsPermission")}</p>}
      </div>
    </Section>
  );
}

/** Lines to copy: a command, or the manual commands of a stop */
function CommandBlock({ t, lines, testId }: { t: T; lines: string[]; testId?: string }) {
  const copy = async () => {
    if (await copyToClipboard(lines.join("\n") + "\n")) toast.success(t("clusterRuns.commandsCopied"));
    else toast.error(t("clusterRuns.copyFailed"));
  };
  return (
    <div className="relative" data-testid={testId}>
      <pre className="whitespace-pre-wrap rounded bg-muted px-2 py-1 pr-10 font-mono text-xs">{lines.join("\n")}</pre>
      <Button size="sm" variant="ghost" className="absolute right-0 top-0" onClick={copy} aria-label={t("clusterRuns.copyCommands")}
        title={t("clusterRuns.copyCommands")}><ClipboardCopy aria-hidden="true" /></Button>
    </div>
  );
}

/** Where a confirmed run stopped and how to go on by hand: it never undoes anything - the node is left as it is */
function StoppedPanel({ t, reason, detail }: { t: T; reason: string | null; detail: StopDetail }) {
  return (
    <Section title={t("clusterRuns.stoppedTitle", { node: detail.node ?? "-", step: detail.step ? t(`clusterRuns.step.${detail.step}`) : "-" })}
      id="stopped" icon={OctagonAlert} testId="cluster-run-stopped">
      <div className="space-y-3 text-sm">
        <p className="text-red-700 dark:text-red-400" role="alert">{reason ?? "-"}</p>
        <p className="text-muted-foreground">{t((detail.manualContinue ?? []).length + (detail.manualRollback ?? []).length > 0
          ? "clusterRuns.stoppedText" : "clusterRuns.stoppedTextNoCommands")}</p>
        {(detail.manualContinue ?? []).length > 0 && (
          <div className="space-y-1"><h3 className="font-medium">{t("clusterRuns.manualContinue")}</h3>
            <CommandBlock t={t} lines={detail.manualContinue ?? []} testId="cluster-run-manual-continue" /></div>
        )}
        {(detail.manualRollback ?? []).length > 0 && (
          <div className="space-y-1"><h3 className="font-medium">{t("clusterRuns.manualRollback")}</h3>
            <CommandBlock t={t} lines={detail.manualRollback ?? []} testId="cluster-run-manual-rollback" /></div>
        )}
      </div>
    </Section>
  );
}

/** What a confirmed run did on a node: each click (who, when) and each step's result with the state before and after */
function NodeDone({ t, lang, node, count }: { t: T; lang: L; node: RunNode; count: number }) {
  return (
    <Section title={t("clusterRuns.nodeTitle", { node: node.name, position: node.position, count })} id={`node-${node.position}`} icon={Server} testId={`cluster-run-node-${node.position}`}>
      <Table>
        <TableHeader><TableRow>
          <TableHead className="w-44">{t("clusterRuns.time")}</TableHead>
          <TableHead className="w-44">{t("clusterRuns.stepColumn")}</TableHead>
          <TableHead className="w-32">{t("clusterRuns.result")}</TableHead>
          <TableHead>{t("clusterRuns.doneColumn")}</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {(node.results ?? []).map((r: RunResult, i) => (
            <TableRow key={`${r.at}-${i}`} data-testid={`cluster-run-done-${r.kind}-${r.step}`}>
              <TableCell className="whitespace-nowrap align-top text-muted-foreground">{formatDateTime(r.at)}</TableCell>
              <TableCell className="align-top font-medium">{t(`clusterRuns.step.${r.step}`)}</TableCell>
              <TableCell className="align-top"><StateText tone={outcomeTone(r.result)}>{t(`clusterRuns.resultName.${r.result}`)}</StateText></TableCell>
              <TableCell className="whitespace-normal align-top">
                {r.kind === "confirm"
                  ? <span>{t("clusterRuns.confirmedBy", { by: r.by ?? "-" })}</span>
                  : <div className="space-y-1">
                      <div>{resultText(lang, r)}</div>
                      {r.detail?.command && <pre className="whitespace-pre-wrap rounded bg-muted px-2 py-1 font-mono text-xs">{r.detail.command}</pre>}
                      {r.detail?.drained && (
                        <div className="text-xs" data-testid="cluster-run-drained">
                          {r.detail.drained.length > 0
                            ? t("clusterRuns.drainedRoles", { count: r.detail.drained.length, names: r.detail.drained.map((d) => d.name).join(", ") })
                            : t("clusterRuns.drainedNone")}
                        </div>
                      )}
                      {r.detail?.output && (
                        <details data-testid="cluster-run-output">
                          <summary className="cursor-pointer text-xs text-muted-foreground">{t("clusterRuns.output")}</summary>
                          <pre className="mt-1 max-h-80 overflow-auto whitespace-pre-wrap rounded bg-muted px-2 py-1 font-mono text-xs">{r.detail.output}</pre>
                        </details>
                      )}
                      {r.detail?.error && (
                        <div className="space-y-0.5 text-xs" data-testid="cluster-run-error-output"><div className="text-muted-foreground">{t("clusterRuns.errorOutput")}</div>
                          <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words rounded bg-muted px-2 py-1 font-mono text-red-700 dark:text-red-400">{r.detail.error}</pre></div>
                      )}
                      {(r.detail?.reads ?? []).length > 0 && (
                        <details className="text-xs" data-testid="cluster-run-reads">
                          <summary className="cursor-pointer text-muted-foreground">{t("clusterRuns.reads", { count: r.detail?.reads?.length ?? 0 })}</summary>
                          <ol className="mt-1 space-y-0.5 font-mono">{listText(lang, r.detail?.reads, r.detail?.t?.reads).map((line, j) => <li key={j} className="break-words">{line}</li>)}</ol>
                        </details>
                      )}
                      {(r.detail?.updateValues ?? []).length > 0 && (
                        <ul className="space-y-0.5 font-mono text-xs" data-testid="cluster-run-update-values" aria-label={t("clusterRuns.updateValues")}>
                          {listText(lang, r.detail?.updateValues, r.detail?.t?.updateValues).map((line, j) => <li key={j} className="break-words">{line}</li>)}
                        </ul>
                      )}
                      {(r.detail?.before || r.detail?.after) && (
                        <dl className="grid grid-cols-[6rem_1fr] gap-x-2 text-xs text-muted-foreground" data-testid="cluster-run-before-after">
                          <dt>{t("clusterRuns.before")}</dt><dd>{stateText(t, lang, r.detail?.before)}</dd>
                          <dt>{t("clusterRuns.after")}</dt><dd>{stateText(t, lang, r.detail?.after)}</dd>
                        </dl>
                      )}
                      {r.durationMs != null && <div className="text-xs text-muted-foreground">{t("clusterRuns.took", { ms: formatNumber(r.durationMs) })}</div>}
                    </div>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}

/** An event's result in words (an unknown value as it is) */
function eventResult(t: T, result: string): string {
  const key = `clusterRuns.eventResult.${result}`;
  const text = t(key);
  return text === key ? result : text;
}

const DECISION_TONE: Record<string, "good" | "bad" | "warn" | undefined> = {
  would_do: "good", ok: "good", would_stop: "warn", failed: "bad",
};

/** One node: its report line (read time, agent CPU, agent version) and every step with its checks */
function NodeSteps({ t, lang, node, count }: { t: T; lang: L; node: RunNode; count: number }) {
  const meta = node.report?.detail ?? {};
  return (
    <Section title={t("clusterRuns.nodeTitle", { node: node.name, position: node.position, count })} icon={Server} testId={`cluster-run-node-${node.position}`}>
      {node.report && (
        <p className="mb-3 text-xs text-muted-foreground" data-testid="cluster-run-node-cost"
          title={Object.entries(meta.partMs ?? {}).map(([k, v]) => `${k}: ${v} ms`).join("\n") || undefined}>
          {t("clusterRuns.nodeCost", {
            time: formatDateTime(meta.readAt ?? node.report.at), read: formatNumber(meta.readMs ?? null),
            // the agent process's CPU, then the read's own queries' (round 5 agents): the process counts every thread
            cpu: (meta.cpuText ?? "-") + (meta.queryCpuText ? t("clusterRuns.nodeCostQueries", { cpu: meta.queryCpuText }) : ""),
            agent: meta.agentVersion ?? "-",
          })}
        </p>
      )}
      {(meta.queries?.length ?? 0) > 0 && (
        // C5-4: where the read's time goes - each query, costliest first (also in the diagnostics text)
        <details className="mb-3 text-xs" data-testid="cluster-run-node-queries">
          <summary className="cursor-pointer text-muted-foreground">{t("clusterRuns.queriesTitle", { count: meta.queries!.length })}</summary>
          <Table className="mt-1">
            <TableHeader><TableRow>
              <TableHead>{t("clusterRuns.queryColumn")}</TableHead>
              <TableHead className="text-right">{t("clusterRuns.queryRows")}</TableHead>
              <TableHead className="text-right">{t("clusterRuns.queryMs")}</TableHead>
              <TableHead className="text-right">{t("clusterRuns.queryCpu")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {[...meta.queries!].sort((a, b) => (b.cpuMs ?? 0) - (a.cpuMs ?? 0) || (b.ms ?? 0) - (a.ms ?? 0)).map((q, i) => (
                <TableRow key={`${q.query}-${i}`}>
                  <TableCell className="whitespace-normal [overflow-wrap:anywhere]">{q.query}{q.error ? <span className="text-amber-500"> - {q.error}</span> : null}</TableCell>
                  <TableCell className="text-right">{q.rows ?? "-"}</TableCell>
                  <TableCell className="text-right">{q.ms ?? "-"}</TableCell>
                  <TableCell className="text-right">{q.cpuMs == null ? "-" : Math.round(q.cpuMs)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </details>
      )}
      {meta.untouched && (
        <p className="mb-3 text-sm font-medium" data-testid="cluster-run-node-untouched">{t("clusterRuns.notTouched")}</p>
      )}
      <Table>
        <TableHeader><TableRow>
          <TableHead className="w-44">{t("clusterRuns.stepColumn")}</TableHead>
          <TableHead className="w-36">{t("clusterRuns.decision")}</TableHead>
          <TableHead>{t("clusterRuns.wouldDoColumn")}</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {node.steps.map((s) => (
            <Fragment key={`${s.step}-${s.attempt}`}>
              <TableRow data-testid={`cluster-run-step-${s.step}`} data-untouched={s.untouched ? "true" : undefined}
                className={s.untouched ? "text-muted-foreground" : undefined}>
                <TableCell className="align-top font-medium">{t(`clusterRuns.step.${s.step}`)}</TableCell>
                <TableCell className="align-top">
                  {s.untouched ? t("clusterRuns.notTouchedStep")
                    : <StateText tone={DECISION_TONE[s.decision ?? ""]}>{t(`clusterRuns.decisionName.${s.decision}`)}</StateText>}
                </TableCell>
                <TableCell className="align-top">
                  {!s.untouched && <div className="whitespace-normal break-words">{fieldText(lang, s, "action")}</div>}
                  {s.reason && !s.untouched && <div className="whitespace-normal break-words text-xs text-muted-foreground">{fieldText(lang, s, "reason")}</div>}
                  {s.command && <pre className="mt-1 whitespace-pre-wrap rounded bg-muted px-2 py-1 font-mono text-xs">{s.command}</pre>}
                  {(s.details ?? []).length > 0 && (
                    <ul className="mt-1 list-disc whitespace-normal break-words pl-5 text-xs text-muted-foreground">
                      {listText(lang, s.details, s.t?.details).map((d, i) => <li key={`${i}-${d}`}>{d}</li>)}
                    </ul>
                  )}
                  {(s.checks ?? []).length > 0 && <ChecksTable t={t} lang={lang} checks={s.checks ?? []} />}
                  {s.ifTouched && (
                    /* C6-3: an untouched node's skipped step - what it would move, only on request: nothing of it happens */
                    <details className="mt-1 text-xs" data-testid="cluster-run-if-touched">
                      <summary className="cursor-pointer">{t("clusterRuns.ifTouched")}</summary>
                      {(s.ifTouched.details ?? []).length > 0 && (
                        <ul className="mt-1 list-disc whitespace-normal break-words pl-5">
                          {listText(lang, s.ifTouched.details, s.ifTouched.t?.details).map((d, i) => <li key={`${i}-${d}`}>{d}</li>)}
                        </ul>
                      )}
                      {(s.ifTouched.checks ?? []).length > 0 && <ChecksTable t={t} lang={lang} checks={s.ifTouched.checks ?? []} />}
                    </details>
                  )}
                </TableCell>
              </TableRow>
            </Fragment>
          ))}
        </TableBody>
      </Table>
    </Section>
  );
}

/** A step's checks: verdict, label, value, expected (what each reads in the row's tooltip) */
function ChecksTable({ t, lang, checks }: { t: T; lang: L; checks: RunCheck[] }) {
  return (
    <table className="mt-2 w-full table-fixed whitespace-normal text-xs" data-testid="cluster-run-checks">
      <tbody>
        {checks.map((c) => (
          <tr key={c.id} className="border-t border-border align-top" title={`${fieldText(lang, c, "reads")}\n${t("clusterRuns.expected")}: ${fieldText(lang, c, "expected")}`}>
            <td className="w-16 py-1 pr-2">
              <StateText tone={c.ok === true ? "good" : c.ok === false ? "bad" : undefined}>
                {c.ok === true ? t("clusterRuns.checkOk") : c.ok === false ? t("clusterRuns.checkFailed") : t("clusterRuns.checkInfo")}
              </StateText>
            </td>
            <td className="w-1/4 py-1 pr-2 text-muted-foreground">{fieldText(lang, c, "label")}</td>
            <td className="break-words py-1 pr-2 font-mono">{fieldText(lang, c, "value")}</td>
            <td className="w-1/5 py-1 text-muted-foreground" data-testid="cluster-run-check-expected">{t("clusterRuns.expected")}: {fieldText(lang, c, "expected")}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The full timeline, oldest first, 100 per page (loaded when it is opened) */
function Timeline({ t, lang, runId, total, tick }: { t: T; lang: L; runId: string; total: number; tick: number }) {
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState(0);
  const [events, setEvents] = useState<TimelineEvent[] | null>(null);
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    apiClient.request<{ events: TimelineEvent[] }>(`/cluster-runs/${encodeURIComponent(runId)}/timeline?limit=${PAGE}&offset=${page * PAGE}`,
      { showErrorToast: false }).then((res) => { if (!cancelled) setEvents(res.ok && res.data ? res.data.events : []); });
    return () => { cancelled = true; };
  }, [open, page, tick, runId]);
  const pages = Math.max(1, Math.ceil(total / PAGE));
  return (
    <Section title={t("clusterRuns.timelineTitle", { count: total })} icon={History} testId="cluster-run-timeline">
      <details onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary className="cursor-pointer text-sm text-muted-foreground">{t("clusterRuns.timelineShow", { count: total })}</summary>
        {events && (
          <>
            <Table className="mt-2">
              <TableHeader><TableRow>
                <TableHead className="w-44">{t("clusterRuns.time")}</TableHead>
                <TableHead>{t("clusters.node")}</TableHead>
                <TableHead>{t("clusterRuns.stepColumn")}</TableHead>
                <TableHead>{t("clusterRuns.result")}</TableHead>
                <TableHead>{t("clusterRuns.message")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {events.map((e) => (
                  <TableRow key={e.id}>
                    <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(e.at)}</TableCell>
                    <TableCell>{e.node ?? "-"}</TableCell>
                    <TableCell>{e.step ? t(`clusterRuns.step.${e.step}`) : t(`clusterRuns.kind.${e.kind}`)}</TableCell>
                    <TableCell><StateText tone={outcomeTone(e.result)}>{e.result ? eventResult(t, e.result) : "-"}</StateText></TableCell>
                    <TableCell className="max-w-xl whitespace-normal">{e.message ? runText(lang, e.message, e.t?.message as RunTextNode | undefined) : "-"}{e.by ? <span className="text-muted-foreground"> ({e.by})</span> : null}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {pages > 1 && (
              <div className="mt-2 flex items-center gap-2 text-sm">
                <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>{t("common.previous")}</Button>
                <span className="text-muted-foreground">{t("clusterRuns.page", { page: page + 1, pages })}</span>
                <Button size="sm" variant="outline" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>{t("common.next")}</Button>
              </div>
            )}
          </>
        )}
      </details>
    </Section>
  );
}
