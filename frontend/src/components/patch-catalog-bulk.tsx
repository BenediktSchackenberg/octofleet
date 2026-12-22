'use client';

import { useState } from 'react';
import { toast } from "sonner";
import { Ban, Check, Loader2, Undo2, X } from 'lucide-react';
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatNumber } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { BusyButton } from "@/components/ui/busy-button";

export type BulkAction = "approve" | "exclude" | "withdraw_approval" | "withdraw_exclusion";

/** The selection as POST /patches/catalog/bulk takes it: ticked IDs, or the list's filter minus unticked rows */
export type BulkSelection =
  | { ids: string[] }
  | { filter: { search?: string; severity?: string; node?: string }; except_ids: string[] };

/** The server's answer (dry run or done): what matched, what changes, what it stops */
interface BulkResult {
  matched: number; selection_token: string; changed: number; unchanged: number; skipped_excluded: number;
  queued_installs?: number; with_other_updates?: number; running_installs?: number; deployments?: number;
  entries_waiting?: number;
}

const JSON_HEADERS = { "Content-Type": "application/json" };
const ACTIONS: Array<[BulkAction, typeof Check, string]> = [
  ["approve", Check, ""],
  ["withdraw_approval", Undo2, ""],
  ["exclude", Ban, "text-red-600 dark:text-red-500"],
  ["withdraw_exclusion", Undo2, ""],
];

/**
 * Bulk actions of the patch catalog: the selected count and one button per action. Each action first
 * asks the server what it would do (dry run on the same selection), shows it, and sends the confirmed
 * count and fingerprint along, so a selection that changed in between is not changed unseen.
 */
export function PatchCatalogBulkBar({ count, allMatching, selection, onDone, onClear }: {
  count: number; allMatching: boolean; selection: () => BulkSelection; onDone: () => void; onClear: () => void;
}) {
  const { t } = useI18n();
  const b = (key: string, params?: Record<string, string | number>) => t(`patchesPage.bulk.${key}`, params);
  const [action, setAction] = useState<BulkAction | null>(null);
  const [dry, setDry] = useState<BulkResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [changedSince, setChangedSince] = useState(false);
  const [busy, setBusy] = useState(false);

  const post = (a: BulkAction, extra: object) => apiClient.request<BulkResult>(`/patches/catalog/bulk`, {
    method: "POST", headers: JSON_HEADERS, showErrorToast: false, body: JSON.stringify({ action: a, ...selection(), ...extra }) });

  const dryRun = async (a: BulkAction) => {
    setDry(null); setError(null);
    const res = await post(a, { dry_run: true });
    if (res.ok && res.data) setDry(res.data); else setError(res.error ?? "");
  };

  const ask = (a: BulkAction) => { setAction(a); setChangedSince(false); dryRun(a); };
  const close = () => { if (!busy) { setAction(null); setDry(null); setError(null); } };

  const run = async () => {
    if (!action || !dry) return;
    setBusy(true);
    const res = await post(action, { expected: dry.matched, expected_token: dry.selection_token });
    setBusy(false);
    if (res.status === 409) { setChangedSince(true); dryRun(action); return; }
    if (!res.ok || !res.data) { toast.error(b("failed"), { description: res.error ?? undefined }); return; }
    const r = res.data;
    toast.success(b(`done.${action}`, { count: r.changed }), {
      description: action === "withdraw_exclusion" ? b("waitingAgain", { count: r.entries_waiting ?? 0 })
        : action === "approve" ? undefined
        : t("patchesPage.stoppedResult", { count: r.queued_installs ?? 0, running: r.running_installs ?? 0 }) });
    setAction(null); setDry(null);
    onClear();
    onDone();
  };

  if (count === 0) return null;
  const stops = action === "exclude" || action === "withdraw_approval";
  return (
    <div role="region" aria-label={b("bar")} data-testid="patch-bulk-bar" className="flex flex-wrap items-center gap-2 border-b pb-3 text-sm">
      <span className="font-medium" data-testid="patch-bulk-count">
        {allMatching ? b("selectedAll", { count: formatNumber(count) }) : b("selected", { count: formatNumber(count) })}
      </span>
      {ACTIONS.map(([a, Icon, cls]) => (
        <Button key={a} size="sm" variant="outline" className={cls} onClick={() => ask(a)} data-testid={`patch-bulk-${a}`}>
          <Icon aria-hidden="true" />{b(`action.${a}`)}
        </Button>
      ))}
      <Button size="sm" variant="ghost" onClick={onClear}><X aria-hidden="true" />{b("clear")}</Button>

      <Dialog open={!!action} onOpenChange={(open) => { if (!open) close(); }}>
        <DialogContent data-testid="patch-bulk-dialog">
          <DialogHeader>
            <DialogTitle>{action && b(`title.${action}`, { count: formatNumber(dry?.matched ?? count) })}</DialogTitle>
            <DialogDescription>{action && b(`text.${action}`)}</DialogDescription>
          </DialogHeader>
          {changedSince && <p role="alert" className="text-sm text-amber-600 dark:text-amber-500">{b("selectionChanged")}</p>}
          {error !== null ? (
            <p className="text-sm text-red-600 dark:text-red-500">{b("countFailed")} {error}</p>
          ) : !dry ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{b("counting")}</p>
          ) : (
            <ul className="list-disc space-y-1 pl-5 text-sm" data-testid="patch-bulk-counts">
              <li>{dry.changed > 0 ? b(`changes.${action}`, { count: formatNumber(dry.changed) }) : b("nothingToChange")}</li>
              {dry.unchanged > 0 && <li className="text-muted-foreground">{b(`unchanged.${action}`, { count: formatNumber(dry.unchanged) })}</li>}
              {dry.skipped_excluded > 0 && <li><StateText tone="warn">{b(`skippedExcluded.${action}`, { count: formatNumber(dry.skipped_excluded) })}</StateText></li>}
              {stops && ((dry.queued_installs ?? 0) > 0
                ? <li><StateText tone="warn">{t("patchesPage.stopsQueued", { count: dry.queued_installs ?? 0 })}</StateText></li>
                : <li>{b("stopsNone")}</li>)}
              {stops && (dry.with_other_updates ?? 0) > 0 && <li>{t("patchesPage.stopsWithOthers", { count: dry.with_other_updates ?? 0 })}</li>}
              {stops && (dry.running_installs ?? 0) > 0 && <li>{t("patchesPage.runningFinish", { count: dry.running_installs ?? 0 })}</li>}
              {action === "withdraw_exclusion" && <li>{b("waitingAgain", { count: dry.entries_waiting ?? 0 })}</li>}
            </ul>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={close} disabled={busy}>{t("common.cancel")}</Button>
            <BusyButton variant={action === "approve" || action === "withdraw_exclusion" ? "default" : "destructive"}
              onAction={run} disabled={busy || !dry || dry.changed === 0} data-testid="patch-bulk-confirm">
              {busy && <Loader2 className="animate-spin" aria-hidden="true" />}
              {action && b(`run.${action}`, { count: formatNumber(dry?.changed ?? 0) })}
            </BusyButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
