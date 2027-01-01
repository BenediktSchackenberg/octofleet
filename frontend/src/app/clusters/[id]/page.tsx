"use client";

import { Fragment, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Boxes, ChevronDown, ChevronRight, Database, HardDrive, Network } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { useLiveReload } from "@/hooks/useLiveReload";
import { useRecentlyOpened } from "@/hooks/useRecentlyOpened";
import { Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { AsOf, PartNotes, PartProblem, ReadOnlyLine } from "@/components/cluster-parts";
import { ClusterRunsSection } from "@/components/cluster-runs";
import { ClusterNodesStatus, ClusterRunNow, useClusterRunNow } from "@/components/cluster-overview";
import {
  diskOk, formatAddress, formatBytes, healthTone, quietOffline, roleTone,
  type AccessPoint, type ClusterDetail, type ClusterPart, type ClusterRole, type GuestLink, type ReadinessReason, type StorageNodeDisks,
} from "@/lib/clusters";
import * as Resource from "@/lib/cim-codes/mscluster-resource";
import * as SharedVolume from "@/lib/cim-codes/mscluster-shared-volume";

type T = (k: string, p?: Record<string, string | number>) => string;

/** One failover cluster: its nodes, roles with their owner and preferred owners (Failover Cluster Manager's role view),
 *  CSVs and the S2D health (Windows Admin Center's cluster health), each with when and by which node it was read - and
 *  its cluster runs (pretend runs only say what they would do; nothing on the cluster changes). */
export default function ClusterPage() {
  const { t, locale } = useI18n();
  const { id } = useParams<{ id: string }>();
  const runNow = useClusterRunNow(id);
  const [cluster, setCluster] = useState<ClusterDetail | null>(null);
  const [error, setError] = useState<"missing" | "failed" | null>(null);
  const reload = useLiveReload();
  const { nameRecent } = useRecentlyOpened();

  useEffect(() => {
    let cancelled = false;
    apiClient.request<ClusterDetail>(`/clusters/${encodeURIComponent(id)}`, { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      if (res.ok && res.data) {
        setCluster(res.data);
        setError(null);
      } else {
        setError(res.status === 404 ? "missing" : "failed"); // i18n-ignore: states, not texts
      }
    });
    return () => { cancelled = true; };
  }, [id, reload]);

  useEffect(() => {
    if (cluster?.name) nameRecent(`/clusters/${cluster.id}`, cluster.name);
  }, [cluster?.id, cluster?.name, nameRecent]);

  if (error) return <div className="p-6"><p role="alert" className="text-sm text-red-500">{t(error === "missing" ? "clusters.notFound" : "clusters.loadError")}</p></div>;
  if (!cluster) return <div className="p-6"><p className="text-sm text-muted-foreground">{t("common.loading")}</p></div>;
  const { parts } = cluster;

  return (
    <div className="space-y-6 p-6" data-testid="cluster-page">
      <div className="space-y-1">
        <Link href="/clusters" className="text-sm text-muted-foreground hover:underline">← {t("clusters.title")}</Link>
        <h1 className="flex items-center gap-2 text-2xl font-semibold">
          <Network className="size-6 shrink-0 text-muted-foreground" aria-hidden="true" />{cluster.name ?? cluster.id}
        </h1>
        <p className="text-sm text-muted-foreground">
          {[cluster.fqdn, cluster.s2d === true ? t("clusters.s2dOn") : cluster.s2d === false ? t("clusters.s2dOff") : null,
            t("clusters.reportingCount", { count: cluster.members.length }),
            t("clusters.lastReportAt", { time: formatDateTime(cluster.reportedAt) })].filter(Boolean).join(" · ")}
        </p>
        {cluster.access && (
          <p className="text-sm" data-testid="cluster-access">
            <span className="text-muted-foreground">{t("clusters.clusterAccess")}: </span><Access point={cluster.access} inline />
          </p>
        )}
        <p className="text-xs text-muted-foreground" title={cluster.idSource === "name" ? t("clusters.idFromName") : undefined}>
          {t("clusters.clusterId", { id: cluster.id })}{cluster.idSource === "name" ? ` (${t("clusters.idFromNameShort")})` : ""}
        </p>
        <GuestLines cluster={cluster} />
      </div>
      <ReadOnlyLine />

      <div className="space-y-14">
        {/* C9-5: nodes first, the update run next to them; the runs' controls and history, then the details */}
        <div className={`grid gap-x-10 gap-y-14 ${runNow.nodes ? "2xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]" : "xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]"}`} data-testid="cluster-overview">
          <div><ClusterNodesStatus t={t} locale={locale} cluster={cluster} now={runNow} /></div>
          <div><ClusterRunNow t={t} locale={locale} clusterId={cluster.id} now={runNow} /></div>
        </div>

        <ClusterRunsSection clusterId={cluster.id} />

        <Section title={t("clusters.roles")} icon={Boxes} action={<AsOf part={parts.roles} />} testId="cluster-roles">
          <PartProblem part={parts.roles} />
          <PartNotes part={parts.roles} />
          {parts.roles.state === "read" && <Roles part={parts.roles} />}
        </Section>

        <Section title={t("clusters.csvs")} icon={Database} action={<AsOf part={parts.csvs} />} testId="cluster-csvs">
          <PartProblem part={parts.csvs} />
          {parts.csvs.state === "read" && ((parts.csvs.items ?? []).length === 0
            ? <p className="text-sm text-muted-foreground">{t("clusters.noCsvs")}</p>
            : (
              <Table>
                <TableHeader><TableRow>
                  <TableHead>{t("clusters.name")}</TableHead>
                  <TableHead>{t("clusters.ownerNode")}</TableHead>
                  <TableHead>{t("clusters.state")}</TableHead>
                  <TableHead>{t("clusters.faultState")}</TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {(parts.csvs.items ?? []).map((c) => (
                    <TableRow key={c.name}>
                      <TableCell title={[c.resource, c.volumeName].filter(Boolean).join("\n") || undefined}>{c.name}</TableCell>
                      <TableCell>{c.ownerNode ?? "-"}</TableCell>
                      <TableCell><StateText tone={c.state === Resource.ONLINE ? "good" : c.state === Resource.FAILED ? "bad" : "warn"}>{c.stateName ?? "-"}</StateText></TableCell>
                      <TableCell><StateText tone={c.faultState === SharedVolume.NO_FAULTS ? "good" : "warn"}>{c.faultStateName ?? "-"}</StateText></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ))}
        </Section>

        <Section title={t("clusters.storageHealth")} icon={HardDrive} testId="cluster-storage">
          {cluster.s2d === false ? <p className="text-sm text-muted-foreground">{t("clusters.notS2d")}</p> : (
            <>
              <Readiness cluster={cluster} />
              <Storage cluster={cluster} />
            </>
          )}
        </Section>
      </div>
    </div>
  );
}

/** "Guest cluster: its nodes run as VMs on cluster-1 (vm-a on node-a, ...)" and the other way round; linked by UUID */
function GuestLines({ cluster }: { cluster: ClusterDetail }) {
  const { t } = useI18n();
  const nodeLink = (id: string | null, name: string | null) =>
    id ? <Link href={`/nodes/${id}`} className="hover:underline">{name ?? "-"}</Link> : <>{name ?? "-"}</>;
  const line = (label: string, links: GuestLink[], testId: string) => links.length === 0 ? null : (
    <p className="text-sm" data-testid={testId} title={t("clusters.guestHint")}>
      <span className="text-muted-foreground">{label} </span>
      {links.map((c, i) => (
        <Fragment key={c.clusterId}>
          {i > 0 && "; "}
          <Link href={`/clusters/${c.clusterId}`} className="font-medium hover:underline" data-testid="cluster-guest-link">{c.name ?? c.clusterId}</Link>
          {c.nodes.length > 0 && (
            <span className="text-muted-foreground">
              {" ("}
              {c.nodes.map((n, j) => (
                <Fragment key={n.nodeId}>
                  {j > 0 && ", "}
                  {nodeLink(n.nodeId, n.hostname)} {t("clusters.vmOn")} {nodeLink(n.hostNodeId, n.host)}
                </Fragment>
              ))}
              {")"}
            </span>
          )}
        </Fragment>
      ))}
    </p>
  );
  return (
    <>
      {line(t("clusters.guestOf"), cluster.hostClusters ?? [], "cluster-guest-of")}
      {line(t("clusters.guestsOn"), cluster.guestClusters ?? [], "cluster-guests")}
    </>
  );
}

function reasonText(t: T, r: ReadinessReason): string {
  const parts: Record<string, string> = {
    nodes: "clusters.nodes", virtualDisks: "clusters.virtualDisks", jobs: "clusters.storageJobs", disks: "clusters.disksPerNode",
    faults: "clusters.healthFaults",
  };
  switch (r.code) {
    case "notRead": return t("clusters.reasonNotRead", { part: t(parts[r.part] ?? "clusters.storage") });
    case "nodeNotUp": return t("clusters.reasonNodeNotUp", { name: r.name ?? "-", state: r.state ?? "-" });
    case "virtualDiskNotHealthy": return t("clusters.reasonVirtualDisk", { name: r.name ?? "-", state: r.state ?? "-" });
    case "storageJob": return r.percent !== null && r.percent !== undefined
      ? t("clusters.reasonStorageJobPercent", { name: r.name ?? "-", state: r.state ?? "-", percent: r.percent })
      : t("clusters.reasonStorageJob", { name: r.name ?? "-", state: r.state ?? "-" });
    case "disksInMaintenance": return t("clusters.disksInMaintenance", { count: r.count });
    case "disksNotHealthy": return t("clusters.reasonDisksNotHealthy", { count: r.count });
    case "healthFault": return t("clusters.reasonHealthFault", { name: r.description ? `${r.name ?? "-"} (${r.description})` : r.name ?? "-", state: r.state ?? "-" });
  }
}

/** One line: ready for the next node of a cluster-aware run, from the reported data (shown only, nothing acts on it) */
function Readiness({ cluster }: { cluster: ClusterDetail }) {
  const { t } = useI18n();
  const r = cluster.readiness;
  if (!r) return null;
  return (
    <p className="mb-8 text-sm" data-testid="cluster-readiness" data-ready={r.ready ? "yes" : "no"}>
      <span title={t("clusters.readyHint")} className="underline decoration-dotted underline-offset-4">
        <StateText tone={r.ready ? "good" : "warn"}>{t(r.ready ? "clusters.readyYes" : "clusters.readyNo")}</StateText>
      </span>
      {!r.ready && <span className="text-muted-foreground"> - {r.reasons.map((x) => reasonText(t, x)).join("; ")}</span>}
    </p>
  );
}

/** A client access point: its network names, then its addresses ("10.0.0.10/24", IPv6 and DHCP marked; the IPv4
 *  mask and the address resource's state in the tooltip) */
function Access({ point, inline = false }: { point: AccessPoint; inline?: boolean }) {
  const { t } = useI18n();
  const items = [
    ...point.names.map((n) => <span key={`n-${n}`} className="font-medium" data-testid="access-name">{n}</span>),
    ...point.addresses.map((a) => (
      <span key={`a-${a.address}`} data-testid="access-address" className="tabular-nums"
        title={[a.subnetMask ? t("clusters.subnetMask", { mask: a.subnetMask }) : null, a.stateName].filter(Boolean).join("\n") || undefined}>
        {a.state !== null && a.state !== Resource.ONLINE ? <StateText tone="warn">{formatAddress(a)}</StateText> : formatAddress(a)}
        {a.ipv6 && <span className="ml-1 rounded border px-1 text-xs text-muted-foreground" data-testid="access-ipv6">{t("clusters.ipv6")}</span>}
        {a.dhcp && <span className="ml-1 rounded border px-1 text-xs text-muted-foreground" data-testid="access-dhcp">{t("clusters.dhcp")}</span>}
      </span>
    )),
  ];
  return inline
    ? <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">{items}</span>
    : <ul className="space-y-0.5">{items.map((x) => <li key={x.key}>{x}</li>)}</ul>;
}

function failback(t: T, role: ClusterRole): string {
  if (role.autoFailback === null) return "-";
  if (!role.autoFailback) return t("clusters.failbackPrevent");
  const start = role.failbackWindowStart, end = role.failbackWindowEnd;
  return start !== null && end !== null && start >= 0 && end >= 0
    ? t("clusters.failbackWindow", { start, end })
    : t("clusters.failbackAllow");
}

/** A role's disk resources ("Physical Disk": a cluster disk or a shared VHDX) */
function disksOf(role: ClusterRole) {
  return (role.resources ?? []).filter((x) => x.type === "Physical Disk");
}

function Roles({ part }: { part: ClusterPart<ClusterRole> }) {
  const { t } = useI18n();
  const items = part.items ?? [];
  const roles = items.filter((r) => !r.isCore);
  const core = items.filter((r) => r.isCore);
  const row = (r: ClusterRole) => (
    <TableRow key={r.name} data-testid="cluster-role">
      <TableCell className="font-medium">{r.name}</TableCell>
      <TableCell className="text-muted-foreground" title={(r.resources ?? []).map((x) => `${x.name}: ${x.type ?? "-"}`).join("\n") || undefined}>
        {r.typeName ?? "-"}
      </TableCell>
      <TableCell>
        {quietOffline(r)
          ? <span className="text-muted-foreground underline decoration-dotted underline-offset-4" title={t("clusters.availableStorageOffline")}
              data-testid="cluster-quiet-offline">{r.stateName ?? "-"}</span>
          : <StateText tone={roleTone(r.state)}>{r.stateName ?? "-"}</StateText>}
      </TableCell>
      <TableCell>
        {r.offPreferred
          ? <span data-testid="cluster-off-preferred"><StateText tone="warn">{r.ownerNode}</StateText>
              <span className="ml-1.5 text-xs text-amber-700 dark:text-amber-400">{t("clusters.notOnPreferred")}</span></span>
          : r.ownerNode ?? "-"}
      </TableCell>
      <TableCell>
        {r.preferredOwners === null
          ? <StateText tone="warn">{t("clusters.unknown")}</StateText>
          : r.preferredOwners.length === 0 ? <span className="text-muted-foreground">{t("clusters.anyNode")}</span>
          : <ol className="flex flex-wrap gap-x-2">{r.preferredOwners.map((o, i) => <li key={o}><span className="text-muted-foreground">{i + 1}.</span> {o}</li>)}</ol>}
      </TableCell>
      <TableCell>{failback(t, r)}</TableCell>
      <TableCell data-testid="cluster-role-access">
        {r.accessPoint ? <Access point={r.accessPoint} /> : r.type === 111 ? null : <span className="text-muted-foreground">-</span>}
      </TableCell>
      <TableCell data-testid="cluster-role-disks">
        {disksOf(r).length === 0 ? <span className="text-muted-foreground">-</span> : (
          <ul>
            {disksOf(r).map((x) => (
              <li key={x.name} title={x.model ?? undefined} data-testid="cluster-role-disk">
                {[x.name, x.size !== null && x.size !== undefined ? formatBytes(x.size) : null,
                  x.virtualDisk ? t("clusters.sharedVhdx") : null].filter(Boolean).join(" - ")}
                <span className="ml-1.5"><StateText tone={x.state === Resource.ONLINE ? "good" : x.state === Resource.FAILED ? "bad" : "warn"}>{x.stateName ?? "-"}</StateText></span>
              </li>
            ))}
          </ul>
        )}
      </TableCell>
      <TableCell className="text-muted-foreground">
        {[...new Set((r.resources ?? []).map((x) => x.type).filter(Boolean))].join(", ") || "-"}
      </TableCell>
    </TableRow>
  );
  const head = (
    <TableHeader><TableRow>
      <TableHead>{t("clusters.role")}</TableHead>
      <TableHead>{t("clusters.type")}</TableHead>
      <TableHead>{t("clusters.state")}</TableHead>
      <TableHead>{t("clusters.ownerNode")}</TableHead>
      <TableHead title={t("clusters.preferredOwnersHint")} className="underline decoration-dotted underline-offset-4">{t("clusters.preferredOwners")}</TableHead>
      <TableHead>{t("clusters.failback")}</TableHead>
      <TableHead>{t("clusters.accessPoint")}</TableHead>
      <TableHead>{t("clusters.roleDisks")}</TableHead>
      <TableHead>{t("clusters.resources")}</TableHead>
    </TableRow></TableHeader>
  );
  return (
    <>
      {roles.length === 0
        ? <p className="text-sm text-muted-foreground">{t("clusters.noRoles")}</p>
        : <Table>{head}<TableBody>{roles.map(row)}</TableBody></Table>}
      {core.length > 0 && (
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer text-muted-foreground">{t("clusters.coreGroups", { count: core.length })}</summary>
          <Table>{head}<TableBody>{core.map(row)}</TableBody></Table>
        </details>
      )}
    </>
  );
}

function Sub({ title, part, children }: { title: string; part: ClusterPart; children: React.ReactNode }) {
  return (
    <div className="mt-10 first:mt-0">
      <div className="mb-1.5 flex items-center justify-between gap-4">
        <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{title}</h3>
        <AsOf part={part} />
      </div>
      <PartProblem part={part} />
      <PartNotes part={part} />
      {part.state === "read" && children}
    </div>
  );
}

function Storage({ cluster }: { cluster: ClusterDetail }) {
  const { t } = useI18n();
  const { pools, virtualDisks, disks, jobs, faults } = cluster.parts;
  // Enclosure / slot only when a disk of the cluster has one (direct-attached NVMe reports none)
  const location = (disks.items ?? []).some((g) => (g.disks ?? []).some((d) => (d.enclosure ?? null) !== null || (d.slot ?? null) !== null));
  return (
    <div>
      <Sub title={t("clusters.pool")} part={pools}>
        <Table>
          <TableHeader><TableRow>
            <TableHead>{t("clusters.name")}</TableHead>
            <TableHead>{t("clusters.health.title")}</TableHead>
            <TableHead>{t("clusters.operationalStatus")}</TableHead>
            <TableHead className="text-right">{t("clusters.size")}</TableHead>
            <TableHead className="text-right">{t("clusters.allocated")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {(pools.items ?? []).map((p) => (
              <TableRow key={p.name} data-testid="cluster-pool">
                <TableCell>{p.name}{p.readOnly && <span className="ml-2"><StateText tone="bad">{t("clusters.readOnlyPool")}</StateText></span>}</TableCell>
                <TableCell><StateText tone={healthTone(p.health)}>{p.healthName ?? "-"}</StateText></TableCell>
                <TableCell>{(p.operationalStatus ?? []).join(", ") || "-"}</TableCell>
                <TableCell className="text-right tabular-nums">{formatBytes(p.size)}</TableCell>
                <TableCell className="text-right tabular-nums">{formatBytes(p.allocated)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Sub>

      <Sub title={t("clusters.virtualDisks")} part={virtualDisks}>
        <Table>
          <TableHeader><TableRow>
            <TableHead>{t("clusters.name")}</TableHead>
            <TableHead>{t("clusters.health.title")}</TableHead>
            <TableHead>{t("clusters.operationalStatus")}</TableHead>
            <TableHead>{t("clusters.resiliency")}</TableHead>
            <TableHead className="text-right">{t("clusters.size")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {(virtualDisks.items ?? []).map((v) => (
              <TableRow key={v.name}>
                <TableCell>{v.name}</TableCell>
                <TableCell><StateText tone={healthTone(v.health)}>{v.healthName ?? "-"}</StateText></TableCell>
                <TableCell>{(v.operationalStatus ?? []).join(", ") || "-"}</TableCell>
                <TableCell>{v.resiliency ?? "-"}</TableCell>
                <TableCell className="text-right tabular-nums">{formatBytes(v.size)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Sub>

      <Sub title={t("clusters.disksPerNode")} part={disks}>
        <Table>
          <TableHeader><TableRow>
            <TableHead>{t("clusters.node")}</TableHead>
            <TableHead className="text-right">{t("clusters.disks")}</TableHead>
            <TableHead className="text-right">{t("clusters.health.0")}</TableHead>
            <TableHead className="text-right">{t("clusters.notHealthy")}</TableHead>
            <TableHead className="text-right">{t("clusters.inMaintenance")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{(disks.items ?? []).map((g) => <DiskRows key={g.name ?? "-"} group={g} location={location} />)}</TableBody>
        </Table>
      </Sub>

      {/* Q1: the Health Service's faults - those that hold the cluster's installs (Error/Critical) first */}
      <Sub title={t("clusters.healthFaults")} part={faults}>
        {(faults.items ?? []).length === 0 ? <p className="text-sm text-muted-foreground">{t("clusters.noFaults")}</p> : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("clusters.severity")}</TableHead>
              <TableHead>{t("clusters.name")}</TableHead>
              <TableHead>{t("clusters.faultObject")}</TableHead>
              <TableHead>{t("clusters.faultReason")}</TableHead>
              <TableHead>{t("clusters.faultActions")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {(faults.items ?? []).map((f, i) => (
                <TableRow key={`${f.faultId ?? f.name}-${i}`} data-testid="cluster-health-fault">
                  <TableCell>
                    <StateText tone={f.blocks ? "bad" : "warn"}>{f.severityName ?? "-"}</StateText>
                    {f.blocks && <span className="ml-2 text-xs text-muted-foreground">{t("clusters.faultBlocks")}</span>}
                  </TableCell>
                  <TableCell className="break-all">{f.name}</TableCell>
                  <TableCell>{[f.description, f.location].filter(Boolean).join(", ") || "-"}</TableCell>
                  <TableCell>{f.reason ?? "-"}</TableCell>
                  <TableCell>{(f.recommendedActions ?? []).join(" ") || "-"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Sub>

      <Sub title={t("clusters.storageJobs")} part={jobs}>
        {(jobs.items ?? []).length === 0 ? <p className="text-sm text-muted-foreground">{t("clusters.noJobs")}</p> : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("clusters.name")}</TableHead>
              <TableHead>{t("clusters.state")}</TableHead>
              <TableHead className="text-right">{t("clusters.progress")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {(jobs.items ?? []).map((j) => (
                <TableRow key={j.name} data-testid="cluster-job">
                  <TableCell>{j.name}</TableCell>
                  <TableCell>{j.running ? <StateText tone="warn">{j.stateName}</StateText> : j.stateName ?? "-"}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {j.percent !== null ? `${j.percent} %` : "-"}
                    {j.bytesTotal ? <span className="ml-2 text-muted-foreground">{formatBytes(j.bytesProcessed)} / {formatBytes(j.bytesTotal)}</span> : null}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Sub>
    </div>
  );
}

/** A storage node's summary row; opened, its disks (problems first, as the server sorts them) */
function DiskRows({ group, location }: { group: StorageNodeDisks; location: boolean }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const notHealthy = (group.warning ?? 0) + (group.unhealthy ?? 0) + (group.unknownHealth ?? 0);
  const name = group.name ?? t("clusters.nodeUnknown");
  const list = group.disks ?? [];
  const notListed = (group.total ?? 0) - list.length;
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <>
      <TableRow data-testid="cluster-disk-node">
        <TableCell>
          <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={t("clusters.showDisks", { node: name })}
            className="mr-1 inline-flex align-middle text-muted-foreground hover:text-foreground" data-testid="cluster-disk-toggle">
            <Chevron className="size-4" aria-hidden="true" />
          </button>
          {group.nodeId ? <Link href={`/nodes/${group.nodeId}`} className="hover:underline">{name}</Link> : name}
        </TableCell>
        <TableCell className="text-right tabular-nums">{group.total ?? "-"}</TableCell>
        <TableCell className="text-right tabular-nums">{group.healthy ?? "-"}</TableCell>
        <TableCell className="text-right tabular-nums">{notHealthy ? <StateText tone={group.unhealthy ? "bad" : "warn"}>{notHealthy}</StateText> : 0}</TableCell>
        <TableCell className="text-right tabular-nums">{group.maintenance ? <StateText tone="warn">{group.maintenance}</StateText> : 0}</TableCell>
      </TableRow>
      {open && (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={5} className="pb-4 pl-7">
            <Table data-testid="cluster-disk-list">
              <TableHeader><TableRow>
                <TableHead>{t("clusters.name")}</TableHead>
                <TableHead>{t("clusters.serial")}</TableHead>
                {location && <TableHead>{t("clusters.location")}</TableHead>}
                <TableHead>{t("clusters.mediaType")}</TableHead>
                <TableHead>{t("clusters.bus")}</TableHead>
                <TableHead className="text-right">{t("clusters.size")}</TableHead>
                <TableHead>{t("clusters.usage")}</TableHead>
                <TableHead>{t("clusters.health.title")}</TableHead>
                <TableHead>{t("clusters.operationalStatus")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {list.map((d, i) => (
                  <TableRow key={`${d.serial ?? d.name}-${i}`} data-testid="cluster-disk" data-ok={diskOk(d) ? "yes" : "no"}>
                    <TableCell>{d.name}</TableCell>
                    <TableCell className="text-muted-foreground">{d.serial ?? "-"}</TableCell>
                    {location && (
                      <TableCell className="tabular-nums text-muted-foreground" data-testid="cluster-disk-location">
                        {(d.enclosure ?? null) === null && (d.slot ?? null) === null ? "-" : `${d.enclosure ?? "-"} / ${d.slot ?? "-"}`}
                      </TableCell>
                    )}
                    <TableCell>{d.mediaType ?? "-"}</TableCell>
                    <TableCell>{d.bus ?? "-"}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatBytes(d.size)}</TableCell>
                    <TableCell>{d.usage === "Retired" ? <StateText tone="warn">{d.usage}</StateText> : d.usage ?? "-"}</TableCell>
                    <TableCell><StateText tone={healthTone(d.health)}>{d.healthName ?? "-"}</StateText></TableCell>
                    <TableCell>
                      {(d.operationalStatus ?? []).length === 0 ? "-" : diskOk(d) ? (d.operationalStatus ?? []).join(", ")
                        : <StateText tone={d.health === 2 ? "bad" : "warn"}>{(d.operationalStatus ?? []).join(", ")}</StateText>}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {notListed > 0 && <p className="mt-1.5 text-sm text-muted-foreground">{t("clusters.disksNotListed", { count: notListed })}</p>}
          </TableCell>
        </TableRow>
      )}
    </>
  );
}
