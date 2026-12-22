"use client";

import { useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CopyButton } from "@/components/ui/copy-button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { Account } from "./accounts-block";
import { EXAMPLES } from "./examples";
import { BusyButton } from "@/components/ui/busy-button";

/** Run on the target: its host key fingerprints, to compare through a channel this page does not control */
export const HOST_KEY_COMMAND = 'for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$f"; done'; // i18n-ignore: a shell command

/** Where a waiting job's approval dialog opens (the bell, the Tasks page, an event's link) */
export const approveHref = (jobId: string) => `/settings/discovery/push?approve=${encodeURIComponent(jobId)}`;
/** One installation's Details on the Client push page, and the installations a host key stopped for a reason */
export const jobHref = (jobId: string) => `/settings/discovery/push?job=${encodeURIComponent(jobId)}`;
export const stoppedHref = (reason: "mismatch" | "revoked") => `/settings/discovery/push?stopped=${reason}`;

/**
 * Approving a target's SSH host key - for a waiting installation job and for an account's Test alike: the
 * fingerprint this server received, and the command that shows the target's own fingerprints - compared through a
 * channel this page does not control (the console, an admin's session), then typed or pasted exactly. A fingerprint
 * copied from this page would prove nothing, so the page offers no copy of it. `approve` sends the typed
 * fingerprint and answers an error text, or null when it was approved.
 */
export function HostKeyDialog({ id, fingerprint, target, approve, onClose }: {
  id: string; fingerprint: string; target?: string; approve: (fingerprint: string) => Promise<string | null>; onClose: () => void;
}) {
  const { t } = useI18n();
  const h = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKey.${key}`, vars);
  const [entered, setEntered] = useState("");
  const [error, setError] = useState<string | null>(null);
  const matches = entered.trim() === fingerprint;
  const send = async () => setError(await approve(entered.trim()));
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
            <div className="break-all font-mono select-none" data-testid="push-host-key-received">{fingerprint}</div>
          </div>
          <div className="space-y-1">
            <p>{h("onTarget")}</p>
            <div className="flex flex-wrap items-start gap-2">
              <pre id={`push-host-key-command-${id}`} className="flex-1 overflow-x-auto whitespace-pre-wrap break-all rounded border bg-muted/40 p-2 font-mono text-xs">
                {HOST_KEY_COMMAND}</pre>
              <CopyButton text={HOST_KEY_COMMAND} box={`push-host-key-command-${id}`} testId="push-host-key-copy-command" />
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
          <BusyButton disabled={!matches} onAction={() => send()} data-testid="push-host-key-approve">{h("approve")}</BusyButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * An installation account's trust on first use: off by default. On, the first host key a target in the account's
 * scope presents is stored as "approved automatically (first use)"; a later other key still stops the job. The
 * risk in one sentence next to it.
 */
export function FirstUseSetting({ account, canEdit, onChanged }: { account: Account; canEdit: boolean; onChanged: () => Promise<void> }) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const h = (key: string) => t(`discovery.hostKey.${key}`);
  const [error, setError] = useState<string | null>(null);
  const set = async (on: boolean) => {
    if (on && !(await confirm({ title: h("firstUse"), body: h("firstUseConfirm"), confirmLabel: t("common.confirm"), tone: "danger",
      testId: "discovery-first-use-confirm" }))) return;
    const result = await apiClient.request(`/discovery/credentials/${account.id}`, {
      method: "PATCH", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trustFirstUse: on }) });
    setError(result.ok ? null : result.error);
    if (result.ok) await onChanged();
  };
  return (
    <div className="space-y-1" data-testid={`discovery-first-use-${account.id}`}>
      {dialog}
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={!canEdit} checked={!!account.trustFirstUse} onChange={(e) => void set(e.target.checked)} />
        {h("firstUse")}
      </label>
      <p className="max-w-4xl text-sm"><StateText tone={account.trustFirstUse ? "warn" : undefined}>{h("firstUseRisk")}</StateText></p>
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
    </div>
  );
}

/** The approval of the host key a Test met, then the Test again */
export function approveForTest(accountId: string, target: string) {
  return async (fingerprint: string): Promise<string | null> => {
    const result = await apiClient.richPost(`/discovery/credentials/${accountId}/approve-host-key`, { target, fingerprint },
      { showErrorToast: false });
    return result.ok ? null : result.error ?? "";
  };
}
