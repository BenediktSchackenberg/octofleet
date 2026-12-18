"use client";

import { useEffect, useRef } from "react";
import { useAuth } from "@/lib/auth-context";
import { API_URL } from "@/lib/api-config";
import { toast } from "sonner";
import { useI18n } from "@/lib/i18n-context";
import { subscribeSharedStream } from "@/lib/shared-stream";

/**
 * Toasts for live events (agent online/offline, finished jobs, critical alerts) on every page of an admin. The
 * stream is shared by all tabs (subscribeSharedStream): one connection instead of one per tab, none while no tab
 * is visible - over HTTP/1.1 six tabs' streams took all six connections the browser allows to the API.
 */
export function LiveEventToast() {
  const { isAdmin, token } = useAuth();
  const { t } = useI18n();
  const show = useRef<(data: string) => void>(() => {});
  // the latest texts for the subscription below, which keeps its stream across re-renders
  useEffect(() => { show.current = (raw: string) => {
    try {
      const data = JSON.parse(raw);
      if (data.type === "heartbeat" || data.type === "ping") return;

      const evType = data.event_type || data.type || "";
      const msg = data.message || data.hostname || evType;

      if (evType.includes("online")) {
        toast.success(t("widgets.live.agentOnline"), { description: msg, duration: 4000 });
      } else if (evType.includes("offline")) {
        toast.error(t("widgets.live.agentOffline"), { description: msg, duration: 5000 });
      } else if (evType.includes("job_complete") || evType.includes("job_success")) {
        toast.success(t("widgets.live.jobCompleted"), { description: msg, duration: 4000 });
      } else if (evType.includes("critical") || evType.includes("alert")) {
        toast.error(t("widgets.live.criticalAlert"), { description: msg, duration: 6000 });
      }
    } catch {}
  }; });
  const admin = isAdmin();

  useEffect(() => {
    if (!admin || !token) return;
    return subscribeSharedStream("agent-live", `${API_URL}/api/v1/admin/agent-live?token=${token}`,
      (data) => show.current(data));
  }, [admin, token]);

  return null;
}
