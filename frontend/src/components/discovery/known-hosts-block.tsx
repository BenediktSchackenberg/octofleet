"use client";

import { useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { EXAMPLES } from "./examples";
import { plural } from "./host-keys-block";
import { BusyButton } from "@/components/ui/busy-button";

type Imported = { added: Record<string, number>; alreadyKnown: number; skipped: string[]; skippedCount: number };

/**
 * Settings -> Discovery -> Trusted host keys: import host keys approved before the first push. known_hosts lines pasted or read
 * from a file (ssh-keyscan on a trusted host, an export from Ansible or Puppet); @cert-authority trusts a host CA,
 * @revoked refuses a key. A job whose host key matches is approved without a click; a key that contradicts an
 * entry stops its job.
 */
export function KnownHostsImport({ canEdit, onImported }: { canEdit: boolean; onImported: () => void }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.knownHosts.${key}`, vars);
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string; skipped?: string[] } | null>(null);

  const readFile = async (file: File | undefined) => {
    if (file) setText(await file.text());
  };
  const importText = async () => {
    const answer = await apiClient.richPost<Imported>("/client-push/known-hosts", { text }, { showErrorToast: false });
    if (!answer.ok || !answer.data) { setResult({ ok: false, text: answer.error ?? "" }); return; }
    const { added, alreadyKnown, skippedCount, skipped } = answer.data;
    const count = (key: string, n: number) => plural(k, `importedCount.${key}`, n);
    setResult({ ok: true, text: k("imported", { hosts: count("hosts", added.host ?? 0), cas: count("cas", added.ca ?? 0),
      revoked: count("revoked", added.revoked ?? 0), known: count("known", alreadyKnown), skipped: count("skipped", skippedCount) }),
    skipped });
    setText(""); setOpen(false);
    onImported();
  };
  return (
    <div className="space-y-3" data-testid="discovery-known-hosts-import">
      <p className="max-w-[90ch] text-sm text-muted-foreground">{k("note")}</p>
      {result && <div role={result.ok ? "status" : "alert"} className="text-sm" data-testid="discovery-known-hosts-result">
        <StateText tone={result.ok ? "good" : "bad"}>{result.text}</StateText>
        {!!result.skipped?.length && <ul className="mt-1 list-disc pl-5 text-xs text-muted-foreground">
          {result.skipped.slice(0, 10).map((line) => <li key={line}>{line}</li>)}</ul>}</div>}
      {canEdit && !open && <Button variant="outline" size="sm" onClick={() => setOpen(true)} data-testid="discovery-known-hosts-add">
        {k("import")}</Button>}
      {canEdit && open && (
        <div className="space-y-3" data-testid="discovery-known-hosts-form">
          <FormField label={k("text")} htmlFor="discovery-known-hosts-text" help={k("textHelp")} className="max-w-3xl">
            <Textarea id="discovery-known-hosts-text" rows={6} value={text} className="font-mono text-xs"
              placeholder={EXAMPLES.knownHosts}
              onChange={(e) => setText(e.target.value)} />
          </FormField>
          <label className="flex items-center gap-2 text-sm">{k("file")}
            <input type="file" accept=".txt,.pub,text/plain" className="text-sm" data-testid="discovery-known-hosts-file"
              onChange={(e) => void readFile(e.target.files?.[0])} /></label>
          <div className="flex gap-2">
            <BusyButton disabled={!text.trim()} onAction={() => importText()}>{k("importButton")}</BusyButton>
            <Button variant="outline" onClick={() => { setOpen(false); setText(""); }}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}
    </div>
  );
}
