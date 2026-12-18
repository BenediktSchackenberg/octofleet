"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDate } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";

type Host = { id: string; source: string; sources: string[]; hostname: string | null; fqdn: string | null;
  ip: string | null; mac: string | null; os_name: string | null; ou: string | null;
  last_seen: string; last_logon: string | null; pwd_last_set: string | null;
  stale: boolean; ignored: boolean; details: { service?: string } };
type Credential = { id: string; name: string; kind: string };
type Job = { id: string; hostname: string | null; ip: string | null; transport: string;
  status: string; step: string; attempt: number; error: string | null; host_fingerprint: string | null };

export default function WithoutAgentPage() {
  const { t } = useI18n();
  const { prompt, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const [hosts, setHosts] = useState<Host[]>([]);
  const [total, setTotal] = useState(0);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [credentials, setCredentials] = useState<Credential[]>([]);
  const [source, setSource] = useState("");
  const [os, setOs] = useState("");
  const [ou, setOu] = useState("");
  const [search, setSearch] = useState("");
  const [showIgnored, setShowIgnored] = useState(false);
  const [showStale, setShowStale] = useState(false);
  const [offset, setOffset] = useState(0);
  const [credentialId, setCredentialId] = useState("");
  const [manualTarget, setManualTarget] = useState("");

  const reload = useCallback(async () => {
    const params = new URLSearchParams({ limit: "50", offset: String(offset) });
    if (source) params.set("source", source);
    if (os) params.set("os_name", os);
    if (ou) params.set("ou", ou);
    if (search) params.set("search", search);
    if (showIgnored) params.set("include_ignored", "true");
    if (showStale) params.set("include_stale", "true");
    const [found, queued] = await Promise.all([
      apiClient.get<{ hosts: Host[]; total: number }>(`/without-agent?${params}`),
      apiClient.get<{ jobs: Job[] }>("/client-push/jobs", { showErrorToast: false }),
    ]);
    if (found) { setHosts(found.hosts); setTotal(found.total); }
    if (queued) setJobs(queued.jobs);
  }, [source, os, ou, search, showIgnored, showStale, offset]);

  useEffect(() => { void reload(); }, [reload]);
  useEffect(() => {
    if (hasPermission("nodes:push")) {
      apiClient.get<{ credentials: Credential[] }>("/discovery/credentials", { showErrorToast: false })
        .then(result => { if (result) setCredentials(result.credentials.filter(c => c.kind !== "ad")); });
    }
  }, [hasPermission]);

  const ignore = async (id: string, value: boolean) => {
    if (await apiClient.patch(`/without-agent/${id}/ignore?ignored=${value}`, {})) await reload();
  };
  const push = async (host: Host) => {
    const credential = credentials.find(c => c.id === credentialId);
    if (!credential) return;
    if (await apiClient.post(`/without-agent/${host.id}/push`, {
      credentialId: credential.id, transport: credential.kind,
    })) await reload();
  };
  const trust = async (job: Job) => {
    const fingerprint = job.host_fingerprint;
    if (!fingerprint) return;
    // approved only when typed exactly (the button stays off until then)
    const entered = await prompt({ title: t("discovery.trustHostKeyTitle", { host: job.hostname || job.ip || job.id }),
      body: <><p>{t("discovery.confirmFingerprint")}</p><p className="font-mono break-all text-foreground">{fingerprint}</p></>,
      label: t("discovery.fingerprint"), maxLength: fingerprint.length, valid: (value) => value === fingerprint,
      confirmLabel: t("discovery.trustHostKey"), testId: "host-key-approve-dialog" });
    if (entered !== fingerprint) return;
    if (await apiClient.post(`/client-push/jobs/${job.id}/approve-host-key`, { fingerprint: entered })) await reload();
  };

  return <div className="p-6 space-y-6">
    {dialog}
    <PageHeader title={t("discovery.title")} description={t("discovery.description")}
      actions={hasPermission("settings:write") ? <Button variant="outline" asChild><Link href="/settings/discovery">{t("discovery.configure")}</Link></Button> : undefined} />
    <div className="flex flex-wrap gap-2">
      <input className="rounded border bg-background p-2 text-sm" placeholder={t("discovery.search")}
        value={search} onChange={e => { setSearch(e.target.value); setOffset(0); }} />
      <select className="rounded border bg-background p-2 text-sm" value={source} onChange={e => { setSource(e.target.value); setOffset(0); }}>
        <option value="">{t("discovery.allSources")}</option><option value="ad">AD</option>
        <option value="neighbor">{t("discovery.neighbor")}</option><option value="probe">{t("discovery.probe")}</option>
        <option value="manual">{t("discovery.manual")}</option>
      </select>
      <input className="rounded border bg-background p-2 text-sm" placeholder={t("discovery.os")}
        value={os} onChange={e => { setOs(e.target.value); setOffset(0); }} />
      <input className="rounded border bg-background p-2 text-sm" placeholder="OU" value={ou}
        onChange={e => { setOu(e.target.value); setOffset(0); }} />
      <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={showIgnored}
        onChange={e => { setShowIgnored(e.target.checked); setOffset(0); }} />{t("discovery.showIgnored")}</label>
      <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={showStale}
        onChange={e => { setShowStale(e.target.checked); setOffset(0); }} />{t("discovery.stale")}</label>
      <Button variant="outline" onClick={() => void reload()}>{t("discovery.refresh")}</Button>
    </div>
    {hasPermission("nodes:push") && <div className="flex flex-wrap gap-2 items-center text-sm">
      <label htmlFor="push-credential">{t("discovery.installAccount")}</label>
      <select id="push-credential" className="rounded border bg-background p-2" value={credentialId} onChange={e => setCredentialId(e.target.value)}>
        <option value="">{t("discovery.selectAccount")}</option>
        {credentials.map(c => <option key={c.id} value={c.id}>{c.name} ({c.kind})</option>)}
      </select>
      <input className="rounded border bg-background p-2" placeholder={t("discovery.manualTarget")}
        value={manualTarget} onChange={event => setManualTarget(event.target.value)} />
      <Button variant="outline" disabled={!credentialId || !manualTarget.trim()} onClick={async () => {
        const credential = credentials.find(item => item.id === credentialId);
        if (credential && await apiClient.post("/client-push/manual", {
          credentialId, transport: credential.kind, target: manualTarget.trim(),
        })) { setManualTarget(""); await reload(); }
      }}>{t("discovery.install")}</Button>
    </div>}
    <div className="overflow-x-auto rounded border"><table className="w-full text-sm">
      <thead><tr className="border-b bg-muted/40 text-left"><th className="p-2">{t("discovery.host")}</th><th className="p-2">{t("discovery.source")}</th><th className="p-2">{t("discovery.os")}</th><th className="p-2">IP / MAC</th><th className="p-2">OU</th><th className="p-2">{t("discovery.lastLogon")}</th><th className="p-2">{t("discovery.pwdLastSet")}</th><th className="p-2">{t("discovery.actions")}</th></tr>{/* i18n-ignore: IP / MAC and OU are technical terms */}</thead>
      <tbody>{hosts.map(host => <tr key={host.id} className="border-b"><td className="p-2 font-medium">{host.fqdn || host.hostname || host.ip}{host.stale && <span className="ml-2 text-amber-500">{t("discovery.stale")}</span>}</td>
        <td className="p-2">{host.sources?.join(", ") || host.source}</td><td className="p-2">{host.os_name || "-"}</td>
        <td className="p-2 font-mono text-xs">{host.ip || "-"}<br />{host.mac || ""}</td><td className="p-2 max-w-48 truncate" title={host.ou || ""}>{host.ou || "-"}</td>
        <td className="p-2 text-xs">{formatDate(host.last_logon)}</td>
        <td className="p-2 text-xs">{formatDate(host.pwd_last_set)}</td>
        <td className="p-2 space-x-2"><Button size="sm" variant="outline" onClick={() => void ignore(host.id, !host.ignored)}>{host.ignored ? t("discovery.restore") : t("discovery.ignore")}</Button>
          {hasPermission("nodes:push") && credentialId && credentials.find(c => c.id === credentialId)?.kind === (host.os_name?.toLowerCase().includes("windows") || host.details?.service === "winrm" ? "winrm" : "ssh") &&
            <Button size="sm" onClick={() => void push(host)}>{t("discovery.install")}</Button>}
        </td></tr>)}</tbody>
    </table></div>
    <div className="flex items-center gap-2 text-sm"><span>{total} {t("discovery.hosts")}</span>
      <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>{t("discovery.previous")}</Button>
      <Button size="sm" variant="outline" disabled={offset + 50 >= total} onClick={() => setOffset(offset + 50)}>{t("discovery.next")}</Button>
    </div>
    <section className="space-y-2"><h2 className="text-lg font-semibold">{t("discovery.pushJobs")}</h2>
      {jobs.map(job => <div key={job.id} className="flex flex-wrap items-center justify-between gap-2 rounded border p-3 text-sm">
        <div><strong>{job.hostname || job.ip}</strong> · {job.transport} · {job.status} / {job.step} · {job.attempt}
          {job.error && <p className="text-amber-500">{job.error}</p>}
          {job.host_fingerprint && <p className="font-mono break-all">{job.host_fingerprint}</p>}</div>
        {job.status === "awaiting_host_key" && hasPermission("nodes:push") && <Button onClick={() => void trust(job)}>{t("discovery.trustHostKey")}</Button>}
        {(job.status === "failed" || job.status === "retry") && hasPermission("nodes:push") &&
          <Button variant="outline" onClick={async () => { if (await apiClient.post(`/client-push/jobs/${job.id}/retry`, {})) await reload(); }}>{t("discovery.retryNow")}</Button>}
      </div>)}
    </section>
  </div>;
}
