"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { FlaskConical } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useLiveReload } from "@/hooks/useLiveReload";
import { Button } from "@/components/ui/button";
import { RunsTable } from "@/components/cluster-runs";
import type { ClusterRunSummary } from "@/lib/cluster-runs";

const PAGE = 50;

/** All runs of one cluster, newest first, 50 per page (one query per page) */
export default function ClusterRunsPage() {
  const { t } = useI18n();
  const { id } = useParams<{ id: string }>();
  const reload = useLiveReload();
  const [page, setPage] = useState(0);
  const [data, setData] = useState<{ runs: ClusterRunSummary[]; total: number } | null>(null);
  const [cluster, setCluster] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiClient.request<{ runs: ClusterRunSummary[]; total: number }>(`/clusters/${encodeURIComponent(id)}/runs?limit=${PAGE}&offset=${page * PAGE}`,
      { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      setData(res.ok && res.data ? res.data : { runs: [], total: 0 });
      if (res.ok && res.data?.runs[0]) setCluster(res.data.runs[0].cluster);
    });
    return () => { cancelled = true; };
  }, [id, page, reload]);

  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE));
  return (
    <div className="space-y-4 p-6" data-testid="cluster-runs-page">
      <Link href={`/clusters/${id}`} className="text-sm text-muted-foreground hover:underline">← {cluster ?? t("clusters.title")}</Link>
      <h1 className="flex items-center gap-2 text-2xl font-semibold">
        <FlaskConical className="size-6 shrink-0 text-muted-foreground" aria-hidden="true" />{t("clusterRuns.title")}
      </h1>
      {!data ? <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
        : data.runs.length === 0 ? <p className="text-sm text-muted-foreground">{t("clusterRuns.none")}</p>
        : <RunsTable t={t} clusterId={id} runs={data.runs} />}
      {pages > 1 && (
        <div className="flex items-center gap-2 text-sm">
          <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>{t("common.previous")}</Button>
          <span className="text-muted-foreground">{t("clusterRuns.page", { page: page + 1, pages })}</span>
          <Button size="sm" variant="outline" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>{t("common.next")}</Button>
        </div>
      )}
    </div>
  );
}
