"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { copyText } from "@/lib/clipboard";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";

type Token = {
  id: string; name: string; expiresAt: string | null; maxUses: number | null;
  currentUses: number; isActive: boolean; revokedAt: string | null; targetGroupId: string | null;
};
type Issued = { token: string; installCommand: string; linuxCommand: string; id: string };
type Group = { id: string; name: string; is_dynamic: boolean };

export default function EnrollmentPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const [tokens, setTokens] = useState<Token[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [name, setName] = useState("");
  const [expiry, setExpiry] = useState("");
  const [maxUses, setMaxUses] = useState("1");
  const [targetGroupId, setTargetGroupId] = useState("");
  const [issued, setIssued] = useState<Issued | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = async () => {
    const result = await apiClient.get<{ tokens: Token[] }>("/enrollment-tokens");
    if (result) setTokens(result.tokens);
  };
  useEffect(() => {
    void reload();
    apiClient.get<{ groups: Group[] }>("/groups", { showErrorToast: false })
      .then(result => { if (result) setGroups(result.groups.filter(g => !g.is_dynamic)); });
  }, []);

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
  const revoke = async (id: string) => {
    if (await apiClient.delete(`/enrollment-tokens/${id}`)) await reload();
  };

  return <div className="p-6 space-y-6">
    <PageHeader title={t("enrollment.title")} description={t("enrollment.description")} />
    {hasPermission("settings:write") && <section className="rounded-lg border p-4 space-y-3 max-w-3xl">
      <h2 className="font-semibold">{t("enrollment.create")}</h2>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm">{t("enrollment.name")}<input className="mt-1 w-full rounded border bg-background p-2" value={name} onChange={e => setName(e.target.value)} maxLength={255} /></label>
        <label className="text-sm">{t("enrollment.expires")}<input className="mt-1 w-full rounded border bg-background p-2" type="datetime-local" value={expiry} onChange={e => setExpiry(e.target.value)} /></label>
        <label className="text-sm">{t("enrollment.maxUses")}<input className="mt-1 w-full rounded border bg-background p-2" type="number" min="1" value={maxUses} onChange={e => setMaxUses(e.target.value)} /></label>
        <label className="text-sm">{t("enrollment.group")}<select className="mt-1 w-full rounded border bg-background p-2" value={targetGroupId} onChange={e => setTargetGroupId(e.target.value)}><option value="">{t("enrollment.noGroup")}</option>{groups.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
      </div>
      <Button onClick={create} disabled={busy || !name.trim()}>{t("enrollment.create")}</Button>
    </section>}
    {issued && <section className="rounded-lg border border-amber-500 p-4 space-y-3 max-w-3xl">
      <h2 className="font-semibold">{t("enrollment.oneTime")}</h2>
      {([["token", issued.token], ["windows", issued.installCommand], ["linux", issued.linuxCommand]] as const).map(([label, value]) => <div key={label}>
        <div className="flex justify-between items-center"><span className="text-sm font-medium">{label}</span><Button variant="outline" size="sm" onClick={() => void copyText(value)}>{t("enrollment.copy")}</Button></div>
        <pre className="p-2 rounded bg-muted text-xs whitespace-pre-wrap break-all">{value}</pre>
      </div>)}
      <Button variant="outline" onClick={() => setIssued(null)}>{t("enrollment.dismiss")}</Button>
    </section>}
    <section className="space-y-2 max-w-3xl"><h2 className="font-semibold">{t("enrollment.existing")}</h2>
      {tokens.map(token => <div key={token.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-sm">
        <div><strong>{token.name}</strong><p className="text-muted-foreground">{token.currentUses}/{token.maxUses ?? "∞"} · {token.expiresAt ? formatDateTime(token.expiresAt) : t("enrollment.noExpiry")} · {token.isActive && !token.revokedAt ? t("enrollment.active") : t("enrollment.revoked")}</p></div>
        {hasPermission("settings:write") && token.isActive && !token.revokedAt && <Button variant="outline" size="sm" onClick={() => void revoke(token.id)}>{t("enrollment.revoke")}</Button>}
      </div>)}
    </section>
  </div>;
}
