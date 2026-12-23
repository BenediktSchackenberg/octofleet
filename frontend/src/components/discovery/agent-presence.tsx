"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { formatDateTime } from "@/lib/format";
import { Input } from "@/components/ui/input";
import { StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadedList, LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { SearchSelect, groupOptions } from "@/components/search-select";
import { plural } from "@/components/discovery/host-keys-block";
import { BusyButton } from "@/components/ui/busy-button";

/** Where the device was last seen alive (backend agent_presence.EVIDENCE) */
export type Evidence = { at: string; source: "ad" | "neighbor" | "probe"; host: string };
export type LostAgent = { node: string; nodeId: string; hostname: string; lastContact: string; lostSince: string | null;
  evidence: Evidence };
type GroupRule = { group: string; name: string; lostDays: number | null; nodes: number };
type Settings = { lostDays: number | null; lostDaysWorkstation: number | null; notifyBell: boolean; defaultLostDays: number;
  defaultLostDaysWorkstation: number; nodes: { server: number; workstation: number }; groupRules: GroupRule[]; lost: number };
type Limit = { days: string; off: boolean };

const limitOf = (days: number | null, fallback: number): Limit => ({ days: String(days ?? fallback), off: days === null });
const validLimit = (limit: Limit) => limit.off || (Number.isInteger(Number(limit.days)) && Number(limit.days) >= 1 && Number(limit.days) <= 365);
const limitValue = (limit: Limit) => (limit.off ? null : Number(limit.days));

/** "after [30] days [ ] Off": one limit, Off possible */
function LimitInput({ label, limit, onChange, disabled, testId }: { label: string; limit: Limit; onChange: (limit: Limit) => void;
  disabled: boolean; testId: string }) {
  const { t } = useI18n();
  const d = (key: string) => t(`discovery.presence.${key}`);
  return (
    <span className="inline-flex flex-wrap items-center gap-2" data-testid={testId}>
      <Input className="h-9 w-20" type="number" min={1} max={365} value={limit.days} disabled={disabled || limit.off}
        aria-label={label} onChange={(e) => onChange({ ...limit, days: e.target.value })} />{d("daysUnit")}
      <label className="flex items-center gap-1"><input type="checkbox" checked={limit.off} disabled={disabled}
        onChange={(e) => onChange({ ...limit, off: e.target.checked })} />{d("off")}</label>
    </span>
  );
}

/** Settings -> Discovery -> Push: after how many days without contact a node whose device is still seen counts as lost -
 * per kind (servers, workstations) and per group (an exception for the group and its subgroups) */
export function AgentPresenceSetting({ canEdit }: { canEdit: boolean }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.presence.${key}`, vars);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [servers, setServers] = useState<Limit>({ days: "", off: false });
  const [workstations, setWorkstations] = useState<Limit>({ days: "", off: false });
  const [bell, setBell] = useState(true);
  const [saved, setSaved] = useState(false);
  const [groups, setGroups] = useState<{ id: string; name: string; parent_id: string | null; color?: string | null }[] | null>(null);
  const [newGroup, setNewGroup] = useState("");
  const [newLimit, setNewLimit] = useState<Limit>({ days: "45", off: false });
  const take = useCallback((next: Settings) => {
    setSettings(next);
    setServers(limitOf(next.lostDays, next.defaultLostDays));
    setWorkstations(limitOf(next.lostDaysWorkstation, next.defaultLostDaysWorkstation));
    setBell(next.notifyBell);
  }, []);
  useEffect(() => {
    void apiClient.richGet<Settings>("/discovery/agent-presence", { showErrorToast: false }).then((result) => {
      if (result.ok && result.data) take(result.data);
    });
    void apiClient.richGet<{ groups: { id: string; name: string; parent_id: string | null; color?: string | null }[] }>("/groups", { showErrorToast: false })
      .then((result) => setGroups(result.ok && result.data ? result.data.groups : []));
  }, [take]);
  const changed = <T,>(set: (value: T) => void) => (value: T) => { set(value); setSaved(false); };
  const save = async () => {
    const answer = await apiClient.put<Settings>("/discovery/agent-presence",
      { lostDays: limitValue(servers), lostDaysWorkstation: limitValue(workstations), notifyBell: bell });
    if (answer) { take(answer); setSaved(true); }
  };
  const putRule = async (group: string, limit: Limit) => {
    const answer = await apiClient.put<Settings>(`/discovery/agent-presence/groups/${group}`, { lostDays: limitValue(limit) });
    if (answer) { take(answer); setNewGroup(""); }
  };
  const removeRule = async (group: string) => {
    const answer = await apiClient.delete<Settings>(`/discovery/agent-presence/groups/${group}`);
    if (answer) take(answer);
  };
  if (!settings) return null;
  // groups by their path ("Office › Field staff"), searched by typing: hundreds of groups fit
  const options = groupOptions(groups ?? []);
  const pathOf = new Map(options.map((option) => [option.id, option.label]));
  const ruled = new Set(settings.groupRules.map((rule) => rule.group));
  const free = options.filter((option) => !ruled.has(option.id));
  const nodes = (n: number) => plural(t, "discovery.presence.nodes", n);
  return (
    <div className="space-y-4 text-sm" data-testid="discovery-agent-presence">
      <p className="max-w-4xl text-muted-foreground">{d("note")}</p>
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="w-44 font-medium">{d("servers")}</span>{d("after")}
          <LimitInput label={d("servers")} limit={servers} onChange={changed(setServers)} disabled={!canEdit}
            testId="discovery-agent-presence-servers" />
          <span className="text-muted-foreground">{nodes(settings.nodes.server)}</span>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="w-44 font-medium">{d("workstations")}</span>{d("after")}
          <LimitInput label={d("workstations")} limit={workstations} onChange={changed(setWorkstations)} disabled={!canEdit}
            testId="discovery-agent-presence-workstations" />
          <span className="text-muted-foreground">{nodes(settings.nodes.workstation)}</span>
        </div>
        <p className="max-w-4xl text-xs text-muted-foreground">{d("kindNote")}</p>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-1"><input type="checkbox" checked={bell} disabled={!canEdit}
            data-testid="discovery-agent-presence-bell" onChange={(e) => changed(setBell)(e.target.checked)} />{d("bell")}</label>
          <BusyButton size="sm" disabled={!canEdit || !validLimit(servers) || !validLimit(workstations)} onAction={() => save()}
            data-testid="discovery-agent-presence-save">{t("common.save")}</BusyButton>
          {saved && <StateText tone="good">{d("saved")}</StateText>}
        </div>
      </div>
      <div className="space-y-2" data-testid="discovery-agent-presence-groups">
        <h4 className="font-medium">{d("groupRules")}</h4>
        <p className="max-w-4xl text-xs text-muted-foreground">{d("groupRulesNote")}</p>
        {settings.groupRules.length > 0 && <Table>
          <TableHeader><TableRow>
            <TableHead>{d("group")}</TableHead><TableHead>{d("after")}</TableHead><TableHead>{d("appliesTo")}</TableHead>
            <TableHead className="text-right">{t("common.actions")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{settings.groupRules.map((rule) => (
            <TableRow key={rule.group} data-testid={`discovery-agent-presence-rule-${rule.group}`}>
              <TableCell className="font-medium"><Link className="underline" href={`/groups/${rule.group}`}>{pathOf.get(rule.group) ?? rule.name}</Link></TableCell>
              <TableCell>{rule.lostDays === null ? d("off") : d("daysValue", { days: rule.lostDays })}</TableCell>
              <TableCell className="text-muted-foreground">{nodes(rule.nodes)}</TableCell>
              <TableCell className="text-right">{canEdit && <BusyButton size="sm" variant="outline"
                onAction={() => removeRule(rule.group)}>{d("removeRule")}</BusyButton>}</TableCell>
            </TableRow>))}
          </TableBody>
        </Table>}
        {canEdit && <div className="flex flex-wrap items-center gap-3" data-testid="discovery-agent-presence-add">
          <div className="w-80"><SearchSelect options={free} value={newGroup || null} onChange={(id) => setNewGroup(id ?? "")}
            label={d("chooseGroup")} placeholder={d("searchGroup")} emptyText={groups ? undefined : t("common.loading")} /></div>{d("after")}
          <LimitInput label={d("group")} limit={newLimit} onChange={setNewLimit} disabled={false} testId="discovery-agent-presence-new" />
          <BusyButton size="sm" disabled={!newGroup || !validLimit(newLimit)} onAction={() => putRule(newGroup, newLimit)}>{d("addRule")}</BusyButton>
        </div>}
      </div>
      <p className="text-muted-foreground" data-testid="discovery-agent-presence-count">{d("count", { count: settings.lost })}</p>
    </div>
  );
}

/** The node page's line: the agent was removed on the device, or it is lost (with where the device was seen) */
export function NodePresenceLine({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.presence.${key}`, vars);
  const [state, setState] = useState<{ agentRemovedAt: string | null; lost: boolean; evidence: Evidence | null;
    lostAfter?: { days: number | null; rule: "server" | "workstation" | "group"; groupName: string | null } } | null>(null);
  useEffect(() => {
    void apiClient.richGet<typeof state>(`/nodes/${encodeURIComponent(nodeId)}/presence`, { showErrorToast: false })
      .then((result) => setState(result.ok ? result.data : null));
  }, [nodeId]);
  if (!state || (!state.agentRemovedAt && !state.lost)) return null;
  return (
    <p className="mt-1 text-sm" data-testid="node-presence">
      {state.agentRemovedAt
        ? <StateText tone="warn">{d("removed", { time: formatDateTime(state.agentRemovedAt) })}</StateText>
        : <><StateText tone="warn">{d("lost")}</StateText>{state.evidence && <>{" "}<span className="text-muted-foreground whitespace-nowrap" data-testid="node-presence-seen-by">
          {d("seenBy", { source: t(`discovered.sources.${state.evidence.source}`), time: formatDateTime(state.evidence.at) })}</span></>}
          {state.lostAfter?.days != null && <>{" "}<span className="text-muted-foreground" data-testid="node-presence-limit">
            {d(`limit.${state.lostAfter.rule}`, { days: state.lostAfter.days, group: state.lostAfter.groupName ?? "" })}</span></>}</>}
    </p>
  );
}

/** Discovered's "Agent lost" view: the lost nodes, each with Reinstall (with the account named and confirmed) */
export function LostAgents({ accounts, canPush }: { accounts: { id: string; name: string; username?: string }[]; canPush: boolean }) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.presence.${key}`, vars);
  const [list, setList] = useState<Loaded<LostAgent[]>>(LOADING);
  const [version, setVersion] = useState(0);
  const reload = useCallback(async () => setVersion((v) => v + 1), []);
  useEffect(() => {
    void load("/discovery/lost-agents?limit=200", (r: { rows: LostAgent[] }) => r.rows).then(setList);
  }, [version]);
  const [account, setAccount] = useState("");
  const chosen = accounts.find((a) => a.id === (account || (accounts.length === 1 ? accounts[0].id : "")));
  const reinstall = async (row: LostAgent) => {
    if (!chosen || !(await confirm({ title: d("reinstallConfirm", { host: row.hostname,
      account: chosen.username ? `${chosen.name} (${chosen.username})` : chosen.name }), confirmLabel: d("reinstall"),
      testId: "discovered-reinstall-confirm" }))) return;
    if (await apiClient.post(`/without-agent/${row.evidence.host}/push`, { credentialId: chosen.id, transport: "ssh", reinstall: true }))
      await reload();
  };
  return (
    <div className="space-y-2" data-testid="discovered-lost">
      {dialog}
      <p className="max-w-4xl text-sm text-muted-foreground">{d("lostNote")}</p>
      {canPush && accounts.length > 1 && <label className="flex items-center gap-2 text-sm">{d("account")}
        <select className="h-9 rounded-md border bg-background px-2" value={account} onChange={(e) => setAccount(e.target.value)}>
          <option value="">{d("chooseAccount")}</option>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.username ? `${a.name} (${a.username})` : a.name}</option>)}
        </select></label>}
      <LoadedList list={list} empty={d("noneLost")} testId="discovered-lost-list">{(rows) => (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{d("node")}</TableHead><TableHead>{d("lastContact")}</TableHead><TableHead>{d("seen")}</TableHead>
            <TableHead className="text-right">{t("common.actions")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{rows.map((row) => (
            <TableRow key={row.node} data-testid={`discovered-lost-${row.node}`}>
              <TableCell className="font-medium"><Link className="underline" href={`/nodes/${row.node}`}>{row.hostname}</Link>
                <div className="text-xs"><StateText tone="warn">{d("lost")}</StateText></div></TableCell>
              <TableCell className="text-xs">{formatDateTime(row.lastContact)}</TableCell>
              <TableCell className="text-xs">{d("seenBy", { source: t(`discovered.sources.${row.evidence.source}`),
                time: formatDateTime(row.evidence.at) })}</TableCell>
              <TableCell className="text-right">{canPush && <BusyButton size="sm" disabled={!chosen}
                title={chosen ? d("reinstallWith", { account: chosen.name }) : d("chooseAccount")}
                onAction={() => reinstall(row)}>{d("reinstall")}</BusyButton>}</TableCell>
            </TableRow>))}
          </TableBody>
        </Table>)}
      </LoadedList>
    </div>
  );
}

/** How many agents are lost (the Discovered filter's count) */
export function useLostCount(): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    void apiClient.richGet<{ total: number }>("/discovery/lost-agents?limit=1", { showErrorToast: false })
      .then((result) => setCount(result.ok && result.data ? result.data.total : null));
  }, []);
  return count;
}
