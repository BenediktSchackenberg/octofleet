"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { BusyButton } from "@/components/ui/busy-button";

/** An installation account as the dialog shows it: name, user and scope */
export type InstallAccount = { id: string; name: string; kind: string; username?: string | null; scope?: string | null };

/** A device Install agent is asked for: its row's id (discovery_hosts) and what identifies it to the admin */
export type InstallHost = { id: string; name: string; ip: string | null; mac: string | null };

/** What the server found before anything starts (client_push.precheck): per host whether it can be installed, why
 * not, and whether its SSH host key is known - else the install waits for an approval */
type Problem = { code: string; text: string; node?: { id: string; hostname: string } | null; scope?: string | null;
  /** it does not stop the install (a name that does not resolve now is resolved again at each attempt) */
  warning?: boolean };
type Check = { hostId: string; address: string | null; ok: boolean; problems: Problem[];
  hostKey: "known" | "approval" | "first_use" | null; hostKeyVia?: string | null };
type Precheck = { hosts: Check[] };
type Queued = { queued: { hostId: string; jobId: string }[]; skipped: { hostId: string; text: string }[] };

const formatMac = (mac: string) => mac.match(/.{2}/g)?.join(":") ?? mac;
const PROBLEMS = ["outside_scope", "unresolved", "has_agent", "active_job", "windows", "no_address", "wrong_kind", "not_found",
  "disabled", "cluster", "not_seen"];

/**
 * Install agent - for one device and for the devices chosen in the list alike: which host (name, IP, MAC) or how
 * many, which account (user and scope), the sentence of what Install does, and what the server checked before
 * anything starts - inside the account's scope, the SSH host key known (else the install waits for an approval). Only
 * Install starts it; Cancel and closing the dialog start nothing.
 */
export function InstallDialog({ hosts, accounts, onClose, onDone }: {
  hosts: InstallHost[]; accounts: InstallAccount[]; onClose: () => void; onDone: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.installDialog.${key}`, vars);
  const ssh = accounts.filter((a) => a.kind === "ssh");
  const [picked, setPicked] = useState(ssh.length === 1 ? ssh[0].id : "");
  const [checked, setChecked] = useState<{ account: string; result: Precheck | null; error: string | null } | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const account = ssh.find((a) => a.id === picked);
  const single = hosts.length === 1 ? hosts[0] : null;
  const hostIds = hosts.map((h) => h.id).join(",");

  // the pre-check runs again for every account chosen (scope and host key trust are the account's)
  useEffect(() => {
    if (!picked) return;
    let current = true;
    void apiClient.richPost<Precheck>("/client-push/precheck", { hostIds: hostIds.split(","), credentialId: picked },
      { showErrorToast: false }).then((answer) => {
      if (current) setChecked({ account: picked, result: answer.data, error: answer.ok ? null : answer.error });
    });
    return () => { current = false; };
  }, [picked, hostIds]);

  const check = checked?.account === picked ? checked : null;
  const byHost = new Map((check?.result?.hosts ?? []).map((c) => [c.hostId, c]));
  const ready = (check?.result?.hosts ?? []).filter((c) => c.ok);
  const outside = (check?.result?.hosts ?? []).filter((c) => c.problems.some((p) => p.code === "outside_scope")).length;
  const approval = ready.filter((c) => c.hostKey === "approval").length;
  const who = account ? (account.username ? `${account.name} (${account.username})` : account.name) : "";
  const problemText = (p: Problem) => PROBLEMS.includes(p.code)
    ? d(`problem.${p.code}`, { scope: p.scope ?? "", node: p.node?.hostname ?? "" }) : p.text;

  const install = async () => {
    if (!account || !ready.length) return;
    setSending(true); setError(null);
    const answer = single
      ? await apiClient.richPost(`/without-agent/${single.id}/push`, { credentialId: account.id, transport: "ssh" }, { showErrorToast: false })
      : await apiClient.richPost<Queued>("/client-push/bulk", { hostIds: ready.map((c) => c.hostId), credentialId: account.id },
        { showErrorToast: false });
    setSending(false);
    if (!answer.ok) { setError(answer.error); return; }
    await onDone();
    onClose();
  };

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-w-xl" data-testid="install-dialog">
        <DialogHeader>
          <DialogTitle>{single ? d("titleOne", { host: single.name }) : d("titleMany", { n: hosts.length })}</DialogTitle>
          <DialogDescription>{d("intro")}</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 text-sm">
          {single
            ? <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1" data-testid="install-dialog-host">
                <dt className="text-muted-foreground">{d("host")}</dt><dd className="break-all">{single.name}</dd>
                <dt className="text-muted-foreground">{d("ip")}</dt><dd className="break-all">{single.ip ?? "-"}</dd>
                <dt className="text-muted-foreground">{d("mac")}</dt><dd>{single.mac ? formatMac(single.mac) : "-"}</dd>
              </dl>
            : <ul className="max-h-48 space-y-0.5 overflow-y-auto rounded border p-2 text-xs" data-testid="install-dialog-hosts">
                {hosts.map((h) => {
                  const c = byHost.get(h.id);
                  return <li key={h.id} className="break-all">
                    {h.name}{h.ip && h.ip !== h.name ? ` - ${h.ip}` : ""}
                    {c && !c.ok && <> - <StateText tone="bad">{c.problems.map(problemText).join("; ")}</StateText></>}
                    {c?.ok && c.hostKey === "approval" && <> - <StateText tone="warn">{d("needsApprovalShort")}</StateText></>}
                  </li>;
                })}
              </ul>}
          <label className="block space-y-1">
            <span className="font-medium">{d("account")}</span>
            {ssh.length === 0
              ? <p className="text-muted-foreground">{t("discovered.noInstallAccount")}</p>
              : <select className={`${SELECT_FIELD} w-full`} value={picked} onChange={(ev) => setPicked(ev.target.value)}
                  data-testid="install-dialog-account">
                  {ssh.length > 1 && <option value="">{d("chooseAccount")}</option>}
                  {ssh.map((a) => <option key={a.id} value={a.id}>
                    {d("accountOption", { name: a.name, user: a.username ?? "-", scope: a.scope || d("noScope") })}</option>)}
                </select>}
          </label>
          {account && <p data-testid="install-dialog-sentence">
            {single ? d("sentenceOne", { host: single.name, account: who }) : d(ready.length === 1 ? "sentenceManyOne" : "sentenceMany", { n: ready.length, account: who })}</p>}
          {account && !check && <p className="text-muted-foreground" role="status">{d("checking")}</p>}
          {check?.error && <p role="alert"><StateText tone="bad">{check.error}</StateText></p>}
          {single && account && (() => {
            const c = byHost.get(single.id);
            if (!c) return null;
            return <div className="space-y-1" data-testid="install-dialog-check">
              {c.problems.map((p) => <p key={p.code}><StateText tone={p.warning ? "warn" : "bad"}>{problemText(p)}</StateText>
                {p.node && <> <Link className="underline" href={`/nodes/${encodeURIComponent(p.node.id)}`}>{d("openNode")}</Link></>}</p>)}
              {c.ok && c.address && c.address !== single.ip && c.address !== single.name &&
                <p className="text-muted-foreground">{d("connectsTo", { address: c.address })}</p>}
              {c.ok && c.hostKey === "known" && <p><StateText tone="good">{d("keyKnown")}</StateText></p>}
              {c.ok && c.hostKey === "first_use" && <p><StateText tone="warn">{d("keyFirstUse")}</StateText></p>}
              {c.ok && c.hostKey === "approval" && <p><StateText tone="warn">{d("keyApproval")}</StateText></p>}
            </div>;
          })()}
          {!single && check?.result && <p data-testid="install-dialog-summary">
            {d("summary", { ok: ready.length, n: hosts.length })}
            {outside > 0 && ` ${d("summaryOutside", { n: outside })}`}
            {approval > 0 && ` ${d(approval === 1 ? "summaryApprovalOne" : "summaryApproval", { n: approval })}`}</p>}
          {error && <p role="alert"><StateText tone="bad">{error}</StateText></p>}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
          <BusyButton disabled={!account || !ready.length || sending} onAction={() => install()} data-testid="install-dialog-install">
            {single ? d("install") : d("installMany", { n: ready.length })}</BusyButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
