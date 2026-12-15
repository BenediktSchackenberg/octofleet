"use client";

import { useCallback, useEffect, useId, useMemo, useState } from "react";
import Link from "next/link";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { SearchSelect, groupOptions, type SearchOption } from "@/components/search-select";
import { StateText } from "@/components/ui/facts";
import { apiClient } from "@/lib/api-client";
import { formatTimeOfDay } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";

/**
 * Maintenance windows (Settings -> Maintenance windows): a window applies to all nodes, one group (its members and
 * the members of its sub-groups) or one node - stored by UUID, the name only shown. They decide when deployments
 * with "Only in maintenance windows" install and, in device-notification mode "In a maintenance window", when a
 * deadline restart happens. Borrowed: ConfigMgr maintenance windows per collection.
 */

export type TargetType = "all" | "group" | "node";

/** GET /maintenance-windows: a window with its target's name (target_missing: the group or node was deleted) */
export interface MaintenanceWindow {
  id: string;
  name: string;
  description: string | null;
  start_time: string;
  end_time: string;
  days_of_week: number[];
  timezone: string | null;
  is_active: boolean;
  target_type: TargetType;
  target_id: string | null;
  target_name: string | null;
  target_missing: boolean;
}

/** GET /maintenance-windows/applying: an active window that applies, with its group's name for a group window */
export type ApplyingWindow = Pick<MaintenanceWindow, "id" | "name" | "start_time" | "end_time" | "days_of_week" | "timezone" | "target_type" | "target_id" | "target_name">;

interface PickedNode { id: string; node_id: string; hostname: string | null; os_name: string | null }
interface PickAnswer { nodes: PickedNode[]; total: number; matched: number }
type GroupRow = { id: string; name: string; parent_id: string | null; color?: string | null };

const FIELD = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm";
const DAYS = [1, 2, 3, 4, 5, 6, 7];
const TARGETS: TargetType[] = ["all", "group", "node"];
const PICK_LIMIT = 20;

/** The page that adds a window for a target, with the form open and the target preset */
export function newWindowHref(target: TargetType, id?: string | null) {
  return `/settings/maintenance-windows?new=1&target=${target}${id && target !== "all" ? `&id=${encodeURIComponent(id)}` : ""}`;
}

/** "22:00 - 06:00 Mon, Tue (Europe/Berlin)" in the user's 12/24-hour setting */
export function useWindowSchedule() {
  const { t } = useI18n();
  return useCallback((w: Pick<MaintenanceWindow, "start_time" | "end_time" | "days_of_week" | "timezone">) =>
    `${formatTimeOfDay(w.start_time)} - ${formatTimeOfDay(w.end_time)} · ${w.days_of_week.map((d) => t(`maintenancePage.day.${d}`)).join(", ")}${w.timezone ? ` · ${w.timezone}` : ""}`, [t]);
}

function timeZones(current: string): string[] {
  let zones: string[] = [];
  try {
    zones = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
  } catch { /* older browsers: the current and UTC */ }
  return [...new Set([current, "UTC", ...zones])].filter(Boolean).sort((a, b) => a.localeCompare(b));
}

function browserZone() {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; }
}

/**
 * New or edit (with `window`): every field - name, description, start and end, days, time zone, the target
 * (All nodes / Group / Node with a search picker; groups by path, nodes searched on the server) and active.
 * The form keeps its own copy: Cancel closes it and nothing changes. `preset` opens a new window for a target.
 */
export function WindowDialog({ window, preset, onClose, onSaved }: {
  window?: MaintenanceWindow | null;
  preset?: { target: TargetType; id: string | null } | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const m = (key: string, vars?: Record<string, string | number>) => t(`maintenancePage.${key}`, vars);
  const editing = !!window;
  const [name, setName] = useState(window?.name ?? "");
  const [description, setDescription] = useState(window?.description ?? "");
  const [startTime, setStartTime] = useState(window ? formatInput(window.start_time) : "22:00");
  const [endTime, setEndTime] = useState(window ? formatInput(window.end_time) : "06:00");
  const [daysOfWeek, setDaysOfWeek] = useState<number[]>(window?.days_of_week ?? [1, 2, 3, 4, 5]);
  const [timezone, setTimezone] = useState(window?.timezone ?? browserZone());
  const [isActive, setIsActive] = useState(window?.is_active ?? true);
  const [targetType, setTargetType] = useState<TargetType>(window?.target_type ?? preset?.target ?? "all");
  const [targetId, setTargetId] = useState<string | null>(window ? (window.target_missing ? null : window.target_id) : preset?.id ?? null);
  const [groups, setGroups] = useState<GroupRow[] | null>(null);
  const [nodeHits, setNodeHits] = useState<{ options: SearchOption[]; more: number }>({ options: [], more: 0 });
  // the chosen node stays an option while other searches run (its label is the hostname)
  const [chosenNode, setChosenNode] = useState<SearchOption | null>(
    window?.target_type === "node" && window.target_id && !window.target_missing ? { id: window.target_id, label: window.target_name ?? window.target_id } : null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const zones = useMemo(() => timeZones(timezone), [timezone]);
  const formId = useId();

  const toggleDay = (day: number) => setDaysOfWeek((prev) => prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day].sort());

  useEffect(() => {
    if (targetType !== "group" || groups) return;
    apiClient.get<{ groups: GroupRow[] }>("/groups", { showErrorToast: false })
      .then((res) => setGroups(res?.groups ?? []), () => setGroups([]));
  }, [targetType, groups]);

  const searchNodes = useCallback((q: string) => {
    apiClient.get<PickAnswer>(`/nodes/pick?limit=${PICK_LIMIT}&q=${encodeURIComponent(q.trim())}`, { showErrorToast: false })
      .then((res) => res && setNodeHits({ options: res.nodes.map(nodeOption), more: Math.max(0, res.matched - res.nodes.length) }))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    if (targetType !== "node") return;
    searchNodes("");
    // a preset node (from the node page's link): its hostname for the picker
    if (targetId && !chosenNode) {
      apiClient.get<PickAnswer>(`/nodes/pick?id=${encodeURIComponent(targetId)}`, { showErrorToast: false })
        .then((res) => { const n = res?.nodes?.[0]; if (n) setChosenNode(nodeOption(n)); }).catch(() => undefined);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per switch to "Node"
  }, [targetType, searchNodes]);

  const nodeOptions = chosenNode && !nodeHits.options.some((o) => o.id === chosenNode.id) ? [chosenNode, ...nodeHits.options] : nodeHits.options;
  const targetReady = targetType === "all" || !!targetId;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError("");
    const body = { name, description: description || null, startTime, endTime, daysOfWeek, timezone, isActive,
      targetType, targetId: targetType === "all" ? null : targetId };
    const res = editing
      ? await apiClient.request(`/maintenance-windows/${window!.id}`, { method: "PUT", body: JSON.stringify(body), headers: { "Content-Type": "application/json" }, showErrorToast: false })
      : await apiClient.richPost(`/maintenance-windows`, body, { showErrorToast: false });
    setSaving(false);
    if (!res.ok) { setError(res.error || m(editing ? "saveError" : "createError")); return; }
    onSaved();
    onClose();
  };

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto">
        <DialogHeader><DialogTitle>{editing ? m("editTitle", { name: window!.name }) : m("newWindow")}</DialogTitle></DialogHeader>
        <form onSubmit={submit} className="space-y-4 text-sm">
          <label className="block">{m("name")}
            <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder={m("namePlaceholder")} className={FIELD} required /></label>
          <label className="block">{m("descriptionLabel")}
            <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} className={FIELD} /></label>
          <fieldset className="space-y-2">
            <legend className="mb-1">{m("appliesTo")}</legend>
            <div className="flex flex-wrap gap-4">
              {TARGETS.map((kind) => (
                <label key={kind} className="flex items-center gap-1.5">
                  <input type="radio" name="mw-target" value={kind} checked={targetType === kind}
                    onChange={() => { setTargetType(kind); setTargetId(null); setChosenNode(null); }} />
                  {m(`target.${kind}`)}
                </label>
              ))}
            </div>
            {targetType === "group" && (
              <SearchSelect options={groups ? groupOptions(groups) : []} value={targetId} onChange={setTargetId}
                label={m("target.chooseGroup")} placeholder={m("target.searchGroup")} emptyText={groups ? undefined : t("common.loading")} />
            )}
            {targetType === "node" && (
              <SearchSelect options={nodeOptions} value={targetId} more={nodeHits.more} onQuery={searchNodes}
                onChange={(id) => { setTargetId(id); setChosenNode(id ? nodeOptions.find((o) => o.id === id) ?? null : null); }}
                label={m("target.chooseNode")} placeholder={m("target.searchNode")} />
            )}
            {editing && window!.target_missing && targetType === window!.target_type && !targetId && (
              <p className="text-xs"><StateText tone="warn">{m(`target.deleted.${window!.target_type}`)}</StateText> {m("target.deletedHint")}</p>
            )}
            <p className="text-xs text-muted-foreground">{m(`target.help.${targetType}`)}</p>
          </fieldset>
          <div className="grid grid-cols-2 gap-4">
            <label className="block">{m("start")}<input type="time" value={startTime} onChange={(e) => setStartTime(e.target.value)} className={FIELD} required /></label>
            <label className="block">{m("end")}<input type="time" value={endTime} onChange={(e) => setEndTime(e.target.value)} className={FIELD} required /></label>
          </div>
          <fieldset>
            <legend className="mb-1">{m("days")}</legend>
            <div className="flex flex-wrap gap-3">
              {DAYS.map((day) => (
                <label key={day} className="flex items-center gap-1.5">
                  <input type="checkbox" checked={daysOfWeek.includes(day)} onChange={() => toggleDay(day)} />{m(`day.${day}`)}
                </label>
              ))}
            </div>
          </fieldset>
          {/* a label of its own (not around the select): the options' text would become part of its name */}
          <div>
            <label htmlFor={`${formId}-tz`} className="block">{m("timezone")}</label>
            <select id={`${formId}-tz`} value={timezone} onChange={(e) => setTimezone(e.target.value)} className={`${SELECT_FIELD} mt-1 w-full`}>
              {zones.map((z) => <option key={z} value={z}>{z}</option>)}
            </select>
          </div>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={isActive} onChange={(e) => setIsActive(e.target.checked)} />{m("active")}
          </label>
          {error && <p role="alert" className="text-red-500">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={saving || !name.trim() || daysOfWeek.length === 0 || !targetReady}>
              {editing ? t("common.save") : t("common.create")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function nodeOption(n: PickedNode): SearchOption {
  return { id: n.id, label: n.hostname || n.node_id, hint: n.os_name ?? undefined };
}

/** "22:00:00" -> "22:00" for <input type="time"> */
function formatInput(value: string) {
  return /^\d{1,2}:\d{2}/.exec(value)?.[0].padStart(5, "0") ?? value;
}

/** A window's target as the list shows it: "All nodes", the group or node as a link by UUID, or "Deleted group" */
export function WindowTarget({ window }: { window: Pick<MaintenanceWindow, "target_type" | "target_id" | "target_name"> & { target_missing?: boolean } }) {
  const { t } = useI18n();
  const m = (key: string) => t(`maintenancePage.${key}`);
  if (window.target_type === "all" || !window.target_type) return <>{m("target.all")}</>;
  if (window.target_missing || !window.target_id) {
    return <span title={m("target.deletedHint")}><StateText tone="warn">{m(`target.deleted.${window.target_type}`)}</StateText></span>;
  }
  const href = window.target_type === "group" ? `/groups/${window.target_id}` : `/nodes/${window.target_id}`;
  return (
    <span>
      <span className="text-muted-foreground">{m(`target.${window.target_type}`)}: </span>
      <Link href={href} className="hover:underline">{window.target_name ?? window.target_id}</Link>
    </span>
  );
}

/**
 * The active maintenance windows that apply to a node (its own, its groups', all nodes), a group (its own, its
 * parent groups', all nodes) or the fleet - each with a link to it on the windows page, and "Add a maintenance
 * window" with the target preset. `onLoaded` gets the count (the device-notification warning uses it). Nothing is
 * shown when the windows cannot be read (no settings:read).
 */
export function ApplyingWindows({ scope, id, onLoaded, compact, hideEmpty }: {
  scope: TargetType; id?: string | null; onLoaded?: (count: number) => void; compact?: boolean;
  /** none apply: no "none" line (the caller shows its own warning), only the link to add one */
  hideEmpty?: boolean;
}) {
  const { t } = useI18n();
  const m = (key: string, vars?: Record<string, string | number>) => t(`maintenancePage.${key}`, vars);
  const schedule = useWindowSchedule();
  const [windows, setWindows] = useState<ApplyingWindow[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    const query = scope === "all" ? "scope=all" : `scope=${scope}&id=${encodeURIComponent(id ?? "")}`;
    apiClient.request<{ windows: ApplyingWindow[] }>(`/maintenance-windows/applying?${query}`, { showErrorToast: false }).then((res) => {
      if (!alive) return;
      if (res.ok && res.data) { setWindows(res.data.windows); onLoaded?.(res.data.windows.length); } else setFailed(true);
    });
    return () => { alive = false; };
  }, [scope, id, onLoaded]);

  if (failed) return null;
  if (!windows) return <p className="text-xs text-muted-foreground">{t("common.loading")}</p>;

  function via(w: ApplyingWindow) {
    if (w.target_type === "all") return m("via.all");
    if (w.target_type === "node") return m("via.node");
    const own = scope === "group" && w.target_id === id;
    return own ? m("via.ownGroup") : <Link href={`/groups/${w.target_id}`} className="hover:underline">{m("via.group", { name: w.target_name ?? "" })}</Link>;
  }

  return (
    <div className={compact ? "space-y-1 text-xs" : "space-y-2 text-sm"} data-testid={`applying-windows-${scope}`}>
      {windows.length === 0 ? (
        !hideEmpty && <p className="text-muted-foreground">{m(`applyingNone.${scope}`)}</p>
      ) : (
        <ul className="space-y-1">
          {windows.map((w) => (
            <li key={w.id} className="flex flex-wrap gap-x-2">
              <Link href={`/settings/maintenance-windows?edit=${w.id}`} className="font-medium hover:underline">{w.name}</Link>
              <span className="tabular-nums text-muted-foreground">{schedule(w)}</span>
              <span className="text-muted-foreground">· {via(w)}</span>
            </li>
          ))}
        </ul>
      )}
      <Link href={newWindowHref(scope, id)} className="inline-flex items-center gap-1 text-primary hover:underline" data-testid="add-maintenance-window">
        <Plus className="size-3.5" aria-hidden="true" />{m("addWindow")}
      </Link>
    </div>
  );
}
