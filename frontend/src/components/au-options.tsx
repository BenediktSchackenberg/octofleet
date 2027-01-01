"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle } from "lucide-react";
import { BusyButton } from "@/components/ui/busy-button";
import { StateText } from "@/components/ui/facts";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";

/** Settings -> Windows Update on servers: the fleet switch and the servers that do not have the value */
export const AU_OPTIONS_PAGE = "/settings/windows-update";

/** What Octofleet does with a server (backend au_options.PLAN) */
export type AuPlan = "change" | "policy" | "agent_too_old" | "left_out" | "os_too_old" | "not_read" | "right";

export interface AuNode {
  state: string | null;
  value: number | null;
  origin: string | null;
  clusterNode: boolean;
  plan: AuPlan;
  result: string | null;
  reason: string | null;
}

interface AuNodeView extends AuNode { leftOut: boolean; ownLeftOut: boolean; fleet: boolean }

type T = (key: string, vars?: Record<string, string | number>) => string;

/** "3 - downloads, asks before it installs" with who sets it: "domain Group Policy" */
export function AuValue({ node }: { node: Pick<AuNode, "state" | "value" | "origin"> }) {
  const { t } = useI18n();
  return (
    <span>
      {t(`auOptions.state.${node.state ?? "unknown"}`)}
      {node.origin && node.origin !== "unknown" && <span className="text-muted-foreground"> · {t(`updateClient.origins.${node.origin}`)}</span>}
    </span>
  );
}

/** What happens to the server, or why nothing does; a failed attempt with its reason */
export function auPlanText(t: T, node: Pick<AuNode, "plan" | "origin" | "result" | "reason">, fleet: boolean): string {
  if (node.plan === "change" && node.result === "failed") return t("auOptions.plan.failed", { reason: node.reason ?? "-" });
  if (node.plan === "change" && node.result === "refused") return t("auOptions.plan.refused", { reason: t(`auOptions.refused.${node.reason === "not_a_server" || node.reason === "os_too_old" || node.reason === "policy" ? node.reason : "not_readable"}`) });
  if (node.plan === "change") return t(fleet ? "auOptions.plan.changeOn" : "auOptions.plan.changeOff");
  if (node.plan === "policy") return t(`auOptions.plan.policy_${node.origin === "mdm" ? "mdm" : node.origin === "localGpo" ? "local" : "domain"}`);
  return t(`auOptions.plan.${node.plan}`);
}

/** The node page (above the Updates tab's views): a warning when a Windows server's value is not 7, stronger on a cluster
 *  node, what Octofleet does about it, and "Leave this node out". Nothing on any other node, nor when the value is right. */
export function NodeAuOptions({ nodeId, canEdit }: { nodeId: string; canEdit: boolean }) {
  const { t } = useI18n();
  const [view, setView] = useState<AuNodeView | null>(null);
  useEffect(() => {
    let alive = true;
    apiClient.get<{ data: AuNodeView | null }>(`/patches/au-options/nodes/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((res) => { if (alive) setView(res?.data ?? null); }).catch(() => undefined);
    return () => { alive = false; };
  }, [nodeId]);
  if (!view || (view.plan === "right" && !view.ownLeftOut)) return null;
  const wrong = view.plan !== "right" && view.plan !== "not_read";
  const change = async () => {
    const res = await apiClient.put<{ data: AuNodeView }>(`/patches/au-options/nodes/${encodeURIComponent(nodeId)}`, { leftOut: !view.ownLeftOut });
    if (res?.data) setView(res.data);
  };
  return (
    <div className="mb-6 space-y-1 text-sm" data-testid="node-au-options" data-plan={view.plan}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-muted-foreground">{t("auOptions.nodeLabel")}</span>
        <StateText tone={wrong ? (view.clusterNode ? "bad" : "warn") : undefined}><AuValue node={view} /></StateText>
        {canEdit && (view.ownLeftOut || ["change", "agent_too_old"].includes(view.plan)) && (
          <BusyButton size="sm" variant="outline" className="h-7 text-xs" onAction={change} data-testid="node-au-options-leave-out">
            {t(view.ownLeftOut ? "auOptions.takeBack" : "auOptions.leaveOutNode")}
          </BusyButton>
        )}
        <Link href={AU_OPTIONS_PAGE} className="text-primary hover:underline">{t("auOptions.fleetLink")}</Link>
      </div>
      {wrong && (
        <p className={`flex items-start gap-2 ${view.clusterNode ? "font-medium text-red-500" : "text-amber-500"}`} role="status" data-testid="node-au-options-warning">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>{t(view.clusterNode ? "auOptions.warnCluster" : "auOptions.warn")} {auPlanText(t, view, view.fleet)}</span>
        </p>
      )}
    </div>
  );
}

/** The cluster page: the nodes without AUOptions 7 - Windows may restart them while another node is down */
export function ClusterAuOptions({ clusterId, reload }: { clusterId: string; reload?: number }) {
  const { t } = useI18n();
  const [nodes, setNodes] = useState<(AuNode & { id: string; hostname: string })[]>([]);
  const [fleet, setFleet] = useState(false);
  useEffect(() => {
    let alive = true;
    apiClient.get<{ items: (AuNode & { id: string; hostname: string })[]; fleet: { on: boolean } }>(
      `/patches/au-options?cluster=${encodeURIComponent(clusterId)}&limit=200`, { showErrorToast: false })
      .then((res) => { if (alive && res) { setNodes(res.items); setFleet(res.fleet.on); } }).catch(() => undefined);
    return () => { alive = false; };
  }, [clusterId, reload]);
  if (nodes.length === 0) return null;
  return (
    <div className="mb-5 text-sm" role="status" data-testid="cluster-au-options">
      <p className="flex items-start gap-2 font-medium text-red-500">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{t("auOptions.warnClusterPage", { count: nodes.length })}</span>
      </p>
      <ul className="ml-6 mt-1 space-y-0.5">
        {nodes.map((node) => (
          <li key={node.id}>
            <Link href={`/nodes/${node.id}?tab=updates`} className="text-primary hover:underline">{node.hostname}</Link>: <AuValue node={node} />{" - "}
            <span className="text-muted-foreground">{auPlanText(t, node, fleet)}</span>
          </li>
        ))}
      </ul>
      <Link href={AU_OPTIONS_PAGE} className="ml-6 text-primary hover:underline">{t("auOptions.fleetLink")}</Link>
    </div>
  );
}

/** The group page: whether Octofleet leaves the group's servers (and its sub-groups') as they are */
export function GroupAuOptions({ groupId, canEdit }: { groupId: string; canEdit: boolean }) {
  const { t } = useI18n();
  const [view, setView] = useState<{ leftOut: boolean; fleet: boolean } | null>(null);
  useEffect(() => {
    let alive = true;
    apiClient.get<{ leftOut: boolean; fleet: boolean }>(`/patches/au-options/groups/${groupId}`, { showErrorToast: false })
      .then((res) => { if (alive) setView(res ?? null); }).catch(() => undefined);
    return () => { alive = false; };
  }, [groupId]);
  if (!view) return null;
  const change = async () => {
    const res = await apiClient.put<{ leftOut: boolean; fleet: boolean }>(`/patches/au-options/groups/${groupId}`, { leftOut: !view.leftOut });
    if (res) setView(res);
  };
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1.5 text-sm" data-testid="group-au-options" data-left-out={view.leftOut}>
      <span className="text-muted-foreground">{t("auOptions.nodeLabel")}</span>
      <span>{t(view.leftOut ? "auOptions.group.leftOut" : view.fleet ? "auOptions.group.on" : "auOptions.group.off")}</span>
      {canEdit && (
        <BusyButton size="sm" variant="outline" className="h-7 text-xs" onAction={change} data-testid="group-au-options-leave-out">
          {t(view.leftOut ? "auOptions.takeBack" : "auOptions.leaveOutGroup")}
        </BusyButton>
      )}
      <Link href={AU_OPTIONS_PAGE} className="text-primary hover:underline">{t("auOptions.fleetLink")}</Link>
    </div>
  );
}
