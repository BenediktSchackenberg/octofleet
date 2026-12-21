"use client";

import Link from "next/link";
import { useI18n } from "@/lib/i18n-context";
import { formatDate } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { formatMac } from "@/components/discovery/address-cell";
import { countKey } from "@/lib/plural";

/** What another discovery method saw of the same device (the API's `linked`) */
export type LinkedRow = { source: string; id: string; ip: string | null; mac: string | null; lastSeen: string;
  ptr: string | null; interface: string | null; reportingNodeId: string | null; reportingNode: string | null;
  service: string | null; banner: string | null };
/** A shared address (discovery_names): the owner lists the others, the others name the owner */
export type AddressConflict = { ip: string; owner?: { kind: "ad" | "node"; id: string; name: string | null };
  others?: { id: string; name: string | null; disabled?: boolean }[]; count?: number };

/** A failover cluster name's address (discovery_names): the node that reports it now, if any agent does */
export type ClusterHost = { ip: string; node: { id: string; name: string | null } | null };

/** a discovered row by its UUID (the list filtered to that row); a node by its UUID */
const rowHref = (id: string) => `/discovered?row=${encodeURIComponent(id)}`;
const nodeHref = (id: string) => `/nodes/${encodeURIComponent(id)}`;

/**
 * Under a row's name: the PTR names it is also known as (the weakest name, never the row's name when it has a
 * stronger one), a shared address with the other computer accounts on it, and per method only what the other columns
 * do not show: "seen by SRV-01 (Ethernet)" with the reporting node linked by its UUID, a MAC other than the row's,
 * an SSH banner. The addresses are in the IP / MAC column, the methods in Seen. A failover cluster name's addresses float: each
 * says which node holds it now ("currently on SRV-01"), never a conflict.
 */
export function RowNames({ alsoKnownAs, alsoAt = [], conflict, clusterHosts = [], linked, lastLogon, source, mac = null }: {
  alsoKnownAs: string[]; alsoAt?: string[]; conflict: AddressConflict | null; clusterHosts?: ClusterHost[]; linked: LinkedRow[];
  lastLogon: string | null; source: string; mac?: string | null }) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovered.${key}`, vars);
  const others = linked.filter((item) => (item.source !== source || item.source === "neighbor")
    && (item.reportingNodeId || (item.mac && item.mac !== mac) || item.banner));
  return (
    <div className="space-y-0.5 font-normal text-xs text-muted-foreground">
      {alsoKnownAs.length > 0 && <div data-testid="discovered-aka">{d("alsoKnownAs", { names: alsoKnownAs.join(", ") })}</div>}
      {alsoAt.length > 0 && <div data-testid="discovered-also-at">{d("alsoAt", { ips: alsoAt.join(", ") })}</div>}
      {clusterHosts.map((host) => (
        <div key={host.ip} data-testid="discovered-cluster-host">{host.node
          ? <>{d("clusterOn", { ip: host.ip })}{" "}
              <Link className="underline hover:text-foreground" href={nodeHref(host.node.id)}>{host.node.name ?? host.node.id}</Link></>
          : d("clusterNoNode", { ip: host.ip })}</div>))}
      {conflict?.owner && (
        <div data-testid="discovered-conflict-owner"><StateText tone="warn">{d("conflictOwner", { ip: conflict.ip })}{" "}
          <Link className="underline hover:text-foreground" href={conflict.owner.kind === "node" ? nodeHref(conflict.owner.id) : rowHref(conflict.owner.id)}>
            {conflict.owner.name ?? conflict.owner.id}</Link>
          {" - "}{lastLogon ? d("probablyOldAccountSince", { date: formatDate(lastLogon) }) : d("probablyOldAccount")}</StateText></div>)}
      {conflict?.others && conflict.others.length > 0 && (
        <div data-testid="discovered-conflict-others"><StateText tone="warn">{d(countKey("conflictOthers", conflict.count ?? conflict.others.length), { ip: conflict.ip, n: conflict.count ?? conflict.others.length })}{" "}
          {conflict.others.map((other, index) => <span key={other.id}>{index > 0 && ", "}
            <Link className="underline hover:text-foreground" href={rowHref(other.id)}>{other.name ?? other.id}</Link></span>)}</StateText></div>)}
      {others.map((item) => (
        <div key={item.id} data-testid="discovered-linked">
          {item.reportingNodeId && <>{d("seenBy")}{" "}
            <Link className="underline hover:text-foreground" href={nodeHref(item.reportingNodeId)}>{item.reportingNode ?? item.reportingNodeId}</Link>
            {item.interface && ` (${item.interface})`}</>}
          {item.mac && item.mac !== mac && <>{item.reportingNodeId && ", "}{d("otherMac", { mac: formatMac(item.mac) })}</>}
          {item.banner && <span className="break-all">{(item.reportingNodeId || (item.mac && item.mac !== mac)) && " - "}
            {d("evidence.banner", { banner: item.banner })}</span>}
        </div>
      ))}
    </div>
  );
}
