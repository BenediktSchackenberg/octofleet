"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { MonitorX, Send } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatNumber } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section, StateText } from "@/components/ui/facts";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { SearchInput } from "@/components/ui/search-input";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EXAMPLES } from "@/components/discovery/examples";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";

type Host = { id: string; source: string; sources: string[]; hostname: string | null; fqdn: string | null;
  ip: string | null; mac: string | null; os_name: string | null; ou: string | null;
  last_seen: string; last_logon: string | null; pwd_last_set: string | null;
  stale: boolean; ignored: boolean; details: { service?: string } };
type Credential = { id: string; name: string; kind: string };
type Job = { id: string; hostname: string | null; ip: string | null; transport: string;
  status: string; step: string; attempt: number; error: string | null; host_fingerprint: string | null };

const PAGE = 50;

export default function WithoutAgentPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const canPush = hasPermission("nodes:push");
  const [hosts, setHosts] = useState<Loaded<Host[]>>(LOADING);
  const [total, setTotal] = useState(0);
  const [jobs, setJobs] = useState<Loaded<Job[]>>(LOADING);
  const [credentials, setCredentials] = useState<Loaded<Credential[]>>(LOADING);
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
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (source) params.set("source", source);
    if (os) params.set("os_name", os);
    if (ou) params.set("ou", ou);
    if (search) params.set("search", search);
    if (showIgnored) params.set("include_ignored", "true");
    if (showStale) params.set("include_stale", "true");
    const [found, queued] = await Promise.all([
      load(`/without-agent?${params}`, (r: { hosts: Host[]; total: number }) => r),
      load("/client-push/jobs", (r: { jobs: Job[] }) => r.jobs),
    ]);
    setHosts({ data: found.data?.hosts ?? null, error: found.error });
    setTotal(found.data?.total ?? 0);
    setJobs(queued);
  }, [source, os, ou, search, showIgnored, showStale, offset]);

  useEffect(() => { void reload(); }, [reload]);
  useEffect(() => {
    if (canPush) {
      void load("/discovery/credentials", (r: { credentials: Credential[] }) => r.credentials.filter(c => c.kind === "ssh"))
        .then(setCredentials);
    }
  }, [canPush]);

  const filter = (set: (value: string) => void) => (value: string) => { set(value); setOffset(0); };
  const ignore = async (id: string, value: boolean) => {
    if (await apiClient.patch(`/without-agent/${id}/ignore?ignored=${value}`, {})) await reload();
  };
  const push = async (host: Host) => {
    const credential = credentials.data?.find(c => c.id === credentialId);
    if (!credential) return;
    if (await apiClient.post(`/without-agent/${host.id}/push`, {
      credentialId: credential.id, transport: credential.kind,
    })) await reload();
  };
  const pushManual = async () => {
    const credential = credentials.data?.find(item => item.id === credentialId);
    if (credential && await apiClient.post("/client-push/manual", {
      credentialId, transport: credential.kind, target: manualTarget.trim(),
    })) { setManualTarget(""); await reload(); }
  };
  const trust = async (job: Job) => {
    if (!job.host_fingerprint) return;
    const entered = window.prompt(d("confirmFingerprint"));
    if (entered !== job.host_fingerprint) return;
    if (await apiClient.post(`/client-push/jobs/${job.id}/approve-host-key`, { fingerprint: entered })) await reload();
  };
  const retry = async (job: Job) => {
    if (await apiClient.post(`/client-push/jobs/${job.id}/retry`, {})) await reload();
  };
  const isWindows = (host: Host) => !!host.os_name?.toLowerCase().includes("windows") || host.details?.service === "winrm";

  return (
    <div className="p-6 space-y-6">
      <PageHeader title={d("title")} description={d("description")}
        actions={hasPermission("settings:write")
          ? <Button size="sm" variant="outline" asChild><Link href="/settings/discovery">{d("configure")}</Link></Button>
          : undefined} />
      <div className="space-y-8">
        <Section title={d("hostsTitle")} icon={MonitorX} testId="without-agent-hosts">
          <p className="mb-4 text-sm text-muted-foreground">{d("hostsNote")}</p>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <SearchInput value={search} onChange={filter(setSearch)} label={d("search")} className="w-72" testId="without-agent-search" />
            <select aria-label={d("source")} className={SELECT_FIELD} value={source} onChange={ev => filter(setSource)(ev.target.value)}>
              <option value="">{d("allSources")}</option>
              <option value="neighbor">{d("neighbor")}</option><option value="probe">{d("probe")}</option>
              <option value="ad">{d("sourceAd")}</option><option value="manual">{d("manual")}</option>
            </select>
            <Input aria-label={d("os")} className="h-9 w-48" placeholder={d("ex.os")} value={os}
              onChange={ev => filter(setOs)(ev.target.value)} />
            <Input aria-label={d("ou")} className="h-9 w-56" placeholder={EXAMPLES.ou} value={ou}
              onChange={ev => filter(setOu)(ev.target.value)} />
            <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={showIgnored}
              onChange={ev => { setShowIgnored(ev.target.checked); setOffset(0); }} />{d("showIgnored")}</label>
            <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={showStale}
              onChange={ev => { setShowStale(ev.target.checked); setOffset(0); }} />{d("showStale")}</label>
            <Button size="sm" variant="outline" onClick={() => void reload()}>{d("refresh")}</Button>
          </div>
          <LoadedList list={hosts} empty={d("noHosts")} testId="without-agent">{(items) => (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{d("host")}</TableHead><TableHead>{d("source")}</TableHead><TableHead>{d("os")}</TableHead>
                <TableHead>{d("ipMac")}</TableHead><TableHead>{d("ou")}</TableHead>
                <TableHead>{d("lastLogon")}</TableHead><TableHead>{d("pwdLastSet")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {items.map(host => (
                  <TableRow key={host.id} data-testid={`without-agent-host-${host.id}`}>
                    <TableCell className="font-medium">{host.fqdn || host.hostname || host.ip}
                      {host.stale && <span className="ml-2 text-xs"><StateText tone="warn">{d("stale")}</StateText></span>}
                      {host.ignored && <span className="ml-2 text-xs text-muted-foreground">{d("ignored")}</span>}</TableCell>
                    <TableCell>{(host.sources?.length ? host.sources : [host.source]).join(", ")}</TableCell>
                    <TableCell>{host.os_name || <span className="text-muted-foreground">-</span>}</TableCell>
                    <TableCell className="font-mono text-xs">{host.ip || "-"}{host.mac && <div>{host.mac}</div>}</TableCell>
                    <TableCell className="max-w-48 truncate" title={host.ou || ""}>{host.ou || <span className="text-muted-foreground">-</span>}</TableCell>
                    <TableCell>{formatDate(host.last_logon)}</TableCell>
                    <TableCell>{formatDate(host.pwd_last_set)}</TableCell>
                    <TableCell className="text-right">
                      <div className="flex justify-end gap-2">
                        {canPush && credentialId && !isWindows(host) &&
                          <Button size="sm" onClick={() => void push(host)}>{d("install")}</Button>}
                        <Button size="sm" variant="outline" onClick={() => void ignore(host.id, !host.ignored)}>
                          {host.ignored ? d("restore") : d("ignore")}</Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}</LoadedList>
          <div className="mt-3 flex items-center gap-2 text-sm">
            <span className="text-muted-foreground">{d("hostsCount", { count: formatNumber(total) })}</span>
            <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{d("previous")}</Button>
            <Button size="sm" variant="outline" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>{d("next")}</Button>
          </div>
        </Section>

        <Section title={d("pushJobs")} icon={Send} testId="without-agent-push">
            <p className="mb-2 text-sm text-muted-foreground">{d("pushJobsNote")}</p>
            <p className="mb-4 text-sm text-muted-foreground" data-testid="windows-push-off">{d("windowsPushOff")}</p>
            {canPush && <div className="mb-4 flex flex-wrap items-start gap-4">
              <FormField label={d("installAccount")} htmlFor="push-credential" className="w-64"
                help={credentials.error !== null ? d("loadFailed", { error: credentials.error })
                  : credentials.data?.length === 0 ? d("noSshAccount") : d("installAccountHelp")}>
                <select id="push-credential" className={`${SELECT_FIELD} w-full`} value={credentialId}
                  onChange={ev => setCredentialId(ev.target.value)}>
                  <option value="">{d("selectAccount")}</option>
                  {(credentials.data ?? []).map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </FormField>
              <FormField label={d("manualTarget")} htmlFor="push-target" help={d("manualTargetHelp")} className="w-80">
                <Input id="push-target" value={manualTarget} placeholder={EXAMPLES.manualTarget}
                  onChange={ev => setManualTarget(ev.target.value)} />
              </FormField>
              <Button className="mt-6" variant="outline" disabled={!credentialId || !manualTarget.trim()}
                onClick={() => void pushManual()}>{d("install")}</Button>
            </div>}
            <LoadedList list={jobs} empty={d("noJobs")} testId="push-jobs">{(items) => (
              <Table>
                <TableHeader><TableRow>
                  <TableHead>{d("host")}</TableHead><TableHead>{d("transport")}</TableHead>
                  <TableHead>{d("state")}</TableHead><TableHead>{d("attempt")}</TableHead>
                  <TableHead>{d("details")}</TableHead>
                  <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {items.map(job => (
                    <TableRow key={job.id} data-testid={`push-job-${job.id}`}>
                      <TableCell className="font-medium">{job.hostname || job.ip}</TableCell>
                      <TableCell>{job.transport.toUpperCase()}</TableCell>
                      <TableCell>{job.status}<div className="text-xs text-muted-foreground">{job.step}</div></TableCell>
                      <TableCell>{job.attempt}</TableCell>
                      <TableCell className="max-w-96 whitespace-normal text-xs">
                        {job.error && <StateText tone="bad">{job.error}</StateText>}
                        {job.host_fingerprint && <div className="break-all font-mono">{job.host_fingerprint}</div>}
                      </TableCell>
                      <TableCell className="text-right">
                        {canPush && job.status === "awaiting_host_key" && <Button size="sm" onClick={() => void trust(job)}>{d("trustHostKey")}</Button>}
                        {canPush && (job.status === "failed" || job.status === "retry") && job.transport !== "winrm" &&
                          <Button size="sm" variant="outline" onClick={() => void retry(job)}>{d("retryNow")}</Button>}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}</LoadedList>
          </Section>
      </div>
    </div>
  );
}
