"use client";

import Link from "next/link";
import { useState } from "react";
import { AlertTriangle, Save } from "lucide-react";
import { toast } from "sonner";
import { BusyButton } from "@/components/ui/busy-button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { fieldText } from "@/lib/run-text";
import type { RunStage, StageLimit, StageListed } from "@/lib/cluster-runs";

type T = (k: string, p?: Record<string, string | number>) => string;
export const STAGE_LIMIT_MAX = 64;

/** "all nodes at the same time" / "at most 2 nodes at the same time" (0: all) */
export function stageLimitText(t: T, limit: number): string {
  return limit === 0 ? t("clusterRuns.stageLimit.all") : t("clusterRuns.stageLimit.some", { count: limit });
}

/** How many nodes of a staged run install at the same time: all, or a number. value: "" the settings' value (only with
 *  `inherited`), "0" all, else the number as typed */
export function StageLimitField({ t, id, value, onChange, disabled, inherited }: {
  t: T; id: string; value: string; onChange: (v: string) => void; disabled: boolean; inherited?: number;
}) {
  const kind = value === "" ? "" : value === "0" ? "0" : "n";
  return (
    <span className="flex flex-wrap items-center gap-2">
      <select id={id} value={kind} disabled={disabled} data-testid={id} className="h-8 rounded-md border bg-background px-2 text-sm"
        onChange={(e) => onChange(e.target.value === "n" ? "2" : e.target.value)}>
        {inherited !== undefined && <option value="">{t("clusterRuns.stageLimit.inherit", { value: stageLimitText(t, inherited) })}</option>}
        <option value="0">{t("clusterRuns.stageLimit.all")}</option>
        <option value="n">{t("clusterRuns.stageLimit.number")}</option>
      </select>
      {kind === "n" && (
        <input type="number" min={1} max={STAGE_LIMIT_MAX} value={value} disabled={disabled} aria-label={t("clusterRuns.stageLimit.count")}
          data-testid={`${id}-count`} className="h-8 w-20 rounded-md border bg-background px-2 text-sm"
          onChange={(e) => onChange(e.target.value === "" || Number(e.target.value) < 1 ? "1" : e.target.value)} />
      )}
    </span>
  );
}

/** The cluster's own number, saved for its next staged run */
export function ClusterStageLimit({ t, clusterId, limit, canEdit, onSaved }: {
  t: T; clusterId: string; limit: StageLimit; canEdit: boolean; onSaved: () => void;
}) {
  const saved = limit.cluster === null ? "" : String(limit.cluster);
  const [draft, setDraft] = useState<string | null>(null);
  const value = draft ?? saved;
  const save = async () => {
    const res = await apiClient.request(`/clusters/${clusterId}/stage-limit`, {
      method: "PUT", body: JSON.stringify({ limit: value === "" ? null : Number(value) }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (!res.ok) { toast.error(t("clusterRuns.stageLimit.failed"), { description: res.error ?? undefined }); return; }
    toast.success(t("clusterRuns.stageLimit.saved"));
    setDraft(null);
    onSaved();
  };
  return (
    <div className="max-w-3xl space-y-1 text-sm" data-testid="cluster-run-stage-limit">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="cluster-stage-limit" className="font-medium">{t("clusterRuns.stageLimit.label")}</label>
        <StageLimitField t={t} id="cluster-stage-limit" value={value} onChange={setDraft} disabled={!canEdit} inherited={limit.global} />
        {canEdit && value !== saved && (
          <BusyButton size="sm" variant="outline" onAction={save} data-testid="cluster-stage-limit-save"><Save aria-hidden="true" />{t("common.save")}</BusyButton>
        )}
      </div>
      <p className="text-xs text-muted-foreground">{t("clusterRuns.stageLimit.hint")}</p>
      {limit.why && <StageLimitWhy t={t} why={limit.why} />}
    </div>
  );
}

/** SQL Server: one node after another, whatever the setting says */
export function StageLimitWhy({ t, why }: { t: T; why: "sql_role" | "sql_update" }) {
  return <p className="text-xs text-amber-700 dark:text-amber-400" data-testid="cluster-run-stage-limit-why">{t(`clusterRuns.stageLimit.why.${why}`)}</p>;
}

/** Before the one click: every node with exactly the updates that would be installed */
export function StageNodes({ t, nodes }: { t: T; nodes: StageListed[] }) {
  return (
    <Table data-testid="cluster-run-stage-nodes">
      <TableHeader><TableRow>
        <TableHead className="w-1/3">{t("clusters.node")}</TableHead>
        <TableHead>{t("clusterRuns.stageNodes.updates")}</TableHead>
      </TableRow></TableHeader>
      <TableBody>
        {nodes.map((n) => (
          <TableRow key={n.nodeId} data-testid="cluster-run-stage-node">
            <TableCell className="whitespace-normal align-top wrap-anywhere"><Link href={`/nodes/${n.nodeId}`} className="hover:underline">{n.name}</Link></TableCell>
            <TableCell className="whitespace-normal align-top wrap-anywhere">
              {n.state !== "waiting"
                ? <span className="text-muted-foreground">{t(`clusterRuns.stageNodes.${n.state}`)}</span>
                : n.updates.length > 0 ? n.updates.join(", ")
                : <span className="text-muted-foreground">{t("clusterRuns.nodeStatus.nothingInstalled")}</span>}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** While the nodes install the cluster is not healthy: no further node starts, what runs goes on to its end */
export function StageWatch({ t, stage }: { t: T; stage: RunStage | null | undefined }) {
  const { locale } = useI18n();
  if (!stage?.watch.length) return null;
  return (
    <div className="mt-2 flex items-start gap-1.5 text-sm text-amber-700 dark:text-amber-400" role="status" data-testid="cluster-run-stage-watch">
      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0">
        <p>{t("clusterRuns.stageWatch")}</p>
        <ul className="list-disc space-y-0.5 pl-5">{stage.watch.map((p, i) => <li key={i} className="wrap-anywhere">{fieldText(locale, p, "text")}</li>)}</ul>
      </div>
    </div>
  );
}
