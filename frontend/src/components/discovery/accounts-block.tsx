"use client";

import { useEffect, useState } from "react";
import { Pencil, Trash2 } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EXAMPLES } from "./examples";
import { LoadedList, type Loaded } from "./loaded";
import { NoCaDocsLink } from "./dc-messages";
import { ImportedKeyFields, SshKeyPanel } from "./ssh-key-panel";
import { HostKeyDialog, approveForTest } from "./host-key-approval";
import { InstallWaysHint } from "./install-ways";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { BusyButton } from "@/components/ui/busy-button";

/** A subsection heading inside a method's section (Read accounts, Sources, Installation accounts) */
export const SUBHEADING = "mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground";

export type Account = { id: string; name: string; kind: string; username: string; scope: string | null;
  auth?: "key" | "password" | "imported"; keyType?: string; keyFingerprint?: string; scopeMissing?: boolean; keyLine?: string; keyFrom?: string[]; fromInContainer?: string[]; setupCommand?: string; previousKeyLine?: string | null;
  removeAfterInstall?: boolean; trustFirstUse?: boolean };

const KIND_LABEL: Record<string, string> = { ad: "AD / LDAPS", ssh: "SSH", winrm: "WinRM" }; // i18n-ignore: protocol names

/**
 * The accounts of one discovery method, inside that method's section: the AD read accounts in Active Directory,
 * the SSH installation accounts (and WinRM accounts stored before Windows push was switched off) in Client push.
 * A row's Test tries the account against the host in "Test against" (an AD account without a host: the DC of a
 * source that uses it), Edit opens it in the form below (the password field empty keeps the stored password).
 * `accounts` holds this method's accounts only; a new account gets `kind`.
 */
/** Set by AccountsBlock: opens its add dialog (a page whose card header holds the Add button) */
export type AddAccountHandle = React.MutableRefObject<(() => void) | null>;

export function AccountsBlock({ kind: newKind, accounts, canEdit, canImport = false, onChanged, bare = false, addRef }: {
  kind: "ad" | "ssh"; accounts: Loaded<Account[]>; canEdit: boolean; canImport?: boolean; onChanged: () => Promise<void>;
  bare?: boolean;
  /** The page's own Add button (in its card header) opens the dialog through this; the block then shows none */
  addRef?: AddAccountHandle;
}) {
  const { t } = useI18n();
  const { confirm, dialog: confirmDialog } = useConfirm();
  const [keyFor, setKeyFor] = useState<string | null>(null);
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const [editing, setEditing] = useState<Account | null>(null);
  // the add/edit form is a dialog, opened from the section header (Add) or a row (Edit)
  const [formOpen, setFormOpen] = useState(false);
  const [kind, setKind] = useState<string>(newKind);
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [scope, setScope] = useState("");
  const [testTarget, setTestTarget] = useState("");
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);
  // the address a target saw an SSH test come from ($SSH_CLIENT), offered for a key account's from=
  const [seen, setSeen] = useState<{ account: Account; address: string } | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  // a Test that met a host key not approved yet: the approval dialog, then the Test again
  const [hostKey, setHostKey] = useState<{ account: Account; target: string; fingerprint: string } | null>(null);
  const [approvingKey, setApprovingKey] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  // a new SSH account: a key Octofleet creates, or an existing automation account's key (imported once)
  const [imported, setImported] = useState(false);
  const [privateKey, setPrivateKey] = useState("");
  const [passphrase, setPassphrase] = useState("");

  const reset = () => {
    setFormOpen(false);
    setEditing(null); setKind(newKind); setName(""); setUsername(""); setPassword(""); setScope(""); setSaveError(null);
    setImported(false); setPrivateKey(""); setPassphrase("");
  };
  const edit = (account: Account) => {
    setFormOpen(true);
    setEditing(account); setKind(account.kind); setName(account.name); setUsername(account.username);
    setPassword(""); setScope(account.scope ?? ""); setSaveError(null);
  };
  const save = async () => {
    const result = editing
      ? await apiClient.request(`/discovery/credentials/${editing.id}`, {
        method: "PATCH", showErrorToast: false, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, username, scope: scope || null, ...(password ? { password } : {}) }),
      })
      : importing
        ? await apiClient.richPost("/discovery/credentials/imported-key",
          { name, username, scope: scope || null, privateKey, ...(passphrase ? { passphrase } : {}) }, { showErrorToast: false })
        : await apiClient.richPost("/discovery/credentials",
          { name, kind, username, ...(kind === "ad" ? { password } : {}), scope: scope || null }, { showErrorToast: false });
    if (!result.ok) { setSaveError(result.error); return; }
    reset();
    await onChanged();
  };
  const test = async (account: Account) => {
    setTesting(account.id);
    setTestResult(null);
    setSeen(null);
    setHostKey(null);
    const result = await apiClient.richPost<{ ok: boolean; error?: string; dc?: string; seenFrom?: string;
      seenFromAllowed?: boolean; fromSet?: boolean; hostKey?: { target: string; fingerprint: string } }>(
      `/discovery/credentials/${account.id}/test`, { target: testTarget.trim() || null }, { showErrorToast: false });
    setTesting(null);
    if (!result.ok || !result.data) setTestResult({ ok: false, text: `${account.name}: ${result.error ?? ""}` });
    else setTestResult(result.data.ok
      ? { ok: true, text: `${account.name}: ${d("testPassed")}${result.data.dc ? ` (${d("answeredBy", { dc: result.data.dc })})` : ""}`
          // a key account whose from= lets this address in: said, so nobody has to wonder
          + (account.auth === "key" && result.data.seenFrom && result.data.fromSet && result.data.seenFromAllowed
            && !account.fromInContainer?.length ? ` - ${d("key.seenFromMatches", { address: result.data.seenFrom })}` : "") }
      : { ok: false, text: `${account.name}: ${d("testFailed")} - ${result.data.error ?? ""}` });
    if (result.data?.hostKey) setHostKey({ account, ...result.data.hostKey });
    const address = result.data?.ok ? result.data.seenFrom : undefined;
    if (address && account.auth === "key" && (!account.keyFrom?.length || !result.data?.seenFromAllowed
      || account.fromInContainer?.length)) setSeen({ account, address });
  };
  const applySeen = async () => {
    if (!seen) return;
    // the target's view replaces addresses of the container's own networks, which no target ever sees
    const keep = (seen.account.keyFrom ?? []).filter((entry) => !(seen.account.fromInContainer ?? []).includes(entry));
    const result = await apiClient.request(`/discovery/credentials/${seen.account.id}`, {
      method: "PATCH", showErrorToast: false, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ keyFrom: [...keep.filter((entry) => entry !== seen.address), seen.address] }) });
    if (!result.ok) { setSaveError(result.error); return; }
    setSeen(null);
    setTestResult({ ok: true, text: d("key.seenSaved", { address: seen.address }) });
    await onChanged();
  };
  // Delete names what it ends: an AD account's scans; an SSH account's open installs, which are cancelled with it
  // (else a job waiting for a host key would offer Approve for an account that is gone)
  const remove = async (account: Account) => {
    let body = d("deleteAccount.ad");
    if (account.kind !== "ad") {
      const open = (await apiClient.get<{ openJobs: number }>(`/discovery/credentials/${account.id}/open-jobs`))?.openJobs ?? 0;
      body = open === 0 ? d("deleteAccount.noOpenJobs") : open === 1 ? d("deleteAccount.openJobsOne") : d("deleteAccount.openJobs", { n: open });
    }
    if (!(await confirm({ title: d("deleteAccount.title", { name: account.name }), body, confirmLabel: t("common.delete"),
      tone: "danger", testId: "discovery-account-delete-confirm" }))) return;
    if (await apiClient.delete(`/discovery/credentials/${account.id}`)) await onChanged();
  };

  // the SSH keys section shows the commands of one account, picked by name and user (the first one by default)
  const sshAccounts = (accounts.data ?? []).filter((a) => a.kind === "ssh");
  const keyAccount = sshAccounts.find((a) => a.id === keyFor) ?? sshAccounts[0];
  const isAd = kind === "ad";
  const openAdd = () => { reset(); setFormOpen(true); };
  useEffect(() => {
    if (addRef) addRef.current = openAdd;
  });
  const importing = !isAd && !editing && imported;
  // a new SSH account gets a key, an SSH key account has no password; only AD and older SSH accounts have one
  const hasPassword = isAd || (editing !== null && editing.auth === "password");
  const canSave = name.trim() && username.trim() && (editing || password || !isAd) && (!importing || privateKey.trim());
  return (
    <div data-testid={`discovery-${newKind}-accounts`}>
      {confirmDialog}
      {!(bare && addRef) && <div className="flex flex-wrap items-center justify-between gap-2">
        {bare ? <span /> : <h3 className={SUBHEADING}>{newKind === "ad" ? d("adAccounts") : d("sshAccounts")}</h3>}
        {canEdit && <Button size="sm" onClick={openAdd} data-testid={`discovery-${newKind}-account-add`}>
          {newKind === "ad" ? d("addAdAccount") : d("addSshAccount")}</Button>}
      </div>}
      <p className="mb-4 text-sm text-muted-foreground">{newKind === "ad" ? d("adAccountsNote") : d("sshAccountsNote")}</p>
      <LoadedList list={accounts} empty={newKind === "ad" ? d("noAdAccounts") : d("noSshAccounts")}
        testId={`discovery-${newKind}-accounts`}>{(items) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("name")}</TableHead>{newKind === "ssh" && <TableHead>{d("type")}</TableHead>}
            <TableHead>{d("username")}</TableHead>{newKind === "ssh" && <TableHead>{d("key.login")}</TableHead>}
            {newKind === "ssh" && <TableHead>{d("scopeColumn")}</TableHead>}
            <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {items.map((account) => (
              <TableRow key={account.id} data-testid={`discovery-account-${account.id}`}>
                <TableCell className="font-medium">{account.name}</TableCell>
                {newKind === "ssh" && <TableCell>{KIND_LABEL[account.kind] ?? account.kind}</TableCell>}
                <TableCell className="font-mono text-xs">{account.username}</TableCell>
                {newKind === "ssh" && <TableCell data-testid="discovery-account-login">{account.kind !== "ssh" ? "-"
                  : account.auth === "key" ? d("key.keyLogin") : account.auth === "imported" ? d("imported.login")
                    : <StateText tone="warn">{d("key.passwordLogin")}</StateText>}</TableCell>}
                {newKind === "ssh" && <TableCell>{account.scope || <span className="text-muted-foreground">-</span>}</TableCell>}
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    {canEdit && account.kind !== "winrm" && <BusyButton size="sm" variant="outline" disabled={testing === account.id}
                      onAction={() => test(account)}>{d("test")}</BusyButton>}
                    {canEdit && <Button size="sm" variant="outline" onClick={() => edit(account)}
                      aria-label={d("editNamed", { name: account.name })}><Pencil aria-hidden="true" />{d("edit")}</Button>}
                    {canEdit && <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500"
                      onAction={() => remove(account)} aria-label={d("deleteNamed", { name: account.name })}>
                      <Trash2 aria-hidden="true" /></BusyButton>}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}</LoadedList>
      {canEdit && !!accounts.data?.length && (
        <div className="mt-4 flex flex-wrap items-end gap-4">
          <FormField label={d("testAgainst")} htmlFor={`discovery-${newKind}-test-target`}
            help={newKind === "ad" ? d("testAgainstHelp") : d("sshTestAgainstHelp")} className="w-96">
            <Input id={`discovery-${newKind}-test-target`} value={testTarget}
              placeholder={newKind === "ad" ? EXAMPLES.dc : EXAMPLES.manualTarget}
              onChange={(e) => setTestTarget(e.target.value)} />
          </FormField>
        </div>
      )}
      {testResult && <p role="status" className="mt-2 text-sm" data-testid={`discovery-${newKind}-test-result`}>
        <StateText tone={testResult.ok ? "good" : "bad"}>{testResult.text}</StateText>
        {!testResult.ok && <NoCaDocsLink text={testResult.text} />}</p>}
      {hostKey && <div className="mt-2 flex flex-wrap items-center gap-2 text-sm" data-testid="discovery-ssh-test-host-key">
        <span>{d("hostKey.testOffer", { fingerprint: hostKey.fingerprint })}</span>
        {canImport && <Button size="sm" onClick={() => setApprovingKey(true)} data-testid="discovery-ssh-test-approve">
          {d("trustHostKey")}</Button>}
      </div>}
      {hostKey && approvingKey && <HostKeyDialog id={`test-${hostKey.account.id}`} fingerprint={hostKey.fingerprint}
        target={hostKey.target} onClose={() => setApprovingKey(false)} approve={async (fingerprint) => {
          const error = await approveForTest(hostKey.account.id, hostKey.target)(fingerprint);
          if (error !== null) return error;
          setApprovingKey(false);
          await test(hostKey.account); // the Test goes on, now with the approved key
          return null;
        }} />}
      {seen && canEdit && <div className="mt-2 flex flex-wrap items-center gap-2 text-sm" data-testid="discovery-ssh-seen-from">
        <span>{d("key.seenFrom", { address: seen.address })}</span>
        <BusyButton size="sm" onAction={() => applySeen()}>{d("key.useSeen")}</BusyButton>
        <Button size="sm" variant="ghost" onClick={() => setSeen(null)}>{t("common.cancel")}</Button>
      </div>}

      {newKind === "ssh" && keyAccount && (
        <div className="mt-6 space-y-3">
          <h4 className="text-sm font-medium">{d("key.title")}</h4>
          <p className="max-w-4xl text-sm text-muted-foreground">{d("key.note")}</p>
          {/* one account's commands at a time: with every block listed, the wrong account's line got copied */}
          {sshAccounts.length > 1 && (
            <FormField label={d("key.account")} htmlFor="discovery-key-account" help={d("key.accountHelp")} className="w-96">
              <select id="discovery-key-account" className={SELECT_FIELD} value={keyAccount.id} data-testid="discovery-key-account"
                onChange={(e) => setKeyFor(e.target.value)}>
                {sshAccounts.map((a) => <option key={a.id} value={a.id}>{d("key.accountOption", { name: a.name, user: a.username })}</option>)}
              </select>
            </FormField>
          )}
          <SshKeyPanel key={keyAccount.id} account={keyAccount} canEdit={keyAccount.auth === "imported" ? canImport : canEdit}
            onChanged={onChanged}
            sameUser={sshAccounts.filter((a) => a.id !== keyAccount.id && a.username === keyAccount.username).map((a) => a.name)} />
        </div>
      )}

      {canEdit && formOpen && (
        <Dialog open onOpenChange={(open) => { if (!open) reset(); }}>
        <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto" aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{editing ? d("editAccount", { name: editing.name }) : newKind === "ad" ? d("addAdAccount") : d("addSshAccount")}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4" data-testid={`discovery-${newKind}-account-form`}>
          {newKind === "ssh" && !editing && <InstallWaysHint />}
          <div className="flex flex-wrap gap-4">
            <FormField label={d("name")} htmlFor={`discovery-${newKind}-account-name`} required className="w-64">
              <Input id={`discovery-${newKind}-account-name`} value={name} maxLength={255}
                placeholder={isAd ? d("ex.adAccountName") : d("ex.sshAccountName")} onChange={(e) => setName(e.target.value)} />
            </FormField>
            <FormField label={d("username")} htmlFor={`discovery-${newKind}-account-user`} required className="w-80"
              help={isAd ? d("usernameHelp") : d("sshUsernameHelp")}>
              <Input id={`discovery-${newKind}-account-user`} value={username} autoComplete="off"
                placeholder={isAd ? EXAMPLES.upn : EXAMPLES.sshUser} onChange={(e) => setUsername(e.target.value)} />
            </FormField>
            {hasPassword && <FormField label={d("password")} htmlFor={`discovery-${newKind}-account-password`} required={!editing} className="w-64"
              help={editing ? d("passwordKeep") : d("passwordHelp")}>
              <Input id={`discovery-${newKind}-account-password`} type="password" value={password} autoComplete="new-password"
                placeholder={editing ? d("passwordKeepShort") : ""} onChange={(e) => setPassword(e.target.value)} />
            </FormField>}
            {!isAd && (
              <FormField label={d("scopeLabel")} htmlFor={`discovery-${newKind}-account-scope`}
                help={d("scopeHelp", { examples: EXAMPLES.scope })} className="w-[32rem]">
                <Input id={`discovery-${newKind}-account-scope`} value={scope} placeholder={EXAMPLES.scope}
                  onChange={(e) => setScope(e.target.value)} />
              </FormField>
            )}
          </div>
          {!isAd && !editing && canImport && (
            <fieldset className="space-y-1 text-sm" data-testid="discovery-ssh-key-source">
              <legend className="mb-1 font-medium">{d("imported.source")}</legend>
              <label className="flex items-center gap-2"><input type="radio" name="discovery-ssh-key-source" checked={!imported}
                onChange={() => setImported(false)} />{d("imported.generate")}</label>
              <label className="flex items-center gap-2"><input type="radio" name="discovery-ssh-key-source" checked={imported}
                onChange={() => setImported(true)} data-testid="discovery-ssh-key-source-imported" />{d("imported.existing")}</label>
            </fieldset>
          )}
          {importing && <ImportedKeyFields privateKey={privateKey} passphrase={passphrase} onKey={setPrivateKey}
            onPassphrase={setPassphrase} idPrefix="discovery-ssh-import" scopeMissing={!scope.trim()} />}
          {!isAd && !editing && !importing && <p className="max-w-4xl text-sm text-muted-foreground">{d("key.newAccount")}</p>}
          {saveError && <p role="alert" className="text-sm"><StateText tone="bad">{saveError}</StateText></p>}
          <DialogFooter>
            <Button variant="outline" onClick={reset}>{t("common.cancel")}</Button>
            <BusyButton disabled={!canSave} onAction={() => save()}>
              {editing ? d("saveAccount") : newKind === "ad" ? d("addAdAccount") : d("addSshAccount")}</BusyButton>
          </DialogFooter>
        </div>
        </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
