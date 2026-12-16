"use client";

import { useState } from "react";
import { KeyRound, Pencil, Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { Section, StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EXAMPLES } from "./examples";
import { LoadedList, type Loaded } from "./loaded";

export type Account = { id: string; name: string; kind: string; username: string; scope: string | null };

const KIND_LABEL: Record<string, string> = { ad: "AD / LDAPS", ssh: "SSH", winrm: "WinRM" }; // i18n-ignore: protocol names

/**
 * Settings -> Discovery -> Accounts: the AD read accounts and SSH installation accounts, one table; a row's Test
 * tries the account against the host in "Test against" (an AD account without a host: the DC of a source that uses
 * it), Edit opens it in the form below (the password field empty keeps the stored password).
 */
export function AccountsSection({ accounts, canEdit, onChanged }: {
  accounts: Loaded<Account[]>; canEdit: boolean; onChanged: () => Promise<void>;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const [editing, setEditing] = useState<Account | null>(null);
  const [kind, setKind] = useState("ad");
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [scope, setScope] = useState("");
  const [testTarget, setTestTarget] = useState("");
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const reset = () => {
    setEditing(null); setKind("ad"); setName(""); setUsername(""); setPassword(""); setScope(""); setSaveError(null);
  };
  const edit = (account: Account) => {
    setEditing(account); setKind(account.kind); setName(account.name); setUsername(account.username);
    setPassword(""); setScope(account.scope ?? ""); setSaveError(null);
  };
  const save = async () => {
    const result = editing
      ? await apiClient.request(`/discovery/credentials/${editing.id}`, {
        method: "PATCH", showErrorToast: false, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, username, scope: scope || null, ...(password ? { password } : {}) }),
      })
      : await apiClient.richPost("/discovery/credentials", { name, kind, username, password, scope: scope || null },
        { showErrorToast: false });
    if (!result.ok) { setSaveError(result.error); return; }
    reset();
    await onChanged();
  };
  const test = async (account: Account) => {
    setTesting(account.id);
    setTestResult(null);
    const result = await apiClient.richPost<{ ok: boolean; error?: string }>(
      `/discovery/credentials/${account.id}/test`, { target: testTarget.trim() || null }, { showErrorToast: false });
    setTesting(null);
    if (!result.ok || !result.data) setTestResult({ ok: false, text: `${account.name}: ${result.error ?? ""}` });
    else setTestResult(result.data.ok
      ? { ok: true, text: `${account.name}: ${d("testPassed")}` }
      : { ok: false, text: `${account.name}: ${d("testFailed")} - ${result.data.error ?? ""}` });
  };
  const remove = async (account: Account) => {
    if (!window.confirm(d("confirmDeleteAccount", { name: account.name }))) return;
    if (await apiClient.delete(`/discovery/credentials/${account.id}`)) await onChanged();
  };

  const isAd = kind === "ad";
  const canSave = name.trim() && username.trim() && (editing || password);
  return (
    <Section title={d("credentials")} icon={KeyRound} testId="discovery-accounts">
      <p className="mb-4 text-sm text-muted-foreground">{d("accountsNote")}</p>
      <LoadedList list={accounts} empty={d("noAccounts")} testId="discovery-accounts">{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("name")}</TableHead><TableHead>{d("type")}</TableHead>
            <TableHead>{d("username")}</TableHead><TableHead>{d("scopeColumn")}</TableHead>
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((account) => (
              <TableRow key={account.id} data-testid={`discovery-account-${account.id}`}>
                <TableCell className="font-medium">{account.name}</TableCell>
                <TableCell>{KIND_LABEL[account.kind] ?? account.kind}</TableCell>
                <TableCell className="font-mono text-xs">{account.username}</TableCell>
                <TableCell>{account.scope || <span className="text-muted-foreground">-</span>}</TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    {canEdit && account.kind !== "winrm" && <Button size="sm" variant="outline" disabled={testing === account.id}
                      onClick={() => void test(account)}>{d("test")}</Button>}
                    {canEdit && <Button size="sm" variant="outline" onClick={() => edit(account)}
                      aria-label={d("editNamed", { name: account.name })}><Pencil aria-hidden="true" />{d("edit")}</Button>}
                    {canEdit && <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500"
                      onClick={() => void remove(account)} aria-label={d("deleteNamed", { name: account.name })}>
                      <Trash2 aria-hidden="true" /></Button>}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      {canEdit && !!accounts.data?.length && (
        <div className="mt-4 flex flex-wrap items-end gap-4">
          <FormField label={d("testAgainst")} htmlFor="discovery-test-target" help={d("testAgainstHelp")} className="w-96">
            <Input id="discovery-test-target" value={testTarget} placeholder={EXAMPLES.dc}
              onChange={(e) => setTestTarget(e.target.value)} />
          </FormField>
        </div>
      )}
      {testResult && <p role="status" className="mt-2 text-sm" data-testid="discovery-test-result">
        <StateText tone={testResult.ok ? "good" : "bad"}>{testResult.text}</StateText></p>}

      {canEdit && (
        <div className="mt-10 space-y-4" data-testid="discovery-account-form">
          <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
            {editing ? d("editAccount", { name: editing.name }) : d("addAccount")}</h3>
          <div className="flex flex-wrap gap-4">
            <FormField label={d("type")} htmlFor="discovery-account-kind" className="w-44">
              <select id="discovery-account-kind" className={`${SELECT_FIELD} w-full`} value={kind} disabled={!!editing}
                onChange={(e) => setKind(e.target.value)}>
                <option value="ad">{KIND_LABEL.ad}</option><option value="ssh">{KIND_LABEL.ssh}</option>
                {editing?.kind === "winrm" && <option value="winrm">{KIND_LABEL.winrm}</option>}
              </select>
            </FormField>
            <FormField label={d("name")} htmlFor="discovery-account-name" required className="w-64">
              <Input id="discovery-account-name" value={name} maxLength={255}
                placeholder={isAd ? d("ex.adAccountName") : d("ex.sshAccountName")} onChange={(e) => setName(e.target.value)} />
            </FormField>
            <FormField label={d("username")} htmlFor="discovery-account-user" required className="w-80"
              help={isAd ? d("usernameHelp") : d("sshUsernameHelp")}>
              <Input id="discovery-account-user" value={username} autoComplete="off"
                placeholder={isAd ? EXAMPLES.upn : EXAMPLES.sshUser} onChange={(e) => setUsername(e.target.value)} />
            </FormField>
            <FormField label={d("password")} htmlFor="discovery-account-password" required={!editing} className="w-64"
              help={editing ? d("passwordKeep") : d("passwordHelp")}>
              <Input id="discovery-account-password" type="password" value={password} autoComplete="new-password"
                placeholder={editing ? d("passwordKeepShort") : ""} onChange={(e) => setPassword(e.target.value)} />
            </FormField>
            {!isAd && (
              <FormField label={d("scopeColumn")} htmlFor="discovery-account-scope" help={d("scopeHelp")} className="w-96">
                <Input id="discovery-account-scope" value={scope} placeholder={EXAMPLES.scope}
                  onChange={(e) => setScope(e.target.value)} />
              </FormField>
            )}
          </div>
          {saveError && <p role="alert" className="text-sm"><StateText tone="bad">{saveError}</StateText></p>}
          <div className="flex gap-2">
            <Button disabled={!canSave} onClick={() => void save()}>{editing ? d("saveAccount") : d("addAccount")}</Button>
            {editing && <Button variant="outline" onClick={reset}>{t("common.cancel")}</Button>}
          </div>
        </div>
      )}
    </Section>
  );
}
