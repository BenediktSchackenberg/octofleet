"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { BusyButton, RunningSince } from "@/components/ui/busy-button";
import { FormField, SELECT_FIELD } from "@/components/ui/form-field";
import { SearchInput } from "@/components/ui/search-input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { AddButton } from "./add-button";
import { AgentPreview } from "@/components/discovery/agent-preview";
import { DeleteSourceDialog } from "@/components/discovery/delete-source-dialog";

/** An AD source as /discovery/sources lists it (the fields this block shows or edits; optional as in sources-block's Source) */
export type DiscoverySource = {
  id: string; name: string; mode?: string; base_dns: string[]; enabled: boolean; search_scope?: string;
  ldap_filter?: string | null; schedule_minutes?: number; stale_days?: number;
  last_run_at: string | null; last_error: string | null; running: boolean;
  running_started_at?: string | null; scan_requested?: boolean;
};
type AgentNode = { id: string; hostname: string; position: number; online: boolean };
type AgentStatus = {
  id: string; nodes: AgentNode[]; scanningNode: string | null; cursorDc: string | null;
  lastNode: string | null; lastDc: string | null; lastFull: boolean | null; lastObjects: number | null;
  lastBatches: number | null; lastDurationMs: number | null; errorKind: string | null; errorCode: string | null;
  failover: { node: string | null; from: string | null; reason: string | null; since: string | null; retryAt: string | null } | null;
};
type Candidate = { id: string; nodeId: string; hostname: string; domain: string | null; online: boolean };
type Picked = { id: string; hostname: string };

const ERROR_KINDS = ["no_domain", "dc_unreachable", "kerberos_failed", "ldap_error", "size_limit", "time_limit",
  "upload_failed", "agent_error"] as const;

/**
 * AD discovery through a domain-joined agent (#610): the recommended mode. One or two discovery nodes read AD with
 * their computer account (Kerberos, signed and sealed); no account, password or certificate. The node picker searches
 * on the server (at most 50 per answer). Changes need discovery:manage (canEdit); the server audits them. The form stays
 * closed until "New source" or Edit (as every "Add ..." form of Settings -> Discovery). bare: inside a SettingsCard,
 * which shows the title and the note.
 */
export function AgentSourcesBlock({ sources, onChange, canEdit = true, bare = false }: {
  sources: DiscoverySource[]; onChange: () => Promise<void>; canEdit?: boolean; bare?: boolean;
}) {
  const { t } = useI18n();
  const agentSources = sources.filter(s => s.mode === "agent");
  const [formOpen, setFormOpen] = useState(false);
  const [status, setStatus] = useState<Record<string, AgentStatus>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [nodes, setNodes] = useState<Picked[]>([]);
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [matched, setMatched] = useState(0);
  const [baseDns, setBaseDns] = useState("");
  const [ldapFilter, setLdapFilter] = useState("");
  const [searchScope, setSearchScope] = useState("subtree");
  const [scheduleMinutes, setScheduleMinutes] = useState("60");
  const [staleDays, setStaleDays] = useState("90");
  const [enabled, setEnabled] = useState(false);
  const [deleting, setDeleting] = useState<DiscoverySource | null>(null);

  // the agent mode's state per source (nodes, cursor, last scan), again whenever the page reloads the sources
  useEffect(() => {
    let live = true;
    void apiClient.get<{ sources?: AgentStatus[] }>("/discovery/agent-sources", { showErrorToast: false }).then(result => {
      if (live && result) setStatus(Object.fromEntries((result.sources ?? []).map(s => [s.id, s])));
    });
    return () => { live = false; };
  }, [sources]);

  // the node search runs on the server, a moment after typing stops (only while the form is open)
  useEffect(() => {
    if (!formOpen) return;
    const timer = setTimeout(async () => {
      const result = await apiClient.get<{ nodes: Candidate[]; matched: number }>(
        `/discovery/agent-nodes?limit=20&q=${encodeURIComponent(query)}`, { showErrorToast: false });
      setCandidates(result?.nodes ?? []);
      setMatched(result?.matched ?? 0);
    }, 250);
    return () => clearTimeout(timer);
  }, [query, formOpen]);

  const reset = () => {
    setFormOpen(false); setEditing(null); setName(""); setNodes([]); setQuery(""); setBaseDns(""); setLdapFilter("");
    setSearchScope("subtree"); setScheduleMinutes("60"); setStaleDays("90"); setEnabled(false);
  };
  const edit = (source: DiscoverySource) => {
    setFormOpen(true); setEditing(source.id); setName(source.name); setBaseDns(source.base_dns.join("\n"));
    setLdapFilter(source.ldap_filter ?? ""); setSearchScope(source.search_scope ?? "subtree");
    setScheduleMinutes(String(source.schedule_minutes ?? 60)); setStaleDays(String(source.stale_days ?? 90));
    setEnabled(source.enabled);
    setNodes((status[source.id]?.nodes ?? []).map(n => ({ id: n.id, hostname: n.hostname })));
  };
  const save = async () => {
    const body = {
      name, nodeIds: nodes.map(n => n.id), baseDns: splitDns(baseDns),
      ldapFilter: ldapFilter || null, searchScope, scheduleMinutes: Number(scheduleMinutes),
      staleDays: Number(staleDays), enabled,
    };
    const result = editing
      ? await apiClient.patch(`/discovery/agent-sources/${editing}`, body)
      : await apiClient.post("/discovery/agent-sources", body);
    if (result) { reset(); await onChange(); }
  };
  const act = async (call: Promise<unknown>) => { if (await call) await onChange(); };

  const pick = (candidate: Candidate) => {
    if (nodes.length < 2 && !nodes.some(n => n.id === candidate.id))
      setNodes([...nodes, { id: candidate.id, hostname: candidate.hostname }]);
  };
  const splitDns = (text: string) => text.split(/\n+/).map(x => x.trim()).filter(Boolean);
  const previewQuery = {
    sourceId: editing, nodeIds: nodes.map(n => n.id), baseDns: splitDns(baseDns), searchScope, ldapFilter: ldapFilter || null,
  };
  const kindText = (kind: string | null) =>
    kind && (ERROR_KINDS as readonly string[]).includes(kind) ? t(`discoveryAgent.error.${kind}`) : null;
  const pickedIds = new Set(nodes.map(n => n.id));

  return <div className="space-y-4" data-testid="agent-sources">
    {!bare && <div>
      <h3 className="text-sm font-semibold">{t("discoveryAgent.title")} <span className="font-normal text-muted-foreground">· {t("discoveryAgent.recommended")}</span></h3>
      <p className="text-sm text-muted-foreground">{t("discoveryAgent.note")}</p>
    </div>}

    {agentSources.length > 0 && <Table>
      <TableHeader><TableRow>
        <TableHead>{t("discovery.name")}</TableHead>
        <TableHead>{t("discoveryAgent.nodes")}</TableHead>
        <TableHead>{t("discoveryAgent.lastScan")}</TableHead>
        {canEdit && <TableHead className="text-right"><span className="sr-only">{t("discoveryAgent.actions")}</span></TableHead>}
      </TableRow></TableHeader>
      <TableBody>
        {agentSources.map(s => {
          const info = status[s.id];
          const error = s.last_error;
          return <TableRow key={s.id} data-testid={`agent-source-${s.id}`}>
            <TableCell className="align-top">
              <div className="font-medium">{s.name}</div>
              <div className="text-xs text-muted-foreground">{s.base_dns.join(", ")} · {s.enabled ? t("discovery.enabled") : t("discovery.disabled")}</div>
              {error && <div className="text-xs text-red-600 dark:text-red-400" role="status">
                {kindText(info?.errorKind ?? null) && <span className="font-medium">{kindText(info?.errorKind ?? null)}: </span>}{error}
              </div>}
            </TableCell>
            <TableCell className="align-top text-sm">
              {(info?.nodes ?? []).map(n => <div key={n.id}>
                {n.hostname} <span className="text-xs text-muted-foreground">· {n.position === 1 ? t("discoveryAgent.primary") : t("discoveryAgent.fallback")} · </span>
                <span className={n.online ? "text-xs text-green-600 dark:text-green-400" : "text-xs text-muted-foreground"}>{n.online ? t("discoveryAgent.online") : t("discoveryAgent.offline")}</span>
              </div>)}
            </TableCell>
            <TableCell className="align-top text-sm">
              {info?.failover && <div className="text-xs text-amber-600 dark:text-amber-400" data-testid="agent-failover">
                {t(info.scanningNode === info.failover.node ? "discoveryAgent.runningFailover" : "discoveryAgent.failoverActive",
                  { node: info.failover.node ?? "-", from: info.failover.from ?? "-", reason: info.failover.reason ?? "-" })}
                {info.failover.retryAt && !info.scanningNode && ` · ${t("discoveryAgent.retryAt", { time: formatDateTime(info.failover.retryAt) })}`}
              </div>}
              {/* a running scan with its time from the server's start; Scan now before a node took it: waiting */}
              {info?.scanningNode || s.running ? info?.failover?.node && info.failover.node === info.scanningNode ? null
                : <RunningSince since={s.running_started_at} testId={`agent-source-running-${s.id}`}
                  text={info?.scanningNode ? t("discoveryAgent.scanningOn", { node: info.scanningNode }) : t("discovery.scanning")} />
                : s.scan_requested && s.enabled ? <RunningSince text={t("discoveryAgent.scanWaiting")} testId={`agent-source-running-${s.id}`} />
                : s.last_run_at ? <>
                  <div>{formatDateTime(s.last_run_at)}</div>
                  {info?.lastObjects != null && <div className="text-xs text-muted-foreground">
                    {t(info.lastFull ? "discoveryAgent.lastFull" : "discoveryAgent.lastDelta", { count: info.lastObjects })}
                    {info.lastDc && ` · ${info.lastDc}`}{info.lastNode && ` · ${info.lastNode}`}
                  </div>}
                </> : <span className="text-muted-foreground">{t("discovery.never")}</span>}
            </TableCell>
            {canEdit && <TableCell className="align-top">
              <div className="flex flex-wrap justify-end gap-2">
                <Button size="sm" variant="outline" onClick={() => edit(s)}>{t("discoveryAgent.edit")}</Button>
                <BusyButton size="sm" variant="outline" onAction={() => act(apiClient.patch(`/discovery/sources/${s.id}`, { enabled: !s.enabled }))}>{s.enabled ? t("discovery.disable") : t("discovery.enable")}</BusyButton>
                <BusyButton size="sm" variant="outline" busy={s.running || Boolean(s.scan_requested && s.enabled)}
                  onAction={() => act(apiClient.post(`/discovery/sources/${s.id}/scan`, {}))} data-testid={`agent-source-scan-${s.id}`}>{t("discovery.scan")}</BusyButton>
                <Button size="sm" variant="outline" className="text-red-600 dark:text-red-400" onClick={() => setDeleting(s)} data-testid="agent-source-delete">{t("common.delete")}</Button>
              </div>
            </TableCell>}
          </TableRow>;
        })}
      </TableBody>
    </Table>}

    {canEdit && !formOpen && <AddButton label={t("discoveryAgent.addSource")} onClick={() => setFormOpen(true)} testId="agent-source-add" />}
    {canEdit && formOpen && <div className="space-y-3" data-testid="agent-source-form">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{editing ? t("discoveryAgent.editSource") : t("discoveryAgent.addSource")}</h4>
      <div className="grid gap-3 md:grid-cols-2">
        <FormField label={t("discovery.name")} htmlFor="agent-source-name" required>
          <input id="agent-source-name" className="h-9 w-full rounded-md border bg-background px-2 text-sm" value={name} onChange={e => setName(e.target.value)} />
        </FormField>
        <FormField label={t("discoveryAgent.nodes")} help={t("discoveryAgent.nodesHelp")} required>
          <div className="space-y-2">
            {nodes.map((n, i) => <div key={n.id} className="flex items-center gap-2 text-sm" data-testid="agent-node-picked">
              <span>{n.hostname}</span><span className="text-xs text-muted-foreground">· {i === 0 ? t("discoveryAgent.primary") : t("discoveryAgent.fallback")}</span>
              <Button size="sm" variant="outline" onClick={() => setNodes(nodes.filter(x => x.id !== n.id))}>{t("discoveryAgent.remove")}</Button>
            </div>)}
            {nodes.length < 2 && <>
              <SearchInput value={query} onChange={setQuery} label={t("discoveryAgent.searchNodes")} testId="agent-node-search" />
              <div className="max-h-48 overflow-y-auto rounded-md border" role="listbox" aria-label={t("discoveryAgent.nodes")}>
                {candidates.filter(c => !pickedIds.has(c.id)).map(c =>
                  <button key={c.id} type="button" role="option" aria-selected={false} onClick={() => pick(c)} data-testid="agent-node-option"
                    className="flex w-full justify-between gap-2 px-2 py-1.5 text-left text-sm hover:bg-muted">
                    <span>{c.hostname}</span><span className="text-xs text-muted-foreground">{c.domain ?? ""} · {c.online ? t("discoveryAgent.online") : t("discoveryAgent.offline")}</span>
                  </button>)}
                {candidates.length === 0 && <p className="px-2 py-1.5 text-sm text-muted-foreground">{t("discoveryAgent.noNodes")}</p>}
              </div>
              {matched > candidates.length && <p className="text-xs text-muted-foreground">{t("discoveryAgent.moreNodes", { shown: candidates.length, count: matched })}</p>}
            </>}
          </div>
        </FormField>
        <FormField label={t("discovery.baseDns")} htmlFor="agent-source-basedns" required>
          <textarea id="agent-source-basedns" rows={2} className="w-full rounded-md border bg-background p-2 text-sm" value={baseDns}
            placeholder="OU=Workstations,DC=contoso,DC=com" onChange={e => setBaseDns(e.target.value)} />{/* i18n-ignore: an example DN */}
        </FormField>
        <FormField label={t("discovery.ldapFilter")} htmlFor="agent-source-filter">
          <input id="agent-source-filter" className="h-9 w-full rounded-md border bg-background px-2 text-sm" value={ldapFilter} onChange={e => setLdapFilter(e.target.value)} />
        </FormField>
        <FormField label={t("discovery.searchScope")} htmlFor="agent-source-scope">
          <select id="agent-source-scope" className={SELECT_FIELD} value={searchScope} onChange={e => setSearchScope(e.target.value)}>
            <option value="subtree">{t("discovery.subtree")}</option><option value="onelevel">{t("discovery.onelevel")}</option>
          </select>
        </FormField>
        <div className="flex gap-3">
          <FormField label={t("discovery.scheduleMinutes")} htmlFor="agent-source-schedule" className="w-40">
            <input id="agent-source-schedule" type="number" min={15} className="h-9 w-full rounded-md border bg-background px-2 text-sm" value={scheduleMinutes} onChange={e => setScheduleMinutes(e.target.value)} />
          </FormField>
          <FormField label={t("discovery.staleDays")} htmlFor="agent-source-stale" className="w-40">
            <input id="agent-source-stale" type="number" min={1} className="h-9 w-full rounded-md border bg-background px-2 text-sm" value={staleDays} onChange={e => setStaleDays(e.target.value)} />
          </FormField>
        </div>
      </div>
      <AgentPreview query={previewQuery} disabled={nodes.length === 0 || !baseDns.trim()} />
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />{t("discovery.enabled")}</label>
      <div className="flex gap-2">
        <BusyButton disabled={!name || nodes.length === 0 || !baseDns.trim()} onAction={save} data-testid="agent-source-save">{editing ? t("discoveryAgent.save") : t("discovery.addSource")}</BusyButton>
        <Button variant="outline" onClick={reset}>{t("discoveryAgent.cancel")}</Button>
      </div>
    </div>}
    {deleting && <DeleteSourceDialog key={deleting.id} source={deleting} onClose={() => setDeleting(null)} onDeleted={onChange} />}
  </div>;
}
