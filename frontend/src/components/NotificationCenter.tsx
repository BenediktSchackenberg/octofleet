"use client";

import { useState, useEffect, useRef } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Bell } from "lucide-react";
import Link from "next/link";
import { NoticeIcon, NoticeLink, RemoveNotice } from "@/components/notices";
import { BusyTextButton } from "@/components/ui/busy-button";
import { useNotices } from "@/hooks/useNotices";
import { useI18n } from "@/lib/i18n-context";
import { markAllRead, noticeText, noticeTitle, waitsForYou, type Notice } from "@/lib/notices";

function timeAgo(dateStr: string | null, t: ReturnType<typeof useI18n>["t"]): string {
  if (!dateStr) return "";
  const diff = Date.now() - new Date(dateStr).getTime();
  const min = Math.floor(diff / 60000);
  if (min < 1) return t("time.now");
  if (min < 60) return t("time.minutesAgo", { minutes: min });
  const hrs = Math.floor(min / 60);
  if (hrs < 24) return t("time.hoursAgo", { hours: hrs });
  return t("time.daysAgo", { days: Math.floor(hrs / 24) });
}

const testId = (n: Notice) => n.kind === "alert" ? `notification-${n.data.event}` : n.kind === "host_key" ? "notifications-host-key-waiting" : `notification-run-${n.state}`;

/** The bell: what waits for the person, then the newest entries. All of it comes from the server (useNotices), so it is the
 *  same in every browser; the page Notifications has the rest. */
export function NotificationCenter() {
  const { t, locale } = useI18n();
  const { bell, reload } = useNotices();
  const { notices, unread, until } = bell;
  const [open, setOpen] = useState(false);
  const [hasNew, setHasNew] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  /** The alerts of the last answer (null: none yet). By id: the list is capped, its length stops growing */
  const known = useRef<Set<string> | null>(null);

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  // a new alert makes the bell pulse; an older one that takes the place of a removed one is no news
  const newest = useRef("");
  useEffect(() => {
    if (!until) return;
    const alerts = notices.filter((n) => n.kind === "alert");
    if (known.current && !open && alerts.some((n) => !n.read && !known.current?.has(n.id) && (n.at ?? "") > newest.current)) setHasNew(true);
    known.current = new Set(alerts.map((n) => n.id));
    newest.current = until;
  }, [notices, until, open]);

  function handleOpen() {
    setOpen(!open);
    setHasNew(false);
    if (!open) void reload();
  }

  return (
    <div ref={ref} className="relative">
      <button
        onClick={handleOpen} aria-label={t("widgets.notifications.title")} data-testid="notifications-bell"
        className="relative p-2 text-muted-foreground hover:text-foreground transition-colors"
      >
        <Bell className={`h-4 w-4 ${hasNew ? "animate-pulse text-yellow-400" : ""}`} />
        {unread > 0 && (
          <span className="absolute -top-0.5 -right-0.5 flex h-4 w-4 items-center justify-center rounded-full bg-red-500 text-[9px] font-bold text-white">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -8, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.95 }}
            transition={{ duration: 0.15 }} data-testid="notifications-panel"
            className="fixed inset-x-2 top-11 z-50 overflow-hidden rounded-xl border border-border bg-card shadow-2xl sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:w-96"
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-border">
              <span className="text-sm font-semibold text-foreground">{t("widgets.notifications.title")}</span>
              {until && notices.some((n) => !n.read && !waitsForYou(n)) && (
                <BusyTextButton onAction={() => markAllRead(until)} testId="notifications-mark-all" className="text-xs text-blue-600 hover:underline dark:text-blue-400">
                  {t("widgets.notifications.markAllRead")}
                </BusyTextButton>
              )}
            </div>

            <ul className="max-h-80 overflow-y-auto" data-notices="" tabIndex={-1}>
              {notices.map((n) => {
                const text = noticeText(t, locale, n);
                return (
                  <li key={n.id} data-testid={testId(n)} data-read={n.read}
                    className={`flex items-start border-b border-border/50 transition-colors ${waitsForYou(n) ? "bg-amber-500/10 hover:bg-amber-500/20" : "hover:bg-muted/50"}`}>
                    <NoticeLink notice={n} onOpen={() => setOpen(false)} className={`flex min-w-0 flex-1 items-start gap-3 py-3 pl-4 ${n.read ? "opacity-60" : ""}`}>
                      <span className="mt-0.5"><NoticeIcon notice={n} /></span>
                      <span className="min-w-0 flex-1">
                        <span className="block text-xs font-medium text-foreground wrap-anywhere">
                          {!n.read && !waitsForYou(n) && <span className="sr-only">{t("widgets.notifications.unread")}: </span>}{noticeTitle(t, n)}
                        </span>
                        {/* an alert's whole text: a lost agent names the host and its last contact */}
                        {text && <span className={`text-xs text-muted-foreground wrap-anywhere ${n.kind === "alert" ? "block" : "line-clamp-3"}`}>{text}</span>}
                        <span className="mt-0.5 block text-[10px] text-muted-foreground">{timeAgo(n.at, t)}</span>
                      </span>
                    </NoticeLink>
                    <RemoveNotice notice={n} className="p-1.5" />
                  </li>
                );
              })}
              {notices.length === 0 && <li className="py-8 text-center text-xs text-muted-foreground">{t("widgets.notifications.none")}</li>}
            </ul>

            <Link
              href="/notifications"
              onClick={() => setOpen(false)}
              className="block text-center py-2.5 text-xs font-medium text-blue-600 dark:text-blue-400 hover:bg-muted/50 border-t border-border transition-colors"
            >
              {t("widgets.notifications.viewAll")}
            </Link>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
