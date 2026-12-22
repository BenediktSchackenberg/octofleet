"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Save } from "lucide-react";
import { toast } from "sonner";
import { SELECT_FIELD } from "@/components/ui/form-field";
import { StateText } from "@/components/ui/facts";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ApplyingWindows } from "@/components/maintenance-windows";
import { apiClient } from "@/lib/api-client";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { BusyButton } from "@/components/ui/busy-button";

/** The fields of a level (backend/device_notifications.py DEFAULTS) */
export interface NotificationValues {
  enabled: boolean;
  restart_show: boolean;
  restart_text: string | null;
  update_installed_show: boolean;
  update_installed_text: string | null;
  screen_share_consent: boolean;
  screen_share_show: boolean;
  screen_share_text: string | null;
  postpone_steps: number[];
  max_postpones: number;
  /** the toast offers "Restart later myself": the planned time is dropped, the deadline stays */
  user_cancel: boolean;
  deadline_hours: number;
  final_countdown_minutes: number;
  /** when the deadline restart happens: at the deadline, outside the PC's active hours, in a maintenance window */
  deadline_mode: DeadlineMode;
  /** the grace period after a PC that was away at the deadline for longer than away_hours comes back (0: none) */
  grace_hours: number;
  away_hours: number;
}
export type DeadlineMode = "deadline" | "active_hours" | "maintenance_window";
const DEADLINE_MODES: DeadlineMode[] = ["deadline", "active_hours", "maintenance_window"];
type Field = keyof NotificationValues;
export type NotificationSettings = Partial<NotificationValues>;

export interface FieldOrigin {
  source: "node" | "group" | "fleet" | "default";
  group: { id: string; name: string | null } | null;
  /** a Linux node with "outside active hours" set: the value set there (it restarts at the deadline, `note`) */
  configured?: string;
  note?: "linux_no_active_hours";
}
export interface Resolved { values: NotificationValues; origins: Record<Field, FieldOrigin> }

/** GET answers of /settings/device-notifications (fleet), …/groups/{id} and …/nodes/{id} */
export interface NotificationAnswer {
  settings: NotificationSettings;
  defaults: NotificationValues;
  postpone_steps: number[];
  limits: Record<"max_postpones" | "deadline_hours" | "final_countdown_minutes" | "grace_hours" | "away_hours", { min: number; max: number }>;
  deadline_modes?: DeadlineMode[];
  /** node: the policy as the agent gets it - in mode maintenance_window with the node's windows (empty: none) */
  agent?: { maintenance_windows?: unknown[] };
  text_max: number;
  /** group: what it inherits from the fleet */
  inherited?: Resolved;
  /** node: the effective values with their origin */
  effective?: Resolved;
  group?: { id: string; name: string };
  /** node: its agent - Linux has no active hours (its deadline mode is "at the deadline" or a maintenance window) */
  os?: "windows" | "linux";
}

type Scope = "fleet" | "group" | "node";
type Row =
  | { field: Field; kind: "switch" | "consent" }
  | { field: Field; kind: "number"; unit: "count" | "hours" | "minutes" }
  | { field: Field; kind: "steps" }
  | { field: Field; kind: "mode" }
  | { field: Field; kind: "text" };

// What the admin sets, in the order the page lists it: everything at once, each kind with its text, then the
// restart's postpone rules (ConfigMgr: Computer restart; Intune: deadline and grace period)
const ROWS: Row[] = [
  { field: "enabled", kind: "switch" },
  { field: "restart_show", kind: "switch" },
  { field: "restart_text", kind: "text" },
  { field: "postpone_steps", kind: "steps" },
  { field: "max_postpones", kind: "number", unit: "count" },
  { field: "user_cancel", kind: "switch" },
  { field: "deadline_hours", kind: "number", unit: "hours" },
  { field: "deadline_mode", kind: "mode" },
  { field: "grace_hours", kind: "number", unit: "hours" },
  { field: "away_hours", kind: "number", unit: "hours" },
  { field: "final_countdown_minutes", kind: "number", unit: "minutes" },
  { field: "update_installed_show", kind: "switch" },
  { field: "update_installed_text", kind: "text" },
  { field: "screen_share_consent", kind: "consent" },
  { field: "screen_share_show", kind: "switch" },
  { field: "screen_share_text", kind: "text" },
];

// Only the Windows agent acts on these: the Linux agent shows no "update installed" notice and has no screen sharing.
// Every level marks them "Windows only"; a Linux node shows them as not used, not with a value that seems to act
const WINDOWS_ONLY = new Set<Field>(["update_installed_show", "update_installed_text", "screen_share_consent", "screen_share_show", "screen_share_text"]);

function sameSettings(a: NotificationSettings, b: NotificationSettings) {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]) as Set<Field>;
  return [...keys].every((k) => JSON.stringify(a[k] ?? null) === JSON.stringify(b[k] ?? null));
}

/** The resolved values of a level as the page shows them "in effect" (the fleet: its own fields over the defaults) */
function inEffect(scope: Scope, answer: NotificationAnswer, own: NotificationSettings): Resolved {
  if (scope === "node" && answer.effective) return answer.effective;
  const base: Resolved = answer.inherited ?? {
    values: answer.defaults,
    origins: Object.fromEntries(Object.keys(answer.defaults).map((k) => [k, { source: "default", group: null }])) as Record<Field, FieldOrigin>,
  };
  const values = { ...base.values };
  const origins = { ...base.origins };
  for (const k of Object.keys(own) as Field[]) {
    if (own[k] === undefined) continue;
    (values as Record<Field, unknown>)[k] = own[k];
    origins[k] = { source: scope === "fleet" ? "fleet" : scope === "group" ? "group" : "node",
      group: scope === "group" && answer.group ? answer.group : null };
  }
  return { values, origins };
}

/**
 * Device notifications of one level - the fleet default, a group or a node - as one settings table: each
 * setting, this level's own value (or "Inherit"), and the value in effect with where it comes from. One Save
 * for the level (PUT replaces its own fields). Read-only without settings:write.
 */
export function DeviceNotificationSettings({ scope, url, canEdit, onSaved }: {
  scope: Scope;
  /** /settings/device-notifications, …/groups/{id} or …/nodes/{id} */
  url: string;
  canEdit: boolean;
  onSaved?: () => void;
}) {
  const { t } = useI18n();
  const [answer, setAnswer] = useState<NotificationAnswer | null>(null);
  const [draft, setDraft] = useState<NotificationSettings>({});
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  // how many maintenance windows apply to this node, group or the fleet (null: not known yet or not readable)
  const [applying, setApplying] = useState<number | null>(null);

  const apply = useCallback((res: { ok: boolean; data?: NotificationAnswer | null }) => {
    if (res.ok && res.data) {
      setAnswer(res.data);
      setDraft({ ...res.data.settings });
      setFailed(false);
    } else {
      setFailed(true);
    }
  }, []);
  const load = useCallback(() => apiClient.request<NotificationAnswer>(url, { showErrorToast: false }), [url]);

  useEffect(() => {
    let alive = true;
    load().then((res) => { if (alive) apply(res); });
    return () => { alive = false; };
  }, [load, apply]);

  if (failed) return <p className="text-sm text-muted-foreground">{t("deviceNotifications.loadFailed")}</p>;
  if (!answer) return <p className="text-sm text-muted-foreground">{t("common.loading")}</p>;

  const dirty = !sameSettings(draft, answer.settings);
  const linuxNode = scope === "node" && answer.os === "linux";
  const effective = inEffect(scope, answer, scope === "node" ? answer.settings : draft);

  function set(field: Field, value: unknown) {
    const next = { ...draft } as Record<string, unknown>;
    if (value === undefined || value === "") delete next[field]; else next[field] = value;
    setDraft(next as NotificationSettings);
  }

  async function save() {
    setSaving(true);
    const res = await apiClient.request<NotificationAnswer>(url, {
      method: "PUT", body: JSON.stringify({ settings: draft }), headers: { "Content-Type": "application/json" }, showErrorToast: false,
    });
    setSaving(false);
    if (res.ok) {
      toast.success(t("deviceNotifications.saved"));
      apply(await load());
      onSaved?.();
    } else {
      toast.error(t("deviceNotifications.saveFailed"), { description: res.error ?? undefined });
    }
  }

  const inheritLabel = scope === "fleet" ? t("deviceNotifications.builtIn") : t("deviceNotifications.inherit");
  const FIELD = "h-8 rounded-md border border-input bg-background px-2 text-sm disabled:opacity-50";

  function describe(field: Field, value: unknown): string {
    if (field === "screen_share_consent") return value ? t("deviceNotifications.consent.required") : t("deviceNotifications.consent.none");
    if (typeof value === "boolean") return value ? t("deviceNotifications.on") : t("deviceNotifications.off");
    if (field === "postpone_steps") {
      const steps = value as number[];
      return steps.length ? steps.map((m) => stepLabel(m)).join(", ") : t("deviceNotifications.noSteps");
    }
    if (field === "max_postpones") return String(value);
    if (field === "deadline_hours" || field === "away_hours") return t("deviceNotifications.hours", { count: value as number });
    if (field === "grace_hours") return value ? t("deviceNotifications.hours", { count: value as number }) : t("deviceNotifications.graceNone");
    if (field === "deadline_mode") return t(`deviceNotifications.deadlineMode.options.${value as string}`);
    if (field === "final_countdown_minutes") return t("deviceNotifications.minutes", { count: value as number });
    return (value as string | null) || t("deviceNotifications.builtInText");
  }

  function stepLabel(minutes: number) {
    return minutes < 60 ? t("deviceNotifications.minutes", { count: minutes }) : t("deviceNotifications.hours", { count: minutes / 60 });
  }

  function origin(o: FieldOrigin) {
    switch (o.source) {
      case "node": return t("deviceNotifications.origin.node");
      case "group": return o.group
        ? <Link href={`/groups/${o.group.id}`} className="hover:underline">{t("deviceNotifications.origin.group", { name: o.group.name ?? o.group.id })}</Link>
        : t("deviceNotifications.origin.groupUnnamed");
      case "fleet": return <Link href="/settings/device-notifications" className="hover:underline">{t("deviceNotifications.origin.fleet")}</Link>;
      default: return t("deviceNotifications.origin.default");
    }
  }

  function control(row: Row) {
    const own = draft[row.field];
    const label = t(`deviceNotifications.fields.${row.field}`);
    const disabled = !canEdit || (linuxNode && WINDOWS_ONLY.has(row.field) && own === undefined);
    switch (row.kind) {
      case "switch":
      case "consent":
        return (
          <select aria-label={label} disabled={disabled} className={SELECT_FIELD}
            value={own === undefined ? "" : own ? "on" : "off"}
            onChange={(e) => set(row.field, e.target.value === "" ? undefined : e.target.value === "on")}>
            <option value="">{inheritLabel}</option>
            <option value="on">{row.kind === "consent" ? t("deviceNotifications.consent.required") : t("deviceNotifications.on")}</option>
            <option value="off">{row.kind === "consent" ? t("deviceNotifications.consent.none") : t("deviceNotifications.off")}</option>
          </select>
        );
      case "number": {
        const limit = answer!.limits[row.field as keyof NotificationAnswer["limits"]];
        return (
          <span className="inline-flex items-center gap-2">
            <input type="number" aria-label={label} disabled={disabled} min={limit.min} max={limit.max} className={`w-20 ${FIELD}`}
              placeholder={String(effective.values[row.field])}
              value={own === undefined ? "" : String(own)}
              onChange={(e) => set(row.field, e.target.value === "" ? undefined : Number(e.target.value))} />
            <span className="text-muted-foreground">{t(`deviceNotifications.unit.${row.unit}`)}</span>
            <span className="text-xs text-muted-foreground">{t("deviceNotifications.range", { min: limit.min, max: limit.max })}</span>
          </span>
        );
      }
      case "steps": {
        const chosen = own as number[] | undefined;
        return (
          <span className="flex flex-wrap items-center gap-3">
            <select aria-label={label} disabled={disabled} className={SELECT_FIELD} value={chosen === undefined ? "" : "set"}
              onChange={(e) => set(row.field, e.target.value === "" ? undefined : [...effective.values.postpone_steps])}>
              <option value="">{inheritLabel}</option>
              <option value="set">{t("deviceNotifications.choose")}</option>
            </select>
            {chosen !== undefined && answer!.postpone_steps.map((m) => (
              <label key={m} className="inline-flex items-center gap-1">
                <input type="checkbox" disabled={disabled} checked={chosen.includes(m)}
                  onChange={(e) => set(row.field, e.target.checked ? [...chosen, m].sort((a, b) => a - b) : chosen.filter((x) => x !== m))} />
                {stepLabel(m)}
              </label>
            ))}
          </span>
        );
      }
      case "mode": {
        // Linux has no active hours: a Linux node is not offered that mode, a value of that kind it has (stored,
        // not changed here) shows as "at the deadline"; the help names only what applies to the node's OS, the fleet
        // and group pages add one line for Linux
        const modes = (answer!.deadline_modes ?? DEADLINE_MODES).filter((m) => !(linuxNode && m === "active_hours"));
        const storedActiveHours = linuxNode && own === "active_hours";
        const inEffectMode = effective.values.deadline_mode;
        const none = applying !== null ? applying === 0 : scope === "node" && (answer!.agent?.maintenance_windows ?? []).length === 0;
        const noWindow = inEffectMode === "maintenance_window" && none;
        const windowScope = scope === "fleet" ? "all" : scope;
        const windowTarget = scope === "fleet" ? null : url.split("/").pop();
        return (
          <div className="space-y-2">
            <select aria-label={label} disabled={disabled} className={SELECT_FIELD} value={(own as string | undefined) ?? ""}
              onChange={(e) => set(row.field, e.target.value === "" ? undefined : e.target.value)}>
              <option value="">{inheritLabel}</option>
              {modes.map((m) => <option key={m} value={m}>{t(`deviceNotifications.deadlineMode.options.${m}`)}</option>)}
              {storedActiveHours && <option value="active_hours">{t("deviceNotifications.deadlineMode.options.deadline")}</option>}
            </select>
            {storedActiveHours && (
              <p className="text-xs text-muted-foreground" data-testid="dn-linux-stored-active-hours">{t("deviceNotifications.deadlineMode.linuxNote")}</p>
            )}
            {/* each choice with what happens and when it fits; the one in effect first in weight */}
            <ul className="space-y-1 text-xs text-muted-foreground" data-testid="dn-deadline-mode-help">
              {modes.map((m) => (
                <li key={m} className={m === inEffectMode ? "text-foreground" : undefined}>
                  <span className="font-medium">{t(`deviceNotifications.deadlineMode.options.${m}`)}</span>
                  {" - "}{t(`deviceNotifications.deadlineMode.help.${m}`)}
                </li>
              ))}
              {scope !== "node" && <li data-testid="dn-linux-line">{t("deviceNotifications.deadlineMode.linuxLine")}</li>}
            </ul>
            {noWindow && (
              <p data-testid="dn-no-window"><StateText tone="warn">{t(`deviceNotifications.deadlineMode.noWindow.${windowScope}`)}</StateText></p>
            )}
            {/* the windows that apply here (own, the groups', all nodes) with links, and "Add a maintenance window"
                with this node, group or the fleet preset */}
            <div className="space-y-1" data-testid="dn-windows">
              {!noWindow && <p className="text-xs font-medium text-muted-foreground">{t("deviceNotifications.deadlineMode.windowsTitle")}</p>}
              <ApplyingWindows scope={windowScope} id={windowTarget} onLoaded={setApplying} compact hideEmpty={noWindow} />
            </div>
          </div>
        );
      }
      case "text":
        return (
          <input type="text" aria-label={label} disabled={disabled} maxLength={answer!.text_max} className={`w-full min-w-[14rem] ${FIELD}`}
            placeholder={scope === "fleet" ? t("deviceNotifications.builtInText") : t("deviceNotifications.inheritText")}
            value={(own as string | null | undefined) ?? ""}
            onChange={(e) => set(row.field, e.target.value === "" ? undefined : e.target.value)} />
        );
    }
  }

  const v = effective.values;
  const noToast = !v.enabled || !v.restart_show;
  return (
    <div className="space-y-3 text-sm" data-testid={`device-notifications-${scope}`}>
      <p className="text-muted-foreground">{t("deviceNotifications.deadlineHint")}</p>
      {noToast && (
        <p><StateText tone="warn">{t("deviceNotifications.noRestartToast")}</StateText></p>
      )}
      {v.screen_share_consent && !v.enabled && !linuxNode && (
        <p className="text-muted-foreground">{t("deviceNotifications.consentStays")}</p>
      )}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("deviceNotifications.columns.setting")}</TableHead>
            <TableHead>{scope === "fleet" ? t("deviceNotifications.columns.fleet")
              : scope === "group" ? t("deviceNotifications.columns.group") : t("deviceNotifications.columns.node")}</TableHead>
            <TableHead>{t("deviceNotifications.columns.effective")}</TableHead>
            <TableHead>{t("deviceNotifications.columns.origin")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {ROWS.map((row) => (
            <TableRow key={row.field} data-testid={`dn-row-${row.field}`}>
              <TableCell className="align-top whitespace-normal">
                <span title={t(`deviceNotifications.help.${row.field}`)} className="underline decoration-dotted decoration-muted-foreground/60 underline-offset-4">
                  {t(`deviceNotifications.fields.${row.field}`)}
                </span>
                {WINDOWS_ONLY.has(row.field) && (
                  <div className="text-xs text-muted-foreground" data-testid="dn-windows-only">{t("deviceNotifications.windowsOnly")}</div>
                )}
              </TableCell>
              <TableCell className="align-top whitespace-normal">{control(row)}</TableCell>
              <TableCell className="align-top whitespace-normal" data-testid={`dn-effective-${row.field}`}>
                {linuxNode && WINDOWS_ONLY.has(row.field)
                  ? <span className="text-muted-foreground">{t("deviceNotifications.notOnLinux")}</span>
                  : describe(row.field, v[row.field])}
                {effective.origins[row.field]?.note === "linux_no_active_hours" && (
                  <div className="text-xs text-muted-foreground" data-testid="dn-linux-no-active-hours">{t("deviceNotifications.deadlineMode.linuxNote")}</div>
                )}
              </TableCell>
              <TableCell className="align-top whitespace-normal text-muted-foreground">
                {linuxNode && WINDOWS_ONLY.has(row.field) ? null : origin(effective.origins[row.field])}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {canEdit && (
        <div className="flex items-center gap-3">
          <BusyButton type="button" size="sm" onAction={save} disabled={!dirty || saving}>
            <Save aria-hidden="true" />{saving ? t("deviceNotifications.saving") : t("common.save")}
          </BusyButton>
          {dirty && <span className="text-xs text-muted-foreground">{t("deviceNotifications.unsaved")}</span>}
        </div>
      )}
    </div>
  );
}

/** The groups with their own device notification fields (settings page) */
export interface GroupOverride { id: string; name: string; settings: NotificationSettings; updated_by: string | null; updated_at: string }

export function GroupOverrideList({ groups, selected, onSelect }: {
  groups: GroupOverride[]; selected: string | null; onSelect: (id: string) => void;
}) {
  const { t } = useI18n();
  if (!groups.length) return <p className="text-sm text-muted-foreground">{t("deviceNotifications.groups.none")}</p>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{t("deviceNotifications.groups.group")}</TableHead>
          <TableHead>{t("deviceNotifications.groups.fields")}</TableHead>
          <TableHead>{t("deviceNotifications.groups.changed")}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {groups.map((g) => (
          <TableRow key={g.id} data-state={g.id === selected ? "selected" : undefined} className="cursor-pointer" onClick={() => onSelect(g.id)}>
            <TableCell>
              <button type="button" className="font-medium hover:underline" onClick={() => onSelect(g.id)}>{g.name}</button>
            </TableCell>
            <TableCell className="whitespace-normal text-muted-foreground">
              {Object.keys(g.settings).map((k) => t(`deviceNotifications.fields.${k}`)).join(", ")}
            </TableCell>
            <TableCell className="text-muted-foreground">{formatDateTime(g.updated_at)}{g.updated_by ? ` · ${g.updated_by}` : ""}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
