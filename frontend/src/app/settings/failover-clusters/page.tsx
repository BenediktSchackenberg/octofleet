"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Network, OctagonX, Save, Timer } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";
import { announceClusterSetting, CLUSTER_SETTING_PATH, type ClusterMode, type ClusterSetting } from "@/lib/cluster-setting";
import { KillSwitchLine, killToast } from "@/components/cluster-runs";
import { StageLimitField } from "@/components/cluster-run-stage";
import { HEALTH_WAIT_KEYS, TIMEOUT_KEYS, type KillAnswer, type KillState, type RunAdminSettings } from "@/lib/cluster-runs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BusyButton } from "@/components/ui/busy-button";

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

  const [runSettings, setRunSettings] = useState<RunAdminSettings | null>(null);
  const [draft, setDraft] = useState<{ required: string; stageLimit: string; timeouts: Record<string, string>; wait: Record<string, string> } | null>(null);
  useEffect(() => {
    let cancelled = false;
    apiClient.request<RunAdminSettings>("/settings/cluster-runs", { showErrorToast: false }).then((res) => {
      if (!cancelled && res.ok && res.data) {
        setRunSettings(res.data);
        setDraft({ required: String(res.data.confirmedRunsRequired), stageLimit: String(res.data.stageLimit ?? 0),
          timeouts: Object.fromEntries(Object.entries(res.data.timeouts).map(([k, v]) => [k, String(v)])),
          wait: Object.fromEntries(Object.entries(res.data.healthWait ?? {}).map(([k, v]) => [k, String(v)])) });
      }
    });
    return () => { cancelled = true; };
  }, []);

  async function saveRunSettings() {
    if (!draft) return;
    const timeouts = Object.fromEntries(Object.entries(draft.timeouts).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, Number(v)]));
    const healthWait = Object.fromEntries(Object.entries(draft.wait).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, Number(v)]));
    const res = await apiClient.request<RunAdminSettings>("/settings/cluster-runs", {
      method: "PUT", body: JSON.stringify({ confirmedRunsRequired: Number(draft.required), stageLimit: Number(draft.stageLimit), timeouts, healthWait }),
      headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok && res.data) { setRunSettings(res.data); toast.success(t("clusterRuns.adminSaved")); }
    else toast.error(t("clusterRuns.adminSaveFailed"), { description: res.error ?? undefined });
  }

  async function setGlobalKill(on: boolean, reason: string | null) {
    const res = await apiClient.request<KillAnswer>(KILL_PATH, {
      method: "PUT", body: JSON.stringify({ on, reason }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    if (res.ok) { killToast(t, on, res.data); setKillTick((n) => n + 1); }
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
              <BusyButton type="button" size="sm" onAction={save} disabled={saving || mode === saved.mode}>
                <Save aria-hidden="true" /> {saving ? t("clusterSetting.saving") : t("common.save")}
              </BusyButton>
            )}
          </div>
        </Section>
      )}
      {kill && (
        <Section title={t("clusterRuns.kill.sectionTitle")} icon={OctagonX} testId="cluster-run-kill-settings">
          <div className="max-w-3xl"><KillSwitchLine t={t} scope="global" state={kill} canEdit={canEdit} onSet={setGlobalKill} /></div>
        </Section>
      )}
      {runSettings && draft && (
        <Section title={t("clusterRuns.adminTitle")} icon={Timer} testId="cluster-run-admin-settings">
          <div className="max-w-3xl space-y-4 text-sm">
            <label className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{t("clusterRuns.adminRequired")}</span>
              <input type="number" min={1} max={50} value={draft.required} disabled={!canEdit} data-testid="cluster-run-admin-required"
                onChange={(e) => setDraft({ ...draft, required: e.target.value })} className="h-8 w-20 rounded-md border bg-background px-2" />
              <span className="text-xs text-muted-foreground">{t("clusterRuns.adminRequiredHint", { count: runSettings.defaults.confirmedRunsRequired })}</span>
            </label>
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <label htmlFor="cluster-run-admin-stage-limit" className="font-medium">{t("clusterRuns.stageLimit.label")}</label>
                <StageLimitField t={t} id="cluster-run-admin-stage-limit" value={draft.stageLimit} disabled={!canEdit}
                  onChange={(v) => setDraft({ ...draft, stageLimit: v })} />
              </div>
              <p className="text-xs text-muted-foreground">{t("clusterRuns.stageLimit.hint")} {t("clusterRuns.stageLimit.perCluster")}</p>
            </div>
            <Table data-testid="cluster-run-admin-timeouts">
              <TableHeader><TableRow>
                <TableHead>{t("clusterRuns.stepColumn")}</TableHead>
                <TableHead className="w-40">{t("clusterRuns.adminMinutes")}</TableHead>
                <TableHead className="w-32">{t("clusterRuns.adminDefault")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {TIMEOUT_KEYS.map((k) => (
                  <TableRow key={k}>
                    <TableCell>{t(`clusterRuns.timeoutName.${k}`)}</TableCell>
                    <TableCell>
                      <input type="number" min={1} max={1440} value={draft.timeouts[k] ?? ""} disabled={!canEdit}
                        placeholder={String(runSettings.defaults.timeouts[k])} aria-label={t(`clusterRuns.timeoutName.${k}`)}
                        onChange={(e) => setDraft({ ...draft, timeouts: { ...draft.timeouts, [k]: e.target.value } })}
                        className="h-8 w-24 rounded-md border bg-background px-2" data-testid={`cluster-run-timeout-${k}`} />
                    </TableCell>
                    <TableCell className="text-muted-foreground">{runSettings.defaults.timeouts[k]}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <p className="text-xs text-muted-foreground">{t("clusterRuns.adminHint")}</p>
            <h3 className="font-medium">{t("clusterRuns.healthWaitTitle")}</h3>
            <Table data-testid="cluster-run-admin-health-wait">
              <TableHeader><TableRow>
                <TableHead>{t("clusterRuns.healthWaitSetting")}</TableHead>
                <TableHead className="w-40">{t("clusterRuns.healthWaitValue")}</TableHead>
                <TableHead className="w-32">{t("clusterRuns.adminDefault")}</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {HEALTH_WAIT_KEYS.map(({ key, min, max }) => (
                  <TableRow key={key}>
                    <TableCell className="whitespace-normal">{t(`clusterRuns.healthWaitName.${key}`)}</TableCell>
                    <TableCell>
                      <input type="number" min={min} max={max} value={draft.wait[key] ?? ""} disabled={!canEdit}
                        placeholder={String(runSettings.defaults.healthWait?.[key] ?? "")} aria-label={t(`clusterRuns.healthWaitName.${key}`)}
                        onChange={(e) => setDraft({ ...draft, wait: { ...draft.wait, [key]: e.target.value } })}
                        className="h-8 w-24 rounded-md border bg-background px-2" data-testid={`cluster-run-health-wait-${key}`} />
                    </TableCell>
                    <TableCell className="text-muted-foreground">{runSettings.defaults.healthWait?.[key]}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <p className="text-xs text-muted-foreground">{t("clusterRuns.healthWaitHint")}</p>
            {canEdit && <BusyButton type="button" size="sm" onAction={saveRunSettings} data-testid="cluster-run-admin-save"><Save aria-hidden="true" /> {t("common.save")}</BusyButton>}
          </div>
        </Section>
      )}
    </div>
  );
}
