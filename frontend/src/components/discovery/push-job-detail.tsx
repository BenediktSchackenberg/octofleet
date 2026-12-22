"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { saveText } from "@/lib/download";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime, formatNumber } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Facts, StateText } from "@/components/ui/facts";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { CopyButton } from "@/components/ui/copy-button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { BusyButton } from "@/components/ui/busy-button";

export type PushStep = { attempt: number; step: string; startedAt: string; durationMs: number | null; result: string;
  detail: string | null };
export type PushJobDetail = {
  id: string; target: string | null; transport: string; status: string; step: string; attempt: number;
  error: string | null; host_fingerprint: string | null; created_at: string; updated_at: string | null;
  next_attempt_at: string | null; deadline_at: string | null; account: { id: string | null; name: string | null };
  /** the installer's combined output of the latest attempt (its tail, secrets masked by the server) */
  install_output: string | null; install_exit_code: number | null;
  steps: PushStep[];
};

/** The steps with words of their own; another step shows its internal name */
const STEP_NAMES = ["queued", "scope_checked", "host_key_read", "host_key_decision", "credential", "connected", "staged",
  "installed", "agent_online", "access_removed", "retried", "succeeded", "failed", "expired", "cancelled"];
const RESULT_TONE: Record<string, "good" | "bad" | "warn" | undefined> = {
  ok: "good", failed: "bad", waiting: "warn", retry: "warn", cancelled: "warn" };

/** A duration in ms as "850 ms", "4.2 s" or "3 min" */
function duration(ms: number | null): string {
  if (ms === null) return "-";
  if (ms < 1000) return `${formatNumber(ms)} ms`; // i18n-ignore: a unit
  if (ms < 120000) return `${formatNumber(ms / 1000, { maximumFractionDigits: 1 })} s`; // i18n-ignore: a unit
  return `${formatNumber(Math.round(ms / 60000))} min`; // i18n-ignore: a unit
}

/**
 * One installation job in detail (a dialog from its state - the job list, a Discovered row): its facts, and the
 * timeline of every attempt - each step with its time, duration, result and our words (the host key decision says
 * how: pinned, known_hosts, host CA, SSHFP, first use, waiting, refused) - and what the installer printed in the
 * latest attempt (its last lines; the server masked the token, passwords and keys). Read only when opened: lists
 * never read it. Download diagnostics saves the job's diagnostics file (facts, timeline, output, host key decision,
 * versions, the backend's lines of the job - no secrets; the server audits the download).
 */
export function PushJobDetailDialog({ jobId, onClose }: { jobId: string; onClose: () => void }) {
  const { t } = useI18n();
  const p = (key: string, vars?: Record<string, string | number>) => t(`discovered.push.detail.${key}`, vars);
  const [job, setJob] = useState<Loaded<PushJobDetail>>(LOADING);
  useEffect(() => {
    void load(`/client-push/jobs/${encodeURIComponent(jobId)}`, (r: PushJobDetail) => r).then(setJob);
  }, [jobId]);
  const data = job.data;
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const download = async () => {
    const answer = await apiClient.richGet<unknown>(`/client-push/jobs/${encodeURIComponent(jobId)}/diagnostics`,
      { showErrorToast: false });
    const saved = answer.ok && saveText(`client-push-${jobId}.json`, JSON.stringify(answer.data, null, 2) + "\n", "application/json");
    setDownloadError(saved ? null : answer.error ?? p("downloadFailed"));
  };
  const attempts = data ? [...new Set(data.steps.map((s) => s.attempt))] : [];
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-h-[90vh] max-w-4xl overflow-y-auto" data-testid="push-job-detail">
        <DialogHeader>
          <DialogTitle>{data?.target ? p("titleNamed", { target: data.target }) : p("title")}</DialogTitle>
          <DialogDescription>{p("intro")}</DialogDescription>
        </DialogHeader>
        {job.error && <p role="alert" className="text-sm"><StateText tone="bad">{job.error}</StateText></p>}
        {!data && !job.error && <p className="text-sm text-muted-foreground">{t("common.loading")}</p>}
        {data && <div className="space-y-6 text-sm">
          <div className="[&>dl+dl]:border-t-0">
          <Facts columns={2} items={[
            [p("account"), data.account.name ?? p("accountDeleted")],
            [p("transport"), data.transport.toUpperCase()],
            [p("state"), <span key="state" title={data.step}>{t(`discovered.push.${data.status}`)}</span>],
            [p("attempts"), formatNumber(data.attempt)],
            [p("queued"), formatDateTime(data.created_at)],
            [p("updated"), formatDateTime(data.updated_at)],
            [p("nextAttempt"), data.status === "retry" ? formatDateTime(data.next_attempt_at) : null],
            [p("deadline"), formatDateTime(data.deadline_at)],
          ]} />
          {/* the host key and the error in full, on rows of their own: the admin compares the fingerprint character by
              character, so it wraps (break-all) and is never cut with "..." (a cut value has only a hover text) */}
          <Facts wrap items={[
            [p("fingerprint"), data.host_fingerprint && <span key="fp" className="flex flex-wrap items-start gap-2">
              <span className="min-w-0 flex-1 break-all font-mono" id="push-job-fingerprint" data-testid="push-job-fingerprint">{data.host_fingerprint}</span>
              <CopyButton text={data.host_fingerprint} box="push-job-fingerprint" ariaLabel={p("copyFingerprint")} testId="push-job-fingerprint-copy" /></span>],
            [p("error"), data.error && <span key="error" className="flex flex-wrap items-start gap-2">
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]" id="push-job-error" data-testid="push-job-error"><StateText tone="bad">{data.error}</StateText></span>
              <CopyButton text={data.error} box="push-job-error" ariaLabel={p("copyError")} testId="push-job-error-copy" /></span>],
          ]} />
          </div>
          <div className="space-y-2" data-testid="push-job-timeline">
            <h3 className="font-semibold">{p("timeline")}</h3>
            {data.steps.length === 0 && <p className="text-muted-foreground">{p("noSteps")}</p>}
            {attempts.map((attempt) => (
              <div key={attempt} className="space-y-1">
                <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{p("attempt", { n: attempt })}</div>
                {/* fixed columns: the detail takes the rest and wraps anywhere (a fingerprint, a path, a URL), so the
                    dialog never scrolls sideways */}
                <Table className="table-fixed">
                  <TableHeader><TableRow>
                    <TableHead className="w-40">{p("time")}</TableHead><TableHead className="w-36">{p("step")}</TableHead>
                    <TableHead className="w-20">{p("duration")}</TableHead><TableHead className="w-24">{p("result")}</TableHead>
                    <TableHead>{p("detail")}</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>
                    {data.steps.filter((s) => s.attempt === attempt).map((s, i) => (
                      <TableRow key={i} data-testid={`push-step-${s.step}`}>
                        <TableCell className="whitespace-nowrap">{formatDateTime(s.startedAt)}</TableCell>
                        <TableCell className="whitespace-normal" title={s.step}>
                          {STEP_NAMES.includes(s.step) ? p(`steps.${s.step}`) : s.step}</TableCell>
                        <TableCell className="whitespace-nowrap">{duration(s.durationMs)}</TableCell>
                        <TableCell><StateText tone={RESULT_TONE[s.result]}>{p(`results.${s.result}`)}</StateText></TableCell>
                        <TableCell className="whitespace-normal [overflow-wrap:anywhere]" data-testid="push-step-detail">{s.detail}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ))}
          </div>
          <div className="space-y-2" data-testid="push-job-output">
            <h3 className="font-semibold">{p("output")}
              {data.install_exit_code !== null && <span className="ml-2 font-normal text-muted-foreground">
                {p("exitCode", { code: data.install_exit_code })}</span>}</h3>
            {data.install_output
              ? <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-all rounded border bg-muted/40 p-2 font-mono text-xs">
                {data.install_output}</pre>
              : <p className="text-muted-foreground">{p("noOutput")}</p>}
          </div>
        </div>}
        {downloadError && <p role="alert" className="text-sm"><StateText tone="bad">{downloadError}</StateText></p>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <span className="mr-auto text-xs text-muted-foreground">{p("diagnosticsHelp")}</span>
          <BusyButton variant="outline" onAction={() => download()} disabled={!data} data-testid="push-job-diagnostics">
            {p("diagnostics")}</BusyButton>
          <Button variant="outline" onClick={onClose}>{p("close")}</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
