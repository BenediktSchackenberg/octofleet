"use client";

import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import { Checkbox } from "@/components/ui/checkbox";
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
}

/** The updates the node's last successful update search found (Windows), reloaded on `refreshKey` */
export function useAvailableUpdates(nodeId: string, refreshKey = 0): AvailableUpdate[] | undefined {
  const [updates, setUpdates] = useState<AvailableUpdate[] | undefined>(undefined);
  useEffect(() => {
    apiClient.get<{ updates?: AvailableUpdate[] }>(`/patches/available/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((res) => setUpdates(res?.updates ?? []))
      .catch(() => setUpdates([]));
  }, [nodeId, refreshKey]);
  return updates;
}

/** Pending updates that need attention: without Defender signature updates */
export function relevantUpdateCount(updates: AvailableUpdate[] | undefined): number {
  return (updates ?? []).filter((u) => !u.definition).length;
}

/** The Windows node's available (pending) updates from its last update search */
export function AvailableUpdates({ updates, selected, onSelectedChange, actions, installing }: {
  updates: AvailableUpdate[] | undefined;
  /** KB IDs selected for "Install selected"; without onSelectedChange there are no checkboxes */
  selected?: string[];
  onSelectedChange?: (kbIds: string[]) => void;
  /** Buttons in the header (search, install) */
  actions?: React.ReactNode;
  /** What the node's open installations install (KB IDs): those rows say "Installing" */
  installing?: { all: boolean; items: Set<string> };
}) {
  const { t } = useI18n();
  if (updates === undefined) return null;
  const selectable = updates.map((u) => u.kb_id).filter((kb): kb is string => !!kb);
  const chosen = selected ?? [];
  const definitions = updates.filter((u) => u.definition).length;
  return (
    <Section title={(definitions > 0
      // the same numbers as the search line and the tab: updates that need attention, Defender signatures apart
      ? t(definitions === 1 ? "nodeDetail.availableUpdatesWithDefinitionsOne" : "nodeDetail.availableUpdatesWithDefinitions",
        { count: relevantUpdateCount(updates), definitions })
      : t("nodeDetail.availableUpdates", { count: updates.length }))} icon={Download} action={actions} testId="available-updates">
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
              {updates.map((u, i) => (
                <TableRow key={`${u.kb_id ?? ""}-${i}`}>
                  {(
                    <TableCell>
                      {onSelectedChange && u.kb_id && (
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
                      <span className="truncate" title={u.title}>{u.title}</span>
                      {u.definition && <span className="shrink-0 text-xs text-muted-foreground">{t("nodeDetail.definitionUpdate")}</span>}
                      <UpdateRebootBadge behavior={u.is_reboot_required ? "always" : u.reboot_behavior} />
                      {u.kb_id && installing && (installing.items.has(u.kb_id) || (installing.all && !u.definition)) && (
                        <span className="shrink-0 text-xs text-muted-foreground" data-testid="update-installing">{t("nodes.updates.rowInstalling")}</span>
                      )}
                    </div>
                  </TableCell>
                  <TableCell>{t(`nodeDetail.installedUpdateType.${availableUpdateType(u)}`)}</TableCell>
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
    </Section>
  );
}
