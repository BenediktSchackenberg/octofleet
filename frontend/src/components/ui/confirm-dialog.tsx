"use client";

import { useCallback, useRef, useState, type ReactNode } from "react";
import { useI18n } from "@/lib/i18n-context";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

export type ConfirmOptions = {
  /** The question, naming what it acts on: "Revoke the host key of srv-01?" */
  title: string;
  /** What happens, in a sentence or two; may name the objects (a list, a fingerprint) */
  body?: ReactNode;
  /** The action's own word ("Revoke"); default "Confirm" */
  confirmLabel?: string;
  /** danger: the confirm button is red and Cancel has the focus (Enter does not destroy anything) */
  tone?: "danger" | "default";
  testId?: string;
};

/**
 * The app's own confirm instead of the browser's window.confirm ("host:3000 says ..."): an Octofleet dialog with a
 * title, a body that can name the objects, Cancel and the action's own button - red for a destructive action.
 *
 *   const { confirm, dialog } = useConfirm();
 *   if (!(await confirm({ title: "Revoke ...?", body, confirmLabel: "Revoke", tone: "danger" }))) return;
 *   ... return <>{dialog}...</>;
 *
 * `confirm` answers true for the confirm button, false for Cancel, Escape, the close button or a click outside.
 */
export function useConfirm(): { confirm: (options: ConfirmOptions) => Promise<boolean>; dialog: ReactNode } {
  const [open, setOpen] = useState<ConfirmOptions | null>(null);
  const answer = useRef<((value: boolean) => void) | null>(null);
  const settle = useCallback((value: boolean) => {
    answer.current?.(value);
    answer.current = null;
    setOpen(null);
  }, []);
  const confirm = useCallback((options: ConfirmOptions) => {
    answer.current?.(false); // a second confirm while one is open: the first one is cancelled
    return new Promise<boolean>((resolve) => {
      answer.current = resolve;
      setOpen(options);
    });
  }, []);
  const dialog = open ? <ConfirmDialog {...open} onAnswer={settle} /> : null;
  return { confirm, dialog };
}

/** The dialog itself (controlled): `onAnswer(true)` for the action, `onAnswer(false)` for every way out */
export function ConfirmDialog({ title, body, confirmLabel, tone = "default", testId = "confirm-dialog", onAnswer }:
  ConfirmOptions & { onAnswer: (confirmed: boolean) => void }) {
  const { t } = useI18n();
  const danger = tone === "danger";
  return (
    <Dialog open onOpenChange={(isOpen) => { if (!isOpen) onAnswer(false); }}>
      <DialogContent className="max-w-lg" data-testid={testId}
        onOpenAutoFocus={(event) => {
          // a destructive action never has the focus: Enter right after the click cancels
          if (!danger) return;
          event.preventDefault();
          (event.currentTarget as HTMLElement | null)?.querySelector<HTMLButtonElement>("[data-confirm-cancel]")?.focus();
        }}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {body ? <DialogDescription asChild><div className="space-y-2 text-sm text-muted-foreground">{body}</div></DialogDescription>
            : <DialogDescription className="sr-only">{title}</DialogDescription>}
        </DialogHeader>
        <DialogFooter className="gap-2">
          <Button variant="outline" data-confirm-cancel onClick={() => onAnswer(false)} data-testid={`${testId}-cancel`}>
            {t("common.cancel")}</Button>
          <Button variant={danger ? "destructive" : "default"} autoFocus={!danger} onClick={() => onAnswer(true)}
            data-testid={`${testId}-confirm`}>{confirmLabel ?? t("common.confirm")}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
