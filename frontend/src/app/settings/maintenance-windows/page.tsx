"use client";
import { BackToSettings } from "@/components/ui/BackToSettings";
import { apiClient } from "@/lib/api-client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Clock, Pencil, Plus, Trash2 } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { useAuth } from "@/lib/auth-context";
import { formatTimeOfDay } from "@/lib/format";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { WindowDialog, WindowTarget, type MaintenanceWindow, type TargetType } from "@/components/maintenance-windows";
import { BusyButton } from "@/components/ui/busy-button";

const TARGETS: TargetType[] = ["all", "group", "node"];

/**
 * Settings -> Maintenance windows: when deployments with "Only in maintenance windows" install and, in
 * device-notification mode "In a maintenance window", when a deadline restart happens. Each window applies to all
 * nodes, a group or a node (column "Applies to", linked by UUID). ?new=1&target=node&id=<uuid> opens the form with
 * the target preset (the link from the device-notification warning); ?edit=<id> opens a window's edit dialog.
 */
export default function MaintenanceWindowsPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("settings:write");
  const m = (key: string, vars?: Record<string, string | number>) => t(`maintenancePage.${key}`, vars);
  const { confirm, dialog } = useConfirm();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [windows, setWindows] = useState<MaintenanceWindow[] | null>(null);
  const [reload, setReload] = useState(0);
  const [creating, setCreating] = useState<{ target: TargetType; id: string | null } | null>(null);
  const [editing, setEditing] = useState<MaintenanceWindow | null>(null);
  const fetchWindows = useCallback(() => setReload((n) => n + 1), []);

  useEffect(() => {
    let alive = true;
    apiClient.get<{ windows: MaintenanceWindow[] }>(`/maintenance-windows`, { showErrorToast: false })
      .catch(() => null).then((data) => { if (alive) setWindows(data?.windows || []); });
    return () => { alive = false; };
  }, [reload]);

  // the links into this page open a dialog once, while their parameters are in the URL: a new window for a target
  // (?new=1&target=node&id=<uuid>) or one window to edit (?edit=<id>). Taken into state when seen (during render,
  // not in an effect), so the form stays open with what was typed while the permissions load again.
  const wantTarget = params.get("target") as TargetType | null;
  const linked = params.get("new") === "1";
  const wantEdit = params.get("edit");
  const link = linked || wantEdit ? params.toString() : null;
  const [seenLink, setSeenLink] = useState<string | null>(null);
  if (!link && seenLink) setSeenLink(null);  // the parameters are gone: the same link opens the dialog again
  if (canEdit && link && link !== seenLink && (linked || windows)) {
    setSeenLink(link);
    if (linked) {
      const target = wantTarget && TARGETS.includes(wantTarget) ? wantTarget : "all";
      setCreating({ target, id: target === "all" ? null : params.get("id") });
    } else {
      setEditing(windows?.find((x) => x.id === wantEdit) ?? null);
    }
  }

  // closing a dialog that a link opened drops the link's parameters, so a reload does not open it again
  const closeDialog = () => {
    setCreating(null);
    setEditing(null);
    if (link) router.replace(pathname, { scroll: false });
  };

  const toggleActive = async (w: MaintenanceWindow) => {
    await apiClient.put(`/maintenance-windows/${w.id}`, { isActive: !w.is_active }, { showErrorToast: false });
    fetchWindows();
  };

  const deleteWindow = async (w: MaintenanceWindow) => {
    if (!(await confirm({ title: m("confirmDelete", { name: w.name }), confirmLabel: t("common.delete"), tone: "danger",
      testId: "window-delete-confirm" }))) return;
    await apiClient.delete(`/maintenance-windows/${w.id}`, { showErrorToast: false });
    fetchWindows();
  };

  return (
    <div className="p-6 space-y-6">
      {dialog}
      <div>
        <BackToSettings />
        <PageHeader title={m("title")} description={m("description")}
          actions={canEdit ? <Button size="sm" variant="outline" onClick={() => setCreating({ target: "all", id: null })}><Plus aria-hidden="true" />{m("newWindow")}</Button> : undefined} />
      </div>
      <div className="flex items-start gap-2 text-sm text-muted-foreground">
        <Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <div className="space-y-1">
          <p>{m("hint")}</p>
          <p>{m("hintRestart")} <Link href="/settings/device-notifications" className="text-primary hover:underline">{m("hintRestartLink")}</Link></p>
          <p>{m("hintTargets")}</p>
        </div>
      </div>

      {windows === null ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : windows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{m("empty")}</p>
      ) : (
        <Table>
          <TableHeader><TableRow>
            <TableHead>{m("name")}</TableHead><TableHead>{m("appliesTo")}</TableHead><TableHead>{m("time")}</TableHead>
            <TableHead>{m("days")}</TableHead><TableHead>{m("state")}</TableHead>
            {canEdit && <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>}
          </TableRow></TableHeader>
          <TableBody>
            {windows.map((w) => (
              <TableRow key={w.id} className="align-top" data-testid={`mw-row-${w.id}`}>
                <TableCell className="whitespace-normal">
                  <div className="font-medium">{w.name}</div>
                  {w.description && <div className="text-muted-foreground">{w.description}</div>}
                </TableCell>
                <TableCell className="whitespace-normal" data-testid="mw-applies-to"><WindowTarget window={w} /></TableCell>
                <TableCell className="tabular-nums">
                  {formatTimeOfDay(w.start_time)} - {formatTimeOfDay(w.end_time)}
                  <div className="text-xs text-muted-foreground" data-testid="mw-timezone">{w.timezone ?? "UTC" /* i18n-ignore: a time zone name */}</div>
                </TableCell>
                <TableCell>{w.days_of_week.map((d) => m(`day.${d}`)).join(", ")}</TableCell>
                <TableCell>{w.target_missing
                  ? <span className="text-muted-foreground">{m("appliesToNothing")}</span>
                  : w.is_active
                    ? <span className="text-green-600 dark:text-green-500">{m("active")}</span>
                    : <span className="text-muted-foreground">{m("inactive")}</span>}</TableCell>
                {canEdit && (
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Button size="sm" variant="outline" onClick={() => setEditing(w)} aria-label={m("editNamed", { name: w.name })}><Pencil aria-hidden="true" />{m("edit")}</Button>
                      <Button size="sm" variant="outline" onClick={() => toggleActive(w)}>{w.is_active ? m("deactivate") : m("activate")}</Button>
                      <BusyButton size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onAction={() => deleteWindow(w)} aria-label={m("deleteNamed", { name: w.name })}><Trash2 aria-hidden="true" /></BusyButton>
                    </div>
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {creating && <WindowDialog preset={creating} onClose={closeDialog} onSaved={fetchWindows} />}
      {editing && <WindowDialog key={editing.id} window={editing} onClose={closeDialog} onSaved={fetchWindows} />}
    </div>
  );
}
