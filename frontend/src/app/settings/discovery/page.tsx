"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Activity, Clock, Database, FolderTree, Network, Radar, Send, Tags } from "lucide-react";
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
import { AccountsBlock, SUBHEADING, type Account } from "@/components/discovery/accounts-block";
import { PushJobsBlock } from "@/components/discovery/push-jobs-block";
import { HostKeysLine } from "@/components/discovery/host-keys-block";
import { AgentPresenceSetting } from "@/components/discovery/agent-presence";
import { InstallWays } from "@/components/discovery/install-ways";
import { MethodStatusBlock, ptrReason, type MethodStatus } from "@/components/discovery/method-status";
import { DataSourcesBlock, type DataSources } from "@/components/discovery/data-sources-block";
import { type Rules } from "@/components/discovery/rules-block";
import { type EolOverride } from "@/components/discovery/eol";
import { FingerprintBlock, type FingerprintSettings } from "@/components/discovery/fingerprint-block";
import { ProbeSettingsBlock, type ProbeSettings } from "@/components/discovery/probe-settings-block";
import { type IgnoreRule } from "@/components/discovery/ignore-rules-block";
import { MissSettingsBlock } from "@/components/discovery/miss-settings-block";
import { SourcesBlock, type Source } from "@/components/discovery/sources-block";
import { NeighborSettingsBlock } from "@/components/discovery/neighbor-settings-block";
import { CertificatesBlock, type TrustedCertificate } from "@/components/discovery/certificates-block";
import { EXAMPLES } from "@/components/discovery/examples";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";

type Group = { id: string; name: string };
type Probe = { id: string; cidr: string; status: string; found: number; created_at?: string; error?: string | null;
  progress?: { done: number; of: number } | null;
  stats?: { addresses: number; hits: number;
    ptr: { total: number; named: number; nxdomain: number; failed: number; reasons: Record<string, number>; resolverDown?: string };
    ssh: { total: number; banner: number; timeout: number; reset: number };
    fingerprint?: { hosts: number; ports?: Record<string, number> } } | null };

const PROBE_STATES = ["queued", "running", "paused", "completed", "failed", "timed_out", "cancelled"];

const only = (list: Loaded<Account[]>, kinds: string[]): Loaded<Account[]> =>
  ({ data: list.data?.filter((account) => kinds.includes(account.kind)) ?? null, error: list.error });

/**
 * Settings -> Discovery, the painless methods first: passive neighbor discovery and the subnet probe need nothing
 * but a switch; Active Directory (its read accounts, then its sources) and client push (its SSH accounts) need
 * setup. Each method keeps its own accounts - no shared list of AD and SSH accounts.
 */
export default function DiscoverySettingsPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const [accounts, setAccounts] = useState<Loaded<Account[]>>(LOADING);
  const [sources, setSources] = useState<Loaded<Source[]>>(LOADING);
  const [certificates, setCertificates] = useState<Loaded<TrustedCertificate[]>>(LOADING);
  const [groups, setGroups] = useState<Loaded<Group[]>>(LOADING);
  const [neighborGroups, setNeighborGroups] = useState<string[]>([]);
  const [probes, setProbes] = useState<Loaded<Probe[]>>(LOADING);
  const [probeEnabled, setProbeEnabled] = useState<boolean | null>(null);
  const [probeSettings, setProbeSettings] = useState<ProbeSettings | null>(null);
  const [push, setPushState] = useState<Loaded<boolean>>(LOADING);
  const [cidr, setCidr] = useState("");
  const [status, setStatus] = useState<Loaded<MethodStatus[]>>(LOADING);
  const [dataSources, setDataSources] = useState<Loaded<DataSources>>(LOADING);
  const [rules, setRules] = useState<Loaded<Rules>>(LOADING);
  const [fingerprint, setFingerprint] = useState<Loaded<FingerprintSettings>>(LOADING);
  const [eolOverrides, setEolOverrides] = useState<Loaded<{ overrides: EolOverride[]; products: string[] }>>(LOADING);
  const [ignoreRules, setIgnoreRules] = useState<Loaded<{ rules: IgnoreRule[]; ignoredByHand?: number }>>(LOADING);

  // every list keeps "loading" until its own first answer, and a failed load shows the error, never "empty"
  const reload = async () => {
    const [creds, src, grp, policy, probe, pushSettings, trusted, methods, data, ruleList, ignoreList, eolList, fpSettings] = await Promise.all([
      load("/discovery/credentials", (r: { credentials: Account[] }) => r.credentials),
      load("/discovery/sources", (r: { sources: Source[] }) => r.sources),
      load("/groups", (r: { groups: Group[] }) => r.groups),
      load("/discovery/neighbor-groups", (r: { groupIds: string[] }) => r.groupIds),
      load("/discovery/probes", (r: ProbeSettings & { jobs: Probe[] }) => r),
      load("/client-push/settings", (r: { enabled: boolean }) => r.enabled),
      load("/discovery/trusted-certificates", (r: { certificates: TrustedCertificate[] }) => r.certificates),
      load("/discovery/status", (r: { methods: MethodStatus[] }) => r.methods),
      load("/discovery/data-sources", (r: DataSources) => r),
      load("/discovery/rules", (r: Rules) => r),
      load("/discovery/ignore-rules", (r: { rules: IgnoreRule[]; ignoredByHand?: number }) => r),
      load("/discovery/eol-overrides", (r: { overrides: EolOverride[]; products: string[] }) => r),
      load("/discovery/fingerprint", (r: FingerprintSettings) => r),
    ]);
    setFingerprint(fpSettings);
    setEolOverrides(eolList);
    setRules(ruleList);
    setIgnoreRules(ignoreList);
    setStatus(methods);
    setDataSources(data);
    setCertificates(trusted);
    setAccounts(creds);
    setSources(src);
    // the group list is only usable with the policy that says which groups are on
    setGroups(policy.error !== null ? { data: null, error: policy.error } : grp);
    if (policy.data) setNeighborGroups(policy.data);
    setProbes({ data: probe.data?.jobs ?? null, error: probe.error });
    setProbeEnabled(probe.data?.enabled ?? null);
    setProbeSettings(probe.data ?? null);
    setPushState(pushSettings);
  };
  // the first load: reload sets state only after its requests answer (never during the effect itself)
  useEffect(() => { void Promise.resolve().then(reload); }, []);
  // the rules, ignore rules and end-of-life dates moved to pages of their own: old links (anchors) land there
  const router = useRouter();
  useEffect(() => {
    const moved: Record<string, string> = { "#discovery-rules": "/settings/discovery/rules",
      "#discovery-ignore-rules": "/settings/discovery/ignore", "#discovery-eol": "/settings/discovery/eol" };
    const target = moved[window.location.hash];
    if (!target) return;
    const query = new URLSearchParams(window.location.search);
    if (target.endsWith("/rules") && query.get("ruleEvidence")) query.set("add", "1");
    router.replace(`${target}${query.size ? `?${query}` : ""}`);
  }, [router]);

  const setPolicy = async (groupId: string, enabled: boolean) => {
    if (await apiClient.put(`/discovery/neighbor-groups/${groupId}?enabled=${enabled}`, {})) await reload();
  };
  const setPush = async (enabled: boolean) => {
    if (await apiClient.put("/client-push/settings", { enabled })) await reload();
  };
  const setProbe = async (enabled: boolean) => {
    if (await apiClient.put("/discovery/probes/settings", { enabled })) await reload();
  };
  const probeAction = async (id: string, action: "cancel" | "resume") => {
    if (await apiClient.post(`/discovery/probes/${id}/${action}`, {})) await reload();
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
      <p className="max-w-4xl text-sm text-muted-foreground" data-testid="discovery-intro">{d("intro")}</p>
      <div className="space-y-8">
        <Section title={t("discovered.status.title")} icon={Activity} testId="discovery-method-status">
          <p className="mb-4 max-w-4xl text-sm text-muted-foreground">{t("discovered.status.note")}</p>
          <MethodStatusBlock list={status} />
        </Section>

        <Section title={t("discovered.data.title")} icon={Database} testId="discovery-data">
          <div className="space-y-8">
            <DataSourcesBlock sources={dataSources} canEdit={canEdit} onChanged={reload} />
          </div>
        </Section>

        <Section title={d("rulesTitle")} icon={Tags} testId="discovery-rules-section">
          <ul className="space-y-2 text-sm" data-testid="discovery-rule-links">
            <li><Link className="font-medium underline hover:text-foreground" href="/settings/discovery/rules">{t("discovered.rules.title")}</Link>
              {" - "}<span className="text-muted-foreground" data-testid="discovery-rules-summary">{rules.data
                ? d("rulesSummary", { admin: rules.data.rules.filter((r) => r.origin === "admin").length,
                    shipped: rules.data.rules.filter((r) => r.origin === "shipped").length, off: rules.data.rules.filter((r) => !r.enabled).length })
                : rules.error ?? t("common.loading")}</span></li>
            <li><Link className="font-medium underline hover:text-foreground" href="/settings/discovery/ignore">{t("discovered.ignoreRules.title")}</Link>
              {" - "}<span className="text-muted-foreground" data-testid="discovery-ignore-summary">{ignoreRules.data
                ? d("ignoreSummary", { rules: ignoreRules.data.rules.length,
                    hidden: ignoreRules.data.rules.reduce((sum, r) => sum + (r.hides ?? 0), 0), byHand: ignoreRules.data.ignoredByHand ?? 0 })
                : ignoreRules.error ?? t("common.loading")}</span></li>
            <li><Link className="font-medium underline hover:text-foreground" href="/settings/discovery/eol">{t("discovered.eol.overrides")}</Link>
              {" - "}<span className="text-muted-foreground" data-testid="discovery-eol-summary">{eolOverrides.data
                ? d("eolSummary", { n: eolOverrides.data.overrides.length }) : eolOverrides.error ?? t("common.loading")}</span></li>
          </ul>
        </Section>

        <Section id="discovery-misses" title={d("misses.title")} icon={Clock} testId="discovery-misses">
          <MissSettingsBlock canEdit={canEdit} />
        </Section>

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
          <NeighborSettingsBlock canEdit={canEdit} />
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
                <TableHead>{t("discovered.status.result")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {items.map((probe) => (
                  <TableRow key={probe.id}>
                    <TableCell className="font-mono text-xs">{probe.cidr}</TableCell>
                    <TableCell data-testid={`discovery-probe-state-${probe.id}`}>
                      <div>{PROBE_STATES.includes(probe.status) ? d(`probe.state.${probe.status}`) : probe.status}</div>
                      {probe.progress && probe.status !== "completed" && <div className="text-xs text-muted-foreground">
                        {d("probe.progress", { done: probe.progress.done, of: probe.progress.of })}</div>}
                      {canEdit && ["queued", "running", "paused"].includes(probe.status) &&
                        <Button size="sm" variant="outline" onClick={() => void probeAction(probe.id, "cancel")}>{d("probe.cancel")}</Button>}
                      {canEdit && ["timed_out", "failed", "cancelled"].includes(probe.status) && (probe.progress?.done ?? 0) < (probe.progress?.of ?? 0) &&
                        <Button size="sm" variant="outline" onClick={() => void probeAction(probe.id, "resume")}>{d("probe.resume")}</Button>}
                    </TableCell>
                    <TableCell>{probe.found}</TableCell>
                    <TableCell>{probe.created_at ? formatDateTime(probe.created_at) : "-"}</TableCell>
                    <TableCell className="max-w-md whitespace-normal text-xs" data-testid={`discovery-probe-result-${probe.id}`}>
                      {probe.error && <div><StateText tone="bad">{probe.error}</StateText></div>}
                      {probe.stats?.ptr && probe.stats.ptr.total > 0 && <div>{probe.stats.ptr.resolverDown
                        ? <StateText tone="bad">{t("discovered.result.ptrDown", { reason: ptrReason(t, probe.stats.ptr.resolverDown) })}</StateText>
                        : t("discovered.result.ptr", { named: probe.stats.ptr.named, total: probe.stats.ptr.total,
                            nxdomain: probe.stats.ptr.nxdomain, failed: probe.stats.ptr.failed })
                          + (probe.stats.ptr.failed ? ` (${Object.entries(probe.stats.ptr.reasons).map(([r, c]) => `${c} ${ptrReason(t, r)}`).join(", ")})` : "")}</div>}
                      {probe.stats?.ssh && probe.stats.ssh.total > 0 && <div>{t("discovered.result.ssh", { banner: probe.stats.ssh.banner,
                        total: probe.stats.ssh.total, timeout: probe.stats.ssh.timeout, reset: probe.stats.ssh.reset })}</div>}
                      {probe.stats?.fingerprint && <div data-testid={`discovery-probe-fingerprint-${probe.id}`}>{t("discovered.result.fingerprint", {
                        hosts: probe.stats.fingerprint.hosts, ports: Object.entries(probe.stats.fingerprint.ports ?? {})
                          .map(([port, count]) => `${port} ${count}`).join(", ") || "-" })}</div>}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}</LoadedList>
          <div className="mt-8"><ProbeSettingsBlock settings={probeSettings} canEdit={canEdit} onChanged={reload} /></div>
          <div className="mt-8"><FingerprintBlock settings={fingerprint} canEdit={canEdit} onChanged={reload} /></div>
        </Section>

        <Section title={d("adTitle")} icon={FolderTree} testId="discovery-ad">
          <p className="mb-2 max-w-4xl text-sm text-muted-foreground">{d("adNote")}</p>
          <p className="mb-6 max-w-4xl text-sm text-muted-foreground" data-testid="discovery-ad-experimental">{d("adExperimental")}</p>
          <div className="space-y-10">
            <AccountsBlock kind="ad" accounts={only(accounts, ["ad"])} canEdit={canEdit} onChanged={reload} />
            <CertificatesBlock certificates={certificates} canEdit={canEdit} onChanged={reload} />
            <SourcesBlock sources={sources} accounts={accounts.data?.filter((a) => a.kind === "ad") ?? []}
              canEdit={canEdit} onChanged={reload} />
          </div>
        </Section>

        <Section id="discovery-push" title={d("clientPush")} icon={Send} testId="discovery-push">
          <div className="mb-6"><InstallWays /></div>
          <p className="mb-2 max-w-4xl text-sm text-muted-foreground">{d("pushNote")}</p>
          <p className="mb-4 max-w-4xl text-sm text-muted-foreground">{d("windowsPushOff")}</p>
          {push.error !== null
            ? <p role="alert" className="text-sm"><StateText tone="bad">{d("loadFailed", { error: push.error })}</StateText></p>
            : <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" disabled={!canEdit || push.data === null} checked={!!push.data}
                onChange={(e) => void setPush(e.target.checked)} />{d("pushEnabled")}
            </label>}
          <div className="mt-8">
            <AccountsBlock kind="ssh" accounts={only(accounts, ["ssh", "winrm"])} canEdit={canEdit}
              canImport={hasPermission("discovery:push")} onChanged={reload} />
          </div>
          <div className="mt-10"><KnownHostsBlock canEdit={hasPermission("discovery:push")} /></div>
          <div className="mt-10" data-testid="discovery-push-jobs">
            <h3 className={SUBHEADING}>{t("discovered.installations")}</h3>
            <p className="mb-4 max-w-4xl text-sm text-muted-foreground">{t("discovered.installationsNote")}</p>
            <PushJobsBlock manual testId="settings-push-jobs"
              accounts={accounts.data ?? (accounts.error === null ? null : [])} />
          </div>
        </Section>
      </div>
    </div>
  );
}
