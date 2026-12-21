"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Network, OctagonX, Save } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { announceClusterSetting, CLUSTER_SETTING_PATH, type ClusterMode, type ClusterSetting } from "@/lib/cluster-setting";
import { KillSwitchLine } from "@/components/cluster-runs";
import type { KillState } from "@/lib/cluster-runs";

const KILL_PATH = "/settings/cluster-runs/kill-switch";

const MODES: ClusterMode[] = ["auto", "on", "off"];

/**
 * Settings -> Failover clusters: Auto (Fleet -> Clusters once a node has reported a cluster) / On / Off (pages hidden,
 * the agents skip the detailed cluster inventory). The restart guard and the maintenance-window-only rule for cluster
 * nodes never depend on it.
 */
export default function FailoverClusterSettingPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const [saved, setSaved] = useState<ClusterSetting | null>(null);
  const [mode, setMode] = useState<ClusterMode>("auto");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(false);
  const [kill, setKill] = useState<KillState | null>(null);
  const [killTick, setKillTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    apiClient.request<KillState>(KILL_PATH, { showErrorToast: false }).then((res) => {
      if (!cancelled && res.ok && res.data) setKill(res.data);
    });
    return () => { cancelled = true; };
  }, [killTick]);

  async function setGlobalKill(on: boolean, reason: string | null) {
    const res = await apiClient.request(KILL_PATH, {
      method: "PUT", body: JSON.stringify({ on, reason }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) { toast.success(t(on ? "clusterRuns.killOnToast" : "clusterRuns.killOffToast")); setKillTick((n) => n + 1); }
    else toast.error(t("clusterRuns.killFailed"), { description: res.error ?? undefined });
  }

  useEffect(() => {
    apiClient.request<ClusterSetting>(CLUSTER_SETTING_PATH, { showErrorToast: false }).then((res) => {
      if (res.ok && res.data) { setSaved(res.data); setMode(res.data.mode); } else setError(true);
    });
  }, []);

  async function save() {
    setSaving(true);
    const res = await apiClient.request<ClusterSetting>(CLUSTER_SETTING_PATH, {
      method: "PUT", body: JSON.stringify({ mode }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setSaving(false);
    if (res.ok && res.data) {
      setSaved(res.data);
      announceClusterSetting(res.data);
      toast.success(t("clusterSetting.saved"));
    } else {
      toast.error(t("clusterSetting.saveFailed"), { description: res.error ?? undefined });
    }
  }

  return (
    <div className="p-6 space-y-10">
      <PageHeader title={t("clusterSetting.title")} description={t("clusterSetting.description")} />
      {error ? (
        <p className="text-sm text-destructive">{t("clusterSetting.loadError")}</p>
      ) : !saved ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : (
        <Section title={t("clusterSetting.sectionTitle")} icon={Network}>
          <div className="max-w-3xl space-y-4 text-sm" data-testid="cluster-setting">
            <fieldset className="space-y-2">
              <legend className="mb-1 font-medium">{t("clusterSetting.modeLabel")}</legend>
              {MODES.map((m) => (
                <label key={m} className="flex items-start gap-2">
                  <input type="radio" name="cluster-mode" value={m} checked={mode === m} disabled={!canEdit}
                    onChange={() => setMode(m)} className="mt-1" />
                  <span>
                    <span className="font-medium">{t(`clusterSetting.modes.${m}`)}</span>
                    <span className="block text-xs text-muted-foreground">{t(`clusterSetting.modeHints.${m}`)}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <p className="text-xs text-muted-foreground" data-testid="cluster-setting-state">
              {saved.clustersKnown ? t("clusterSetting.known") : t("clusterSetting.noneKnown")}{" "}
              {saved.shown ? t("clusterSetting.shownNow") : t("clusterSetting.hiddenNow")}
            </p>
            <p className="rounded-md border px-3 py-2 text-xs text-muted-foreground">{t("clusterSetting.neverAffected")}</p>
            {canEdit && (
              <Button type="button" size="sm" onClick={save} disabled={saving || mode === saved.mode}>
                <Save aria-hidden="true" /> {saving ? t("clusterSetting.saving") : t("common.save")}
              </Button>
            )}
          </div>
        </Section>
      )}
      {kill && (
        <Section title={t("clusterRuns.kill.sectionTitle")} icon={OctagonX} testId="cluster-run-kill-settings">
          <div className="max-w-3xl"><KillSwitchLine t={t} scope="global" state={kill} canEdit={canEdit} onSet={setGlobalKill} /></div>
        </Section>
      )}
    </div>
  );
}
