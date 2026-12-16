"use client";

import { useEffect, useState } from "react";
import { Network, Radar, Send } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section, StateText } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { AccountsSection, type Account } from "@/components/discovery/accounts-section";
import { SourcesSection, type Source } from "@/components/discovery/sources-section";
import { EXAMPLES } from "@/components/discovery/examples";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";

type Group = { id: string; name: string };
type Probe = { id: string; cidr: string; status: string; found: number; created_at?: string };

export default function DiscoverySettingsPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const [accounts, setAccounts] = useState<Loaded<Account[]>>(LOADING);
  const [sources, setSources] = useState<Loaded<Source[]>>(LOADING);
  const [groups, setGroups] = useState<Loaded<Group[]>>(LOADING);
  const [neighborGroups, setNeighborGroups] = useState<string[]>([]);
  const [probes, setProbes] = useState<Loaded<Probe[]>>(LOADING);
  const [probeEnabled, setProbeEnabled] = useState<boolean | null>(null);
  const [push, setPushState] = useState<Loaded<boolean>>(LOADING);
  const [cidr, setCidr] = useState("");

  // every list keeps "loading" until its own first answer, and a failed load shows the error, never "empty"
  const reload = async () => {
    const [creds, src, grp, policy, probe, pushSettings] = await Promise.all([
      load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials),
      load("/discovery/sources", (r: { sources: Source[] }) => r.sources),
      load("/groups", (r: { groups: Group[] }) => r.groups),
      load("/discovery/neighbor-groups", (r: { groupIds: string[] }) => r.groupIds),
      load("/discovery/probes", (r: { enabled: boolean; jobs: Probe[] }) => r),
      load("/client-push/settings", (r: { enabled: boolean }) => r.enabled),
    ]);
    setAccounts(creds);
    setSources(src);
    // the group list is only usable with the policy that says which groups are on
    setGroups(policy.error !== null ? { data: null, error: policy.error } : grp);
    if (policy.data) setNeighborGroups(policy.data);
    setProbes({ data: probe.data?.jobs ?? null, error: probe.error });
    setProbeEnabled(probe.data?.enabled ?? null);
    setPushState(pushSettings);
  };
  useEffect(() => { void reload(); }, []);

  const setPolicy = async (groupId: string, enabled: boolean) => {
    if (await apiClient.put(`/discovery/neighbor-groups/${groupId}?enabled=${enabled}`, {})) await reload();
  };
  const setPush = async (enabled: boolean) => {
    if (await apiClient.put("/client-push/settings", { enabled })) await reload();
  };
  const setProbe = async (enabled: boolean) => {
    if (await apiClient.put("/discovery/probes/settings", { enabled })) await reload();
  };
  const queueProbe = async () => {
    if (await apiClient.post("/discovery/probes", { cidr: cidr.trim() })) { setCidr(""); await reload(); }
  };

  return (
    <div className="p-6 space-y-6">
      <div>
        <BackToSettings />
        <PageHeader title={d("settingsTitle")} description={d("settingsDescription")}
          actions={<Button size="sm" variant="outline" onClick={() => void reload()}>{d("refresh")}</Button>} />
      </div>
      <p className="max-w-4xl text-sm text-muted-foreground" data-testid="discovery-experimental">{d("experimental")}</p>
      <div className="space-y-8">
        <AccountsSection accounts={accounts} canEdit={canEdit} onChanged={reload} />
        <SourcesSection sources={sources} accounts={accounts.data ?? []} canEdit={canEdit} onChanged={reload} />

        <Section title={d("passive")} icon={Network} testId="discovery-neighbors">
          <p className="mb-4 text-sm text-muted-foreground">{d("passiveNote")}</p>
          <LoadedList list={groups} empty={d("noGroups")} testId="discovery-groups">{(items) => (
            <div className="grid gap-x-8 gap-y-2 sm:grid-cols-2 xl:grid-cols-3">
              {items.map((group) => (
                <label key={group.id} className="flex items-center gap-2 text-sm">
                  <input type="checkbox" disabled={!canEdit} checked={neighborGroups.includes(group.id)}
                    onChange={(e) => void setPolicy(group.id, e.target.checked)} />{group.name}
                </label>
              ))}
            </div>
          )}</LoadedList>
        </Section>

        <Section title={d("active")} icon={Radar} testId="discovery-probes">
          <p className="mb-4 text-sm text-muted-foreground">{d("activeNote")}</p>
          <label className="mb-4 flex items-center gap-2 text-sm">
            <input type="checkbox" disabled={!canEdit || probeEnabled === null} checked={!!probeEnabled}
              onChange={(e) => void setProbe(e.target.checked)} />{d("probeEnabled")}
          </label>
          {canEdit && (
            <div className="mb-4 flex flex-wrap items-start gap-2">
              <FormField label={d("subnet")} htmlFor="discovery-probe-cidr" help={d("subnetHelp")} className="w-80">
                <Input id="discovery-probe-cidr" value={cidr} placeholder={EXAMPLES.cidr} onChange={(e) => setCidr(e.target.value)} />
              </FormField>
              <Button className="mt-6" disabled={!probeEnabled || !cidr.trim()} onClick={() => void queueProbe()}>{d("probeNow")}</Button>
            </div>
          )}
          <LoadedList list={probes} empty={d("noProbes")} testId="discovery-probes">{(items) => (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{d("subnet")}</TableHead><TableHead>{d("state")}</TableHead>
                <TableHead>{d("found")}</TableHead><TableHead>{d("queuedAt")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {items.map((probe) => (
                  <TableRow key={probe.id}>
                    <TableCell className="font-mono text-xs">{probe.cidr}</TableCell>
                    <TableCell>{probe.status}</TableCell>
                    <TableCell>{probe.found}</TableCell>
                    <TableCell>{probe.created_at ? formatDateTime(probe.created_at) : "-"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}</LoadedList>
        </Section>

        <Section title={d("clientPush")} icon={Send} testId="discovery-push">
          <p className="mb-2 text-sm text-muted-foreground">{d("pushNote")}</p>
          <p className="mb-4 text-sm text-muted-foreground">{d("windowsPushOff")}</p>
          {push.error !== null
            ? <p role="alert" className="text-sm"><StateText tone="bad">{d("loadFailed", { error: push.error })}</StateText></p>
            : <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" disabled={!canEdit || push.data === null} checked={!!push.data}
                onChange={(e) => void setPush(e.target.checked)} />{d("pushEnabled")}
            </label>}
        </Section>
      </div>
    </div>
  );
}
