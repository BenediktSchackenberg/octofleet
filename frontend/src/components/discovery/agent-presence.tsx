"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadedList, LOADING, load, type Loaded } from "@/components/discovery/loaded";

/** Where the device was last seen alive (backend agent_presence.EVIDENCE) */
export type Evidence = { at: string; source: "ad" | "neighbor" | "probe"; host: string };
export type LostAgent = { node: string; nodeId: string; hostname: string; lastContact: string; lostSince: string | null;
  evidence: Evidence };
type Settings = { lostDays: number | null; notifyBell: boolean; defaultLostDays: number; lost: number };

/** Settings -> Discovery: after how many days without contact a node whose device is still seen counts as lost */
export function AgentPresenceSetting({ canEdit }: { canEdit: boolean }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.presence.${key}`, vars);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [days, setDays] = useState("");
  const [off, setOff] = useState(false);
  const [bell, setBell] = useState(true);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    void apiClient.richGet<Settings>("/discovery/agent-presence", { showErrorToast: false }).then((result) => {
      if (!result.ok || !result.data) return;
      setSettings(result.data);
      setOff(result.data.lostDays === null);
      setBell(result.data.notifyBell);
      setDays(String(result.data.lostDays ?? result.data.defaultLostDays));
    });
  }, []);
  const value = Number(days);
  const valid = off || (Number.isInteger(value) && value >= 1 && value <= 365);
  const save = async () => {
    const answer = await apiClient.put<Settings>("/discovery/agent-presence", { lostDays: off ? null : value, notifyBell: bell });
    if (answer) { setSettings(answer); setSaved(true); }
  };
  if (!settings) return null;
  return (
    <div className="space-y-2 text-sm" data-testid="discovery-agent-presence">
      <p className="max-w-4xl text-muted-foreground">{d("note")}</p>
      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2">{d("after")}
          <Input className="h-9 w-20" type="number" min={1} max={365} value={days} disabled={!canEdit || off}
            aria-label={d("days")} onChange={(e) => { setDays(e.target.value); setSaved(false); }} />{d("daysUnit")}</label>
        <label className="flex items-center gap-1"><input type="checkbox" checked={off} disabled={!canEdit}
          onChange={(e) => { setOff(e.target.checked); setSaved(false); }} />{d("off")}</label>
        <label className="flex items-center gap-1"><input type="checkbox" checked={bell} disabled={!canEdit || off}
          data-testid="discovery-agent-presence-bell"
          onChange={(e) => { setBell(e.target.checked); setSaved(false); }} />{d("bell")}</label>
        <Button size="sm" disabled={!canEdit || !valid} onClick={() => void save()}>{t("common.save")}</Button>
        {saved && <StateText tone="good">{d("saved")}</StateText>}
      </div>
      <p className="text-muted-foreground" data-testid="discovery-agent-presence-count">{d("count", { count: settings.lost })}</p>
    </div>
  );
}

/** The node page's line: the agent was removed on the device, or it is lost (with where the device was seen) */
export function NodePresenceLine({ nodeId }: { nodeId: string }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.presence.${key}`, vars);
  const [state, setState] = useState<{ agentRemovedAt: string | null; lost: boolean; evidence: Evidence | null } | null>(null);
  useEffect(() => {
    void apiClient.richGet<typeof state>(`/nodes/${encodeURIComponent(nodeId)}/presence`, { showErrorToast: false })
      .then((result) => setState(result.ok ? result.data : null));
  }, [nodeId]);
  if (!state || (!state.agentRemovedAt && !state.lost)) return null;
  return (
    <p className="mt-1 text-sm" data-testid="node-presence">
      {state.agentRemovedAt
        ? <StateText tone="warn">{d("removed", { time: formatDateTime(state.agentRemovedAt) })}</StateText>
        : <><StateText tone="warn">{d("lost")}</StateText>{state.evidence && <>{" "}<span className="text-muted-foreground whitespace-nowrap">
          {d("seenBy", { source: t(`discovered.sources.${state.evidence.source}`), time: formatDateTime(state.evidence.at) })}</span></>}</>}
    </p>
  );
}

/** Discovered's "Agent lost" view: the lost nodes, each with Reinstall (with the account named and confirmed) */
export function LostAgents({ accounts, canPush }: { accounts: { id: string; name: string; username?: string }[]; canPush: boolean }) {
  const { t } = useI18n();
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
    if (!chosen || !window.confirm(d("reinstallConfirm", { host: row.hostname, account: chosen.username ? `${chosen.name} (${chosen.username})` : chosen.name }))) return;
    if (await apiClient.post(`/without-agent/${row.evidence.host}/push`, { credentialId: chosen.id, transport: "ssh", reinstall: true }))
      await reload();
  };
  return (
    <div className="space-y-2" data-testid="discovered-lost">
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
              <TableCell className="text-right">{canPush && <Button size="sm" disabled={!chosen}
                title={chosen ? d("reinstallWith", { account: chosen.name }) : d("chooseAccount")}
                onClick={() => void reinstall(row)}>{d("reinstall")}</Button>}</TableCell>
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
