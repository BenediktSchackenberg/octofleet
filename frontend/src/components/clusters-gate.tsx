"use client";

import Link from "next/link";
import { Network } from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { PageHeader } from "@/components/ui/PageHeader";
import { CLUSTER_SETTING_PATH, useClusterSetting } from "@/lib/cluster-setting";

/** Fleet -> Clusters and a cluster's page: with Settings -> Failover clusters set to Off they say so (admins get the link
 *  to the setting) instead of the page. While the setting loads nothing is shown; when it cannot be read the page is. */
export function ClustersGate({ children }: { children: React.ReactNode }) {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const { setting, loaded } = useClusterSetting();
  if (!loaded) return null;
  if (setting?.mode !== "off") return <>{children}</>;
  return (
    <div className="p-6 space-y-6" data-testid="clusters-off">
      <PageHeader title={t("clusters.title")} />
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Network className="h-4 w-4 shrink-0" aria-hidden="true" />
        {t("clusterSetting.offNotice")}
        {hasPermission("settings:write") && (
          <Link href={CLUSTER_SETTING_PATH} className="text-primary hover:underline">{t("clusterSetting.openSetting")}</Link>
        )}
      </p>
    </div>
  );
}
