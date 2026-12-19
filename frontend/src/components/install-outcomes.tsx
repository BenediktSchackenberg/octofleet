"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { apiClient } from "@/lib/api-client";
import { formatDate, formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { explainCode, useErrorCodes } from "@/lib/error-codes";
import { UPDATE_COLS, historyUpdateType, isKblessKey } from "@/lib/update-tables";

export interface InstallOutcome {
  kb_id: string;
  /** postponed: the Microsoft Update part of a job with both lists waited for a restart */
  outcome: "installed" | "failed" | "already_installed" | "replaced" | "not_offered" | "postponed" | "not_started" | "cancelled";
  replaced_by: string | null;
  installed_at: string | null;
  hresult: string | null;
  /** Windows' own message for the code, in the node's language (agents with error texts) */
  hresult_text?: string | null;
  hint: string | null;
  /** The update's title: the patch catalog's, else the node's Windows Update history or Microsoft Update comparison */
  title?: string | null;
  /** security / feature / driver from the same sources; null if none has one (the type then comes from the title) */
  category?: string | null;
  recorded_at: string;
  job_id: string | null;
  /** microsoft_update: installed from Microsoft Update, picked from the "Not offered by WSUS" block */
  source?: string | null;
}

const PAGE = 20;

/**
 * What the node's update installations from Octofleet did per KB (GET /patches/install-outcomes):
 * installed, failed (with Windows' code and hint), already installed (Windows had installed it
 * before the job ran), replaced (by a newer update), no longer offered. The Windows Update history
 * has no entry for the last three. Nothing is shown before the first installation.
 */
export function InstallOutcomes({ nodeId, refreshKey = 0 }: { nodeId: string; refreshKey?: number }) {
  const { t } = useI18n();
  const codes = useErrorCodes();
  const [data, setData] = useState<{ total: number; outcomes: InstallOutcome[] } | null>(null);
  const [limit, setLimit] = useState(PAGE);
  useEffect(() => {
    apiClient.get<{ total: number; outcomes: InstallOutcome[] }>(
      `/patches/install-outcomes/${encodeURIComponent(nodeId)}?limit=${limit}`, { showErrorToast: false })
      .then((res) => setData(res ?? null))
      .catch(() => setData(null));
  }, [nodeId, refreshKey, limit]);
  if (!data || data.total === 0) return null;
  const word = (o: InstallOutcome) => {
    if (o.outcome === "replaced") return o.replaced_by ? t("installOutcomes.replacedBy", { kb: o.replaced_by }) : t("installOutcomes.outcome.replaced");
    if (o.outcome === "already_installed" && o.installed_at) return t("installOutcomes.alreadyOn", { date: formatDate(o.installed_at) });
    return t(`installOutcomes.outcome.${o.outcome}`);
  };
  return (
    <div data-testid="install-outcomes">
      <h3 className="mt-10 mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">
        {t("installOutcomes.title", { count: data.total })}
      </h3>
      <Table className="table-fixed">
        <TableHeader>
          <TableRow>
            <TableHead className={UPDATE_COLS.select} />
            <TableHead className={UPDATE_COLS.kb}>KB{/* i18n-ignore */}</TableHead>
            <TableHead>{t("nodeDetail.title")}</TableHead>
            <TableHead className={UPDATE_COLS.type}>{t("nodeDetail.type")}</TableHead>
            <TableHead className="w-56">{t("installOutcomes.result")}</TableHead>
            <TableHead className="w-44">{t("installOutcomes.when")}</TableHead>
            <TableHead className="w-28">{t("installOutcomes.job")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.outcomes.map((o, i) => {
            // a failure's code with its symbol and meaning; the reason: the agent's hint, else what the code means
            const code = o.outcome === "failed" ? explainCode(codes, o.hresult, t, o.hresult_text) : null;
            const reason = o.hint ?? code?.text ?? null;
            return (
            <TableRow key={`${o.kb_id}-${o.recorded_at}-${i}`}>
              <TableCell />
              <TableCell className="font-mono text-xs">
                {isKblessKey(o.kb_id) ? <span data-testid="kb-none" className="text-muted-foreground" title={o.kb_id}>-</span> : o.kb_id}
              </TableCell>
              {/* the same title and type as in "Installed updates" above */}
              <TableCell className="truncate" title={o.title ?? undefined} data-testid="outcome-title">
                {o.title || (isKblessKey(o.kb_id) ? o.kb_id : <span className="text-muted-foreground">-</span>)}
              </TableCell>
              <TableCell className="truncate" data-testid="outcome-type">
                {o.title || o.category
                  ? t(`nodeDetail.installedUpdateType.${historyUpdateType({ category: o.category, title: o.title ?? "", kbId: isKblessKey(o.kb_id) ? null : o.kb_id })}`)
                  : <span className="text-muted-foreground">-</span>}
              </TableCell>
              <TableCell className="truncate" title={[reason, o.source === "microsoft_update" ? t("nodes.updates.muInstall.historyNote") : null].filter(Boolean).join(" - ") || undefined}>
                <span className={o.outcome === "failed" ? "text-red-500" : o.outcome === "installed" ? "" : "text-muted-foreground"}>
                  {word(o)}
                </span>
                {/* "0x00000000" says nothing */}
                {code && (
                  // the code only (the column is narrow); its symbol and meaning on hover
                  <span className="ml-2 font-mono text-xs text-muted-foreground" data-testid="outcome-code"
                    title={[code.symbol, code.meaning].filter(Boolean).join(": ") || undefined}>
                    {code.code}
                  </span>
                )}
                {(o.outcome === "failed" || o.outcome === "not_started" || o.outcome === "postponed" || o.outcome === "cancelled") && reason && (
                  <span className="block truncate text-xs text-muted-foreground" data-testid="outcome-hint">{reason}</span>
                )}
                {o.source === "microsoft_update" && (
                  <span className="block truncate text-xs text-muted-foreground" data-testid="outcome-from-mu">{t("nodes.updates.muInstall.historyNote")}</span>
                )}
              </TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">{formatDateTime(o.recorded_at)}</TableCell>
              <TableCell>
                {o.job_id ? <Link className="text-primary hover:underline" href={`/jobs/${o.job_id}`}>{t("installOutcomes.openJob")}</Link> : "-"}
              </TableCell>
            </TableRow>
            );
          })}
        </TableBody>
      </Table>
      {data.total > data.outcomes.length && limit < 200 && (
        <Button variant="link" size="sm" className="mt-2 px-0" onClick={() => setLimit((l) => Math.min(200, l + PAGE * 5))}>
          {t("installOutcomes.more", { shown: data.outcomes.length, total: data.total })}
        </Button>
      )}
    </div>
  );
}
