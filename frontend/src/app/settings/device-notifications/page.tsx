"use client";
import { useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { BellRing, Users } from "lucide-react";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";
import { GroupOverrideList, type GroupOverride } from "@/components/device-notification-settings";
import { DeviceNotificationSection } from "@/components/device-notification-section";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";

/**
 * Admin -> Settings -> Device notifications: what the agent shows the signed-on user (the restart notice,
 * "Updates installed", screen sharing) and how long a restart may be postponed - the fleet default (one line while
 * notifications are off, the table when they are on or opened), and the groups with their own settings as an
 * overview, each linking to its group page where they are set (#device-notifications). An older link
 * ?group=<id> moves to that group page. A node's own values and what is in effect for it are on the node page
 * (Updates -> Device notifications).
 */
export default function DeviceNotificationsPage() {
  const { t } = useI18n();
  const { token, hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const router = useRouter();
  const group = useSearchParams().get("group");
  const [overrides, setOverrides] = useState<GroupOverride[] | null>(null);

  // the group's settings moved to its page: old links (bookmarks, other pages) go there
  useEffect(() => {
    if (group) router.replace(`/groups/${encodeURIComponent(group)}#device-notifications`);
  }, [group, router]);

  const loadOverrides = useCallback(() => {
    apiClient.request<{ groups: GroupOverride[] }>("/settings/device-notifications/groups", { showErrorToast: false })
      .then((res) => { if (res.ok && res.data) setOverrides(res.data.groups); });
  }, []);

  useEffect(() => {
    if (token && !group) loadOverrides();
  }, [token, group, loadOverrides]);

  if (group) return null;
  return (
    <div className="p-6 space-y-14">
      <div>
        <BackToSettings />
        <PageHeader title={t("deviceNotifications.title")} description={t("deviceNotifications.subtitle")} />
      </div>

      <Section title={t("deviceNotifications.fleetTitle")} icon={BellRing} testId="dn-fleet">
        <DeviceNotificationSection scope="fleet" canEdit={canEdit} />
      </Section>

      <Section title={t("deviceNotifications.groups.title")} icon={Users} testId="dn-groups">
        <div className="space-y-4 text-sm">
          <p className="text-muted-foreground">{t("deviceNotifications.groups.hint")} {t("deviceNotifications.groups.where")}</p>
          {overrides === null ? <p className="text-muted-foreground">{t("common.loading")}</p> : <GroupOverrideList groups={overrides} />}
        </div>
      </Section>
    </div>
  );
}
