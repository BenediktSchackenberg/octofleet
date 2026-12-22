"use client";

import { useI18n } from "@/lib/i18n-context";

import { useState, useEffect, useRef } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Bell, AlertTriangle, AlertCircle, Info, CheckCircle, X } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import Link from "next/link";
import { useAuth } from "@/lib/auth-context";
import { approveHref } from "@/components/discovery/host-key-approval";
import { countKey } from "@/lib/plural";
import { alertEventName } from "@/lib/alert-events";

/** Installations waiting for a host key approval (client push): not an alert to mark read, a task until approved */
type Waiting = { count: number; jobs: { id: string }[] };

/** A row of /alert-history: the text and the node are in event_data, the time is created_at (older code read
 *  message/sent_at, which the rows do not have) */
interface Alert {
  id: string;
  event_type: string;
  message?: string;
  event_data?: { message?: string; node?: string; node_id?: string; hostname?: string } | null;
  severity?: string;
  sent_at?: string;
  created_at?: string;
  /** the node the alert is about, resolved by the server */
  node_uuid?: string | null;
  node_id?: string;
  hostname?: string;
}

const alertText = (alert: Alert) => alert.message || alert.event_data?.message;
const alertTime = (alert: Alert) => alert.sent_at || alert.created_at || "";
// the events name their node as node (its UUID) or, older ones, as node_id
const alertNode = (alert: Alert) => alert.node_uuid || alert.node_id || alert.event_data?.node || alert.event_data?.node_id;

function timeAgo(dateStr: string, t: ReturnType<typeof useI18n>["t"]): string {
  if (!dateStr) return "";
  const diff = Date.now() - new Date(dateStr).getTime();
  const min = Math.floor(diff / 60000);
  if (min < 1) return t("time.now");
  if (min < 60) return t("time.minutesAgo", { minutes: min });
  const hrs = Math.floor(min / 60);
  if (hrs < 24) return t("time.hoursAgo", { hours: hrs });
  return t("time.daysAgo", { days: Math.floor(hrs / 24) });
}

function severityIcon(alert: Alert) {
  const type = alert.severity || alert.event_type;
  if (type?.includes("critical") || type?.includes("offline")) return <AlertCircle className="h-4 w-4 text-red-400" />;
  if (type?.includes("warning") || type?.includes("failed")) return <AlertTriangle className="h-4 w-4 text-yellow-400" />;
  if (type?.includes("online") || type?.includes("success")) return <CheckCircle className="h-4 w-4 text-green-400" />;
  return <Info className="h-4 w-4 text-blue-400" />;
}

export function NotificationCenter() {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [readIds, setReadIds] = useState<Set<string>>(new Set());
  const [hasNew, setHasNew] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  /** The alerts of the last read (null: none read yet). By id: the list is capped, its length stops growing */
  const knownRef = useRef<Set<string> | null>(null);
  const { hasPermission } = useAuth();
  const canPush = hasPermission("discovery:push");
  const [waiting, setWaiting] = useState<Waiting | null>(null);

  useEffect(() => {
    const stored = localStorage.getItem("octofleet-read-alerts");
    if (stored) {
      try { setReadIds(new Set(JSON.parse(stored))); } catch {}
    }
  }, []);

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  async function fetchAlerts() {
    const data = await apiClient.get<Alert[]>("/alert-history?limit=10", { showErrorToast: false });
    if (data) {
      const known = knownRef.current;
      if (known && data.some((alert) => !known.has(alert.id))) setHasNew(true);
      knownRef.current = new Set(data.map((alert) => alert.id));
      setAlerts(data);
    }
    if (canPush) setWaiting(await apiClient.get<Waiting>("/client-push/waiting", { showErrorToast: false }));
  }

  useEffect(() => {
    fetchAlerts();
    const interval = setInterval(fetchAlerts, 60000);
    return () => clearInterval(interval);
    // again once the permissions are known (the waiting installations only for who may approve them)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canPush]);

  function handleOpen() {
    setOpen(!open);
    setHasNew(false);
    if (!open) fetchAlerts().then(() => setHasNew(false));  // what came with this read is on screen
  }

  function markAllRead() {
    const ids = new Set(alerts.map(a => a.id));
    setReadIds(ids);
    localStorage.setItem("octofleet-read-alerts", JSON.stringify([...ids]));
  }

  const waitingCount = waiting?.count ?? 0;
  const unreadCount = alerts.filter(a => !readIds.has(a.id)).length + waitingCount;

  return (
    <div ref={ref} className="relative">
      <button
        onClick={handleOpen} aria-label={t("widgets.notifications.title")} data-testid="notifications-bell"
        className="relative p-2 text-muted-foreground hover:text-foreground transition-colors"
      >
        <Bell className={`h-4 w-4 ${hasNew ? "animate-pulse text-yellow-400" : ""}`} />
        {unreadCount > 0 && (
          <span className="absolute -top-0.5 -right-0.5 flex h-4 w-4 items-center justify-center rounded-full bg-red-500 text-[9px] font-bold text-white">
            {unreadCount > 9 ? "9+" : unreadCount}
          </span>
        )}
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -8, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.95 }}
            transition={{ duration: 0.15 }}
            className="absolute right-0 top-full mt-2 w-80 bg-card border border-border rounded-xl shadow-2xl z-50 overflow-hidden"
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-border">
              <span className="text-sm font-semibold text-foreground">{t("widgets.notifications.title")}</span>
              {unreadCount > 0 && (
                <button onClick={markAllRead} className="text-xs text-blue-400 hover:text-blue-300">
                  {t("widgets.notifications.markAllRead")}
                </button>
              )}
            </div>

            {waitingCount > 0 && waiting?.jobs[0] && (
              <Link href={approveHref(waiting.jobs[0].id)} onClick={() => setOpen(false)} data-testid="notifications-host-key-waiting"
                className="flex items-start gap-3 px-4 py-3 border-b border-border bg-amber-500/10 hover:bg-amber-500/20 transition-colors">
                <AlertTriangle className="mt-0.5 h-4 w-4 text-amber-500" />
                <span className="text-xs text-foreground">{t(countKey("discovery.hostKey.waiting", waitingCount), { n: waitingCount })}</span>
              </Link>
            )}
            <div className="max-h-80 overflow-y-auto">
              {alerts.length === 0 && waitingCount === 0 ? (
                <div className="py-8 text-center text-xs text-muted-foreground">{t("widgets.notifications.none")}</div>
              ) : (
                alerts.map(alert => (
                  <div
                    key={alert.id}
                    className={`flex items-start gap-3 px-4 py-3 border-b border-border/50 hover:bg-muted/50 transition-colors ${
                      readIds.has(alert.id) ? "opacity-60" : ""
                    }`}
                  >
                    <div className="mt-0.5">{severityIcon(alert)}</div>
                    <div className="flex-1 min-w-0" data-testid={`notification-${alert.event_type}`}>
                      {/* the event as on the Alerts page, the whole text (a lost agent names the host and its last contact), the node linked by its id */}
                      <p className="text-xs font-medium text-foreground">{alertEventName(t, alert.event_type)}</p>
                      {alertText(alert) && (alertNode(alert)
                        ? <Link href={`/nodes/${alertNode(alert)}`} onClick={() => setOpen(false)}
                            className="block text-xs text-muted-foreground break-words hover:underline">{alertText(alert)}</Link>
                        : <p className="text-xs text-muted-foreground break-words">{alertText(alert)}</p>)}
                      <p className="text-[10px] text-muted-foreground mt-0.5">{timeAgo(alertTime(alert), t)}</p>
                    </div>
                  </div>
                ))
              )}
            </div>

            <Link
              href="/alerts"
              onClick={() => setOpen(false)}
              className="block text-center py-2.5 text-xs font-medium text-blue-400 hover:bg-muted/50 border-t border-border transition-colors"
            >
              {t("widgets.notifications.viewAll")}
            </Link>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
