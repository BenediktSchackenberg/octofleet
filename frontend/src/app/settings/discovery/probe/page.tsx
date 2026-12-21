"use client";

import { useEffect, useState } from "react";
import { Fingerprint, Radar, SlidersHorizontal } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { EXAMPLES } from "@/components/discovery/examples";
import { AddButton } from "@/components/discovery/add-button";
import { FingerprintBlock, type FingerprintSettings } from "@/components/discovery/fingerprint-block";
import { ProbeSettingsBlock, type ProbeSettings } from "@/components/discovery/probe-settings-block";
import { ProbeRuns, type Probe } from "@/components/discovery/probe-runs";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { DiscoverySubPage, More, ScanCallout, SettingsCard } from "@/components/discovery/settings-layout";
import { StatusCard } from "@/components/discovery/status-rows";

/**
 * Settings -> Discovery -> Subnet probe: the switch and "Probe a subnet", the runs, the limits (rate, window,
 * exclude list) and fingerprinting with its SNMP account. The firewall/IDS warning is shown once, on top.
 */
export default function DiscoveryProbePage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const [probes, setProbes] = useState<Loaded<Probe[]>>(LOADING);
  const [settings, setSettings] = useState<ProbeSettings | null>(null);
  const [fingerprint, setFingerprint] = useState<Loaded<FingerprintSettings>>(LOADING);
  const [cidr, setCidr] = useState("");
  const [queueOpen, setQueueOpen] = useState(false);
  const [version, setVersion] = useState(0);
  const reload = async () => {
    const [probe, fp] = await Promise.all([
      load("/discovery/probes", (r: ProbeSettings & { jobs: Probe[] }) => r),
      load("/discovery/fingerprint", (r: FingerprintSettings) => r),
    ]);
    setProbes({ data: probe.data?.jobs ?? null, error: probe.error });
    setSettings(probe.data ?? null);
    setFingerprint(fp);
    setVersion((v) => v + 1);
  };
  useEffect(() => { void Promise.resolve().then(reload); }, []);
  const setProbe = async (enabled: boolean) => {
    if (await apiClient.put("/discovery/probes/settings", { enabled })) await reload();
  };
  const queueProbe = async () => {
    if (await apiClient.post("/discovery/probes", { cidr: cidr.trim() })) { setCidr(""); setQueueOpen(false); await reload(); }
  };

  return (
    <DiscoverySubPage title={d("active")} help={d("probeHelp")} testId="discovery-probes"
      actions={<Button size="sm" variant="outline" onClick={() => void reload()}>{d("refresh")}</Button>}>
      <ScanCallout text={d("scanWarning")} testId="discovery-scan-warning" />
      <SettingsCard title={d("probeRuns")} icon={Radar} testId="discovery-probe-runs">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" disabled={!canEdit || settings === null} checked={!!settings?.enabled}
            onChange={(e) => void setProbe(e.target.checked)} />{d("probeEnabled")}
        </label>
        <More><p className="max-w-[90ch] text-sm text-muted-foreground">{d("activeNote")}</p></More>
        <ProbeRuns probes={probes} canEdit={canEdit} onChanged={reload} />
        {canEdit && !queueOpen && <AddButton label={d("probeNow")} onClick={() => setQueueOpen(true)} testId="discovery-probe-add" />}
        {canEdit && queueOpen && (
          <div className="flex flex-wrap items-start gap-2" data-testid="discovery-probe-form">
            <FormField label={d("subnet")} htmlFor="discovery-probe-cidr" help={d("subnetHelp")} className="w-80">
              <Input id="discovery-probe-cidr" value={cidr} placeholder={EXAMPLES.cidr} onChange={(e) => setCidr(e.target.value)} />
            </FormField>
            <Button className="mt-6" disabled={!settings?.enabled || !cidr.trim()} onClick={() => void queueProbe()}>{d("probeNow")}</Button>
            <Button className="mt-6" variant="outline" onClick={() => { setQueueOpen(false); setCidr(""); }}>{t("common.cancel")}</Button>
          </div>
        )}
      </SettingsCard>
      <SettingsCard title={d("probe.title")} icon={SlidersHorizontal} testId="discovery-probe-limits">
        <ProbeSettingsBlock settings={settings} canEdit={canEdit} onChanged={reload} bare />
      </SettingsCard>
      <SettingsCard title={t("discovered.fingerprint.title")} icon={Fingerprint} testId="discovery-fingerprint-card">
        <FingerprintBlock settings={fingerprint} canEdit={canEdit} onChanged={reload} bare />
      </SettingsCard>
      <StatusCard pick={(m) => ["probe", "ptr", "ssh_banner", "fingerprint", "snmp"].includes(m)} version={version} />
    </DiscoverySubPage>
  );
}
