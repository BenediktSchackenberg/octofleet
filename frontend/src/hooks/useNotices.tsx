"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { toast } from "sonner";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { NOTICE_KINDS, NOTICE_PERMISSIONS, bellChanges, handOverOldList, noticeHref, noticeKey, noticeText, noticeTitle, onBell, publishBell,
  runOpened, waitsForYou, type Bell } from "@/lib/notices";

const IDLE_MS = 60000;
const ACTIVE_MS = 10000;
const EMPTY: Bell = { active: false, unread: 0, until: null, notices: [] };
const visible = () => document.visibilityState === "visible";
/** The run whose own page this is */
const runOf = (path: string) => /^\/clusters\/[^/]+\/runs\/([0-9a-f-]{36})$/i.exec(path)?.[1] ?? null;

/** The person's own notices (GET /notices) for the bell, and their popups: each occasion once, over all tabs and reloads (the
 *  server answers "first" to one caller only), and none on the page the notice is about. A run whose page is open is read. */
export function useNotices(): { bell: Bell; reload: () => Promise<void> } {
  const { t, locale } = useI18n();
  const { hasPermission } = useAuth();
  const allowed = NOTICE_KINDS.some((kind) => hasPermission(NOTICE_PERMISSIONS[kind]));
  const router = useRouter();
  const pathname = usePathname();
  const [bell, setBell] = useState<Bell>(EMPTY);
  const open = useRef(new Map<string, string>()); // notice id -> the popup on screen
  const path = useRef(pathname);
  const opened = useRef<string | null>(null); // the run page the server knows about

  const ask = useCallback(async (): Promise<Bell | null> => {
    const old = await handOverOldList();
    const run = visible() ? runOf(path.current) : null;
    if (run && opened.current !== run) {
      const answer = await runOpened(run);
      if (answer) { opened.current = run; return answer; }
    }
    if (old) return old;
    const before = bellChanges();
    const data = await apiClient.get<Bell>("/notices", { showErrorToast: false });
    if (!Array.isArray(data?.notices)) return null; // the bell is on every page: an odd answer must not break them
    if (before !== bellChanges()) return null; // something was marked meanwhile: that answer is the newer one
    // it ended, or an alert about it came in, while its page is open
    if (run && data.notices.some((n) => !n.read && !waitsForYou(n) && n.kind !== "host_key" && n.data.runId === run)) return (await runOpened(run)) ?? data;
    publishBell(data);
    return data;
  }, []);

  const load = useCallback(async () => {
    const data = await ask();
    if (data) setBell(data); // also when it is the same answer as before: this bell may be a new one
    for (const n of data?.notices ?? []) {
      if (n.shown || n.read || n.kind !== "cluster_run" || !visible()) continue;
      const href = noticeHref(n);
      const first = await apiClient.richPost<{ first: boolean }>(`/notices/${encodeURIComponent(n.id)}/shown`, { version: n.version }, { showErrorToast: false });
      if (!first.ok || !first.data?.first || !href || path.current === href) continue;
      const key = noticeKey(n);
      const show = n.state === "failed" ? toast.error : n.state === "finished" ? toast.success : toast.warning;
      show(noticeTitle(t, n), {
        id: key, position: "bottom-right", // it stays: never over the bell and the buttons of the bar
        description: noticeText(t, locale, n), duration: n.state === "finished" ? 15000 : Infinity, closeButton: true,
        action: { label: t("notices.open"), onClick: () => router.push(href) }, // the run's page marks it as read
        onDismiss: () => open.current.delete(n.id), onAutoClose: () => open.current.delete(n.id),
      });
      open.current.set(n.id, key);
    }
  }, [ask, t, locale, router]);

  // every answer comes this way, also the one to a click on the page Notifications
  useEffect(() => onBell((data) => {
    setBell(data);
    // confirmed, ended, read, removed or replaced by a newer one: its popup leaves
    for (const [id, key] of open.current) {
      if (!data.notices.some((n) => noticeKey(n) === key && !n.read)) { toast.dismiss(key); open.current.delete(id); }
    }
  }), []);

  const latest = useRef(load);
  useEffect(() => { latest.current = load; }, [load]);
  const reload = useCallback(() => latest.current(), []);

  // on every page change too: a run just started is asked for more often from the next page on
  useEffect(() => {
    path.current = pathname;
    const run = runOf(pathname);
    if (run !== opened.current) opened.current = null;
    if (run && open.current.has(run)) { toast.dismiss(open.current.get(run)); open.current.delete(run); }
    if (allowed) void latest.current();
  }, [allowed, pathname]);

  const { active } = bell;
  useEffect(() => {
    if (!allowed) return;
    const again = () => { if (visible()) void latest.current(); };
    const timer = setInterval(again, active ? ACTIVE_MS : IDLE_MS);
    document.addEventListener("visibilitychange", again);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", again); };
  }, [allowed, active]);

  return { bell: allowed ? bell : EMPTY, reload };
}
