"use client";

import { useEffect, useState } from "react";
import { ChevronRight, Download, Eraser, Loader2 } from "lucide-react";
import { Checkbox } from "@/components/ui/checkbox";
import { DriverSetting, type DriverSettingEffective } from "@/components/driver-setting";
import { Section, StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { apiClient } from "@/lib/api-client";
import { formatDate, formatLocalDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { UPDATE_COLS, availableUpdateType, isKblessKey } from "@/lib/update-tables";
import { BusyButton } from "@/components/ui/busy-button";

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
  /** Installed, only the node's restart is missing: the search still lists it, nothing installs it again */
  awaiting_restart?: boolean;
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
  /** The last WSUS search included drivers and WSUS offered none (drivers come from Microsoft Update) */
  wsus_offers_none?: boolean;
  /** "Turn off access to all Windows Update features" is set (the last search was blocked, pinned to WSUS or made
   *  despite it): the search offers "Ignore the Windows Update policy" */
  access_policy?: boolean;
  /** The last search was made despite that policy ("Ignore the Windows Update policy") */
  policy_overridden?: boolean;
}

/** An update Microsoft Update offers that WSUS does not offer the node (detection only) */
export interface ComparisonUpdate {
  kb_id: string;
  title: string;
  severity: string | null;
  category: string;
  update_id: string | null;
  release_date: string | null;
  reboot_behavior?: string | null;
  driver?: { class: string | null; model: string | null } | null;
  /** Approved for installation by the patch catalog (as in the node's list) */
  approved?: boolean;
}

/** The last "Also search Microsoft Update (ignores WSUS)" search; null without one */
export interface UpdateComparison {
  searched_at: string;
  status: "succeeded" | "partial" | "failed";
  /** Why it failed: not_wsus, blocked_by_policy, no_connection, proxy, server_error, tls, registration_failed, time_limit,
   * previous_still_running, install_running, error */
  reason: string | null;
  error: string | null;
  /** Made with "Ignore the Windows Update policy": an installation from it ignores the access policy too (the server passes it on) */
  policy_overridden?: boolean;
  /** Whether the node's agent reports that it installs from Microsoft Update (older ones ignore the source) */
  install?: { supported: boolean;
    /** ... and that it installs updates ticked in both lists in one job */
    combined?: boolean } | null;
  updates: ComparisonUpdate[];
}

/** The comparison's updates that can be picked for "Install from Microsoft Update": they need an update ID */
export function pickableComparison(comparison: UpdateComparison | null | undefined): ComparisonUpdate[] {
  return (comparison?.status === "failed" ? [] : comparison?.updates ?? []).filter((u) => !!u.update_id);
}

/** Picking from the comparison: the ticked keys - "Install selected" of the list (UpdateActions) counts and installs
 *  them with the list's */
export interface ComparisonPicking {
  selected: string[];
  onSelectedChange: (kbIds: string[]) => void;
}

/** The list, with the node's driver state and the last comparison search from the same answer */
export type AvailableUpdateList = AvailableUpdate[] & { drivers?: DriverState | null; comparison?: UpdateComparison | null;
  /** mu_search: the agent searches Microsoft Update on request (agent_capabilities.can_search_microsoft_update);
   *  install_ignore_policy: a manual installation can ignore the policy too */
  agent?: { mu_search?: boolean; install_ignore_policy?: boolean } | null;
  /** Windows waits for a restart (null: not known) */
  restartPending?: boolean | null };

/** The updates "Install updates" installs: not Defender signatures, not superseded, none that is installed and only waits
 *  for the restart, no drivers while they are
 *  excluded (a driver from "Include drivers this time" is installed by selecting it) */
export function installableAll(updates: AvailableUpdateList | undefined): AvailableUpdate[] {
  const excluded = updates?.drivers?.excluded === true;
  return (updates ?? []).filter((u) => u.kb_id && !u.definition && !u.superseded_by && !u.awaiting_restart && !(excluded && u.category === "driver"));
}

/** The updates the node's last successful update search found (Windows), reloaded on `refreshKey` */
export function useAvailableUpdates(nodeId: string, refreshKey = 0): AvailableUpdateList | undefined {
  const [updates, setUpdates] = useState<AvailableUpdateList | undefined>(undefined);
  useEffect(() => {
    apiClient.get<{ updates?: AvailableUpdate[]; drivers?: DriverState | null; comparison?: UpdateComparison | null; agent?: { mu_search?: boolean; install_ignore_policy?: boolean } | null; restart_pending?: boolean | null }>(
      `/patches/available/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((res) => setUpdates(Object.assign([...(res?.updates ?? [])], { drivers: res?.drivers ?? null, comparison: res?.comparison ?? null, agent: res?.agent ?? null,
        restartPending: res?.restart_pending ?? null })))
      .catch(() => setUpdates([]));
  }, [nodeId, refreshKey]);
  return updates;
}

/** Pending updates that need attention: without Defender signature updates, superseded ones and those that only wait for the
 *  restart (the node's header says that) */
export function relevantUpdateCount(updates: AvailableUpdate[] | undefined): number {
  return (updates ?? []).filter((u) => !u.definition && !u.superseded_by && !u.awaiting_restart).length;
}

/** "Clear drivers": removes the node's listed driver updates (an unfinished installation keeps its rows) */
function ClearDrivers({ nodeUuid, count, onCleared }: { nodeUuid: string; count: number; onCleared?: () => void }) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  return (
    <BusyButton variant="outline" size="sm" disabled={busy} data-testid="clear-drivers" title={t("nodes.updates.drivers.clearHint")}
      onAction={async () => {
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
    </BusyButton>
  );
}

const COMPARE_REASONS = ["not_wsus", "blocked_by_policy", "no_connection", "proxy", "server_error", "tls", "registration_failed",
  "time_limit", "previous_still_running", "install_running", "error"];

/** Q4: the Windows Update code in the agent's error text ("0x80244022: ..."), shown with the reason - "-" without one */
export function compareErrorCode(error: string | null | undefined): string {
  return /0x[0-9A-Fa-f]{8}/.exec(error ?? "")?.[0]?.toUpperCase().replace("0X", "0x") ?? "-";
}

/**
 * What a Microsoft Update search found beyond WSUS: one collapsed block below the list, closed by default -
 * never mixed into it. With `picking` (who may install): checkboxes - the ticked updates are installed from Microsoft
 * Update on this node only by the list's "Install selected" (one button for both lists, UpdateActions); disabled
 * with "needs agent <version> or later" for agents that cannot do it. Not shown
 * without a comparison search; a failed or empty one is one line.
 */
export function NotOfferedByWsus({ comparison, picking }: { comparison: UpdateComparison | null | undefined; picking?: ComparisonPicking }) {
  const { t } = useI18n();
  if (!comparison) return null;
  const date = formatDate(comparison.searched_at);
  if (comparison.status === "failed") {
    const reason = COMPARE_REASONS.includes(comparison.reason ?? "") ? comparison.reason! : "error";
    return (
      <p className="mt-10 text-sm text-muted-foreground" data-testid="not-offered-by-wsus-failed" title={comparison.error ?? undefined}>
        {t("nodes.updates.compare.failed", { date, reason: t(`nodes.updates.compare.reason.${reason}`, { code: compareErrorCode(comparison.error) }) })}
      </p>
    );
  }
  if (comparison.updates.length === 0) {
    return <p className="mt-10 text-sm text-muted-foreground" data-testid="not-offered-by-wsus-none">{t("nodes.updates.compare.none", { date })}</p>;
  }
  const supported = comparison.install?.supported === true;
  const pickable = pickableComparison(comparison).map((u) => u.kb_id);
  const chosen = (picking?.selected ?? []).filter((kb) => pickable.includes(kb));
  const needsAgent = !supported && comparison.install ? t("nodes.updates.muInstall.needsAgent") : undefined;
  return (
    <details className="group mt-10" data-testid="not-offered-by-wsus">
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-2 text-sm font-semibold [&::-webkit-details-marker]:hidden">
        <ChevronRight className="h-4 w-4 text-muted-foreground transition-transform group-open:rotate-90" aria-hidden="true" />
        {t("nodes.updates.compare.title", { count: comparison.updates.length, date })}
        {picking && (needsAgent || chosen.length > 0) && (
          <span className="ml-auto text-xs font-normal text-muted-foreground"
            data-testid={needsAgent ? "mu-install-needs-agent" : "mu-ticked"}>
            {needsAgent ?? t("nodes.updates.muInstall.ticked", { count: chosen.length })}
          </span>
        )}
      </summary>
      <p className="mt-2 text-xs text-muted-foreground">{t("nodes.updates.compare.note")}</p>
      <Table className="mt-2 table-fixed">
        <TableHeader>
          <TableRow>
            {picking && (
              <TableHead className={UPDATE_COLS.select}>
                <Checkbox aria-label={t("nodes.updates.muInstall.selectAll")} disabled={!supported || pickable.length === 0}
                  title={needsAgent} data-testid="mu-select-all"
                  checked={chosen.length > 0 && chosen.length === pickable.length}
                  onCheckedChange={(checked) => picking.onSelectedChange(checked ? pickable : [])} />
              </TableHead>
            )}
            <TableHead className={UPDATE_COLS.kb}>KB{/* i18n-ignore */}</TableHead>
            <TableHead>{t("nodeDetail.title")}</TableHead>
            <TableHead className={UPDATE_COLS.type}>{t("nodeDetail.type")}</TableHead>
            <TableHead className={UPDATE_COLS.date}>{t("nodes.updates.compare.released")}</TableHead>
            <TableHead className={UPDATE_COLS.status}>{t("nodeDetail.availableUpdateSeverity")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {comparison.updates.map((u, i) => (
            <TableRow key={`${u.update_id ?? u.kb_id}-${i}`} data-testid="mu-row">
              {picking && (
                <TableCell>
                  <Checkbox aria-label={t("nodes.updates.muInstall.select", { name: isKblessKey(u.kb_id) ? u.title : u.kb_id })}
                    disabled={!supported || !u.update_id} title={needsAgent ?? (!u.update_id ? t("nodes.updates.muInstall.noId") : undefined)}
                    checked={chosen.includes(u.kb_id)}
                    onCheckedChange={(checked) => picking.onSelectedChange(checked
                      ? [...chosen.filter((kb) => kb !== u.kb_id), u.kb_id] : chosen.filter((kb) => kb !== u.kb_id))} />
                </TableCell>
              )}
              <TableCell className="font-mono">
                {!isKblessKey(u.kb_id) ? u.kb_id
                  : <span className="text-muted-foreground" title={u.update_id ?? u.kb_id}>-</span>}
              </TableCell>
              <TableCell>
                <span className="block truncate" title={[u.title, u.driver?.model].filter(Boolean).join("\n")}>{u.title}</span>
              </TableCell>
              <TableCell>
                <div className="truncate">
                  {t(`nodeDetail.installedUpdateType.${availableUpdateType(u)}`)}
                  {u.driver?.class && <span className="text-muted-foreground"> · {u.driver.class}</span>}
                </div>
              </TableCell>
              <TableCell>{formatLocalDate(u.release_date)}</TableCell>
              <TableCell>
                {u.severity
                  ? <StateText tone={u.severity === "critical" || u.severity === "important" ? "bad" : undefined}>{u.severity}</StateText>
                  : <span className="text-muted-foreground">-</span>}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </details>
  );
}

/** The Windows node's available (pending) updates from its last update search */
export function AvailableUpdates({ updates, selected, onSelectedChange, actions, installing, nodeUuid, canEditSetting = false,
  canClearDrivers = false, onDriversChanged, comparisonPicking }: {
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
  /** Who may install: updates of the "Not offered by WSUS" block can be ticked and installed from Microsoft Update */
  comparisonPicking?: ComparisonPicking;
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
  // a superseded update is not selected: the newer one is what to install; nor one that is installed already
  const selectable = shown.filter((u) => !u.superseded_by && !u.awaiting_restart).map((u) => u.kb_id).filter((kb): kb is string => !!kb);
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
              policyExcludes={drivers.excluded_by_policy} wsusOffersNone={drivers.wsus_offers_none === true} />
            {drivers.this_time && driverRows.length > 0 && (
              <p className="text-xs text-muted-foreground" data-testid="drivers-this-time">{t("nodes.updates.drivers.thisTime")}</p>
            )}
          </div>
        )}
        {updates.restartPending === true && updates.length > 0 && (
          <p className="mb-2 text-sm" data-testid="updates-restart-first"><StateText tone="warn">{t("nodes.updates.restartFirst")}</StateText></p>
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
                      {onSelectedChange && u.kb_id && !u.superseded_by && !u.awaiting_restart && (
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
                      {u.awaiting_restart
                        ? <span className="shrink-0 text-xs" data-testid="update-awaiting-restart"><StateText tone="warn">{t("nodes.updates.awaitingRestart")}</StateText></span>
                        : <UpdateRebootBadge behavior={u.is_reboot_required ? "always" : u.reboot_behavior} />}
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
        {/* "Also search Microsoft Update": apart from the list, below it, closed */}
        <NotOfferedByWsus comparison={updates.comparison} picking={comparisonPicking} />
    </Section>
  );
}
