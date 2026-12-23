"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import Link from "next/link";
import { HostKeyDialog } from "./host-key-approval";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { PushJobDetailDialog } from "./push-job-detail";
import { HOST_KEYS_HREF } from "./host-keys-block";
import { BusyButton } from "@/components/ui/busy-button";

export type PushJob = { id: string; status: string; step: string; attempt: number; error: string | null;
  /** after a host key refusal: whether a host key decision changed since (only then a retry can work) */
  trust_changed?: boolean | null;
  host_fingerprint: string | null; transport: string; updated_at?: string | null;
  access_removal?: string | null; access_error?: string | null;
  /** its installation account was deleted: the next step is Install agent with another account, not Retry */
  account_gone?: boolean | null };

const PUSH_STATES = ["queued", "running", "retry", "awaiting_host_key", "waiting_for_agent", "succeeded", "failed", "cancelled"];
/** An install that is not finished: it can be cancelled (client_push.cancel_job) */
export const OPEN_PUSH_STATES = ["queued", "running", "retry", "awaiting_host_key", "waiting_for_agent"];
/** Failed steps with words of their own ("Expired: host key never approved") */
const FAILED_STEPS = ["host_key_expired", "host_key_mismatch", "needs_action"];
/** Retry steps with words of their own ("Installer timed out - one automatic retry") */
const RETRY_STEPS = ["install_timeout_retry"];
const TONE: Record<string, "good" | "bad" | "warn" | undefined> = { succeeded: "good", failed: "bad", awaiting_host_key: "warn", retry: "warn" };
/** A job in one of these states changes no more by itself */
export const FINAL_PUSH_STATES = ["succeeded", "failed", "cancelled"];

/** Retry now can work: failed or waiting for a retry, not Windows, not a refused key (until a decision changed), and
 * its account still there - a cancelled job or one whose account was deleted is installed again (Install agent) */
export const retryable = (job: PushJob) => (job.status === "failed" || job.status === "retry") && job.transport !== "winrm"
  && !(job.status === "failed" && job.step === "host_key_mismatch" && !job.trust_changed) && !job.account_gone;

/**
 * Cancel install - a queued install, one waiting for a retry or a host key approval, running, or waiting for its
 * agent: asked in the app's dialog naming the host, then stopped (its enrollment token revoked, audited).
 */
export function useCancelInstall(onChanged: () => void | Promise<void>) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const cancel = async (jobId: string, target?: string) => {
    const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.push.cancel.${key}`, vars);
    if (!(await confirm({ title: target ? d("titleNamed", { target }) : d("title"), body: d("body"), confirmLabel: d("confirm"),
      tone: "danger", testId: "push-cancel-confirm" }))) return;
    if (await apiClient.post(`/client-push/jobs/${jobId}/cancel`, {})) await onChanged();
  };
  return { cancel, dialog };
}
/** A job in one of these states still changes by itself: its list reads it again every POLL_MS */
export const MOVING_PUSH_STATES = ["queued", "running", "retry"];
const POLL_MS = 5000;

/** Read a list again while one of its jobs is moving (queued -> running -> waiting for a host key ...) */
export function usePushPolling(jobs: (PushJob | null | undefined)[], reload: () => void | Promise<void>) {
  const moving = jobs.some((job) => job && MOVING_PUSH_STATES.includes(job.status));
  useEffect(() => {
    if (!moving) return;
    const timer = setInterval(() => void reload(), POLL_MS);
    return () => clearInterval(timer);
  }, [moving, reload]);
}

/**
 * A push job's state where the device is listed (Discovered row, Settings -> Discovery, Jobs): the state in words
 * (the internal step only on hover), the attempt, the error, and the two actions it may need - approve the SSH host
 * key (in a dialog: the fingerprint typed or pasted from the target, exactly) or retry now. Details opens the job's
 * timeline (read only then: the lists never read it).
 */
/** Trusted host keys, filtered to the host whose key was refused */
export const checkHostKeysHref = (target?: string) => `${HOST_KEYS_HREF}${target ? `?search=${encodeURIComponent(target)}` : ""}`;
/** A refused host key: Retry would be refused again until a host key decision changed (client_push.retry_now) */
export const refusedKey = (job: PushJob) => job.status === "failed" && job.step === "host_key_mismatch" && !job.trust_changed;

export function PushState({ job, canPush, onChanged, target, openApproval = false, openDetails = false, stateOnly = false, removed = null,
  onLinkClosed }: {
  job: PushJob; canPush: boolean; onChanged: () => void | Promise<void>; target?: string;
  /** What became of the agent this job installed (the device's newest history item): its state comes first */
  removed?: AgentRemoval | null;
  /** Open the approval dialog right away (a link from the bell, the Tasks page or an event) */
  openApproval?: boolean;
  /** The row's one action is elsewhere (Fleet -> Discovered: Retry now or Check host keys is the row's primary
   * button, Approve a waiting job's host key - ApproveHostKeyButton): the state only */
  stateOnly?: boolean;
  /** Open the job's Details right away (the link of a count on Trusted host keys or Client push) */
  openDetails?: boolean;
  /** A dialog the link opened was closed: the page drops the link's parameter, so the same link opens it again */
  onLinkClosed?: () => void;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const state = (job.status === "failed" && FAILED_STEPS.includes(job.step))
    || (job.status === "retry" && RETRY_STEPS.includes(job.step)) ? d(`push.steps.${job.step}`)
    : PUSH_STATES.includes(job.status) ? d(`push.${job.status}`) : job.status;
  // the link's dialog follows the URL: a link clicked on this very page opens it too (user 2026-12-20: "links to nowhere")
  const [approvingOwn, setApproving] = useState(false);
  const approving = approvingOwn || (openApproval && job.status === "awaiting_host_key");
  const [detailsOwn, setDetails] = useState(false);
  const details = detailsOwn || openDetails;
  const closeApproval = () => { setApproving(false); if (openApproval) onLinkClosed?.(); };
  // a refused host key: Retry would be refused again until a host key decision changed - check the trusted keys first
  const refused = refusedKey(job);
  const retry = async () => {
    if (await apiClient.post(`/client-push/jobs/${job.id}/retry`, {})) await onChanged();
  };
  const { cancel, dialog: cancelDialog } = useCancelInstall(onChanged);
  // installed, then the agent removed: the device's state is the removal ("Agent removed on the device 17.12 14:40"),
  // the install a line under it
  if (job.status === "succeeded" && removed)
    return (
      <div data-testid={`push-state-${job.id}`} className="space-y-1">
        <div data-testid="push-state-text"><StateText tone="warn">{d(`push.gone.${removed.how}`, { time: formatDateTime(removed.at) })}</StateText></div>
        {job.updated_at && <div className="text-muted-foreground">{d("history.installed", { time: formatDateTime(job.updated_at) })}</div>}
      </div>
    );
  return (
    <div data-testid={`push-state-${job.id}`} className="space-y-1">
      <div title={job.step} data-testid="push-state-text"><StateText tone={TONE[job.status]}>{state}</StateText>
        {job.attempt > 1 && <span className="text-muted-foreground"> - {d("attempt", { n: job.attempt })}</span>}</div>
      {job.updated_at && <div className="text-muted-foreground">{formatDateTime(job.updated_at)}</div>}
      {/* a deliberate cancel is no error: its reason ("Cancelled by admin") in the neutral state colour */}
      {job.error && <div data-testid="push-state-error">
        <StateText tone={job.status === "cancelled" ? undefined : "bad"}>{job.error}</StateText></div>}
      {job.access_removal === "removed" && <div data-testid="push-access"><StateText tone="good">{d("push.accessRemoved")}</StateText></div>}
      {job.access_removal === "not_found" && <div data-testid="push-access"><StateText tone="warn">{d("push.accessNotFound")}</StateText></div>}
      {job.access_removal === "failed" && <div data-testid="push-access"><StateText tone="bad">{job.access_error ?? d("push.accessFailed")}</StateText></div>}
      {job.status === "awaiting_host_key" && job.host_fingerprint && <div className="break-all font-mono">{job.host_fingerprint}</div>}
      {canPush && !stateOnly && job.status === "awaiting_host_key" && job.host_fingerprint &&
        <Button size="sm" onClick={() => setApproving(true)} data-testid="push-approve-host-key">{t("discovery.trustHostKey")}</Button>}
      {refused && !stateOnly && <Link className="block underline hover:text-foreground" data-testid="push-check-host-keys"
        href={checkHostKeysHref(target)}>{d("push.checkHostKeys")}</Link>}
      {job.account_gone && (job.status === "failed" || job.status === "retry") && <div data-testid="push-account-gone">
        <StateText tone="warn">{d("push.accountGone")}</StateText></div>}
      {canPush && !stateOnly && retryable(job) &&
        <BusyButton size="sm" variant="outline" onAction={() => retry()}>{t("discovery.retryNow")}</BusyButton>}
      {canPush && !stateOnly && OPEN_PUSH_STATES.includes(job.status) &&
        <BusyButton size="sm" variant="outline" onAction={() => cancel(job.id, target)} data-testid="push-cancel">
          {d("push.cancel.action")}</BusyButton>}
      {cancelDialog}
      <button type="button" className="block underline hover:text-foreground" onClick={() => setDetails(true)}
        data-testid="push-details">{d("push.details")}</button>
      {details && <PushJobDetailDialog jobId={job.id} onClose={() => { setDetails(false); if (openDetails) onLinkClosed?.(); }} />}
      {approving && job.host_fingerprint && <HostKeyDialog id={job.id} fingerprint={job.host_fingerprint} target={target}
        onClose={closeApproval} approve={async (fingerprint) => {
          const result = await apiClient.richPost(`/client-push/jobs/${job.id}/approve-host-key`, { fingerprint }, { showErrorToast: false });
          if (!result.ok) return result.error ?? "";
          closeApproval();
          await onChanged();
          return null;
        }} />}
    </div>
  );
}

/** A waiting job's one action where the row has a slot for it (Fleet -> Discovered): Approve, then the dialog */
export function ApproveHostKeyButton({ job, target, onChanged, className, label }: {
  job: PushJob; target?: string; onChanged: () => void | Promise<void>; className?: string; label: string;
}) {
  const { t } = useI18n();
  const [approving, setApproving] = useState(false);
  if (!job.host_fingerprint) return null;
  return (
    <>
      <Button size="sm" className={className} onClick={() => setApproving(true)} title={t("discovery.trustHostKey")}
        data-testid="push-approve-host-key">{label}</Button>
      {approving && <HostKeyDialog id={job.id} fingerprint={job.host_fingerprint} target={target}
        onClose={() => setApproving(false)} approve={async (fingerprint) => {
          const result = await apiClient.richPost(`/client-push/jobs/${job.id}/approve-host-key`, { fingerprint }, { showErrorToast: false });
          if (!result.ok) return result.error ?? "";
          setApproving(false);
          await onChanged();
          return null;
        }} />}
    </>
  );
}

/** What became of an installed agent: removed on the device (its goodbye), uninstalled from the console, node deleted */
export type AgentRemoval = { at: string; how: "node_deleted" | "uninstalled" | "removed_on_device" };

/** One install job of a device (any of its rows), and what became of its agent (discovered_merge.HISTORY_OF) */
export type PushHistoryItem = { id: string; status: string; step: string; createdAt: string; updatedAt: string;
  error: string | null; removed: AgentRemoval | null };

/**
 * The earlier installs of a device - every job of every row the device has but the newest, which is the state above
 * it (PushState, with its removal): folded as "4 earlier installs", each on hover and when opened with what became of
 * its agent - "Installed 17.12 14:30 - agent removed on the device 17.12 14:40", "Failed 15.12 08:06".
 */
export function PushHistory({ items }: { items: PushHistoryItem[] }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const earlier = items.slice(1);
  if (!earlier.length) return null;
  const line = (item: PushHistoryItem) =>
    (item.status === "succeeded" ? d("history.installed", { time: formatDateTime(item.updatedAt) })
      : d("history.other", { state: PUSH_STATES.includes(item.status) ? d(`push.${item.status}`) : item.status,
        time: formatDateTime(item.updatedAt) }))
    + (item.removed ? ` - ${d(`history.${item.removed.how}`, { date: formatDateTime(item.removed.at) })}` : "");
  const lines = earlier.map(line);
  return (
    <details className="mt-1 text-muted-foreground" data-testid="discovered-push-history">
      <summary className="cursor-pointer hover:text-foreground" title={lines.join("\n")}>
        {earlier.length === 1 ? d("history.earlierOne") : d("history.earlier", { n: earlier.length })}</summary>
      <ul className="mt-1 space-y-0.5">
        {earlier.map((item, index) => <li key={item.id}>{lines[index]}</li>)}
      </ul>
    </details>
  );
}
