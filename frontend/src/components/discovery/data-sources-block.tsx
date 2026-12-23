"use client";

import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { formatDate, formatDateTime, formatNumber } from "@/lib/format";
import { StateText } from "@/components/ui/facts";
import { BusyButton } from "@/components/ui/busy-button";
import { type Loaded } from "@/components/discovery/loaded";

export type DataSource = { enabled: boolean; envOff: boolean; source: "synced" | "snapshot"; rows: number;
  snapshotDate: string; syncedAt: string | null; lastRunAt: string | null; lastError: string | null; running: boolean };
export type DataSources = Record<string, DataSource>;

/** What the downloaded data is and how old: "from IEEE, synced ..." or "bundled snapshot of ... - sync off/failed: ..." */
export function sourceLine(t: (key: string, vars?: Record<string, string | number>) => string, name: string, s: DataSource) {
  const origin = t(`discovered.data.${name}.origin`);
  if (s.source === "synced") {
    return t("discovered.data.synced", { origin, date: s.syncedAt ? formatDateTime(s.syncedAt) : "-", rows: formatNumber(s.rows) });
  }
  const why = s.envOff ? t("discovered.data.whyEnvOff", { env: t(`discovered.data.${name}.env`) })
    : !s.enabled ? t("discovered.data.whyOff")
    : s.lastError ? t("discovered.data.whyFailed", { error: s.lastError })
    : t("discovered.data.whyNotYet");
  return t("discovered.data.snapshot", { date: formatDate(s.snapshotDate), why });
}

/** Settings -> Discovery -> Reference data: each source's origin and age, its switch and "Sync now" */
export function DataSourcesBlock({ sources, canEdit, onChanged }: {
  sources: Loaded<DataSources>; canEdit: boolean; onChanged: () => void | Promise<void>;
}) {
  const { t } = useI18n();
  if (sources.error !== null) {
    return <p role="alert" className="text-sm"><StateText tone="bad">{t("discovery.loadFailed", { error: sources.error })}</StateText></p>;
  }
  if (sources.data === null) return <p className="text-sm text-muted-foreground">{t("common.loading")}</p>;
  const toggle = async (name: string, enabled: boolean) => {
    if (await apiClient.put(`/discovery/data-sources/${name}`, { enabled })) await onChanged();
  };
  const syncNow = async (name: string) => {
    if (await apiClient.post(`/discovery/data-sources/${name}/sync`, {})) await onChanged();
  };
  return (
    <div className="space-y-6">
      {Object.entries(sources.data).map(([name, s]) => (
        <div key={name} data-testid={`discovery-data-${name}`} className="space-y-2">
          <h3 className="text-sm font-medium">{t(`discovered.data.${name}.title`)}</h3>
          <p className="max-w-4xl text-sm text-muted-foreground">{t(`discovered.data.${name}.note`)}</p>
          <p className="text-sm" data-testid={`discovery-data-${name}-source`}>
            {s.source === "snapshot" && (s.lastError || s.envOff || !s.enabled)
              ? <StateText tone={s.lastError && s.enabled && !s.envOff ? "warn" : undefined}>{sourceLine(t, name, s)}</StateText>
              : sourceLine(t, name, s)}</p>
          {s.source === "synced" && s.lastError && s.enabled &&
            <p className="text-xs"><StateText tone="warn">{t("discovered.data.lastFailed", { error: s.lastError })}</StateText></p>}
          <div className="flex flex-wrap items-center gap-4">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" disabled={!canEdit || s.envOff} checked={s.enabled && !s.envOff}
                onChange={(e) => void toggle(name, e.target.checked)} />{t("discovered.data.enabled")}
            </label>
            {canEdit && !s.envOff && <BusyButton size="sm" variant="outline" busy={s.running} onAction={() => syncNow(name)}
              busyText={t("discovered.data.running")} data-testid={`discovery-data-${name}-sync`}>{t("discovered.data.syncNow")}</BusyButton>}
          </div>
        </div>
      ))}
    </div>
  );
}
