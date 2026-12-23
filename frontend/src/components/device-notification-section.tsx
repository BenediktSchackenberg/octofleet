"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { BusyButton } from "@/components/ui/busy-button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DeviceNotificationSettings, type FieldOrigin, type NotificationAnswer, type NotificationValues, type Resolved } from "@/components/device-notification-settings";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";

type Scope = "fleet" | "group" | "node";

const URLS = {
  fleet: () => "/settings/device-notifications",
  group: (id: string) => `/settings/device-notifications/groups/${id}`,
  node: (id: string) => `/settings/device-notifications/nodes/${id}`,
};

/** What is in effect on a level: the node's and the group's as the server resolves them, the fleet's own fields over
 *  the built-in defaults */
function inEffect(scope: Scope, answer: NotificationAnswer): Resolved {
  if (answer.effective) return answer.effective;
  const values = { ...answer.defaults, ...answer.settings } as NotificationValues;
  const origins = Object.fromEntries(Object.keys(answer.defaults).map((k) => [k,
    { source: k in answer.settings && scope === "fleet" ? "fleet" : "default", group: null }])) as Resolved["origins"];
  return { values, origins };
}

/** Where the level's values come from, in one origin: the level itself when it sets any field, else the nearest
 *  level that does - the group deciding "Notifications" (or the first field a group decides), the fleet default - else
 *  the built-in defaults */
function nearest(effective: Resolved, groupId?: string): FieldOrigin | undefined {
  const origins = Object.values(effective.origins) as FieldOrigin[];
  const enabled = effective.origins.enabled;
  return origins.find((o) => o.source === "node" || (groupId && o.source === "group" && o.group?.id === groupId))
    ?? (enabled?.source === "group" ? enabled : origins.find((o) => o.source === "group"))
    ?? origins.find((o) => o.source === "fleet")
    ?? enabled;
}

/**
 * Device notifications of one level as a section that stays small: one line with the state in effect and where it
 * comes from, and - on a group or node - the switch "Own settings for this group/node". The full settings table opens
 * when the level has its own settings (on load), when the switch is turned on, or with "Show settings" (read-only while
 * the level has none). Turning the switch off removes the level's own settings after a confirmation. The fleet has no
 * switch: its table is open when notifications are on in effect, otherwise behind "Show settings".
 */
export function DeviceNotificationSection({ scope, id, canEdit }: {
  scope: Scope;
  /** the group's or node's UUID */
  id?: string;
  canEdit: boolean;
}) {
  const { t } = useI18n();
  const d = (key: string, params?: Record<string, string | number>) => t(`deviceNotifications.section.${key}`, params);
  const url = scope === "fleet" ? URLS.fleet() : URLS[scope](id ?? "");
  const [answer, setAnswer] = useState<NotificationAnswer | null>(null);
  const [failed, setFailed] = useState(false);
  // open: the table is shown; editing: the switch is on (own settings, saved or about to be)
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [version, setVersion] = useState(0);

  const fetchAnswer = useCallback(() => apiClient.request<NotificationAnswer>(url, { showErrorToast: false }), [url]);
  const apply = useCallback((res: { ok: boolean; data?: NotificationAnswer | null }, initial: boolean) => {
    if (!res.ok || !res.data) { setFailed(true); return; }
    setFailed(false);
    setAnswer(res.data);
    const own = Object.keys(res.data.settings).length > 0;
    if (scope !== "fleet") setEditing(own);
    if (initial) setOpen(scope === "fleet" ? Boolean(inEffect(scope, res.data).values.enabled) : own);
    else if (own) setOpen(true);
  }, [scope]);

  useEffect(() => {
    let alive = true;
    fetchAnswer().then((res) => { if (alive) apply(res, true); });
    return () => { alive = false; };
  }, [fetchAnswer, apply]);

  if (failed) return <p className="text-sm text-muted-foreground">{t("deviceNotifications.loadFailed")}</p>;
  if (!answer) return <p className="text-sm text-muted-foreground">{t("common.loading")}</p>;

  const own = Object.keys(answer.settings).length > 0;
  const effective = inEffect(scope, answer);
  const v = effective.values;

  function source(o: FieldOrigin | undefined) {
    if (!o || o.source === "default") return d(scope === "fleet" ? "source.builtIn" : "source.inheritedBuiltIn");
    if (o.source === "fleet") {
      return scope === "fleet" ? d("source.fleet")
        : <>{d("source.inheritedFrom")} <Link href="/settings/device-notifications" className="text-primary hover:underline">{d("source.fleetDefault")}</Link></>;
    }
    if (o.source === "group" && o.group && !(scope === "group" && o.group.id === id)) {
      return <>{d("source.inheritedFromGroup")} <Link href={`/groups/${o.group.id}#device-notifications`} className="text-primary hover:underline">{o.group.name ?? o.group.id}</Link></>;
    }
    return d(`source.own.${scope}`);
  }

  // the state in words: off, or on with the notices shown; the deadline restart happens either way
  const kinds = [
    v.restart_show && "restart",
    v.update_installed_show && "update_installed",
    v.screen_share_show && "screen_share",
  ].filter(Boolean).map((k) => d(`kinds.${k}`));
  const state = !v.enabled ? d("off") : kinds.length ? d("on", { kinds: kinds.join(", ") }) : d("onNone");

  async function remove() {
    setRemoving(true);
    // a group: DELETE; a node: PUT {} (both audited, both answer like the GET)
    const res = await apiClient.request<NotificationAnswer>(url, scope === "group" ? { method: "DELETE", showErrorToast: false }
      : { method: "PUT", body: JSON.stringify({ settings: {} }), headers: { "Content-Type": "application/json" }, showErrorToast: false });
    setRemoving(false);
    setConfirming(false);
    if (!res.ok || !res.data) {
      toast.error(d("removeFailed"), { description: res.error ?? undefined });
      return;
    }
    toast.success(d(`removed.${scope}`));
    setAnswer(res.data);
    setEditing(false);
    setOpen(false);
    setVersion((n) => n + 1);
  }

  function toggleOwn() {
    if (!editing) { setEditing(true); setOpen(true); return; }
    // switched on but nothing saved yet: nothing to remove
    if (!own) { setEditing(false); setOpen(false); setVersion((n) => n + 1); return; }
    setConfirming(true);
  }

  return (
    <div className="space-y-4 text-sm" data-testid={`dn-section-${scope}`}>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <p data-testid="dn-summary">
          <span className="font-medium">{source(nearest(effective, scope === "group" ? id : undefined))}</span>
          <span className="text-muted-foreground">{" "}({state}; {d("deadline", { hours: v.deadline_hours })})</span>
        </p>
        {scope !== "fleet" && canEdit && (
          <label className="inline-flex items-center gap-2">
            <button type="button" role="switch" aria-checked={editing} data-testid="dn-own-switch"
              aria-label={d(`ownSwitch.${scope}`)} disabled={removing} onClick={toggleOwn}
              className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 ${editing ? "border-primary bg-primary" : "border-border bg-muted"}`}>
              <span aria-hidden="true" className={`inline-block size-3.5 rounded-full bg-background shadow transition-transform ${editing ? "translate-x-4" : "translate-x-0.5"}`} />
            </button>
            <span>{d(`ownSwitch.${scope}`)}</span>
          </label>
        )}
        {!(editing && scope !== "fleet") && (
          <Button type="button" variant="ghost" size="sm" data-testid="dn-toggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
            {open ? d("hide") : d("show")}
          </Button>
        )}
      </div>
      {editing && !own && scope !== "fleet" && (
        <p className="text-muted-foreground" data-testid="dn-own-hint">{d(`ownHint.${scope}`)}</p>
      )}
      {open && (
        <DeviceNotificationSettings key={`${version}-${editing}`} scope={scope} url={url}
          canEdit={canEdit && (scope === "fleet" || editing)} onSaved={() => { fetchAnswer().then((res) => apply(res, false)); }} />
      )}
      <Dialog open={confirming} onOpenChange={(o) => { if (!o && !removing) setConfirming(false); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{d(`confirm.title.${scope}`)}</DialogTitle>
            <DialogDescription>{d(`confirm.text.${scope}`)}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setConfirming(false)} disabled={removing}>{t("common.cancel")}</Button>
            <BusyButton type="button" variant="destructive" onAction={remove} disabled={removing} data-testid="dn-own-remove">
              {d("confirm.remove")}
            </BusyButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
