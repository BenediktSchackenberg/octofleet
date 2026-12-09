"use client";

import { useEffect, useState } from "react";
import { Download, Eraser, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { DriverSetting, type DriverSettingEffective } from "@/components/driver-setting";
import { Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { apiClient } from "@/lib/api-client";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { UPDATE_COLS, availableUpdateType, isKblessKey } from "@/lib/update-tables";

/** An update's reboot marker, the same on Windows (reported by Windows Update) and Linux (estimated by
 *  the server from the package name): "Needs a reboot" / "May need a reboot", nothing otherwise */
export function UpdateRebootBadge({ behavior }: { behavior?: string | null }) {
  const { t } = useI18n();
  // state as coloured text in the row (style guide rule 5), not a badge
  if (behavior === "always") return <span className="shrink-0 text-xs"><StateText tone="warn">{t("nodes.updates.rebootBadge.always")}</StateText></span>;
  if (behavior === "can") return <span className="shrink-0 text-xs text-muted-foreground">{t("nodes.updates.rebootBadge.can")}</span>;
  return null;
}

export interface AvailableUpdate {
  kb_id: string | null;
  title: string;
  /** MSRC severity; null when Microsoft gives none (drivers, most non-security updates) */
  severity: string | null;
  category: string;
  source: string | null;
  is_reboot_required: boolean;
  /** never / always / can (may request one), as Windows reports it; null from older agents */
  reboot_behavior?: string | null;
  discovered_at: string | null;
  /** A Microsoft Defender signature update: offered several times a day, installed by Defender itself */
  definition: boolean;
  /** Approved for installation by the patch catalog (Operate -> Patches) */
  approved?: boolean;
  /** Windows Update's ID of the update (agents from 0.9.50) */
  update_id?: string | null;
  /** A newer update of the same search replaces it (decided when the search was stored): its key and title */
  superseded_by?: string | null;
  superseded_by_title?: string | null;
  /** A driver's device facts (IWindowsDriverUpdate) */
  driver?: { hardware_id: string | null; model: string | null; class: string | null; provider: string | null; ver_date: string | null } | null;
}

/** Whether drivers are excluded for the node (its setting or a client policy) and whether the list came from
 *  an "Include drivers this time" search */
export interface DriverState {
  setting: DriverSettingEffective;
  excluded_by_policy: boolean;
  excluded: boolean;
  this_time: boolean;
  /** The last search was blocked by policy (no WSUS, Windows Update access turned off) */
  blocked?: boolean;
}

/** The list, with the node's driver state from the same answer */
export type AvailableUpdateList = AvailableUpdate[] & { drivers?: DriverState | null };

/** The updates "Install updates" installs: not Defender signatures, not superseded, no drivers while they are
 *  excluded (a driver from "Include drivers this time" is installed by selecting it) */
export function installableAll(updates: AvailableUpdateList | undefined): AvailableUpdate[] {
  const excluded = updates?.drivers?.excluded === true;
  return (updates ?? []).filter((u) => u.kb_id && !u.definition && !u.superseded_by && !(excluded && u.category === "driver"));
}

/** The updates the node's last successful update search found (Windows), reloaded on `refreshKey` */
export function useAvailableUpdates(nodeId: string, refreshKey = 0): AvailableUpdateList | undefined {
  const [updates, setUpdates] = useState<AvailableUpdateList | undefined>(undefined);
  useEffect(() => {
    apiClient.get<{ updates?: AvailableUpdate[]; drivers?: DriverState | null }>(`/patches/available/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((res) => setUpdates(Object.assign([...(res?.updates ?? [])], { drivers: res?.drivers ?? null })))
      .catch(() => setUpdates([]));
  }, [nodeId, refreshKey]);
  return updates;
}

/** Pending updates that need attention: without Defender signature updates and superseded ones */
export function relevantUpdateCount(updates: AvailableUpdate[] | undefined): number {
  return (updates ?? []).filter((u) => !u.definition && !u.superseded_by).length;
}

/** "Clear drivers": removes the node's listed driver updates (an unfinished installation keeps its rows) */
function ClearDrivers({ nodeUuid, count, onCleared }: { nodeUuid: string; count: number; onCleared?: () => void }) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  return (
    <Button variant="outline" size="sm" disabled={busy} data-testid="clear-drivers" title={t("nodes.updates.drivers.clearHint")}
      onClick={async () => {
        setBusy(true);
        try {
          await apiClient.post(`/patches/available/${encodeURIComponent(nodeUuid)}/clear-drivers`, {});
          onCleared?.();
        } finally {
          setBusy(false);
        }
      }}>
      {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Eraser aria-hidden="true" />}
      {t("nodes.updates.drivers.clear", { count })}
    </Button>
  );
}

/** The Windows node's available (pending) updates from its last update search */
export function AvailableUpdates({ updates, selected, onSelectedChange, actions, installing, nodeUuid, canEditSetting = false,
  canClearDrivers = false, onDriversChanged }: {
  updates: AvailableUpdateList | undefined;
  /** KB IDs selected for "Install selected"; without onSelectedChange there are no checkboxes */
  selected?: string[];
  onSelectedChange?: (kbIds: string[]) => void;
  /** Buttons in the header (search, install) */
  actions?: React.ReactNode;
  /** What the node's open installations install (KB IDs): those rows say "Installing" */
  installing?: { all: boolean; items: Set<string> };
  /** The node's UUID: its "Include driver updates" line and "Clear drivers" */
  nodeUuid?: string;
  /** packages:write: the node's driver setting can be changed here */
  canEditSetting?: boolean;
  /** packages:deploy: "Clear drivers" */
  canClearDrivers?: boolean;
  /** The driver setting changed or drivers were cleared: reload the list */
  onDriversChanged?: () => void;
}) {
  const { t } = useI18n();
  // Superseded updates (a newer one of the same search replaces them) are hidden, as Windows Update and WSUS
  // offer only the newest; "Show superseded" lists them, marked
  const [showSuperseded, setShowSuperseded] = useState(false);
  if (updates === undefined) return null;
  const superseded = updates.filter((u) => u.superseded_by);
  const current = updates.filter((u) => !u.superseded_by);
  // shown: each superseded update right below the one that replaces it (not where the search listed it)
  const shown = showSuperseded ? [
    ...current.flatMap((u) => [u, ...superseded.filter((s) => u.kb_id && s.superseded_by === u.kb_id)]),
    ...superseded.filter((s) => !current.some((u) => u.kb_id && u.kb_id === s.superseded_by)),
  ] : current;
  // a superseded update is not selected: the newer one is what to install
  const selectable = shown.filter((u) => !u.superseded_by).map((u) => u.kb_id).filter((kb): kb is string => !!kb);
  const chosen = selected ?? [];
  const definitions = current.filter((u) => u.definition).length;
  const drivers = updates.drivers;
  const driverRows = updates.filter((u) => u.category === "driver");
  // "Clear drivers": only when drivers are listed although the setting or a policy excludes them
  const clear = canClearDrivers && nodeUuid && drivers?.excluded && driverRows.length > 0
    ? <ClearDrivers nodeUuid={nodeUuid} count={driverRows.length} onCleared={onDriversChanged} /> : null;
  return (
    <Section title={(definitions > 0
      // the same numbers as the search line and the tab: updates that need attention, Defender signatures apart
      ? t(definitions === 1 ? "nodeDetail.availableUpdatesWithDefinitionsOne" : "nodeDetail.availableUpdatesWithDefinitions",
        { count: relevantUpdateCount(updates), definitions })
      : t("nodeDetail.availableUpdates", { count: relevantUpdateCount(updates) }))} icon={Download}
      action={clear ? <div className="flex flex-wrap items-center gap-2">{clear}{actions}</div> : actions} testId="available-updates">
        {nodeUuid && drivers && (
          <div className="mb-2 space-y-0.5">
            <DriverSetting level="node" id={nodeUuid} canEdit={canEditSetting} onChanged={onDriversChanged} compact
              policyExcludes={drivers.excluded_by_policy} />
            {drivers.this_time && driverRows.length > 0 && (
              <p className="text-xs text-muted-foreground" data-testid="drivers-this-time">{t("nodes.updates.drivers.thisTime")}</p>
            )}
          </div>
        )}
        {updates.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("nodeDetail.availableUpdatesNone")}</p>
        ) : (
          <Table className="table-fixed">
            <TableHeader>
              <TableRow>
                <TableHead className={UPDATE_COLS.select}>
                  {onSelectedChange && (
                    <Checkbox aria-label={t("nodes.updates.selectAll")}
                      checked={chosen.length > 0 && chosen.length === selectable.length}
                      onCheckedChange={(checked) => onSelectedChange(checked ? selectable : [])} />
                  )}
                </TableHead>
                <TableHead className={UPDATE_COLS.kb}>KB{/* i18n-ignore */}</TableHead>
                <TableHead>{t("nodeDetail.title")}</TableHead>
                <TableHead className={UPDATE_COLS.type}>{t("nodeDetail.type")}</TableHead>
                <TableHead className={UPDATE_COLS.date}>{t("nodeDetail.availableUpdateFound")}</TableHead>
                <TableHead className={UPDATE_COLS.status}>{t("nodeDetail.availableUpdateSeverity")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((u, i) => (
                <TableRow key={`${u.kb_id ?? ""}-${i}`} data-superseded={u.superseded_by ? "true" : undefined}
                  className={u.superseded_by ? "text-muted-foreground" : undefined}>
                  {(
                    <TableCell>
                      {onSelectedChange && u.kb_id && !u.superseded_by && (
                        <Checkbox aria-label={t("nodes.updates.selectPackage", { name: isKblessKey(u.kb_id) ? u.title : u.kb_id })}
                          checked={chosen.includes(u.kb_id)}
                          onCheckedChange={(checked) => onSelectedChange(checked
                            ? [...chosen.filter((kb) => kb !== u.kb_id), u.kb_id!] : chosen.filter((kb) => kb !== u.kb_id))} />
                      )}
                    </TableCell>
                  )}
                  <TableCell className="font-mono">
                    {/* an update without a KB: its key is no KB (and wider than the column) - "-", the ID as hover text */}
                    {u.kb_id && !isKblessKey(u.kb_id) ? u.kb_id
                      : <span data-testid="kb-none" className="text-muted-foreground" title={u.update_id ?? u.kb_id ?? undefined}>-</span>}
                  </TableCell>
                  <TableCell>
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="min-w-0">
                        <span className="block truncate" title={[u.title, u.driver?.model, u.driver?.hardware_id, u.driver?.ver_date].filter(Boolean).join("\n")}>{u.title}</span>
                        {/* a driver's device: two equal titles are two devices (shown, not only on hover) */}
                        {u.category === "driver" && u.driver?.model && (
                          <span className="block truncate text-xs text-muted-foreground" data-testid="update-device">{u.driver.model}</span>
                        )}
                        {/* the newer update of the same search, on its own line: the title stays readable */}
                        {u.superseded_by && (
                          <span className="block truncate text-xs" data-testid="update-superseded">
                            {t("nodes.updates.supersededBy", { title: u.superseded_by_title ?? u.superseded_by })}
                          </span>
                        )}
                      </span>
                      {u.definition && <span className="shrink-0 text-xs text-muted-foreground">{t("nodeDetail.definitionUpdate")}</span>}
                      <UpdateRebootBadge behavior={u.is_reboot_required ? "always" : u.reboot_behavior} />
                      {u.kb_id && installing && (installing.items.has(u.kb_id) || (installing.all && !u.definition)) && (
                        <span className="shrink-0 text-xs text-muted-foreground" data-testid="update-installing">{t("nodes.updates.rowInstalling")}</span>
                      )}
                    </div>
                  </TableCell>
                  <TableCell>
                    {/* the driver's class (Firmware, Display, Extension, ...) as Windows names it; a long one
                        (AudioProcessingObject) is cut, not run into the next column - in full on hover */}
                    <div className="truncate" data-testid="update-type"
                      title={u.driver?.class ? `${t(`nodeDetail.installedUpdateType.${availableUpdateType(u)}`)} · ${u.driver.class}` : undefined}>
                      {t(`nodeDetail.installedUpdateType.${availableUpdateType(u)}`)}
                      {u.driver?.class && <span className="text-muted-foreground"> · {u.driver.class}</span>}
                    </div>
                  </TableCell>
                  <TableCell>{formatDate(u.discovered_at)}</TableCell>
                  <TableCell>
                    {u.severity
                      ? <StateText tone={u.severity === "critical" || u.severity === "important" ? "bad" : undefined}>{u.severity}</StateText>
                      : <span className="text-muted-foreground">-</span>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {superseded.length > 0 && (
          <button type="button" className="mt-2 text-xs text-primary hover:underline" data-testid="show-superseded"
            onClick={() => setShowSuperseded((v) => !v)}>
            {t(showSuperseded ? "nodes.updates.hideSuperseded" : "nodes.updates.showSuperseded", { count: superseded.length })}
          </button>
        )}
    </Section>
  );
}
