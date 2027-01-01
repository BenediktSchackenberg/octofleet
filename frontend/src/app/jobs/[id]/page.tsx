"use client";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { useAuth } from "@/lib/auth-context";
import { parsePatchResult, patchResultSentence } from "@/lib/patch-result";
import { explainExitCode, useErrorCodes } from "@/lib/error-codes";
import { translateJobLogMessage } from "@/lib/job-log-messages";

import { Fragment, useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { ArrowLeft, ChevronDown, ChevronLeft, ChevronRight, Info, ListChecks, RotateCcw, Square, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { FactGroup, FactGroups, Section } from "@/components/ui/facts";
import { formatDateTime } from "@/lib/format";
import { JsonDetails, parseJsonValue } from "@/components/JsonDetails";
import { DecodedPowerShell } from "@/components/decoded-powershell";
import {
  CLUSTER_WAIT_REASON, canInstallNow, ClusterInstallWaitLine, ForcedInstallNote, InstallNowButton, forcedOf, type ClusterInstallWait,
  type InstallForced,
} from "@/components/cluster-install-wait";
import { JobStateText, JobTarget, formatDuration, useJobTypeLabel } from "@/components/job-ui";
import { WaitsBehindLine, type WaitsBehind } from "@/components/job-waits-behind";
import { CancelRunButton } from "@/components/cancel-run";
import { BusyButton } from "@/components/ui/busy-button";

/** A job's page (docs/UI-STYLE.md; the node page is the reference): the job's name, state and facts in
 *  the header with its actions; *Details* with the command; *Runs* - one row per node, by state, one page
 *  at a time (a job for 10,000 nodes reads 100 runs with their output, not all of them). */

interface Run {
  id: string;
  nodeId: string;
  /** The node's UUID for links (nodeId is what the job was queued for: a UUID or an agent ID). */
  nodeUuid: string | null;
  hostname: string | null;
  status: string;
  queuedAt: string | null;
  startedAt: string | null;
  completedAt: string | null;
  exitCode: number | null;
  stdout: string | null;
  stderr: string | null;
  errorMessage: string | null;
  durationMs: number | null;
  attempt: number | null;
  /** waits for the cluster node's maintenance window (or for another node of its cluster) */
  waiting: ClusterInstallWait | null;
  /** an admin started it outside a maintenance window: who, why */
  forced: InstallForced | null;
  /** not started: the job its node's agent runs now (the agent runs one job at a time) */
  /** a cluster run's check answered while the node still restarted */
  restarting: boolean;
  waitsBehind: WaitsBehind | null;
  /** who asked to cancel it, when, why (a running installation: the agent stops before its next update) */
  cancelRequestedAt: string | null;
  cancelRequestedBy: string | null;
  cancelReason: string | null;
}

/** Job types that install: a running run's cancel is requested, the agent stops between Windows Update steps */
const INSTALL_TYPES = ["patch_install", "install_package", "uninstall_package", "update_package"];

type RunCounts = Record<"total" | "failed" | "running" | "pending" | "success" | "cancelled", number> & { restarting?: number };

interface JobDetail {
  id: string;
  name: string;
  description: string | null;
  targetType: string;
  targetId: string | null;
  targetName: string | null;
  commandType: string;
  commandData: unknown;
  priority: number | null;
  scheduledAt: string | null;
  expiresAt: string | null;
  createdBy: string | null;
  createdAt: string;
  timeoutSeconds: number | null;
  counts: RunCounts;
  runs: Run[];
  runsTotal: number;
}

const RUN_STATES = ["failed", "running", "pending", "success", "cancelled"] as const;
const PAGE_SIZE = 100;

/** Why a run failed: the error message, else stderr, else the agent's output (last lines) */
function failureReason(run: Run): string | null {
  const text = [run.errorMessage, run.stderr, run.stdout].map((x) => (x || "").trim()).find((x) => x.length > 0);
  if (!text) return null;
  const lines = text.split("\n");
  return lines.length > 8 ? ["…", ...lines.slice(-8)].join("\n") : text;
}

// Notes the server writes on runs that never reported (routers/jobs.CANCELLED_AT_AGENT, job_upkeep.TIMED_OUT_MESSAGE):
// the page shows its own translated text for them. Other notes (e.g. a withdrawn approval) are shown as they are.
const SERVER_NOTES = [
  { status: "cancelled", prefix: "Cancelled after the agent received it.", key: "jobDetail.cancelledAtAgentNote" },
  { status: "failed", prefix: "No result within the timeout", key: "jobDetail.timedOutNote" },
] as const;

/** The translation key of the server's note on this run, if it is one of SERVER_NOTES */
function serverNoteKey(run: Run): string | null {
  if (run.restarting) return "jobDetail.nodeRestartingNote";
  if (run.exitCode !== null) return null;
  const message = (run.errorMessage || "").trim();
  return SERVER_NOTES.find((n) => n.status === run.status && message.startsWith(n.prefix))?.key ?? null;
}

/** The job's state from its runs */
function jobState(c: RunCounts): string {
  if (c.running > 0) return "running";
  if (c.pending > 0) return "pending";
  if (c.failed > 0) return "failed";
  if (c.total > 0 && c.success === c.total) return "success";
  if ((c.restarting ?? 0) > 0) return "restarting";
  if (c.cancelled > 0) return "cancelled";
  return "pending";
}

function toJob(data: Record<string, any>): JobDetail {
  const runs: Run[] = (data.instances || []).map((i: Record<string, any>) => ({
    id: String(i.id),
    nodeId: i.node_id ?? i.nodeId,
    nodeUuid: i.node_uuid ?? null,
    hostname: i.hostname ?? null,
    status: i.status,
    queuedAt: i.queued_at ?? null,
    startedAt: i.started_at ?? null,
    completedAt: i.completed_at ?? null,
    exitCode: i.exit_code ?? null,
    stdout: i.stdout ?? null,
    stderr: i.stderr ?? null,
    errorMessage: i.error_message ?? null,
    // the agent's duration, else start to finish - only for a run the agent reported (an exit code): a run
    // cancelled while running or failed for its timeout has no known duration
    durationMs: i.duration_ms ?? (i.exit_code != null && i.started_at && i.completed_at
      ? Math.max(0, new Date(i.completed_at).getTime() - new Date(i.started_at).getTime()) : null),
    attempt: i.attempt ?? null,
    waiting: i.status === "pending" && i.waiting_reason === CLUSTER_WAIT_REASON ? i.waiting_detail ?? null : null,
    forced: forcedOf(i),
    restarting: i.node_restarting === true,
    waitsBehind: i.waits_behind ?? null,
    cancelRequestedAt: i.cancel_requested_at ?? null,
    cancelRequestedBy: i.cancel_requested_by ?? null,
    cancelReason: i.cancel_reason ?? null,
  }));
  return {
    id: String(data.id),
    name: data.name,
    description: data.description ?? null,
    targetType: data.target_type,
    targetId: data.target_id ? String(data.target_id) : null,
    targetName: data.target_name ?? null,
    commandType: data.command_type,
    commandData: parseJsonValue(data.command_data),
    priority: data.priority ?? null,
    scheduledAt: data.scheduled_at ?? null,
    expiresAt: data.expires_at ?? null,
    createdBy: data.created_by ?? null,
    createdAt: data.created_at,
    timeoutSeconds: data.timeout_seconds ?? null,
    counts: data.instance_counts ?? { total: runs.length, failed: 0, running: 0, pending: 0, success: 0, cancelled: 0 },
    runs,
    runsTotal: data.instances_total ?? runs.length,
  };
}

/** The command in a readable form: a command line or script as text, a software library package as name
 *  and version, repository packages as action, names and whether dependent packages may go too, anything
 *  else as its fields */
function CommandView({ type, data }: { type: string; data: unknown }) {
  const { t } = useI18n();
  const d = (data && typeof data === "object" ? data : {}) as Record<string, unknown>;
  const text = Array.isArray(d.command) ? d.command.join(" ") : typeof d.command === "string" ? d.command
    : typeof d.script === "string" ? d.script : null;
  if (text) return <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs">{text}</pre>;
  if (d.source === "repository" && (type === "install_package" || type === "update_package" || type === "uninstall_package")) {
    const names = Array.isArray(d.packageNames) ? d.packageNames.map(String) : [];
    return <FactGroup title={t("jobDetail.repository")} items={[
      [t("jobDetail.packageAction"), t(`jobDetail.packageActions.${type}`)],
      [t("jobDetail.packageNames"), <span key="names" className="font-mono" data-testid="job-package-names">{names.join(" ")}</span>],
      ...(type === "uninstall_package"
        ? [[t("jobDetail.dependents"), d.allowDependents === true ? t("jobDetail.dependentsRemoved") : t("jobDetail.dependentsKept")] as [string, string]]
        : []),
    ]} />;
  }
  if (type === "install_package" || type === "uninstall_package") {
    return <FactGroup title={t("jobDetail.package")} items={[
      [t("jobsPage.create.package"), String(d.packageName ?? d.packageId ?? "")],
      [t("jobsPage.create.version"), String(d.version ?? "")],
    ]} />;
  }
  if (Object.keys(d).length === 0) return <p className="text-sm text-muted-foreground">{t("jobDetail.noCommandData")}</p>;
  return <JsonDetails value={data} />;
}

/** A Windows update installation's output: one sentence from the agent's result object (installed,
 *  already installed, replaced, failed with Windows' hint); the raw output behind "Show raw". Outputs
 *  without a result object (Linux, older agents' errors) stay as they are. */
function PatchOutput({ output }: { output: string }) {
  const { t } = useI18n();
  const [raw, setRaw] = useState(false);
  const codes = useErrorCodes();
  const result = parsePatchResult(output);
  const pre = <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs">{output}</pre>;
  if (!result) return pre;
  return (
    <div className="space-y-2" data-testid="patch-output">
      <p className="text-sm">{patchResultSentence(result, t, undefined, undefined, codes)}</p>
      {result.note && <p className="text-sm text-muted-foreground">{result.note}</p>}
      <Button variant="link" size="sm" className="px-0" aria-expanded={raw} onClick={() => setRaw((v) => !v)}>
        {raw ? t("jobDetail.hideRaw") : t("jobDetail.showRaw")}
      </Button>
      {raw && pre}
    </div>
  );
}

interface RunLogLine { timestamp: string | null; level: string; message: string }

const LOG_LEVEL_CLASS: Record<string, string> = { error: "text-red-500", warn: "text-amber-500" };

/** An opened run's history (GET /jobs/{id}/instances/{run}/logs): one line per step the server recorded
 *  (started, cancelled, timed out, completed). Read when the run is opened and again when its state
 *  changes - never for the closed runs of the page. The server writes the messages in English: the known ones are
 *  shown in the user's language (the server's text as hover text), others as sent. */
function RunHistory({ jobId, runId, version }: { jobId: string; runId: string; version: string }) {
  const { t } = useI18n();
  const [history, setHistory] = useState<{ key: string; logs: RunLogLine[]; total: number; truncated: boolean } | null>(null);
  const [failed, setFailed] = useState(false);
  const key = `${runId}|${version}`;
  useEffect(() => {
    let active = true;
    apiClient.get<{ logs?: RunLogLine[]; total?: number; truncated?: boolean }>(
      `/jobs/${encodeURIComponent(jobId)}/instances/${encodeURIComponent(runId)}/logs`, { showErrorToast: false })
      .then((d) => {
        if (!active) return;
        if (!d) { setFailed(true); return; }
        setFailed(false);
        setHistory({ key, logs: d.logs ?? [], total: d.total ?? 0, truncated: d.truncated === true });
      })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [jobId, runId, key]);
  // the lines of an earlier state stay until the new ones are there (no flicker every change)
  const shown = history && history.key.startsWith(`${runId}|`) ? history : null;
  return (
    <div data-testid="run-history">
      <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("jobDetail.history.title")}</h4>
      {failed && !shown ? <p className="text-sm text-muted-foreground">{t("jobDetail.history.loadFailed")}</p>
        : !shown ? <p className="text-sm text-muted-foreground">…</p>
        : shown.logs.length === 0 ? <p className="text-sm text-muted-foreground">{t("jobDetail.history.none")}</p>
        : (
          <>
            {shown.truncated && (
              <p className="mb-1 text-xs text-muted-foreground">
                {t("jobDetail.history.truncated", { shown: shown.logs.length, total: shown.total })}
              </p>
            )}
            <ol className="space-y-0.5 text-xs">
              {shown.logs.map((line, i) => {
                const translated = translateJobLogMessage(line.message, t);
                return (
                  <li key={i} className="grid grid-cols-[auto_4.5rem_1fr] gap-x-3">
                    <span className="whitespace-nowrap text-muted-foreground">{formatDateTime(line.timestamp)}</span>
                    <span className={LOG_LEVEL_CLASS[line.level] ?? "text-muted-foreground"}>
                      {t(`jobDetail.history.level.${["info", "warn", "error", "debug"].includes(line.level) ? line.level : "info"}`)}
                    </span>
                    <span className="break-words" title={translated !== null ? line.message : undefined}>{translated ?? line.message}</span>
                  </li>
                );
              })}
            </ol>
          </>
        )}
    </div>
  );
}

export default function JobDetailPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const codes = useErrorCodes();
  const { hasPermission } = useAuth();
  const canExecute = hasPermission("jobs:execute");
  const canCancel = hasPermission("jobs:cancel");
  const params = useParams();
  const router = useRouter();
  const typeLabel = useJobTypeLabel();
  const jobId = params.id as string;

  const [job, setJob] = useState<JobDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [state, setState] = useState<string>("");
  const [offset, setOffset] = useState(0);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const fetchJob = useCallback(async () => {
    try {
      const q = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (state) q.set("instance_status", state);
      const data = await apiClient.get<Record<string, any>>(`/jobs/${jobId}?${q.toString()}`, { showErrorToast: false });
      if (!data) { setError(t("jobDetail.notFound")); return; }
      setJob(toJob(data));
      setError(null);
    } catch {
      setError(t("jobDetail.connectionFailed"));
    } finally {
      setLoading(false);
    }
  }, [jobId, state, offset, t]);

  useEffect(() => {
    // the first load on the next tick, then every 5 s: no state is set while the effect runs
    const first = setTimeout(fetchJob, 0);
    const interval = setInterval(fetchJob, 5000);
    return () => { clearTimeout(first); clearInterval(interval); };
  }, [fetchJob]);

  async function retryRun(runId: string) {
    setBusy(runId);
    try {
      const res = await apiClient.richPost(`/jobs/instances/${runId}/retry`, {}, { showErrorToast: false });
      if (!res.ok) toast.error(t("jobsPage.detail.retryFailed"), { description: res.error ?? undefined });
      await fetchJob();
    } finally {
      setBusy(null);
    }
  }

  async function retryAllFailed() {
    setBusy("all");
    try {
      const res = await apiClient.richPost(`/jobs/${jobId}/retry-failed`, {}, { showErrorToast: false });
      if (!res.ok) toast.error(t("jobsPage.detail.retryFailed"), { description: res.error ?? undefined });
      await fetchJob();
    } finally {
      setBusy(null);
    }
  }

  async function cancelOrDelete(cancel: boolean) {
    const name = job?.name ?? jobId;
    if (!(await confirm(cancel
      ? { title: t("jobsPage.detail.confirmCancel", { name }), body: t("jobsPage.detail.confirmCancelBody"),
        confirmLabel: t("jobsPage.detail.cancel"), tone: "danger", testId: "job-cancel-confirm" }
      : { title: t("jobsPage.detail.confirmDelete", { name }), confirmLabel: t("jobsPage.detail.delete"), tone: "danger",
        testId: "job-delete-confirm" }))) return;
    setBusy("delete");
    try {
      const result = await apiClient.delete<{ status: string; instancesCancelled?: number; cancelledAtAgent?: number;
        cancelRequested?: number }>(`/jobs/${jobId}`);
      // running installations: their cancel is requested - the agent stops before its next update
      if ((result?.cancelRequested ?? 0) > 0) {
        toast.info(t("cancelRun.jobRequested", { count: result?.cancelRequested ?? 0 }), { description: t("cancelRun.olderAgent"), duration: 10000 });
      }
      if (result?.status === "cancelled" && (result.instancesCancelled ?? 0) > 0) {
        const count = result.instancesCancelled ?? 0;
        const agent = result.cancelledAtAgent ?? 0;
        // a run the agent already has (fetched or started) is only marked: it may still run, and its result then
        // replaces the state
        if (agent > 0) {
          toast.success(t(count === 1 ? "jobsPage.detail.cancelledAtAgentOne" : "jobsPage.detail.cancelledAtAgent", { count, agent }),
            { description: t("jobsPage.detail.cancelledAtAgentHint"), duration: 10000 });
        } else {
          toast.success(t(count === 1 ? "jobsPage.detail.cancelledOne" : "jobsPage.detail.cancelled", { count }));
        }
      }
      if (cancel) await fetchJob(); else router.push("/jobs");
    } finally {
      setBusy(null);
    }
  }

  const back = (
    <Link href="/jobs" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="size-4" aria-hidden="true" />{t("jobDetail.back")}
    </Link>
  );

  if (loading || error || !job) {
    return (
      <div className="min-h-screen bg-background p-6">
        <div className="max-w-7xl">
          {back}
          <p className={`mt-4 text-sm ${error ? "text-red-500" : "text-muted-foreground"}`}>{error ?? (loading ? t("common.loading") : t("jobDetail.notFound"))}</p>
        </div>
      </div>
    );
  }

  const c = job.counts;
  const unfinished = c.running + c.pending > 0;
  const target = job.targetType === "device" && job.targetId
    ? <Link href={`/nodes/${job.targetId}`} className="hover:underline"><JobTarget type="device" name={job.targetName ?? job.runs[0]?.hostname} /></Link>
    : <JobTarget type={job.targetType} name={job.targetName} />;

  return (
    <div className="min-h-screen bg-background p-6">
      {dialog}
      <div className="max-w-7xl">
        {back}
        {/* Header: name and state, the facts in one line; the actions (destructive last, in red) */}
        <div className="mt-2 mb-6 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <h1 className="min-w-0 wrap-break-word text-2xl font-semibold">{job.name}</h1>
              <JobStateText state={jobState(c)} className="text-sm font-medium" />
            </div>
            <p className="mt-1 flex flex-wrap items-center gap-x-1.5 text-sm text-muted-foreground">
              <span>{typeLabel(job.commandType)}</span>·<span className="text-foreground/80">{target}</span>·
              <span>{job.createdBy ? t("jobDetail.createdBy", { user: job.createdBy, time: formatDateTime(job.createdAt) })
                : t("jobDetail.createdAt", { time: formatDateTime(job.createdAt) })}</span>
            </p>
            {job.description && <p className="mt-1 text-sm text-muted-foreground">{job.description}</p>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {c.failed > 0 && canExecute && (
              <BusyButton variant="outline" size="sm" onAction={retryAllFailed} disabled={busy !== null}>
                <RotateCcw aria-hidden="true" />{t("jobDetail.retryAllFailed", { count: c.failed })}
              </BusyButton>
            )}
            {!canCancel ? null : unfinished ? (
              <BusyButton variant="outline" size="sm" className="text-red-500 hover:text-red-500" onAction={() => cancelOrDelete(true)} disabled={busy !== null}>
                <Square aria-hidden="true" />{t("jobsPage.detail.cancel")}
              </BusyButton>
            ) : (
              <BusyButton variant="outline" size="sm" className="text-red-500 hover:text-red-500" onAction={() => cancelOrDelete(false)} disabled={busy !== null}>
                <Trash2 aria-hidden="true" />{t("jobsPage.detail.delete")}
              </BusyButton>
            )}
          </div>
        </div>

        <div className="space-y-14">
          <Section title={t("jobDetail.details")} icon={Info}>
            <FactGroups>
              {/* type, target, creator and time are in the header line - each fact once */}
              <FactGroup title={t("jobDetail.job")} items={[
                [t("jobDetail.scheduled"), job.scheduledAt ? formatDateTime(job.scheduledAt) : null],
                [t("jobDetail.expires"), job.expiresAt ? formatDateTime(job.expiresAt) : null],
                [t("jobDetail.timeout"), job.timeoutSeconds ? formatDuration(job.timeoutSeconds * 1000) : null],
                [t("jobDetail.priority"), job.priority !== null ? String(job.priority) : null],
              ]} />
              <div className="min-w-0">
                <h3 className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("jobDetail.command")}</h3>
                <CommandView type={job.commandType} data={job.commandData} />
                {/* an encoded PowerShell command, decoded on request (nothing is run) */}
                <DecodedPowerShell command={job.commandData} className="mt-3" />
              </div>
            </FactGroups>
          </Section>

          <Section title={t("jobDetail.runs", { count: c.total })} icon={ListChecks}>
            {/* The runs by state: each count once, in its tab */}
            <Tabs value={state || "all"} onValueChange={(v) => { setState(v === "all" ? "" : v); setOffset(0); setExpanded(null); }}>
              <TabsList variant="line" aria-label={t("jobDetail.runsByState")}
                className="mb-3 flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
                <TabsTrigger value="all">{t("jobsPage.tabs.all")} <span className="text-muted-foreground">{c.total}</span></TabsTrigger>
                {RUN_STATES.filter((s) => c[s] > 0 || s === state).map((s) => (
                  <TabsTrigger key={s} value={s} className={s === "failed" ? "text-red-500 dark:text-red-500" : ""}>
                    {t(`jobsPage.status.${s}`)} <span className={s === "failed" ? "" : "text-muted-foreground"}>{c[s]}</span>
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>

            {job.runs.length === 0 ? (
              <p className="border-t py-3 text-sm text-muted-foreground">{t("jobDetail.noInstances")}</p>
            ) : (
              <>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("jobDetail.node")}</TableHead>
                      <TableHead className="w-36">{t("jobsPage.columns.status")}</TableHead>
                      <TableHead>{t("jobsPage.detail.exitCode")}</TableHead>
                      <TableHead>{t("jobDetail.started")}</TableHead>
                      <TableHead>{t("jobDetail.duration")}</TableHead>
                      <TableHead>{t("jobDetail.attemptColumn")}</TableHead>
                      <TableHead className="w-28"><span className="sr-only">{t("jobDetail.actions")}</span></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {job.runs.map((run) => {
                      const open = expanded === run.id;
                      const noteKey = serverNoteKey(run);
                      // a Windows update installation's reason is its result object's sentence (as in the opened run), not the
                      // object itself; an error message or stderr stays first, as in failureReason
                      const patchResult = run.status === "failed" && !noteKey && job.commandType === "patch_install"
                        && !run.errorMessage?.trim() && !run.stderr?.trim() ? parsePatchResult(run.stdout) : null;
                      const reason = run.status === "failed"
                        ? (noteKey ? t(noteKey) : patchResult ? patchResultSentence(patchResult, t, undefined, undefined, codes) : failureReason(run))
                        : null;
                      // a cancelled run's note (the agent may still send a result; or why it was cancelled)
                      const note = run.status === "cancelled" ? (noteKey ? t(noteKey) : run.errorMessage?.trim() || null) : null;
                      return (
                        <Fragment key={run.id}>
                          <TableRow className="cursor-pointer" onClick={() => setExpanded(open ? null : run.id)} aria-expanded={open}>
                            <TableCell>
                              <span className="inline-flex items-center gap-1.5">
                                <ChevronDown className={`size-3.5 shrink-0 text-muted-foreground transition-transform ${open ? "" : "-rotate-90"}`} aria-hidden="true" />
                                <Link href={`/nodes/${run.nodeUuid ?? run.nodeId}`} className="font-medium hover:underline" onClick={(e) => e.stopPropagation()}>
                                  {run.hostname || run.nodeId}
                                </Link>
                              </span>
                              {run.waiting && (
                                <div className="mt-0.5 flex flex-wrap items-center gap-2 pl-5" onClick={(e) => e.stopPropagation()}>
                                  <ClusterInstallWaitLine detail={run.waiting} />
                                  {!run.forced && canInstallNow(run.waiting) && (
                                    <InstallNowButton nodeId={run.nodeUuid ?? run.nodeId} hostname={run.hostname}
                                      kind="job_instance" id={run.id} onDone={fetchJob} compact />
                                  )}
                                </div>
                              )}
                              {run.forced && (
                                <div className="mt-0.5 pl-5"><ForcedInstallNote forced={run.forced} /></div>
                              )}
                              {!run.waiting && run.waitsBehind && (
                                <div className="mt-0.5 pl-5"><WaitsBehindLine behind={run.waitsBehind} node={run.hostname || run.nodeId} /></div>
                              )}
                              {run.status === "running" && run.cancelRequestedAt && (
                                <p className="mt-0.5 pl-5 text-xs text-amber-600 dark:text-amber-400" data-testid="run-cancel-requested">
                                  {t(run.cancelReason ? "cancelRun.requestedByBecause" : "cancelRun.requestedBy",
                                    { by: run.cancelRequestedBy ?? "-", reason: run.cancelReason ?? "", time: formatDateTime(run.cancelRequestedAt) })}
                                </p>
                              )}
                            </TableCell>
                            <TableCell><JobStateText state={run.restarting ? "restarting" : run.status} /></TableCell>
                            <TableCell className={run.exitCode === null ? "text-muted-foreground" : run.exitCode === 0 ? "" : "text-red-500"}
                              title={(() => { const e = run.exitCode ? explainExitCode(codes, run.exitCode) : null; return e ? `${e.symbol}: ${e.meaning}` : undefined; })()}>
                              {run.exitCode ?? "-"}
                            </TableCell>
                            <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(run.startedAt)}</TableCell>
                            <TableCell className="whitespace-nowrap text-muted-foreground">{formatDuration(run.durationMs) || "-"}</TableCell>
                            <TableCell className="text-muted-foreground">{run.attempt ?? "-"}</TableCell>
                            <TableCell className="text-right">
                              {(run.status === "failed" || run.status === "cancelled") && canExecute && (
                                <BusyButton variant="ghost" size="sm" disabled={busy !== null}
                                  onAction={(e) => { e.stopPropagation(); return retryRun(run.id); }}>
                                  <RotateCcw aria-hidden="true" />{t("jobsPage.detail.retry")}
                                </BusyButton>
                              )}
                              {canCancel && ["pending", "queued", "running"].includes(run.status) && !run.cancelRequestedAt && (
                                <CancelRunButton jobId={job.id} runId={run.id} node={run.hostname || run.nodeId} status={run.status}
                                  installs={INSTALL_TYPES.includes(job.commandType)} onDone={fetchJob} />
                              )}
                            </TableCell>
                          </TableRow>
                          {/* Why it failed, under the row - without opening it */}
                          {reason && !open && (
                            <TableRow className="hover:bg-transparent">
                              <TableCell colSpan={7} className="pt-0">
                                {patchResult
                                  ? <p className="whitespace-normal pl-5 text-xs text-red-500" data-testid="run-reason">{reason}</p>
                                  : <pre className="max-h-40 overflow-auto whitespace-pre-wrap pl-5 font-mono text-xs text-red-500" data-testid="run-reason">{reason}</pre>}
                              </TableCell>
                            </TableRow>
                          )}
                          {note && !open && (
                            <TableRow className="hover:bg-transparent">
                              <TableCell colSpan={7} className="pt-0">
                                <p className="pl-5 text-xs whitespace-normal text-muted-foreground">{note}</p>
                              </TableCell>
                            </TableRow>
                          )}
                          {open && (
                            <TableRow className="hover:bg-transparent">
                              <TableCell colSpan={7} className="space-y-3 pb-4 pl-7 whitespace-normal">
                                <p className="text-xs text-muted-foreground">
                                  {[
                                    t("jobDetail.queuedAt", { time: formatDateTime(run.queuedAt) }),
                                    run.startedAt ? t("jobDetail.startedAt", { time: formatDateTime(run.startedAt) }) : null,
                                    run.completedAt ? t("jobDetail.finishedAt", { time: formatDateTime(run.completedAt) }) : null,
                                  ].filter(Boolean).join(" · ")}
                                </p>
                                {note && <p className="text-sm text-muted-foreground">{note}</p>}
                                {run.errorMessage && !note && (
                                  <div>
                                    <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("jobDetail.errorMessage")}</h4>
                                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs text-red-500">{noteKey ? t(noteKey) : run.errorMessage}</pre>
                                  </div>
                                )}
                                {run.stderr?.trim() && (
                                  <div>
                                    <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("jobDetail.errors")}</h4>
                                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs text-red-500">{run.stderr}</pre>
                                  </div>
                                )}
                                <div>
                                  <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("jobDetail.output")}</h4>
                                  {run.stdout?.trim()
                                    ? job.commandType === "patch_install"
                                      ? <PatchOutput output={run.stdout} />
                                      : <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs">{run.stdout}</pre>
                                    : <p className="text-sm text-muted-foreground">{t("jobDetail.noOutput")}</p>}
                                </div>
                                <RunHistory jobId={job.id} runId={run.id}
                                  version={`${run.status}|${run.startedAt ?? ""}|${run.completedAt ?? ""}|${run.attempt ?? ""}`} />
                              </TableCell>
                            </TableRow>
                          )}
                        </Fragment>
                      );
                    })}
                  </TableBody>
                </Table>
                {job.runsTotal > PAGE_SIZE && (
                  <div className="mt-3 flex items-center justify-between text-sm text-muted-foreground">
                    <span>{t("jobsPage.paging.range", { from: offset + 1, to: offset + job.runs.length, total: job.runsTotal })}</span>
                    <div className="flex gap-2">
                      <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
                        <ChevronLeft aria-hidden="true" />{t("jobsPage.paging.previous")}
                      </Button>
                      <Button variant="outline" size="sm" disabled={offset + job.runs.length >= job.runsTotal} onClick={() => setOffset(offset + PAGE_SIZE)}>
                        {t("jobsPage.paging.next")}<ChevronRight aria-hidden="true" />
                      </Button>
                    </div>
                  </div>
                )}
              </>
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}
