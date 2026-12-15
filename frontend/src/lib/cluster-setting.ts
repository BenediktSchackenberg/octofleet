"use client";

import { useEffect, useState } from "react";
import { apiClient } from "@/lib/api-client";

/** Settings -> Failover clusters (GET/PUT /api/v1/settings/failover-clusters) */
export type ClusterMode = "auto" | "on" | "off";

export interface ClusterSetting {
  mode: ClusterMode;
  default: ClusterMode;
  /** any node has reported a failover cluster */
  clustersKnown: boolean;
  /** Fleet -> Clusters is shown: on, or auto with a known cluster */
  shown: boolean;
  /** the agents read the cluster's details (roles, CSVs, S2D) - all but off */
  detail: boolean;
}

export const CLUSTER_SETTING_PATH = "/settings/failover-clusters";
const CHANGED = "octofleet:cluster-setting";

/** Tells the sidebar and the cluster pages that the setting changed (Settings -> Failover clusters saved) */
export function announceClusterSetting(setting: ClusterSetting) {
  window.dispatchEvent(new CustomEvent<ClusterSetting>(CHANGED, { detail: setting }));
}

/** The setting; null while it loads or when it cannot be read (then nothing is hidden by it - see `clustersOff`) */
export function useClusterSetting(): { setting: ClusterSetting | null; loaded: boolean } {
  const [setting, setSetting] = useState<ClusterSetting | null>(null);
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    let cancelled = false;
    apiClient.request<ClusterSetting>(CLUSTER_SETTING_PATH, { showErrorToast: false }).then((res) => {
      if (cancelled) return;
      setSetting(res.ok && res.data ? res.data : null);
      setLoaded(true);
    });
    const changed = (e: Event) => { setSetting((e as CustomEvent<ClusterSetting>).detail); setLoaded(true); };
    window.addEventListener(CHANGED, changed);
    return () => { cancelled = true; window.removeEventListener(CHANGED, changed); };
  }, []);
  return { setting, loaded };
}
