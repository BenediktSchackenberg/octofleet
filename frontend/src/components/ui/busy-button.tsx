"use client";

import { useCallback, useEffect, useRef, useState, type ComponentProps, type MouseEvent, type ReactNode } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n-context";
import { formatTime } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * Every button that calls the API shows that it works (docs/UI-STYLE.md, "Actions that call the server"):
 * a spinner in place of its icon, disabled while the call runs, `aria-busy` and `data-busy` (for E2E). A call that
 * throws is never swallowed: it ends in a toast with the reason. `apiClient` toasts its own HTTP errors, so an
 * action that only calls it needs nothing more. `npm run check:busy` fails on an API-calling button without it.
 */

/** The busy state of one action: `run` ignores a second click while the first call runs */
export function useBusy() {
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const { t } = useI18n();
  const run = useCallback(async <T,>(action: () => Promise<T> | T): Promise<T | undefined> => {
    if (running.current) return undefined;
    running.current = true;
    setBusy(true);
    try {
      return await action();
    } catch (error) {
      toast.error(t("busy.failed"), { description: error instanceof Error ? error.message : String(error) });
      return undefined;
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, [t]);
  return { busy, run };
}

type BusyButtonProps = Omit<ComponentProps<typeof Button>, "onClick" | "asChild"> & {
  /** The action; the button is busy until its promise settles. The click is passed for stopPropagation (called at once). */
  onAction: (event: MouseEvent<HTMLButtonElement>) => Promise<unknown> | unknown;
  /** Busy from outside as well: the server says the work still runs (a scan, a sync) */
  busy?: boolean;
  /** The icon, replaced by the spinner while busy */
  icon?: ReactNode;
  /** The text while busy (e.g. "Scanning..."); the normal text when left out */
  busyText?: ReactNode;
};

/**
 * A button that calls the API: spinner, disabled, `aria-busy` and `data-busy` while its action (or `busy`) runs. The
 * spinner takes the place of the icon - `icon`, or an icon among the children, which is hidden meanwhile.
 */
export function BusyButton({ onAction, busy: outside = false, icon, busyText, disabled, children, className, ...props }: BusyButtonProps) {
  const { busy: own, run } = useBusy();
  const busy = own || outside;
  return (
    <Button {...props} disabled={disabled || busy} aria-busy={busy || undefined} data-busy={busy ? "true" : undefined}
      className={cn("data-[busy=true]:[&>svg:not([data-spinner])]:hidden", className)}
      onClick={(event) => void run(() => onAction(event))}>
      {busy ? <Loader2 className="animate-spin" aria-hidden="true" data-spinner="" /> : icon}
      {busy && busyText ? busyText : children}
    </Button>
  );
}

/** A text action inside a sentence ("Cancel request", "Manage again"), styled by `className`, with the same busy state */
export function BusyTextButton({ onAction, className, children, testId }: {
  onAction: () => Promise<unknown> | unknown; className?: string; children: ReactNode; testId?: string;
}) {
  const { busy, run } = useBusy();
  return (
    <button type="button" className={cn("inline-flex items-center gap-1 disabled:cursor-not-allowed disabled:opacity-60", className)}
      disabled={busy} aria-busy={busy || undefined} data-busy={busy ? "true" : undefined} data-testid={testId}
      onClick={() => void run(onAction)}>
      {busy && <Loader2 className="size-3 animate-spin" aria-hidden="true" />}{children}
    </button>
  );
}

/**
 * Refresh: the page's data stays on screen while it loads again (the reload replaces it only when the answer is
 * there), then "Updated 14:03:22" next to the button. `onRefresh` returning `false` means the load failed (the page
 * shows why): no "Updated" then.
 */
export function RefreshButton({ onRefresh, label, testId = "refresh", size = "sm", variant = "outline", className, iconOnly = false }: {
  onRefresh: () => Promise<unknown> | unknown; label?: string; testId?: string;
  size?: ComponentProps<typeof Button>["size"]; variant?: ComponentProps<typeof Button>["variant"]; className?: string;
  /** Only the icon (a small toolbar), the label as its accessible name and hover text */
  iconOnly?: boolean;
}) {
  const { t } = useI18n();
  const [updated, setUpdated] = useState<Date | null>(null);
  const refresh = async () => {
    const result = await onRefresh();
    if (result !== false) setUpdated(new Date());
  };
  return (
    <span className="inline-flex items-center gap-2">
      {updated && <span className="text-xs text-muted-foreground" data-testid={`${testId}-updated`} role="status">
        {t("busy.updated", { time: formatTime(updated, { hour: "2-digit", minute: "2-digit", second: "2-digit" }) })}</span>}
      <BusyButton size={size} variant={variant} className={className} onAction={refresh} data-testid={testId}
        icon={<RefreshCw aria-hidden="true" />} aria-label={iconOnly ? label ?? t("common.refresh") : undefined}
        title={iconOnly ? label ?? t("common.refresh") : undefined}>{iconOnly ? null : label ?? t("common.refresh")}</BusyButton>
    </span>
  );
}

/** Seconds as "0:42", "12:05", "1:02:07" */
export function elapsedText(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const pad = (n: number) => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

/**
 * Work the server runs, with how long it runs so far: "Scanning... 0:42", counted from the server's start time, so
 * it is right after a reload and in another browser. Without a start time (queued, not started yet) only the text.
 */
export function RunningSince({ since, text, testId }: { since?: string | null; text: string; testId?: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!since) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [since]);
  const started = since ? Date.parse(since) : NaN;
  return (
    <span className="inline-flex items-center gap-1.5 text-muted-foreground" data-testid={testId} aria-busy="true" data-busy="true">
      <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden="true" />
      <span>{text}{Number.isFinite(started) && <> <span className="tabular-nums">{elapsedText((now - started) / 1000)}</span></>}</span>
    </span>
  );
}
