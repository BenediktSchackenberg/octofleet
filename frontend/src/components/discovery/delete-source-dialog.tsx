"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { BusyButton } from "@/components/ui/busy-button";

/**
 * Confirms deleting an AD source (either mode). It says first how many discovered entries go with it - those only this
 * source found - and how many stay because another source or method found them too (the server counts:
 * /discovery/sources/{id}/delete-impact). Mount it with key={source.id}: it loads the counts once.
 */
export function DeleteSourceDialog({ source, onClose, onDeleted }: {
  source: { id: string; name: string }; onClose: () => void; onDeleted: () => Promise<void> | void;
}) {
  const { t } = useI18n();
  const [impact, setImpact] = useState<{ remove: number; keep: number } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    void apiClient.get<{ remove: number; keep: number }>(`/discovery/sources/${source.id}/delete-impact`).then(result => {
      if (live && result) setImpact(result);
    });
    return () => { live = false; };
  }, [source.id]);

  const confirm = async () => {
    setBusy(true);
    const result = await apiClient.delete(`/discovery/sources/${source.id}`);
    setBusy(false);
    if (result) { onClose(); await onDeleted(); }
  };

  return <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
    <DialogContent data-testid="delete-source-dialog">
      <DialogHeader>
        <DialogTitle>{t("discoveryAgent.deleteTitle", { name: source.name })}</DialogTitle>
        <DialogDescription>
          {impact ? t("discoveryAgent.deleteImpact", { remove: impact.remove, keep: impact.keep }) : t("discoveryAgent.deleteCounting")}
        </DialogDescription>
      </DialogHeader>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>{t("discoveryAgent.cancel")}</Button>
        <BusyButton variant="destructive" disabled={!impact || busy} onAction={() => confirm()} data-testid="delete-source-confirm">
          {t("discoveryAgent.deleteConfirm")}
        </BusyButton>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
