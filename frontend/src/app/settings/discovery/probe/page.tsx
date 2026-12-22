"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Fingerprint, Radar, SlidersHorizontal } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { BusyButton, RefreshButton } from "@/components/ui/busy-button";
import { usePollWhile, useRunEnds } from "@/hooks/usePollWhile";
import { EXAMPLES } from "@/components/discovery/examples";
import { AddButton } from "@/components/discovery/add-button";
import { FingerprintBlock, type FingerprintSettings } from "@/components/discovery/fingerprint-block";
import { ProbeSettingsBlock, type ProbeSettings } from "@/components/discovery/probe-settings-block";
import { ProbeRuns, probeActive, type Probe } from "@/components/discovery/probe-runs";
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
  const loadAll = async () => {
    const [probe, fp] = await Promise.all([
      load("/discovery/probes", (r: ProbeSettings & { jobs: Probe[] }) => r),
      load("/discovery/fingerprint", (r: FingerprintSettings) => r),
    ]);
    setProbes({ data: probe.data?.jobs ?? null, error: probe.error });
    setSettings(probe.data ?? null);
    setFingerprint(fp);
    setVersion((v) => v + 1);
    return probe.error === null && fp.error === null;
  };
  const reload = async () => { await loadAll(); };
  useEffect(() => { void Promise.resolve().then(loadAll); }, []);
  // a probe is queued or runs: only the runs load again (backing off, none while nothing runs); the end is a toast
  const reloadProbes = async () => {
    const probe = await load("/discovery/probes", (r: ProbeSettings & { jobs: Probe[] }) => r);
    if (probe.data) { setProbes({ data: probe.data.jobs, error: null }); setSettings(probe.data); }
  };
  usePollWhile(Boolean(probes.data?.some(probeActive)), reloadProbes);
  useRunEnds(probes.data, (p) => p.id, probeActive, (p) => {
    setVersion((v) => v + 1);
    if (p.status === "completed") toast.success(d("probe.ended", { cidr: p.cidr, found: p.found }), { duration: 20_000 });
    else if (p.status !== "paused") toast.error(d("probe.endedState", { cidr: p.cidr, state: d(`probe.state.${p.status}`) }),
      { description: p.error ?? undefined, duration: Infinity });
  });
  const setProbe = async (enabled: boolean) => {
    if (await apiClient.put("/discovery/probes/settings", { enabled })) await reload();
  };
  const queueProbe = async () => {
    if (await apiClient.post("/discovery/probes", { cidr: cidr.trim() })) { setCidr(""); setQueueOpen(false); await reload(); }
  };

  return (
    <DiscoverySubPage title={d("active")} help={d("probeHelp")} testId="discovery-probes"
      actions={<RefreshButton onRefresh={loadAll} label={d("refresh")} />}>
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
            <BusyButton className="mt-6" disabled={!settings?.enabled || !cidr.trim()} onAction={queueProbe}>{d("probeNow")}</BusyButton>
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
