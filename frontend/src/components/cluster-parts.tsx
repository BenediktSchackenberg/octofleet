"use client";

import { AlertTriangle } from "lucide-react";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import type { ClusterPart } from "@/lib/clusters";

/** What the page shows and what a run changes: on a cluster's page, and (`list`) on the list, which starts no run */
export function ReadOnlyLine({ list = false }: { list?: boolean }) {
  const { t } = useI18n();
  return <p className="text-sm text-muted-foreground" data-testid="cluster-read-only">{t(list ? "clusters.readOnlyList" : "clusters.readOnly")}</p>;
}

/** When and by which node a part was read: "as of 12.12.2026 09:30 from FSN1" */
export function AsOf({ part }: { part: ClusterPart }) {
  const { t } = useI18n();
  if (!part.at) return null;
  return (
    <span className="text-xs text-muted-foreground" data-testid="cluster-as-of">
      {part.node ? t("clusters.asOfFrom", { time: formatDateTime(part.at), node: part.node }) : t("clusters.asOf", { time: formatDateTime(part.at) })}
    </span>
  );
}

/** A part that was not read: amber with the reason (never shown as healthy); never reported: one muted line.
 *  Null when the part was read. */
export function PartProblem({ part }: { part: ClusterPart }) {
  const { t } = useI18n();
  if (part.state === "read") return null;
  if (part.state === "unknown")
    return (
      <p className="flex items-start gap-1.5 text-sm text-amber-700 dark:text-amber-400" role="status" data-testid="cluster-part-unknown">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        {t("clusters.partUnknown", { error: part.error || t("clusters.noReason") })}
      </p>
    );
  return <p className="text-sm text-muted-foreground">{part.state === "not_s2d" ? t("clusters.notS2d") : t("clusters.partMissing")}</p>;
}

/** Notes of a part that was read but missed a side query ("preferred owners unknown: ...") */
export function PartNotes({ part }: { part: ClusterPart }) {
  if (!part.notes?.length) return null;
  return (
    <ul className="mb-2 space-y-0.5 text-sm text-amber-700 dark:text-amber-400">
      {part.notes.map((n) => <li key={n}>{n}</li>)}
    </ul>
  );
}
