"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Boxes, Database, HardDrive, Network, Server } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { useLiveReload } from "@/hooks/useLiveReload";
import { useRecentlyOpened } from "@/hooks/useRecentlyOpened";
import { Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { AsOf, PartNotes, PartProblem, ReadOnlyLine } from "@/components/cluster-parts";
import {
  formatBytes, healthTone, nodeTone, roleTone,
  type ClusterDetail, type ClusterPart, type ClusterRole, type StorageNodeDisks,
} from "@/lib/clusters";

/** One failover cluster, read-only: its nodes, roles with their owner and preferred owners (Failover Cluster
 *  Manager's role view), CSVs and the S2D health (Windows Admin Center's cluster health), each with when and by which
 *  node it was read. No actions: cluster-aware updates come in steps, pretend runs first. */
export default function ClusterPage() {
  const { t } = useI18n();
  const { id } = useParams<{ id: string }>();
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
        <p className="text-xs text-muted-foreground" title={cluster.idSource === "name" ? t("clusters.idFromName") : undefined}>
          {t("clusters.clusterId", { id: cluster.id })}{cluster.idSource === "name" ? ` (${t("clusters.idFromNameShort")})` : ""}
        </p>
      </div>
      <ReadOnlyLine />

      <div className="space-y-14">
        <Section title={t("clusters.nodes")} icon={Server} action={<AsOf part={parts.nodes} />} testId="cluster-nodes">
          <PartProblem part={parts.nodes} />
          {parts.nodes.state === "read" && (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{t("clusters.node")}</TableHead>
                <TableHead>{t("clusters.state")}</TableHead>
                <TableHead>{t("clusters.drain")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {(parts.nodes.items ?? []).map((n) => (
                  <TableRow key={n.name}>
                    <TableCell>{n.nodeId ? <Link href={`/nodes/${n.nodeId}`} className="hover:underline">{n.name}</Link> : n.name}</TableCell>
                    <TableCell><StateText tone={nodeTone(n.state)}>{n.stateName ?? "-"}</StateText></TableCell>
                    <TableCell className="text-muted-foreground">
                      {n.drainName && n.drain !== 0 ? `${n.drainName}${n.drainTarget ? ` → ${n.drainTarget}` : ""}` : "-"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Section>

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
                      <TableCell title={c.volumeName ?? undefined}>{c.name}</TableCell>
                      <TableCell>{c.ownerNode ?? "-"}</TableCell>
                      <TableCell><StateText tone={c.state === 2 ? "good" : c.state === 4 ? "bad" : "warn"}>{c.stateName ?? "-"}</StateText></TableCell>
                      <TableCell><StateText tone={c.faultState === 0 ? "good" : "warn"}>{c.faultStateName ?? "-"}</StateText></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ))}
        </Section>

        <Section title={t("clusters.storageHealth")} icon={HardDrive} testId="cluster-storage">
          {cluster.s2d === false ? <p className="text-sm text-muted-foreground">{t("clusters.notS2d")}</p> : <Storage cluster={cluster} />}
        </Section>
      </div>
    </div>
  );
}

function failback(t: (k: string, p?: Record<string, string | number>) => string, role: ClusterRole): string {
  if (role.autoFailback === null) return "-";
  if (!role.autoFailback) return t("clusters.failbackPrevent");
  const start = role.failbackWindowStart, end = role.failbackWindowEnd;
  return start !== null && end !== null && start >= 0 && end >= 0
    ? t("clusters.failbackWindow", { start, end })
    : t("clusters.failbackAllow");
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
      <TableCell><StateText tone={roleTone(r.state)}>{r.stateName ?? "-"}</StateText></TableCell>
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
  const { pools, virtualDisks, disks, jobs } = cluster.parts;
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
            <TableHead>{t("clusters.disksNotOk")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{(disks.items ?? []).map((g) => <DiskRow key={g.name ?? "-"} group={g} />)}</TableBody>
        </Table>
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

function DiskRow({ group }: { group: StorageNodeDisks }) {
  const { t } = useI18n();
  const notHealthy = (group.warning ?? 0) + (group.unhealthy ?? 0) + (group.unknownHealth ?? 0);
  const name = group.name ?? t("clusters.nodeUnknown");
  return (
    <TableRow data-testid="cluster-disk-node">
      <TableCell>{group.nodeId ? <Link href={`/nodes/${group.nodeId}`} className="hover:underline">{name}</Link> : name}</TableCell>
      <TableCell className="text-right tabular-nums">{group.total ?? "-"}</TableCell>
      <TableCell className="text-right tabular-nums">{group.healthy ?? "-"}</TableCell>
      <TableCell className="text-right tabular-nums">{notHealthy ? <StateText tone={group.unhealthy ? "bad" : "warn"}>{notHealthy}</StateText> : 0}</TableCell>
      <TableCell className="text-right tabular-nums">{group.maintenance ? <StateText tone="warn">{group.maintenance}</StateText> : 0}</TableCell>
      <TableCell className="text-muted-foreground">
        {(group.disks ?? []).length === 0 ? "-" : (
          <ul>
            {(group.disks ?? []).map((d, i) => (
              <li key={`${d.serial ?? d.name}-${i}`} title={[d.serial, d.mediaType, d.usage].filter(Boolean).join(" · ") || undefined}>
                {d.name}: <StateText tone={healthTone(d.health)}>{(d.operationalStatus ?? []).join(", ") || d.healthName || "-"}</StateText>
              </li>
            ))}
          </ul>
        )}
      </TableCell>
    </TableRow>
  );
}
