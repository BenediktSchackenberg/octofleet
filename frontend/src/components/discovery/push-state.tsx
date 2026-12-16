"use client";

import { useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatDateTime } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CopyButton } from "@/components/ui/copy-button";
import { EXAMPLES } from "./examples";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

export type PushJob = { id: string; status: string; step: string; attempt: number; error: string | null;
  host_fingerprint: string | null; transport: string; updated_at?: string | null;
  access_removal?: string | null; access_error?: string | null };

const PUSH_STATES = ["queued", "running", "retry", "awaiting_host_key", "waiting_for_agent", "succeeded", "failed"];
const TONE: Record<string, "good" | "bad" | "warn" | undefined> = { succeeded: "good", failed: "bad", awaiting_host_key: "warn", retry: "warn" };
/** A job in one of these states changes no more by itself */
export const FINAL_PUSH_STATES = ["succeeded", "failed"];
/** Run on the target: its host key fingerprints, to compare through a channel this page does not control */
export const HOST_KEY_COMMAND = 'for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$f"; done'; // i18n-ignore: a shell command

/**
 * A push job's state where the device is listed (Discovered row, Settings -> Discovery, Jobs): the state in words
 * (the internal step only on hover), the attempt, the error, and the two actions it may need - approve the SSH host
 * key (in a dialog: the fingerprint typed or pasted from the target, exactly) or retry now.
 */
export function PushState({ job, canPush, onChanged, target }: {
  job: PushJob; canPush: boolean; onChanged: () => void | Promise<void>; target?: string;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const state = PUSH_STATES.includes(job.status) ? d(`push.${job.status}`) : job.status;
  const [approving, setApproving] = useState(false);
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
      {canPush && (job.status === "failed" || job.status === "retry") && job.transport !== "winrm" &&
        <Button size="sm" variant="outline" onClick={() => void retry()}>{t("discovery.retryNow")}</Button>}
      {approving && job.host_fingerprint && <HostKeyDialog job={job} target={target} onClose={() => setApproving(false)}
        onApproved={async () => { setApproving(false); await onChanged(); }} />}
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

/**
 * Approving a target's SSH host key: the fingerprint this server received, and the command that shows the target's
 * own fingerprints - compared through a channel this page does not control (the console, an admin's session), then
 * typed or pasted exactly. A fingerprint copied from this page would prove nothing, so the page offers no copy of it.
 */
function HostKeyDialog({ job, target, onClose, onApproved }: {
  job: PushJob; target?: string; onClose: () => void; onApproved: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const h = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKey.${key}`, vars);
  const [entered, setEntered] = useState("");
  const [error, setError] = useState<string | null>(null);
  const matches = entered.trim() === job.host_fingerprint;
  const approve = async () => {
    const result = await apiClient.richPost(`/client-push/jobs/${job.id}/approve-host-key`, { fingerprint: entered.trim() },
      { showErrorToast: false });
    if (!result.ok) { setError(result.error); return; }
    await onApproved();
  };
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-w-2xl" data-testid="push-host-key-dialog">
        <DialogHeader>
          <DialogTitle>{target ? h("titleNamed", { target }) : h("title")}</DialogTitle>
          <DialogDescription>{h("intro")}</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 text-sm">
          <div>
            <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{h("received")}</div>
            <div className="break-all font-mono select-none" data-testid="push-host-key-received">{job.host_fingerprint}</div>
          </div>
          <div className="space-y-1">
            <p>{h("onTarget")}</p>
            <div className="flex flex-wrap items-start gap-2">
              <pre id={`push-host-key-command-${job.id}`} className="flex-1 overflow-x-auto whitespace-pre-wrap break-all rounded border bg-muted/40 p-2 font-mono text-xs">
                {HOST_KEY_COMMAND}</pre>
              <CopyButton text={HOST_KEY_COMMAND} box={`push-host-key-command-${job.id}`} testId="push-host-key-copy-command" />
            </div>
          </div>
          <label className="block space-y-1">
            <span className="font-medium">{h("enter")}</span>
            <Input value={entered} autoComplete="off" spellCheck={false} placeholder={EXAMPLES.hostFingerprint} className="font-mono"
              onChange={(e) => { setEntered(e.target.value); setError(null); }} data-testid="push-host-key-input" />
          </label>
          {entered.trim() && !matches && <p className="text-xs" data-testid="push-host-key-mismatch">
            <StateText tone="bad">{h("mismatch")}</StateText></p>}
          {error && <p role="alert"><StateText tone="bad">{error}</StateText></p>}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
          <Button disabled={!matches} onClick={() => void approve()} data-testid="push-host-key-approve">{h("approve")}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
