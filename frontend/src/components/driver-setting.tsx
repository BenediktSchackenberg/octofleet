"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { StateText } from "@/components/ui/facts";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";

/** "Include driver updates" as it applies to a node (backend/update_settings.py): node > group > fleet > default */
export interface DriverSettingEffective {
  include_drivers: boolean;
  source: "node" | "group" | "fleet" | "default";
  group: { id: string; name: string | null } | null;
}

type Level = "fleet" | "group" | "node";
type Choice = "inherit" | "on" | "off";

const toChoice = (v: boolean | null | undefined): Choice => (v === true ? "on" : v === false ? "off" : "inherit");
const fromChoice = (c: Choice): boolean | null => (c === "on" ? true : c === "off" ? false : null);

function url(level: Level, id?: string) {
  if (level === "fleet") return "/patches/update-settings";
  return `/patches/update-settings/${level === "group" ? "groups" : "nodes"}/${encodeURIComponent(id ?? "")}`;
}

/** The effective value in words with where it comes from: "Excluded - by group Workstations". `policyExcludes`:
 *  the node's last search found a client policy that excludes drivers - said after "Included", which the
 *  setting alone would claim */
export function DriverSettingText({ effective, policyExcludes = false, wsusOffersNone = false }: {
  effective: DriverSettingEffective; policyExcludes?: boolean;
  /** The last WSUS search included drivers and WSUS offered none: "Included - default - WSUS offers none; drivers
   *  come from Microsoft Update" (how to search them there on hover) */
  wsusOffersNone?: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`driverSetting.${key}`, vars);
  return (
    <span data-testid="driver-setting-effective" data-include={effective.include_drivers ? "true" : "false"}>
      <StateText tone={effective.include_drivers ? undefined : "warn"}>{d(effective.include_drivers ? "included" : "excluded")}</StateText>
      <span className="text-muted-foreground">
        {" - "}
        {effective.source === "group" && effective.group
          ? <>{d("byGroupPrefix")} <Link href={`/groups/${effective.group.id}`} className="text-primary hover:underline">{effective.group.name ?? effective.group.id}</Link></>
          : d(`source.${effective.source}`)}
      </span>
      {effective.include_drivers && policyExcludes && (
        <span data-testid="driver-setting-policy">{" - "}<StateText tone="warn">{d("policyExcludes")}</StateText></span>
      )}
      {wsusOffersNone && !(effective.include_drivers && policyExcludes) && (
        <span className="text-muted-foreground" data-testid="driver-setting-wsus-none" title={d("wsusOffersNoneHint")}>{" - "}{d("wsusOffersNone")}</span>
      )}
    </span>
  );
}

/**
 * "Include driver updates" on one level: the fleet default (Fleet updates page), a group (group page) or a
 * node (its Updates tab, with the effective value and its source). Off: scheduled searches list no drivers and
 * no bulk or scheduled installation installs one; a manual "Include drivers this time" search on one node may.
 * `canEdit`: packages:write. `onChanged` after a change (the node page reloads its list).
 */
export function DriverSetting({ level, id, canEdit, onChanged, compact = false, policyExcludes = false, wsusOffersNone = false }: {
  level: Level; id?: string; canEdit: boolean; onChanged?: () => void; compact?: boolean; policyExcludes?: boolean;
  wsusOffersNone?: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string, vars?: Record<string, string | number>) => t(`driverSetting.${key}`, vars);
  const [value, setValue] = useState<boolean | null | undefined>(undefined);
  const [effective, setEffective] = useState<DriverSettingEffective | null>(null);
  const [inherited, setInherited] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (level !== "fleet" && !id) return;
    apiClient.get<{ include_drivers: boolean | null; effective?: DriverSettingEffective; fleet?: boolean; default?: boolean }>(
      url(level, id), { showErrorToast: false })
      .then((res) => {
        setValue(res?.include_drivers ?? null);
        setEffective(res?.effective ?? null);
        setInherited(res?.fleet ?? res?.default ?? null);
      })
      .catch(() => setValue(undefined));
  }, [level, id]);

  if (value === undefined) return null;

  async function change(choice: Choice) {
    setSaving(true);
    try {
      const res = await apiClient.put<{ include_drivers: boolean | null; effective?: DriverSettingEffective }>(
        url(level, id), { include_drivers: fromChoice(choice) });
      setValue(res?.include_drivers ?? null);
      if (res?.effective) setEffective(res.effective);
      onChanged?.();
    } finally {
      setSaving(false);
    }
  }

  const inheritLabel = level === "fleet" ? d("defaultIncluded")
    : level === "group" ? d("inheritFleet", { value: d(inherited === false ? "excluded" : "included") }) : d("inherit");
  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-sm ${compact ? "" : "py-1.5"}`} data-testid={`driver-setting-${level}`}>
      <span className="text-muted-foreground">{d(level === "fleet" ? "labelFleet" : "label")}</span>
      {effective && <DriverSettingText effective={effective} policyExcludes={policyExcludes} wsusOffersNone={wsusOffersNone} />}
      {canEdit ? (
        <Select value={toChoice(value)} onValueChange={(v) => void change(v as Choice)} disabled={saving}>
          <SelectTrigger className="h-8 w-auto min-w-[11rem]" aria-label={d("change")} data-testid={`driver-setting-${level}-select`}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="inherit">{inheritLabel}</SelectItem>
            <SelectItem value="on">{d("include")}</SelectItem>
            <SelectItem value="off">{d("exclude")}</SelectItem>
          </SelectContent>
        </Select>
      ) : !effective && (
        <span>{value === null ? inheritLabel : d(value ? "include" : "exclude")}</span>
      )}
      {level === "node" && (
        // where "Inherit" takes the value from: the group's and the fleet's setting, one click away
        <span className="text-muted-foreground" data-testid="driver-setting-where">
          {d("whereGroup")}{" "}
          <Link href={effective?.group ? `/groups/${effective.group.id}` : "/groups"} className="text-primary hover:underline">
            {effective?.group ? (effective.group.name ?? effective.group.id) : d("groupsPage")}
          </Link>
          {" · "}{d("whereFleet")}{" "}
          <Link href="/patches/updates" className="text-primary hover:underline">{d("fleetPage")}</Link>
        </span>
      )}
    </div>
  );
}
