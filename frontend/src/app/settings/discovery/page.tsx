"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";

type Credential = { id: string; name: string; kind: string; username: string; scope: string | null };
type Source = { id: string; name: string; host: string; base_dns: string[]; enabled: boolean;
  last_run_at: string | null; last_error: string | null; running: boolean };
type Group = { id: string; name: string };
type Probe = { id: string; cidr: string; status: string; found: number };

export default function DiscoverySettingsPage() {
  const { t } = useI18n();
  const [credentials, setCredentials] = useState<Credential[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [neighborGroups, setNeighborGroups] = useState<string[]>([]);
  const [probeEnabled, setProbeEnabled] = useState(false);
  const [probes, setProbes] = useState<Probe[]>([]);
  const [pushEnabled, setPushEnabled] = useState(false);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("ad");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [scope, setScope] = useState("");
  const [testTarget, setTestTarget] = useState("");
  const [testResult, setTestResult] = useState("");
  const [sourceName, setSourceName] = useState("");
  const [host, setHost] = useState("");
  const [baseDns, setBaseDns] = useState("");
  const [credentialId, setCredentialId] = useState("");
  const [ldapFilter, setLdapFilter] = useState("");
  const [searchScope, setSearchScope] = useState("subtree");
  const [scheduleMinutes, setScheduleMinutes] = useState("60");
  const [staleDays, setStaleDays] = useState("90");
  const [sourceEnabled, setSourceEnabled] = useState(false);
  const [previewCount, setPreviewCount] = useState<number | null>(null);
  const [cidr, setCidr] = useState("");

  const reload = async () => {
    const [creds, src, grp, policy, probe, push] = await Promise.all([
      apiClient.get<{ credentials: Credential[] }>("/discovery/credentials"),
      apiClient.get<{ sources: Source[] }>("/discovery/sources"),
      apiClient.get<{ groups: Group[] }>("/groups"),
      apiClient.get<{ groupIds: string[] }>("/discovery/neighbor-groups"),
      apiClient.get<{ enabled: boolean; jobs: Probe[] }>("/discovery/probes"),
      apiClient.get<{ enabled: boolean }>("/client-push/settings"),
    ]);
    if (creds) setCredentials(creds.credentials);
    if (src) setSources(src.sources);
    if (grp) setGroups(grp.groups);
    if (policy) setNeighborGroups(policy.groupIds);
    if (probe) { setProbeEnabled(probe.enabled); setProbes(probe.jobs); }
    if (push) setPushEnabled(push.enabled);
  };
  useEffect(() => { void reload(); }, []);

  const createCredential = async () => {
    const result = await apiClient.post("/discovery/credentials", { name, kind, username, password, scope: scope || null });
    if (result) { setName(""); setUsername(""); setPassword(""); setScope(""); await reload(); }
  };
  const sourceBody = () => ({
      name: sourceName || "Preview", host, credentialId, baseDns: baseDns.split(/\n+/).map(x => x.trim()).filter(Boolean),
      ldapFilter: ldapFilter || null, searchScope, scheduleMinutes: Number(scheduleMinutes),
      staleDays: Number(staleDays), enabled: sourceEnabled,
  });
  const createSource = async () => {
    const result = await apiClient.post("/discovery/sources", sourceBody());
    if (result) { setSourceName(""); setHost(""); setBaseDns(""); await reload(); }
  };
  const previewSource = async () => {
    const result = await apiClient.post<{ count: number }>("/discovery/sources/preview", sourceBody());
    if (result) setPreviewCount(result.count);
  };
  const setPolicy = async (groupId: string, enabled: boolean) => {
    if (await apiClient.put(`/discovery/neighbor-groups/${groupId}?enabled=${enabled}`, {})) await reload();
  };
  const setPush = async (enabled: boolean) => {
    if (await apiClient.put("/client-push/settings", { enabled })) await reload();
  };
  const setProbe = async (enabled: boolean) => {
    if (await apiClient.put("/discovery/probes/settings", { enabled })) await reload();
  };

  const field = (label: string, value: string, set: (value: string) => void, type = "text") =>
    <label className="text-sm">{label}<input className="mt-1 w-full rounded border bg-background p-2" type={type} value={value}
      onChange={event => set(event.target.value)} /></label>;

  return <div className="p-6 space-y-8 max-w-5xl">
    <PageHeader title={t("discovery.settingsTitle")} description={t("discovery.settingsDescription")}
      actions={<Button variant="outline" onClick={() => void reload()}>{t("discovery.refresh")}</Button>} />
    <section className="rounded border p-4 space-y-3"><h2 className="text-lg font-semibold">{t("discovery.credentials")}</h2>
      <p className="text-sm text-muted-foreground">{t("discovery.credentialNote")}</p>
      <div className="grid gap-3 md:grid-cols-2">
        {field(t("discovery.name"), name, setName)}
        <label className="text-sm">{t("discovery.type")}<select className="mt-1 w-full rounded border bg-background p-2" value={kind} onChange={e => setKind(e.target.value)}>
          <option value="ad">AD / LDAPS</option><option value="ssh">SSH</option><option value="winrm">WinRM HTTPS</option>{/* i18n-ignore: protocol names */}
        </select></label>
        <div>{field(t("discovery.username"), username, setUsername)}
          {kind === "ad" && <p className="mt-1 text-xs text-muted-foreground">{t("discovery.usernameHelp")}</p>}</div>
        {field(t("discovery.password"), password, setPassword, "password")}
        {field(t("discovery.scope"), scope, setScope)}
      </div>
      <Button disabled={!name || !username || !password} onClick={() => void createCredential()}>{t("discovery.addAccount")}</Button>
      {field(t("discovery.testTarget"), testTarget, setTestTarget)}
      {testResult && <p className="text-sm" role="status">{testResult}</p>}
      {credentials.map(c => <div key={c.id} className="flex justify-between gap-2 border-t pt-2 text-sm">
        <span>{c.name} · {c.kind} · {c.username} {c.scope && `(${c.scope})`}</span>
        <div className="flex gap-2"><Button size="sm" variant="outline" onClick={async () => {
          const result = await apiClient.post<{ ok: boolean; error?: string }>(`/discovery/credentials/${c.id}/test`, { target: testTarget || null });
          if (result) setTestResult(result.ok ? t("discovery.testPassed") : `${t("discovery.testFailed")}: ${result.error || ""}`);
        }}>{t("discovery.test")}</Button>
          <Button size="sm" variant="outline" onClick={async () => { if (await apiClient.delete(`/discovery/credentials/${c.id}`)) await reload(); }}>{t("discovery.delete")}</Button></div>
      </div>)}
    </section>
    <section className="rounded border p-4 space-y-3"><h2 className="text-lg font-semibold">{t("discovery.adSources")}</h2>
      <p className="text-sm text-muted-foreground">{t("discovery.adNote")}</p>
      <div className="grid gap-3 md:grid-cols-2">
        {field(t("discovery.name"), sourceName, setSourceName)}
        {field(t("discovery.dcHost"), host, setHost)}
        {field(t("discovery.baseDns"), baseDns, setBaseDns)}
        <label className="text-sm">{t("discovery.readAccount")}<select className="mt-1 w-full rounded border bg-background p-2" value={credentialId} onChange={e => setCredentialId(e.target.value)}>
          <option value="">{t("discovery.selectAccount")}</option>{credentials.filter(c => c.kind === "ad").map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select></label>
        {field(t("discovery.ldapFilter"), ldapFilter, setLdapFilter)}
        <label className="text-sm">{t("discovery.searchScope")}<select className="mt-1 w-full rounded border bg-background p-2" value={searchScope} onChange={e => setSearchScope(e.target.value)}>
          <option value="subtree">{t("discovery.subtree")}</option><option value="onelevel">{t("discovery.onelevel")}</option>
        </select></label>
        {field(t("discovery.scheduleMinutes"), scheduleMinutes, setScheduleMinutes, "number")}
        {field(t("discovery.staleDays"), staleDays, setStaleDays, "number")}
      </div>
      <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={sourceEnabled} onChange={e => setSourceEnabled(e.target.checked)} />{t("discovery.enabled")}</label>
      <div className="flex items-center gap-3"><Button disabled={!sourceName || !host || !baseDns || !credentialId} onClick={() => void createSource()}>{t("discovery.addSource")}</Button>
        <Button variant="outline" disabled={!host || !baseDns || !credentialId} onClick={() => void previewSource()}>{t("discovery.preview")}</Button>
        {previewCount !== null && <span className="text-sm" role="status">{t("discovery.previewCount")}: {previewCount}</span>}</div>
      {sources.map(s => <div key={s.id} className="flex flex-wrap justify-between gap-2 border-t pt-2 text-sm">
        <div><strong>{s.name}</strong> · {s.host} · {s.enabled ? t("discovery.enabled") : t("discovery.disabled")}
          <p className="text-muted-foreground">{s.base_dns.join(", ")} · {s.running ? t("discovery.running") : s.last_run_at ? formatDateTime(s.last_run_at) : t("discovery.never")}{s.last_error && ` · ${s.last_error}`}</p></div>
        <div className="flex gap-2"><Button size="sm" variant="outline" onClick={async () => { if (await apiClient.patch(`/discovery/sources/${s.id}`, { enabled: !s.enabled })) await reload(); }}>{s.enabled ? t("discovery.disable") : t("discovery.enable")}</Button>
          <Button size="sm" variant="outline" onClick={async () => { if (await apiClient.post(`/discovery/sources/${s.id}/scan`, {})) await reload(); }}>{t("discovery.scan")}</Button>
          <Button size="sm" variant="outline" onClick={async () => { if (await apiClient.delete(`/discovery/sources/${s.id}`)) await reload(); }}>{t("discovery.delete")}</Button></div>
      </div>)}
    </section>
    <section className="rounded border p-4 space-y-3"><h2 className="text-lg font-semibold">{t("discovery.passive")}</h2>
      <p className="text-sm text-muted-foreground">{t("discovery.passiveNote")}</p>
      {groups.map(g => <label key={g.id} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={neighborGroups.includes(g.id)}
        onChange={e => void setPolicy(g.id, e.target.checked)} />{g.name}</label>)}
    </section>
    <section className="rounded border p-4 space-y-3"><h2 className="text-lg font-semibold">{t("discovery.active")}</h2>
      <p className="text-sm text-muted-foreground">{t("discovery.activeNote")}</p>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={probeEnabled} onChange={e => void setProbe(e.target.checked)} />{t("discovery.enabled")}</label>
      <div className="flex gap-2">{field("CIDR", cidr, setCidr)}<Button disabled={!probeEnabled || !cidr} onClick={async () => { if (await apiClient.post("/discovery/probes", { cidr })) { setCidr(""); await reload(); } }}>{t("discovery.probe")}</Button></div>
      {probes.map(p => <p key={p.id} className="text-sm">{p.cidr} · {p.status} · {p.found}</p>)}
    </section>
    <section className="rounded border p-4 space-y-3"><h2 className="text-lg font-semibold">{t("discovery.clientPush")}</h2>
      <p className="text-sm text-muted-foreground">{t("discovery.pushNote")}</p>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={pushEnabled} onChange={e => void setPush(e.target.checked)} />{t("discovery.enabled")}</label>
    </section>
  </div>;
}
