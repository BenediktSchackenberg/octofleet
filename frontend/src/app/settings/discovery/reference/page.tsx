"use client";

import { useEffect, useState } from "react";
import { Database } from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { DataSourcesBlock, type DataSources } from "@/components/discovery/data-sources-block";
import { LOADING, load, type Loaded } from "@/components/discovery/loaded";
import { DiscoverySubPage, SettingsCard } from "@/components/discovery/settings-layout";
import { StatusCard } from "@/components/discovery/status-rows";

/** Settings -> Discovery -> Reference data: the MAC vendor registry and the OS end-of-life dates, synced or bundled */
export default function DiscoveryReferencePage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const [sources, setSources] = useState<Loaded<DataSources>>(LOADING);
  const [version, setVersion] = useState(0);
  const reload = async () => {
    setSources(await load("/discovery/data-sources", (r: DataSources) => r));
    setVersion((v) => v + 1);
  };
  useEffect(() => { void Promise.resolve().then(reload); }, []);
  return (
    <DiscoverySubPage title={t("discovered.data.title")} help={t("discovery.referenceHelp")} testId="discovery-data">
      <SettingsCard title={t("discovered.data.title")} icon={Database} testId="discovery-data-sources">
        <DataSourcesBlock sources={sources} canEdit={canEdit} onChanged={reload} />
      </SettingsCard>
      <StatusCard pick={(m) => ["oui_sync", "os_eol_sync"].includes(m)} version={version} />
    </DiscoverySubPage>
  );
}
