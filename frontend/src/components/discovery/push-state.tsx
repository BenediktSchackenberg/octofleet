"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatDateTime } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import Link from "next/link";
import { HostKeyDialog } from "./host-key-approval";
import { HOST_KEYS_HREF } from "./host-keys-block";

export type PushJob = { id: string; status: string; step: string; attempt: number; error: string | null;
  /** after a host key refusal: whether a host key decision changed since (only then a retry can work) */
  trust_changed?: boolean | null;
  host_fingerprint: string | null; transport: string; updated_at?: string | null;
  access_removal?: string | null; access_error?: string | null };

const PUSH_STATES = ["queued", "running", "retry", "awaiting_host_key", "waiting_for_agent", "succeeded", "failed"];
/** Failed steps with words of their own ("Expired: host key never approved") */
const FAILED_STEPS = ["host_key_expired", "host_key_mismatch"];
const TONE: Record<string, "good" | "bad" | "warn" | undefined> = { succeeded: "good", failed: "bad", awaiting_host_key: "warn", retry: "warn" };
/** A job in one of these states changes no more by itself */
export const FINAL_PUSH_STATES = ["succeeded", "failed"];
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
 * key (in a dialog: the fingerprint typed or pasted from the target, exactly) or retry now.
 */
export function PushState({ job, canPush, onChanged, target, openApproval = false }: {
  job: PushJob; canPush: boolean; onChanged: () => void | Promise<void>; target?: string;
  /** Open the approval dialog right away (a link from the bell, the Tasks page or an event) */
  openApproval?: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const state = job.status === "failed" && FAILED_STEPS.includes(job.step) ? d(`push.steps.${job.step}`)
    : PUSH_STATES.includes(job.status) ? d(`push.${job.status}`) : job.status;
  const [approving, setApproving] = useState(openApproval && job.status === "awaiting_host_key");
  // a refused host key: Retry would be refused again until a host key decision changed - check the trusted keys first
  const refused = job.status === "failed" && job.step === "host_key_mismatch" && !job.trust_changed;
  const retry = async () => {
    if (await apiClient.post(`/client-push/jobs/${job.id}/retry`, {})) await onChanged();
  };
  return (
    <div data-testid={`push-state-${job.id}`} className="space-y-1">
      <div title={job.step} data-testid="push-state-text"><StateText tone={TONE[job.status]}>{state}</StateText>
        {job.attempt > 1 && <span className="text-muted-foreground"> - {d("attempt", { n: job.attempt })}</span>}</div>
      {job.updated_at && <div className="text-muted-foreground">{formatDateTime(job.updated_at)}</div>}
      {job.error && <div><StateText tone="bad">{job.error}</StateText></div>}
      {job.access_removal === "removed" && <div data-testid="push-access"><StateText tone="good">{d("push.accessRemoved")}</StateText></div>}
      {job.access_removal === "not_found" && <div data-testid="push-access"><StateText tone="warn">{d("push.accessNotFound")}</StateText></div>}
      {job.access_removal === "failed" && <div data-testid="push-access"><StateText tone="bad">{job.access_error ?? d("push.accessFailed")}</StateText></div>}
      {job.status === "awaiting_host_key" && job.host_fingerprint && <div className="break-all font-mono">{job.host_fingerprint}</div>}
      {canPush && job.status === "awaiting_host_key" && job.host_fingerprint &&
        <Button size="sm" onClick={() => setApproving(true)} data-testid="push-approve-host-key">{t("discovery.trustHostKey")}</Button>}
      {refused && <Link className="block underline hover:text-foreground" data-testid="push-check-host-keys"
        href={`${HOST_KEYS_HREF}${target ? `?search=${encodeURIComponent(target)}` : ""}`}>{d("push.checkHostKeys")}</Link>}
      {canPush && (job.status === "failed" || job.status === "retry") && job.transport !== "winrm" && !refused &&
        <Button size="sm" variant="outline" onClick={() => void retry()}>{t("discovery.retryNow")}</Button>}
      {approving && job.host_fingerprint && <HostKeyDialog id={job.id} fingerprint={job.host_fingerprint} target={target}
        onClose={() => setApproving(false)} approve={async (fingerprint) => {
          const result = await apiClient.richPost(`/client-push/jobs/${job.id}/approve-host-key`, { fingerprint }, { showErrorToast: false });
          if (!result.ok) return result.error ?? "";
          setApproving(false);
          await onChanged();
          return null;
        }} />}
    </div>
  );
}

/** One install job of a device (any of its rows), and what became of its agent (discovered_merge.HISTORY_OF) */
export type PushHistoryItem = { id: string; status: string; step: string; createdAt: string; updatedAt: string;
  error: string | null; removed: { at: string; how: "node_deleted" | "uninstalled" } | null };

/**
 * The install history of a device - every job of every row the device has, newest first: "Installed 16.12 21:03 -
 * agent removed 17.12 (node deleted)", "Failed 15.12 08:06". The newest job is the state above it, so it is listed
 * here only when its agent was removed since.
 */
export function PushHistory({ items }: { items: PushHistoryItem[] }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const shown = items.filter((item, index) => index > 0 || item.removed);
  if (!shown.length) return null;
  return (
    <ul className="mt-1 space-y-0.5 text-muted-foreground" data-testid="discovered-push-history">
      {shown.map((item) => (
        <li key={item.id}>
          {item.status === "succeeded" ? d("history.installed", { time: formatDateTime(item.updatedAt) })
            : d("history.other", { state: PUSH_STATES.includes(item.status) ? d(`push.${item.status}`) : item.status,
              time: formatDateTime(item.updatedAt) })}
          {item.removed && ` - ${d(`history.${item.removed.how}`, { date: formatDate(item.removed.at) })}`}
        </li>
      ))}
    </ul>
  );
}
