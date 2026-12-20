"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { BellRing, Users } from "lucide-react";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";
import { SearchSelect, groupOptions } from "@/components/search-select";
import { DeviceNotificationSettings, GroupOverrideList, type GroupOverride } from "@/components/device-notification-settings";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";

interface GroupRow { id: string; name: string; parent_id: string | null; color?: string | null }

/**
 * Admin -> Settings -> Device notifications: what the agent shows the signed-on user (the restart notice,
 * "Updates installed", screen sharing) and how long a restart may be postponed - the fleet default, and the
 * groups that override it (?group=<id> opens one). A node's own value and what is in effect for it are on the
 * node page (Updates -> Device notifications).
 */
export default function DeviceNotificationsPage() {
  const { t } = useI18n();
  const { token, hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const selected = params.get("group");
  const [overrides, setOverrides] = useState<GroupOverride[]>([]);
  const [groups, setGroups] = useState<GroupRow[] | null>(null); // null while they load
  const groupChoices = useMemo(() => groupOptions(groups ?? []), [groups]);

  const loadOverrides = useCallback(() => {
    apiClient.request<{ groups: GroupOverride[] }>("/settings/device-notifications/groups", { showErrorToast: false })
      .then((res) => { if (res.ok && res.data) setOverrides(res.data.groups); });
  }, []);

  useEffect(() => {
    if (!token) return;
    loadOverrides();
    apiClient.get<{ groups: GroupRow[] }>("/groups", { showErrorToast: false }).then((g) => setGroups(g?.groups ?? []));
  }, [token, loadOverrides]);

  function select(id: string) {
    const next = new URLSearchParams(params.toString());
    if (id) next.set("group", id); else next.delete("group");
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  }

  const selectedName = groupChoices.find((g) => g.id === selected)?.label ?? overrides.find((g) => g.id === selected)?.name;
  return (
    <div className="p-6 space-y-14">
      <div>
        <BackToSettings />
        <PageHeader title={t("deviceNotifications.title")} description={t("deviceNotifications.subtitle")} />
      </div>

      <Section title={t("deviceNotifications.fleetTitle")} icon={BellRing} testId="dn-fleet">
        <DeviceNotificationSettings scope="fleet" url="/settings/device-notifications" canEdit={canEdit} />
      </Section>

      <Section title={t("deviceNotifications.groups.title")} icon={Users} testId="dn-groups">
        <div className="space-y-4 text-sm">
          <p className="text-muted-foreground">{t("deviceNotifications.groups.hint")}</p>
          <GroupOverrideList groups={overrides} selected={selected} onSelect={select} />
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{t("deviceNotifications.groups.pick")}</span>
            <div className="w-80 max-w-full">
              <SearchSelect options={groupChoices} value={selected} onChange={(id) => select(id ?? "")}
                label={t("deviceNotifications.groups.pick")} placeholder={t("searchSelect.placeholderGroup")}
                emptyText={groups ? undefined : t("common.loading")} />
            </div>
          </div>
          {selected && (
            <div className="mt-10 space-y-3">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {t("deviceNotifications.groups.editing", { name: selectedName ?? selected })}
              </h3>
              <DeviceNotificationSettings key={selected} scope="group" canEdit={canEdit}
                url={`/settings/device-notifications/groups/${selected}`} onSaved={loadOverrides} />
            </div>
          )}
        </div>
      </Section>
    </div>
  );
}
