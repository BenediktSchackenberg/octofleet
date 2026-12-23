"use client";

import { useRef, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { EXAMPLES } from "./examples";
import { FirstUseSetting } from "./host-key-approval";
import type { Account } from "./accounts-block";
import { BusyButton } from "@/components/ui/busy-button";

/** A key line or the setup commands with Copy (over plain HTTP too; a failed copy says so and selects the text) */
function CopyBlock({ text, label, testId }: { text: string; label: string; testId: string }) {
  const { t } = useI18n();
  const box = useRef<HTMLPreElement>(null);
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-2 text-sm font-medium">{label}
        <CopyButton text={text} box={box} ariaLabel={t("discovery.key.copyNamed", { name: label })} testId={`${testId}-copy`} />
      </div>
      <pre ref={box} className="max-w-5xl overflow-x-auto whitespace-pre-wrap break-all rounded border bg-muted/40 p-2 font-mono text-xs"
        data-testid={testId}>{text}</pre>
    </div>
  );
}

/**
 * An existing automation account's private key: pasted or read from a file, with its passphrase if it has one. Says
 * plainly what it means to hand it over (Octofleet then holds a key that is root on those hosts) and asks for a scope.
 */
export function ImportedKeyFields({ privateKey, passphrase, onKey, onPassphrase, idPrefix, scopeMissing }: {
  privateKey: string; passphrase: string; onKey: (value: string) => void; onPassphrase: (value: string) => void;
  idPrefix: string; scopeMissing: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string) => t(`discovery.imported.${key}`);
  return (
    <div className="space-y-3" data-testid={idPrefix}>
      <p className="max-w-4xl text-sm" data-testid={`${idPrefix}-trust`}><StateText tone="warn">{d("trust")}</StateText></p>
      <FormField label={d("key")} htmlFor={`${idPrefix}-key`} required help={d("keyHelp")} className="max-w-3xl">
        <Textarea id={`${idPrefix}-key`} rows={5} value={privateKey} autoComplete="off" spellCheck={false}
          className="font-mono text-xs" onChange={(e) => onKey(e.target.value)} />
      </FormField>
      <label className="flex items-center gap-2 text-sm">{d("file")}
        <input type="file" className="text-sm" data-testid={`${idPrefix}-file`}
          onChange={(e) => { const file = e.target.files?.[0]; if (file) void file.text().then(onKey); e.target.value = ""; }} /></label>
      <FormField label={d("passphrase")} htmlFor={`${idPrefix}-passphrase`} help={d("passphraseHelp")} className="w-80">
        <Input id={`${idPrefix}-passphrase`} type="password" value={passphrase} autoComplete="new-password"
          onChange={(e) => onPassphrase(e.target.value)} />
      </FormField>
      <p className="max-w-4xl text-sm text-muted-foreground">{d("never")}</p>
      {scopeMissing && <p className="text-sm" data-testid={`${idPrefix}-no-scope`}><StateText tone="warn">{d("noScope")}</StateText></p>}
    </div>
  );
}

/** An account with an imported key: what the key is (type, fingerprint), never the key; its line is never removed */
function ImportedKeyPanel({ account, canEdit, onChanged }: { account: Account; canEdit: boolean; onChanged: () => Promise<void> }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.imported.${key}`, vars);
  const [replacing, setReplacing] = useState(false);
  const [privateKey, setPrivateKey] = useState("");
  const [passphrase, setPassphrase] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [replaced, setReplaced] = useState(false);
  const close = () => { setReplacing(false); setPrivateKey(""); setPassphrase(""); };
  const replace = async () => {
    const result = await apiClient.request(`/discovery/credentials/${account.id}/imported-key`, {
      method: "PUT", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ privateKey, ...(passphrase ? { passphrase } : {}) }) });
    if (!result.ok) { setError(result.error); return; }
    setError(null); close(); setReplaced(true);
    await onChanged();
  };
  return (
    <div className="space-y-2 rounded border p-3" data-testid={`discovery-key-${account.id}`}>
      <div className="text-sm font-medium">{account.name}</div>
      <p className="text-sm" data-testid={`discovery-imported-key-${account.id}`}>
        {d("what", { type: account.keyType ?? "", fingerprint: account.keyFingerprint ?? "" })}</p>
      <p className="max-w-4xl text-sm"><StateText tone="warn">{d("trust")}</StateText></p>
      {account.scopeMissing && <p className="text-sm" data-testid={`discovery-imported-no-scope-${account.id}`}>
        <StateText tone="warn">{d("noScope")}</StateText></p>}
      <p className="max-w-4xl text-sm text-muted-foreground" data-testid={`discovery-imported-kept-${account.id}`}>{d("kept")}</p>
      {replaced && <p role="status" className="text-sm"><StateText tone="good">{d("replaced")}</StateText></p>}
      {canEdit && !replacing && <Button size="sm" variant="outline" onClick={() => { setReplacing(true); setReplaced(false); }}
        data-testid={`discovery-imported-replace-${account.id}`}>{d("replace")}</Button>}
      {canEdit && replacing && (
        <div className="space-y-3">
          <ImportedKeyFields privateKey={privateKey} passphrase={passphrase} onKey={setPrivateKey} onPassphrase={setPassphrase}
            idPrefix={`discovery-imported-replace-form-${account.id}`} scopeMissing={false} />
          <div className="flex gap-2">
            <BusyButton size="sm" disabled={!privateKey.trim()} onAction={() => replace()}>{d("replaceSave")}</BusyButton>
            <Button size="sm" variant="outline" onClick={close}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}
      <FirstUseSetting account={account} canEdit={canEdit} onChanged={onChanged} />
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
    </div>
  );
}

/**
 * An SSH installation account's login: a key account shows its authorized_keys line, the commands for a target and
 * its from= list, and can rotate the key (the old line stays shown until it is removed from the targets); an account
 * from before keys has a password, a warning and "Switch to a key".
 */
export function SshKeyPanel({ account, canEdit, onChanged, sameUser = [] }: {
  account: Account; canEdit: boolean; onChanged: () => Promise<void>;
  /** the other installation accounts with this account's user name: they share its sudoers file */
  sameUser?: string[];
}) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.key.${key}`, vars);
  const [from, setFrom] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const newKey = async (confirmText: string, confirmLabel: string) => {
    if (!(await confirm({ title: confirmText, confirmLabel, testId: "discovery-new-key-confirm" }))) return;
    const result = await apiClient.richPost(`/discovery/credentials/${account.id}/key`, {}, { showErrorToast: false });
    if (!result.ok) { setError(result.error); return; }
    await onChanged();
  };
  const patch = async (body: Record<string, unknown>) => {
    const result = await apiClient.request(`/discovery/credentials/${account.id}`, {
      method: "PATCH", showErrorToast: false, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!result.ok) { setError(result.error); return false; }
    setError(null);
    await onChanged();
    return true;
  };
  const saveFrom = async () => {
    if (from === null) return;
    if (await patch({ keyFrom: from.split(",").map((x) => x.trim()).filter(Boolean) })) { setFrom(null); setSaved(true); }
  };
  const dismissPrevious = async () => {
    if (await apiClient.delete(`/discovery/credentials/${account.id}/previous-key`)) await onChanged();
  };

  if (account.auth === "imported") return <ImportedKeyPanel account={account} canEdit={canEdit} onChanged={onChanged} />;
  if (account.auth !== "key") {
    return (
      <div className="space-y-2 rounded border p-3" data-testid={`discovery-key-${account.id}`}>
        {dialog}
        <div className="text-sm font-medium">{account.name}</div>
        <p className="text-sm"><StateText tone="warn">{d("passwordWarning")}</StateText></p>
        {canEdit && <BusyButton size="sm" onAction={() => newKey(d("confirmSwitch", { name: account.name }), d("switch"))}>{d("switch")}</BusyButton>}
        {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
      </div>
    );
  }
  return (
    <div className="space-y-3 rounded border p-3" data-testid={`discovery-key-${account.id}`}>
      {dialog}
      <div className="text-sm font-medium">{account.name}</div>
      {account.keyLine && <CopyBlock text={account.keyLine} label={d("line")} testId={`discovery-key-line-${account.id}`} />}
      {!account.keyFrom?.length && <p className="text-sm" data-testid={`discovery-key-no-from-${account.id}`}>
        <StateText tone="warn">{d("noFrom")}</StateText></p>}
      {!!account.fromInContainer?.length && <p className="text-sm" data-testid={`discovery-key-container-from-${account.id}`}>
        <StateText tone="warn">{d("containerFrom", { addresses: account.fromInContainer.join(", ") })}</StateText></p>}
      {account.setupCommand && <CopyBlock text={account.setupCommand} label={d("setup")} testId={`discovery-key-setup-${account.id}`} />}
      <p className="max-w-4xl text-sm text-muted-foreground">{d("setupNote")}</p>
      {/* /etc/sudoers.d/<user>: one file per user name, not per account (push_keys.setup_command) */}
      <p className="max-w-4xl text-sm text-muted-foreground" data-testid={`discovery-key-sudoers-${account.id}`}>
        {d("sudoersPerUser", { user: account.username })}
        {sameUser.length > 0 && <> <StateText tone="warn">{d("sudoersShared", { names: sameUser.join(", ") })}</StateText></>}</p>
      {canEdit && (
        <div className="flex flex-wrap items-start gap-2">
          <FormField label={d("from")} htmlFor={`discovery-key-from-${account.id}`} help={d("fromHelp")} className="w-96">
            <Input id={`discovery-key-from-${account.id}`} value={from ?? (account.keyFrom ?? []).join(", ")} placeholder={EXAMPLES.keyFrom}
              onChange={(e) => { setFrom(e.target.value); setSaved(false); }} />
          </FormField>
          <BusyButton className="mt-6" variant="outline" disabled={from === null} onAction={() => saveFrom()}>{d("saveFrom")}</BusyButton>
          {saved && <p role="status" className="mt-8 text-sm" data-testid={`discovery-key-from-saved-${account.id}`}>
            <StateText tone="good">{d("fromSaved")}</StateText></p>}
        </div>
      )}
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={!canEdit} checked={account.removeAfterInstall !== false}
          onChange={(e) => void patch({ removeAfterInstall: e.target.checked })} />{d("removeAfter")}
      </label>
      <p className="max-w-4xl text-sm text-muted-foreground">{d("removeAfterHelp")}</p>
      {canEdit && <BusyButton size="sm" variant="outline" onAction={() => newKey(d("confirmRotate", { name: account.name }), d("rotate"))}>{d("rotate")}</BusyButton>}
      {account.previousKeyLine && (
        <div className="space-y-2" data-testid={`discovery-key-previous-${account.id}`}>
          <p className="text-sm"><StateText tone="warn">{d("previousNote")}</StateText></p>
          <CopyBlock text={account.previousKeyLine} label={d("previous")} testId={`discovery-key-previous-line-${account.id}`} />
          {canEdit && <BusyButton size="sm" variant="outline" onAction={() => dismissPrevious()}>{d("previousDone")}</BusyButton>}
        </div>
      )}
      <FirstUseSetting account={account} canEdit={canEdit} onChanged={onChanged} />
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
    </div>
  );
}
