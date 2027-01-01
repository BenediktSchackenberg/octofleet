"use client";

import { useRef, type MouseEvent, type ReactNode } from "react";
import { AlertCircle, AlertTriangle, CheckCircle, Info, X } from "lucide-react";
import Link from "next/link";
import { BusyButton } from "@/components/ui/busy-button";
import { useI18n } from "@/lib/i18n-context";
import { markRead, noticeHref, noticeTitle, removeNotice, waitsForYou, type Notice } from "@/lib/notices";

/** Red: it failed or is gone; amber: it waits or warns; green: it went well */
export function NoticeIcon({ notice: n }: { notice: Notice }) {
  const what = n.kind === "alert" ? n.data.event : n.state;
  if (n.kind !== "alert" ? what === "failed" : /critical|offline/.test(what)) return <AlertCircle className="size-4 shrink-0 text-red-500 dark:text-red-400" aria-hidden="true" />;
  if (n.kind !== "alert" ? what !== "finished" : /warning|failed/.test(what)) return <AlertTriangle className="size-4 shrink-0 text-amber-500" aria-hidden="true" />;
  if (n.kind !== "alert" || /online|success|finished/.test(what)) return <CheckCircle className="size-4 shrink-0 text-green-600 dark:text-green-400" aria-hidden="true" />;
  return <Info className="size-4 shrink-0 text-blue-500 dark:text-blue-400" aria-hidden="true" />;
}

/** The entry as the way to what it is about; a click (also one that opens a new tab) marks it as read. An entry about nothing
 *  that has a page is a button that only does that. */
export function NoticeLink({ notice, onOpen, className, children }: { notice: Notice; onOpen?: () => void; className?: string; children: ReactNode }) {
  const href = noticeHref(notice);
  const read = () => { void markRead(notice); };
  if (!href) return <button type="button" onClick={read} className={`text-left ${className ?? ""}`}>{children}</button>;
  return (
    <Link href={href} className={className} onAuxClick={(e) => { if (e.button === 1) read(); }}
      onClick={(e: MouseEvent) => { read(); if (!e.ctrlKey && !e.metaKey && !e.shiftKey) onOpen?.(); }}>{children}</Link>
  );
}

/** The x of an entry: gone for this person only. What waits for them has none. The focus goes to the next entry's x, so the
 *  keyboard can go on; `data-notices` marks the list. */
export function RemoveNotice({ notice, className }: { notice: Notice; className?: string }) {
  const { t } = useI18n();
  const ref = useRef<HTMLSpanElement>(null);
  if (waitsForYou(notice)) return null;
  const label = t("widgets.notifications.remove", { title: noticeTitle(t, notice) });
  const remove = async () => {
    const list = ref.current?.closest<HTMLElement>("[data-notices]");
    const buttons = () => [...(list?.querySelectorAll<HTMLElement>("[data-remove] button") ?? [])];
    const at = buttons().findIndex((b) => ref.current?.contains(b));
    if (!(await removeNotice(notice))) return;
    setTimeout(() => {
      if (document.activeElement && document.activeElement !== document.body) return; // the person is somewhere else already
      const left = buttons();
      (left[Math.min(at, left.length - 1)] ?? list)?.focus();
    }, 0);
  };
  return (
    <span ref={ref} data-remove="" className={className}>
      <BusyButton size="icon-sm" variant="ghost" className="text-muted-foreground hover:text-foreground" onAction={remove} aria-label={label} title={label}
        data-testid="notice-remove" icon={<X aria-hidden="true" />} />
    </span>
  );
}
