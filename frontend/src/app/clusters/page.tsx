"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Network } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDateTime } from "@/lib/format";
import { useUrlText } from "@/hooks/useUrlText";
import { useLiveReload } from "@/hooks/useLiveReload";
import { PageHeader } from "@/components/ui/PageHeader";
import { SearchInput } from "@/components/ui/search-input";
import { StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ListPager } from "@/components/list-pager";
import { ClusterRunCell } from "@/components/cluster-run-cell";
import { ReadOnlyLine } from "@/components/cluster-parts";
import { healthTone, type ClusterPart, type ClusterSummary } from "@/lib/clusters";

const PAGE = 50;

/** Fleet -> Clusters: the failover clusters the nodes report, one row each, with its cluster run: the active ones on top (the server's order) */
export default function ClustersPage() {
  return <Suspense fallback={null}><ClustersList /></Suspense>;
}

function ClustersList() {
  const { t } = useI18n();
  const router = useRouter();
  const params = useSearchParams();
  const search = params.get("q") ?? "";
  const [page, setPage] = useState(0);
  const [clusters, setClusters] = useState<ClusterSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const reload = useLiveReload();

  // the search is kept in the URL (useUrlText: 300 ms after the last key, Back/Forward restore the field)
  const query = useUrlText(search, (value) => {
    const next = new URLSearchParams(window.location.search);
    if (value) next.set("q", value); else next.delete("q");
    router.replace(`/clusters${next.toString() ? `?${next}` : ""}`);
    setPage(0);
  });

  useEffect(() => {
    let cancelled = false;
    const q = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE) });
    if (search) q.set("search", search);
    apiClient.request<{ clusters: ClusterSummary[]; total: number }>(`/clusters?${q}`, { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      if (res.ok && res.data) {
        setClusters(res.data.clusters);
        setTotal(res.data.total);
        setError(false);
      } else {
        setError(true);
      }
      setLoading(false);
    });
    return () => { cancelled = true; };
  }, [search, page, reload]);

  return (
    <div className="space-y-4 p-6">
      <PageHeader title={t("clusters.title")} description={t("clusters.description")} icon={Network} />
      <ReadOnlyLine list />
      <SearchInput {...query.field} label={t("clusters.search")} className="max-w-sm" testId="clusters-search" />
      {loading ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : error ? (
        <p role="alert" className="text-sm text-red-500">{t("clusters.loadError")}</p>
      ) : clusters.length === 0 ? (
        <p className="text-sm text-muted-foreground">{search ? t("clusters.noMatch") : t("clusters.empty")}</p>
      ) : (
        <>
          <Table data-testid="clusters-table">
            <TableHeader>
              <TableRow>
                <TableHead>{t("clusters.cluster")}</TableHead>
                <TableHead>{t("clusterRuns.list.column")}</TableHead>
                <TableHead>{t("clusters.nodes")}</TableHead>
                <TableHead>{t("clusters.roles")}</TableHead>
                <TableHead>{t("clusters.storage")}</TableHead>
                <TableHead title={t("clusters.reportingHint")} className="underline decoration-dotted underline-offset-4">{t("clusters.reporting")}</TableHead>
                <TableHead>{t("clusters.lastReport")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {clusters.map((c) => (
                <TableRow key={c.id} className="cursor-pointer" onClick={() => router.push(`/clusters/${c.id}`)}>
                  <TableCell>
                    <Link href={`/clusters/${c.id}`} className="font-medium hover:underline" onClick={(e) => e.stopPropagation()}>{c.name ?? c.id}</Link>
                    {c.s2d && <span className="ml-2 text-xs text-muted-foreground">S2D</span>}
                  </TableCell>
                  <TableCell className="min-w-48 max-w-xs whitespace-normal wrap-anywhere"><ClusterRunCell t={t} cluster={c} /></TableCell>
                  <TableCell><NodesCell part={c.parts.nodes} /></TableCell>
                  <TableCell><RolesCell part={c.parts.roles} /></TableCell>
                  <TableCell><StorageCell cluster={c} /></TableCell>
                  <TableCell className="tabular-nums">{c.members}</TableCell>
                  <TableCell className="text-muted-foreground">{formatDateTime(c.reportedAt)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <ListPager page={page} total={total} onPage={setPage} size={PAGE} />
        </>
      )}
    </div>
  );
}

function Unknown({ part }: { part: ClusterPart }) {
  const { t } = useI18n();
  if (part.state === "unknown") return <span title={part.error ?? undefined}><StateText tone="warn">{t("clusters.unknown")}</StateText></span>;
  return <span className="text-muted-foreground">-</span>;
}

function NodesCell({ part }: { part: ClusterPart }) {
  const { t } = useI18n();
  if (part.state !== "read" || !part.summary) return <Unknown part={part} />;
  const { total = 0, up = 0, paused = 0, down = 0 } = part.summary;
  return (
    <span className="space-x-2">
      <span>{t("clusters.nodesUp", { up: up ?? 0, total: total ?? 0 })}</span>
      {!!paused && <StateText tone="warn">{t("clusters.nodesPaused", { count: paused })}</StateText>}
      {!!down && <StateText tone="bad">{t("clusters.nodesDown", { count: down })}</StateText>}
    </span>
  );
}

function RolesCell({ part }: { part: ClusterPart }) {
  const { t } = useI18n();
  if (part.state !== "read" || !part.summary) return <Unknown part={part} />;
  const { total = 0, offPreferred = 0, notOnline = 0 } = part.summary;
  return (
    <span className="space-x-2">
      <span>{total}</span>
      {!!offPreferred && <StateText tone="warn">{t("clusters.offPreferredCount", { count: offPreferred })}</StateText>}
      {!!notOnline && <StateText tone="bad">{t("clusters.notOnlineCount", { count: notOnline })}</StateText>}
    </span>
  );
}

function StorageCell({ cluster }: { cluster: ClusterSummary }) {
  const { t } = useI18n();
  const { pools, disks, jobs } = cluster.parts;
  if (!cluster.s2d) return <span className="text-muted-foreground">{t("clusters.noS2d")}</span>;
  const health = pools.summary?.health;
  return (
    <span className="space-x-2">
      {pools.state === "read" && health !== undefined
        ? <StateText tone={healthTone(health)}>{t(`clusters.health.${health ?? 5}`)}</StateText>
        : <Unknown part={pools} />}
      {disks.state === "read" && !!disks.summary?.maintenance && <StateText tone="warn">{t("clusters.disksInMaintenance", { count: disks.summary.maintenance })}</StateText>}
      {disks.state === "unknown" && <span title={disks.error ?? undefined}><StateText tone="warn">{t("clusters.disksUnknown")}</StateText></span>}
      {jobs.state === "read" && !!jobs.summary?.running && <span>{t("clusters.jobsRunning", { count: jobs.summary.running })}</span>}
    </span>
  );
}
