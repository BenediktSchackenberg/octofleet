"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { PageHeader } from "@/components/ui/PageHeader";
import { HostKeysCounts, TrustedHostKeys, useHostKeysSummary } from "@/components/discovery/host-keys-block";
import { KnownHostsImport } from "@/components/discovery/known-hosts-block";

/**
 * Settings -> Discovery -> Trusted host keys: every SSH host key decision - approved by hand in a push job, imported
 * known_hosts lines, host CAs, revoked keys - searchable and paged; Forget, Revoke and Import known_hosts.
 */
export default function TrustedHostKeysPage() {
  const { t } = useI18n();
  const k = (key: string, vars?: Record<string, string | number>) => t(`discovery.hostKeys.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("nodes:push");
  const [version, setVersion] = useState(0);
  const changed = () => setVersion((v) => v + 1);
  const summary = useHostKeysSummary(version);

  return (
    <div className="space-y-6 p-6" data-testid="discovery-host-keys-page">
      <div>
        <Link href="/settings/discovery" className="mb-2 flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("discovery.settingsTitle")}</Link>
        <PageHeader title={k("title")} description={k("description")} />
      </div>
      {summary && <p className="text-sm text-muted-foreground"><HostKeysCounts summary={summary} /></p>}
      <TrustedHostKeys canEdit={canEdit} version={version} onChanged={changed} />
      <section className="space-y-3 border-t pt-6" aria-labelledby="discovery-known-hosts-heading">
        <h2 id="discovery-known-hosts-heading" className="text-base font-semibold">{t("discovery.knownHosts.import")}</h2>
        <KnownHostsImport canEdit={canEdit} onImported={changed} />
      </section>
    </div>
  );
}
