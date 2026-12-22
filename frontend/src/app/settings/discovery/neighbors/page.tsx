"use client";

import { useEffect, useState } from "react";
import { Filter, Users } from "lucide-react";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { RefreshButton } from "@/components/ui/busy-button";
import { NeighborSettingsBlock } from "@/components/discovery/neighbor-settings-block";
import { LOADING, LoadedList, load, type Loaded } from "@/components/discovery/loaded";
import { DiscoverySubPage, SettingsCard } from "@/components/discovery/settings-layout";
import { StatusCard } from "@/components/discovery/status-rows";

type Group = { id: string; name: string };

/** Settings -> Discovery -> Passive neighbor discovery: the groups whose agents report, and the interfaces to skip */
export default function DiscoveryNeighborsPage() {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`discovery.${key}`, vars);
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("discovery:manage");
  const [groups, setGroups] = useState<Loaded<Group[]>>(LOADING);
  const [enabled, setEnabled] = useState<string[]>([]);
  const [version, setVersion] = useState(0);
  const loadAll = async () => {
    const [grp, policy] = await Promise.all([
      load("/groups", (r: { groups: Group[] }) => r.groups),
      load("/discovery/neighbor-groups", (r: { groupIds: string[] }) => r.groupIds),
    ]);
    // the group list is only usable with the policy that says which groups are on
    setGroups(policy.error !== null ? { data: null, error: policy.error } : grp);
    if (policy.data) setEnabled(policy.data);
    setVersion((v) => v + 1);
    return grp.error === null && policy.error === null;
  };
  const reload = async () => { await loadAll(); };
  useEffect(() => { void Promise.resolve().then(loadAll); }, []);
  const setPolicy = async (groupId: string, on: boolean) => {
    if (await apiClient.put(`/discovery/neighbor-groups/${groupId}?enabled=${on}`, {})) await reload();
  };

  return (
    <DiscoverySubPage title={d("passive")} help={d("passiveNote")} testId="discovery-neighbors"
      actions={<RefreshButton onRefresh={loadAll} label={d("refresh")} />}>
      <SettingsCard title={d("neighborGroups")} icon={Users} testId="discovery-neighbor-groups">
        <LoadedList list={groups} empty={d("noGroups")} testId="discovery-groups">{(items) => (
          <div className="grid gap-x-8 gap-y-2 sm:grid-cols-2 xl:grid-cols-3">
            {items.map((group) => (
              <label key={group.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" disabled={!canEdit} checked={enabled.includes(group.id)}
                  onChange={(e) => void setPolicy(group.id, e.target.checked)} />{group.name}
              </label>
            ))}
          </div>
        )}</LoadedList>
      </SettingsCard>
      <SettingsCard title={d("skipInterfaces")} icon={Filter} testId="discovery-neighbor-filter">
        <NeighborSettingsBlock canEdit={canEdit} bare />
      </SettingsCard>
      <StatusCard pick={(m) => ["neighbor", "neighbor_ptr"].includes(m)} version={version} />
    </DiscoverySubPage>
  );
}
