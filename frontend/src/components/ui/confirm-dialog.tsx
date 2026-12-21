"use client";

import { useCallback, useId, useRef, useState, type ReactNode } from "react";
import { useI18n } from "@/lib/i18n-context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

export type ConfirmOptions = {
  /** The question, naming the action and what it acts on: "Delete the maintenance window Patch Tuesday?" */
  title: string;
  /** What happens, in a sentence or two; may name the objects (a list, a fingerprint) */
  body?: ReactNode;
  /** The action's own word ("Delete"); default "Confirm" */
  confirmLabel?: string;
  /** danger: the confirm button is red - for an action that deletes or cannot be undone */
  tone?: "danger" | "default";
  testId?: string;
};

export type PromptOptions = ConfirmOptions & {
  /** The text field's label */
  label: string;
  /** The longest text the server accepts */
  maxLength: number;
  placeholder?: string;
  /** The confirm button stays off until this is true (the field must not be empty in any case) */
  valid?: (value: string) => boolean;
};

type Open =
  | ({ kind: "confirm" } & ConfirmOptions)
  | ({ kind: "prompt" } & PromptOptions);

/**
 * The app's own confirm instead of the browser's window.confirm / window.prompt ("host:3000 says ..."): an Octofleet
 * dialog with a title that names the action and its object, Cancel and the action's own button - red for a
 * destructive action. Cancel has the focus, so Enter right after the click never runs the action.
 *
 *   const { confirm, prompt, dialog } = useConfirm();
 *   if (!(await confirm({ title: "Delete the rule X?", confirmLabel: "Delete", tone: "danger" }))) return;
 *   const reason = await prompt({ title: "Block CU 12?", label: "Reason", maxLength: 500 }); // null when cancelled
 *   ... return <>{dialog}...</>;
 *
 * `confirm` answers true for the confirm button, false for Cancel, Escape, the close button or a click outside;
 * `prompt` answers the entered text (trimmed, never empty) or null.
 */
export function useConfirm(): {
  confirm: (options: ConfirmOptions) => Promise<boolean>;
  prompt: (options: PromptOptions) => Promise<string | null>;
  dialog: ReactNode;
} {
  const [open, setOpen] = useState<Open | null>(null);
  const answer = useRef<((value: string | null) => void) | null>(null);
  const settle = useCallback((value: string | null) => {
    answer.current?.(value);
    answer.current = null;
    setOpen(null);
  }, []);
  const ask = useCallback((options: Open) => {
    answer.current?.(null); // a second question while one is open: the first one is cancelled
    return new Promise<string | null>((resolve) => {
      answer.current = resolve;
      setOpen(options);
    });
  }, []);
  const confirm = useCallback(async (options: ConfirmOptions) => (await ask({ kind: "confirm", ...options })) !== null, [ask]);
  const prompt = useCallback((options: PromptOptions) => ask({ kind: "prompt", ...options }), [ask]);
  const dialog = open?.kind === "prompt" ? <PromptDialog {...open} onAnswer={settle} />
    : open ? <ConfirmDialog {...open} onAnswer={(yes) => settle(yes ? "" : null)} /> : null;
  return { confirm, prompt, dialog };
}

/** Cancel gets the focus when the dialog opens (Enter right after the click cancels) */
function focusCancel(event: Event) {
  event.preventDefault();
  (event.currentTarget as HTMLElement | null)?.querySelector<HTMLButtonElement>("[data-confirm-cancel]")?.focus();
}

/** The dialog itself (controlled): `onAnswer(true)` for the action, `onAnswer(false)` for every way out */
export function ConfirmDialog({ title, body, confirmLabel, tone = "default", testId = "confirm-dialog", onAnswer }:
  ConfirmOptions & { onAnswer: (confirmed: boolean) => void }) {
  const { t } = useI18n();
  return (
    <Dialog open onOpenChange={(isOpen) => { if (!isOpen) onAnswer(false); }}>
      <DialogContent className="max-w-lg" data-testid={testId} onOpenAutoFocus={focusCancel}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {body ? <DialogDescription asChild><div className="space-y-2 text-sm text-muted-foreground">{body}</div></DialogDescription>
            : <DialogDescription className="sr-only">{title}</DialogDescription>}
        </DialogHeader>
        <DialogFooter className="gap-2">
          <Button variant="outline" data-confirm-cancel onClick={() => onAnswer(false)} data-testid={`${testId}-cancel`}>
            {t("common.cancel")}</Button>
          <Button variant={tone === "danger" ? "destructive" : "default"} onClick={() => onAnswer(true)}
            data-testid={`${testId}-confirm`}>{confirmLabel ?? t("common.confirm")}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** A confirm with a required text field: `onAnswer(text)` for the action, `onAnswer(null)` for every way out */
export function PromptDialog({ title, body, confirmLabel, tone = "default", testId = "prompt-dialog", label, maxLength,
  placeholder, valid, onAnswer }: PromptOptions & { onAnswer: (value: string | null) => void }) {
  const { t } = useI18n();
  const id = useId();
  const [value, setValue] = useState("");
  const text = value.trim();
  const ok = text.length > 0 && (valid ? valid(text) : true);
  return (
    <Dialog open onOpenChange={(isOpen) => { if (!isOpen) onAnswer(null); }}>
      <DialogContent className="max-w-lg" data-testid={testId}>
        <form className="grid gap-4" onSubmit={(event) => { event.preventDefault(); if (ok) onAnswer(text); }}>
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            {body ? <DialogDescription asChild><div className="space-y-2 text-sm text-muted-foreground">{body}</div></DialogDescription>
              : <DialogDescription className="sr-only">{title}</DialogDescription>}
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor={id}>{label}</Label>
            <Input id={id} value={value} onChange={(event) => setValue(event.target.value)} required maxLength={maxLength}
              placeholder={placeholder} autoComplete="off" data-testid={`${testId}-input`} />
          </div>
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onAnswer(null)} data-testid={`${testId}-cancel`}>
              {t("common.cancel")}</Button>
            <Button type="submit" variant={tone === "danger" ? "destructive" : "default"} disabled={!ok}
              data-testid={`${testId}-confirm`}>{confirmLabel ?? t("common.confirm")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
