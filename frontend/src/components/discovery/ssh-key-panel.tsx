"use client";

import { useState } from "react";
import { Copy } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { EXAMPLES } from "./examples";
import type { Account } from "./accounts-block";

function CopyBlock({ text, label, testId }: { text: string; label: string; testId: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setCopied(true); } catch { setCopied(false); }
  };
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-2 text-sm font-medium">{label}
        <Button size="sm" variant="outline" onClick={() => void copy()} aria-label={t("discovery.key.copyNamed", { name: label })}>
          <Copy aria-hidden="true" />{copied ? t("discovery.key.copied") : t("discovery.key.copy")}</Button>
      </div>
      <pre className="max-w-5xl overflow-x-auto whitespace-pre-wrap break-all rounded border bg-muted/40 p-2 font-mono text-xs"
        data-testid={testId}>{text}</pre>
    </div>
  );
}

/**
 * An SSH installation account's login: a key account shows its authorized_keys line, the commands for a target and
 * its from= list, and can rotate the key (the old line stays shown until it is removed from the targets); an account
 * from before keys has a password, a warning and "Switch to a key".
 */
export function SshKeyPanel({ account, canEdit, onChanged }: { account: Account; canEdit: boolean; onChanged: () => Promise<void> }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.key.${key}`, vars);
  const [from, setFrom] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const newKey = async (confirmText: string) => {
    if (!window.confirm(confirmText)) return;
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
    if (await patch({ keyFrom: from.split(",").map((x) => x.trim()).filter(Boolean) })) setFrom(null);
  };
  const dismissPrevious = async () => {
    if (await apiClient.delete(`/discovery/credentials/${account.id}/previous-key`)) await onChanged();
  };

  if (account.auth !== "key") {
    return (
      <div className="space-y-2 rounded border p-3" data-testid={`discovery-key-${account.id}`}>
        <div className="text-sm font-medium">{account.name}</div>
        <p className="text-sm"><StateText tone="warn">{d("passwordWarning")}</StateText></p>
        {canEdit && <Button size="sm" onClick={() => void newKey(d("confirmSwitch", { name: account.name }))}>{d("switch")}</Button>}
        {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
      </div>
    );
  }
  return (
    <div className="space-y-3 rounded border p-3" data-testid={`discovery-key-${account.id}`}>
      <div className="text-sm font-medium">{account.name}</div>
      {account.keyLine && <CopyBlock text={account.keyLine} label={d("line")} testId={`discovery-key-line-${account.id}`} />}
      {!account.keyFrom?.length && <p className="text-sm"><StateText tone="warn">{d("noFrom")}</StateText></p>}
      {account.setupCommand && <CopyBlock text={account.setupCommand} label={d("setup")} testId={`discovery-key-setup-${account.id}`} />}
      <p className="max-w-4xl text-sm text-muted-foreground">{d("setupNote")}</p>
      {canEdit && (
        <div className="flex flex-wrap items-start gap-2">
          <FormField label={d("from")} htmlFor={`discovery-key-from-${account.id}`} help={d("fromHelp")} className="w-96">
            <Input id={`discovery-key-from-${account.id}`} value={from ?? (account.keyFrom ?? []).join(", ")} placeholder={EXAMPLES.keyFrom}
              onChange={(e) => setFrom(e.target.value)} />
          </FormField>
          <Button className="mt-6" variant="outline" disabled={from === null} onClick={() => void saveFrom()}>{d("saveFrom")}</Button>
        </div>
      )}
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={!canEdit} checked={account.removeAfterInstall !== false}
          onChange={(e) => void patch({ removeAfterInstall: e.target.checked })} />{d("removeAfter")}
      </label>
      <p className="max-w-4xl text-sm text-muted-foreground">{d("removeAfterHelp")}</p>
      {canEdit && <Button size="sm" variant="outline" onClick={() => void newKey(d("confirmRotate", { name: account.name }))}>{d("rotate")}</Button>}
      {account.previousKeyLine && (
        <div className="space-y-2" data-testid={`discovery-key-previous-${account.id}`}>
          <p className="text-sm"><StateText tone="warn">{d("previousNote")}</StateText></p>
          <CopyBlock text={account.previousKeyLine} label={d("previous")} testId={`discovery-key-previous-line-${account.id}`} />
          {canEdit && <Button size="sm" variant="outline" onClick={() => void dismissPrevious()}>{d("previousDone")}</Button>}
        </div>
      )}
      {error && <p role="alert" className="text-sm"><StateText tone="bad">{error}</StateText></p>}
    </div>
  );
}
