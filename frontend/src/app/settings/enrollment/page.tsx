"use client";

import { useEffect, useMemo, useState } from "react";
import { KeyRound, ListChecks } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { CopyButton } from "@/components/ui/copy-button";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDateTime } from "@/lib/format";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section, StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { SearchSelect, groupOptions } from "@/components/search-select";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

type Token = {
  id: string; name: string; expiresAt: string | null; maxUses: number | null;
  currentUses: number; isActive: boolean; revokedAt: string | null; targetGroupId: string | null;
};
type Issued = { token: string; installCommand: string; linuxCommand: string; id: string };
type Group = { id: string; name: string; parent_id: string | null; color?: string | null; is_dynamic: boolean };

export default function EnrollmentPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const e = (key: string, vars?: Record<string, string | number>) => t(`enrollment.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const [tokens, setTokens] = useState<Loaded<Token[]>>(LOADING);
  // all groups (a static group's path may run through dynamic ones); null while they load
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [name, setName] = useState("");
  const [expiry, setExpiry] = useState("");
  const [maxUses, setMaxUses] = useState("1");
  const [targetGroupId, setTargetGroupId] = useState("");
  const [issued, setIssued] = useState<Issued | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = async () => {
    setTokens(await load("/enrollment-tokens", (r: { tokens: Token[] }) => r.tokens));
  };
  useEffect(() => {
    void reload();
    apiClient.get<{ groups: Group[] }>("/groups", { showErrorToast: false })
      .then(result => setGroups(result?.groups ?? []));
  }, []);

  // only static groups: enrollment makes the node a member
  const groupChoices = useMemo(() => {
    const statics = new Set((groups ?? []).filter(g => !g.is_dynamic).map(g => g.id));
    return groupOptions(groups ?? []).filter(o => statics.has(o.id));
  }, [groups]);

  const create = async () => {
    if (!name.trim()) return;
    setBusy(true);
    const result = await apiClient.post<Issued>("/enrollment-tokens", {
      name: name.trim(), expiresAt: expiry ? new Date(expiry).toISOString() : null,
      maxUses: maxUses ? Number(maxUses) : null, targetGroupId: targetGroupId || null,
    });
    setBusy(false);
    if (result) {
      setIssued(result);
      setName("");
      await reload();
    }
  };
  const revoke = async (token: Token) => {
    if (!(await confirm({ title: e("confirmRevoke", { name: token.name }), confirmLabel: e("revoke"), tone: "danger",
      testId: "enrollment-revoke-confirm" }))) return;
    if (await apiClient.delete(`/enrollment-tokens/${token.id}`)) await reload();
  };
  const groupName = (id: string | null) => (groups ?? []).find(g => g.id === id)?.name;

  return (
    <div className="p-6 space-y-6">
      {dialog}
      <div>
        <BackToSettings />
        <PageHeader title={e("title")} description={e("description")} />
      </div>
      <div className="space-y-8">
        {canEdit && (
          <Section title={e("create")} icon={KeyRound} testId="enrollment-create">
            <p className="mb-4 text-sm text-muted-foreground">{e("createNote")}</p>
            <div className="flex flex-wrap gap-4">
              <FormField label={e("name")} htmlFor="enrollment-name" required className="w-72">
                <Input id="enrollment-name" value={name} maxLength={255} placeholder={e("ex.name")}
                  onChange={ev => setName(ev.target.value)} />
              </FormField>
              <FormField label={e("expires")} htmlFor="enrollment-expires" help={e("expiresHelp")} className="w-60">
                <Input id="enrollment-expires" type="datetime-local" value={expiry} onChange={ev => setExpiry(ev.target.value)} />
              </FormField>
              <FormField label={e("maxUses")} htmlFor="enrollment-uses" help={e("maxUsesHelp")} className="w-48">
                <Input id="enrollment-uses" type="number" min={1} value={maxUses}
                  onChange={ev => setMaxUses(ev.target.value)} />
              </FormField>
              {/* no htmlFor: the picker names itself, and a label would also catch its clear button */}
              <FormField label={e("group")} help={e("groupHelp")} className="w-80">
                <SearchSelect options={groupChoices} value={targetGroupId || null} onChange={id => setTargetGroupId(id ?? "")}
                  label={e("group")} placeholder={t("searchSelect.placeholderGroupOr", { none: e("noGroup") })}
                  emptyText={groups ? undefined : t("common.loading")} />
              </FormField>
            </div>
            <BusyButton className="mt-2" onAction={() => create()} disabled={busy || !name.trim()}>{e("create")}</BusyButton>
          </Section>
        )}

        {issued && (
          <section className="space-y-3 border-l-2 border-amber-500 pl-4" data-testid="enrollment-issued" role="status">
            <h2 className="text-base font-semibold"><StateText tone="warn">{e("oneTime")}</StateText></h2>
            {([["tokenLabel", issued.token], ["windowsCommand", issued.installCommand], ["linuxCommand", issued.linuxCommand]] as const)
              .map(([label, value]) => (
                <div key={label}>
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{e(label)}</span>
                    <CopyButton text={value} box={`enrollment-${label}`} label={e("copy")} testId={`enrollment-copy-${label}`} />
                  </div>
                  <pre id={`enrollment-${label}`} className="mt-1 whitespace-pre-wrap break-all rounded bg-muted p-2 text-xs">{value}</pre>
                </div>
              ))}
            <Button variant="outline" onClick={() => setIssued(null)}>{e("dismiss")}</Button>
          </section>
        )}

        <Section title={e("existing")} icon={ListChecks} testId="enrollment-tokens">
          <p className="mb-4 text-sm text-muted-foreground">{e("existingNote")}</p>
          <LoadedList list={tokens} empty={e("noTokens")} testId="enrollment-tokens">{(items) => (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{e("name")}</TableHead><TableHead>{e("uses")}</TableHead>
                <TableHead>{e("expires")}</TableHead><TableHead>{e("group")}</TableHead>
                <TableHead>{e("state")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {items.map(token => {
                  const active = token.isActive && !token.revokedAt;
                  return (
                    <TableRow key={token.id} data-testid={`enrollment-token-${token.id}`}>
                      <TableCell className="font-medium">{token.name}</TableCell>
                      <TableCell>{token.maxUses === null ? e("usesUnlimited", { used: token.currentUses })
                        : e("usesOf", { used: token.currentUses, max: token.maxUses })}</TableCell>
                      <TableCell>{token.expiresAt ? formatDateTime(token.expiresAt) : <span className="text-muted-foreground">{e("noExpiry")}</span>}</TableCell>
                      <TableCell>{groupName(token.targetGroupId) ?? <span className="text-muted-foreground">-</span>}</TableCell>
                      <TableCell>{active ? <StateText tone="good">{e("active")}</StateText> : <span className="text-muted-foreground">{e("revoked")}</span>}</TableCell>
                      <TableCell className="text-right">
                        {canEdit && active && <BusyButton variant="outline" size="sm" onAction={() => revoke(token)}>{e("revoke")}</BusyButton>}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}</LoadedList>
        </Section>
      </div>
    </div>
  );
}
