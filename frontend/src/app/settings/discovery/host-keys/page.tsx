"use client";

import { useState } from "react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { HostKeysCounts, TrustedHostKeys, useHostKeysSummary } from "@/components/discovery/host-keys-block";
import { KnownHostsImport } from "@/components/discovery/known-hosts-block";
import { DiscoverySubPage, SettingsCard } from "@/components/discovery/settings-layout";

/**
 * Settings -> Discovery -> Trusted host keys: every SSH host key decision - approved by hand in a push job, imported
 * known_hosts lines, host CAs, revoked keys - searchable and paged; Forget, Revoke and Import known_hosts.
 */
export default function TrustedHostKeysPage() {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:push");
  const [version, setVersion] = useState(0);
  const changed = () => setVersion((v) => v + 1);
  const summary = useHostKeysSummary(version);

  return (
    <DiscoverySubPage title={k("title")} help={k("description")} testId="discovery-host-keys-page">
      {summary && <p className="text-sm text-muted-foreground"><HostKeysCounts summary={summary} /></p>}
      <TrustedHostKeys canEdit={canEdit} version={version} onChanged={changed} />
      <SettingsCard id="discovery-known-hosts-import" title={t("discovery.knownHosts.import")} testId="discovery-known-hosts-import-card">
        <KnownHostsImport canEdit={canEdit} onImported={changed} />
      </SettingsCard>
    </DiscoverySubPage>
  );
}
