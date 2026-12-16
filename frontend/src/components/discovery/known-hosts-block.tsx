"use client";

import { useEffect, useState } from "react";
import { Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SUBHEADING } from "./accounts-block";
import { LOADING, LoadedList, load, type Loaded } from "./loaded";

type Entry = { id: string; kind: "host" | "ca" | "revoked"; hosts: string; keyType: string; fingerprint: string;
  createdBy: string | null; createdAt: string };
type Imported = { added: Record<string, number>; alreadyKnown: number; skipped: string[]; skippedCount: number };

/**
 * Settings -> Discovery -> Client push: host keys approved before the first push. known_hosts lines pasted or read
 * from a file (ssh-keyscan on a trusted host, an export from Ansible or Puppet); @cert-authority trusts a host CA,
 * @revoked refuses a key. A job whose host key matches is approved without a click; a key that contradicts an
 * entry stops its job.
 */
export function KnownHostsBlock({ canEdit, bare = false }: { canEdit: boolean; bare?: boolean }) {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.knownHosts.${key}`, vars);
  const [list, setList] = useState<Loaded<Entry[]>>(LOADING);
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string; skipped?: string[] } | null>(null);
  const reload = async () => setList(await load("/client-push/known-hosts", (r: { entries: Entry[] }) => r.entries));
  useEffect(() => { void Promise.resolve().then(reload); }, []);

  const readFile = async (file: File | undefined) => {
    if (file) setText(await file.text());
  };
  const importText = async () => {
    const answer = await apiClient.richPost<Imported>("/client-push/known-hosts", { text }, { showErrorToast: false });
    if (!answer.ok || !answer.data) { setResult({ ok: false, text: answer.error ?? "" }); return; }
    const { added, alreadyKnown, skippedCount, skipped } = answer.data;
    setResult({ ok: true, text: k("imported", { hosts: added.host ?? 0, cas: added.ca ?? 0, revoked: added.revoked ?? 0,
      known: alreadyKnown, skipped: skippedCount }), skipped });
    setText(""); setOpen(false);
    await reload();
  };
  const remove = async (entry: Entry) => {
    if (!window.confirm(k("confirmDelete", { fingerprint: entry.fingerprint }))) return;
    if (await apiClient.delete(`/client-push/known-hosts/${entry.id}`)) await reload();
  };

  return (
    <div className="space-y-3" data-testid="discovery-known-hosts">
      {!bare && <h3 className={SUBHEADING}>{k("title")}</h3>}
      <p className="max-w-[90ch] text-sm text-muted-foreground">{k("note")}</p>
      <LoadedList list={list} empty={k("empty")} testId="discovery-known-hosts">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{k("kind")}</TableHead><TableHead>{k("hosts")}</TableHead><TableHead>{k("key")}</TableHead>
            <TableHead>{k("added")}</TableHead><TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((entry) => (
              <TableRow key={entry.id} data-testid={`discovery-known-host-${entry.id}`}>
                <TableCell>{entry.kind === "revoked" ? <StateText tone="bad">{k("kinds.revoked")}</StateText> : k(`kinds.${entry.kind}`)}</TableCell>
                <TableCell className="max-w-72 truncate font-mono text-xs" title={entry.hosts}>
                  {entry.hosts.startsWith("|1|") ? <span className="font-sans text-muted-foreground">{k("hashed")}</span> : entry.hosts}</TableCell>
                <TableCell className="max-w-80 truncate font-mono text-xs" title={entry.fingerprint}>{entry.keyType} {entry.fingerprint}</TableCell>
                <TableCell className="text-xs">{formatDateTime(entry.createdAt)}{entry.createdBy ? ` - ${entry.createdBy}` : ""}</TableCell>
                <TableCell className="text-right">
                  {canEdit && <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onClick={() => void remove(entry)}
                    aria-label={k("delete", { fingerprint: entry.fingerprint })}><Trash2 aria-hidden="true" /></Button>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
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
              placeholder={"srv-01.example.com ssh-ed25519 AAAAC3...\n@cert-authority *.example.com ssh-ed25519 AAAAC3..."}
              onChange={(e) => setText(e.target.value)} />
          </FormField>
          <label className="flex items-center gap-2 text-sm">{k("file")}
            <input type="file" accept=".txt,.pub,text/plain" className="text-sm" data-testid="discovery-known-hosts-file"
              onChange={(e) => void readFile(e.target.files?.[0])} /></label>
          <div className="flex gap-2">
            <Button disabled={!text.trim()} onClick={() => void importText()}>{k("importButton")}</Button>
            <Button variant="outline" onClick={() => { setOpen(false); setText(""); }}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}
    </div>
  );
}
