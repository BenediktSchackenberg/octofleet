"use client";
import { useState } from "react";
import { LoaderCircle, Square } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { BusyButton } from "@/components/ui/busy-button";

interface CancelResult {
  status: "cancelled" | "cancel_requested";
  changed: boolean;
  /** a running installation: whether the node's agent stops before its next update (install_cancel) */
  agentStops?: boolean;
}

/** One run's cancel (POST /jobs/{job}/instances/{run}/cancel, jobs:cancel): a confirmation that says what happens -
 *  not started: cancelled, never handed out; a running installation: the agent finishes the Windows Update step it is
 *  in and installs nothing more (an older agent finishes the whole installation) - with an optional reason (audited). */
export function CancelRunButton({ jobId, runId, node, status, installs, onDone }: {
  jobId: string;
  runId: string;
  node: string;
  status: string;
  /** the job installs (patch_install, packages): a running run gets its cancel requested */
  installs: boolean;
  onDone?: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const running = status === "running";

  async function submit() {
    setBusy(true);
    try {
      const res = await apiClient.request<CancelResult>(`/jobs/${jobId}/instances/${runId}/cancel`, {
        method: "POST", headers: { "Content-Type": "application/json" }, showErrorToast: false,
        body: JSON.stringify(reason.trim() ? { reason: reason.trim() } : {}),
      });
      if (!res.ok || !res.data) {
        toast.error(t("cancelRun.failed", { node }), { description: res.error ?? undefined });
        return;
      }
      if (res.data.status === "cancel_requested") {
        toast.success(t("cancelRun.requested", { node }), {
          description: res.data.agentStops === false ? t("cancelRun.olderAgent") : t("cancelRun.agentStops"), duration: 10000,
        });
      } else {
        toast.success(t("cancelRun.cancelled", { node }));
      }
      setOpen(false);
      setReason("");
      await onDone?.();
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button variant="ghost" size="sm" className="text-red-500 hover:text-red-500" data-testid="run-cancel"
        onClick={(e) => { e.stopPropagation(); setOpen(true); }}>
        <Square aria-hidden="true" />{t("cancelRun.button")}
      </Button>
      <Dialog open={open} onOpenChange={(v) => { if (!busy) setOpen(v); }}>
        <DialogContent onClick={(e) => e.stopPropagation()} data-testid="run-cancel-dialog">
          <DialogHeader>
            <DialogTitle>{t("cancelRun.title", { node })}</DialogTitle>
            <DialogDescription>
              {running && installs ? t("cancelRun.bodyRunning") : running ? t("cancelRun.bodyRunningScript") : t("cancelRun.bodyNotStarted")}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-sm">
            {running && installs && <p className="text-muted-foreground">{t("cancelRun.olderAgent")}</p>}
            <div className="space-y-1">
              <Label htmlFor={`run-cancel-reason-${runId}`}>{t("cancelRun.reason")}</Label>
              <Textarea id={`run-cancel-reason-${runId}`} value={reason} maxLength={500} rows={2}
                placeholder={t("cancelRun.reasonPlaceholder")} onChange={(e) => setReason(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)} disabled={busy}>{t("common.cancel")}</Button>
            <BusyButton variant="destructive" onAction={submit} disabled={busy} data-testid="run-cancel-confirm">
              {busy ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <Square aria-hidden="true" />}
              {t("cancelRun.confirm")}
            </BusyButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
