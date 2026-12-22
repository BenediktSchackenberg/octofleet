"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

/** What the form would save, as the preview sends it (nothing is saved) */
export type PreviewQuery = { sourceId: string | null; nodeIds: string[]; baseDns: string[]; searchScope: string; ldapFilter: string | null };
type Row = { name: string | null; dnsHostName: string | null; operatingSystem: string | null; distinguishedName: string | null };
type Answer =
  | { status: "waiting" | "running"; node: string; pollSeconds?: number }
  | { status: "done"; node: string; count: number; countComplete: boolean; dc: string | null; rows: Row[] }
  | { status: "failed"; node: string; error: string; dc: string | null }
  | { status: "expired"; node: string; seconds: number }
  | { status: "refused"; error: string };

/** How often the page asks the server for the answer while it waits (the node is woken by the long-poll) */
const READ_EVERY_MS = 2000;

/**
 * Preview of an agent-mode AD source before it is saved (#610): the first online chosen node runs the query once -
 * Kerberos, signed and sealed, the same filter as a full scan - and answers with the number of computers and the
 * first 50. The server keeps the request 2 minutes and the rows only until this read.
 */
export function AgentPreview({ query, disabled }: { query: PreviewQuery; disabled: boolean }) {
  const { t } = useI18n();
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);

  // while a preview is open: read it every 2 s until it is answered or expired (the server deletes it then)
  useEffect(() => {
    if (!previewId) return;
    let live = true;
    const timer = setInterval(async () => {
      const result = await apiClient.get<Answer>(`/discovery/agent-sources/preview/${previewId}`, { showErrorToast: false });
      if (!live || !result) return;
      setAnswer(result);
      if (result.status !== "waiting" && result.status !== "running") { setPreviewId(null); }
    }, READ_EVERY_MS);
    return () => { live = false; clearInterval(timer); };
  }, [previewId]);

  const start = async () => {
    const result = await apiClient.richPost<{ id: string; node: string; pollSeconds: number }>(
      "/discovery/agent-sources/preview", query, { showErrorToast: false });
    if (result.ok && result.data) {
      setAnswer({ status: "waiting", node: result.data.node, pollSeconds: result.data.pollSeconds });
      setPreviewId(result.data.id);
    } else {
      setPreviewId(null);
      setAnswer({ status: "refused", error: result.error ?? "" });
    }
  };

  const open = answer?.status === "waiting" || answer?.status === "running";
  return <div className="space-y-2" data-testid="agent-preview">
    <div className="flex items-center gap-3">
      <BusyButton variant="outline" disabled={disabled || open} onAction={() => start()} data-testid="agent-preview-start">{t("discoveryAgent.preview")}</BusyButton>
      <span className="text-xs text-muted-foreground">{t("discoveryAgent.previewNote")}</span>
    </div>
    {answer && <div role="status" className="text-sm" data-testid="agent-preview-answer">
      {answer.status === "waiting" && <span className="text-muted-foreground">{t("discoveryAgent.previewWaiting", { node: answer.node, seconds: answer.pollSeconds ?? 60 })}</span>}
      {answer.status === "running" && <span className="text-muted-foreground">{t("discoveryAgent.previewRunning", { node: answer.node })}</span>}
      {answer.status === "expired" && <span className="text-amber-600 dark:text-amber-400">{t("discoveryAgent.previewExpired", { node: answer.node, seconds: answer.seconds })}</span>}
      {(answer.status === "failed" || answer.status === "refused") && <span className="text-red-600 dark:text-red-400">{t("discoveryAgent.previewFailed")}: {answer.error}</span>}
      {answer.status === "done" && <div className="space-y-2">
        <div>
          <span className="font-medium">{t(answer.countComplete ? "discoveryAgent.previewCount" : "discoveryAgent.previewAtLeast", { count: answer.count })}</span>
          <span className="text-muted-foreground"> · {t("discoveryAgent.previewFrom", { dc: answer.dc ?? "-", node: answer.node })}</span>
        </div>
        {answer.rows.length > 0 && <div className="max-h-72 overflow-y-auto rounded-md border">
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("discovery.name")}</TableHead>
              <TableHead>{t("discoveryAgent.dnsName")}</TableHead>
              <TableHead>{t("discoveryAgent.operatingSystem")}</TableHead>
              <TableHead>{t("discoveryAgent.dn")}</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {answer.rows.map((row, i) => <TableRow key={i}>
                <TableCell>{row.name ?? "-"}</TableCell>
                <TableCell>{row.dnsHostName ?? "-"}</TableCell>
                <TableCell>{row.operatingSystem ?? "-"}</TableCell>
                <TableCell className="text-xs text-muted-foreground">{row.distinguishedName ?? "-"}</TableCell>
              </TableRow>)}
            </TableBody>
          </Table>
        </div>}
        {answer.rows.length < answer.count && <p className="text-xs text-muted-foreground">{t("discoveryAgent.previewFirst", { shown: answer.rows.length })}</p>}
      </div>}
    </div>}
  </div>;
}
