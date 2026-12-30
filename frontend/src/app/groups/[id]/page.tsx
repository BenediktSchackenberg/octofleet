"use client";
import { apiClient } from "@/lib/api-client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { ArrowLeft, BellRing, CalendarClock, ChevronRight, Download, FolderPlus, FolderTree, ListFilter, Loader2, Pencil, RefreshCw, Sparkles, Trash2, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Section } from "@/components/ui/facts";
import { OsIcon } from "@/components/ui/os-icon";
import { AddDevicesDialog } from "@/components/add-devices-dialog";
import { statusFromLastSeen } from "@/lib/node-status";
import { GroupFormDialog, MAX_GROUP_LEVELS, passGroupNotice, takeGroupNotice } from "@/components/group-form-dialog";
import { GroupDeleteDialog } from "@/components/group-delete-dialog";
import { GroupAuOptions } from "@/components/au-options";
import { DriverSetting } from "@/components/driver-setting";
import { ApplyingWindows } from "@/components/maintenance-windows";
import { DeviceNotificationSection } from "@/components/device-notification-section";
import type { GroupRule } from "@/components/group-rule-builder";
import { formatDateTime } from "@/lib/format";
import { useRecentlyOpened } from "@/hooks/useRecentlyOpened";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";

interface GroupMember {
  id: string;
  node_id: string;
  hostname: string;
  os_name: string | null;
  last_seen: string;
  is_online: boolean;
  assigned_at: string | null;
  assigned_by: string | null;
  /** a member of this group itself; otherwise it comes through the sub-groups in `via` */
  direct: boolean;
  via: string[];
  tags?: Array<{ id: string; name: string; color: string | null }>;
}

interface GroupDetail {
  id: string;
  name: string;
  description: string | null;
  parent_id: string | null;
  is_dynamic: boolean;
  dynamic_rule: GroupRule | null;
  color: string | null;
  created_at: string;
  members: GroupMember[];
  /** ancestors, top-level first (breadcrumb) */
  parents?: Array<{ id: string; name: string }>;
  /** direct sub-groups */
  children?: Array<{ id: string; name: string; is_dynamic: boolean; color: string | null; member_count: number }>;
}

/** online / away / offline by last contact, as everywhere (5 minutes, an hour) */
function contact(lastSeen: string): "online" | "away" | "offline" {
  return statusFromLastSeen(lastSeen, Date.now());
}
const CONTACT_TEXT = { online: "text-green-500", away: "text-amber-500", offline: "text-muted-foreground" } as const;

/** A group's page in the style of docs/UI-STYLE.md: name and one line of facts, a short action bar, then
 *  sections - the rule (dynamic groups), sub-groups and members - each in the shared table. */
export default function GroupDetailPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("groups:write");
  const g = (key: string, params?: Record<string, string | number>) => t(`groupDetail.${key}`, params);
  const params = useParams();
  const router = useRouter();
  const groupId = params.id as string;

  const [group, setGroup] = useState<GroupDetail | null>(null);
  const { nameRecent } = useRecentlyOpened();
  useEffect(() => {
    if (group?.name) nameRecent(`/groups/${String(params.id)}`, group.name);
  }, [group?.name, params.id, nameRecent]);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(false);
  const [creatingChild, setCreatingChild] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [evaluating, setEvaluating] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    fetchGroup();
    setNotice(takeGroupNotice(`/groups/${groupId}`));
  }, [groupId]); // eslint-disable-line react-hooks/exhaustive-deps

  // a link to a section of the page (#device-notifications from Settings -> Device notifications): the sections render
  // only once the group is loaded, so the browser's own jump to it found nothing
  const loaded = group !== null;
  useEffect(() => {
    if (!loaded || !window.location.hash) return;
    // after the router's own scroll to the top of a new page (as the node page's vulnerabilities do)
    const timer = setTimeout(() => document.getElementById(decodeURIComponent(window.location.hash.slice(1)))?.scrollIntoView(), 300);
    return () => clearTimeout(timer);
  }, [loaded]);

  async function fetchGroup() {
    const data = await apiClient.get<GroupDetail>(`/groups/${groupId}`, { showErrorToast: false });
    if (!data) { router.push("/groups"); return; }
    setGroup(data);
    setLoading(false);
  }



  async function handleRemoveMember(memberId: string) {
    const res = await apiClient.delete(`/groups/${groupId}/members/${encodeURIComponent(memberId)}`, { showErrorToast: false });
    if (res) await fetchGroup();
  }

  async function handleEvaluate() {
    setEvaluating(true);
    const data = await apiClient.post<{ added: number; removed: number }>(`/groups/${groupId}/evaluate`, {}, { showErrorToast: false });
    setEvaluating(false);
    if (data) { await fetchGroup(); setNotice(g("evaluated", { added: data.added, removed: data.removed })); }
    else setNotice(g("evaluateFailed"));
  }

  if (loading || !group) {
    return <main className="p-6"><Loader2 className="size-5 animate-spin text-muted-foreground" aria-label={t("common.loading")} /></main>;
  }
  const children = group.children ?? [];

  return (
    <main className="p-6 space-y-10">
      <header className="space-y-2">
        {/* the parent groups */}
        <nav aria-label={g("parents")} className="flex flex-wrap items-center gap-1 text-sm text-muted-foreground">
          <Link href="/groups" className="inline-flex items-center gap-1 text-primary hover:underline">
            <ArrowLeft className="size-3.5" aria-hidden="true" />{g("allGroups")}
          </Link>
          {(group.parents ?? []).map((p) => (
            <span key={p.id} className="inline-flex items-center gap-1">
              <ChevronRight className="size-3.5" aria-hidden="true" />
              <Link href={`/groups/${p.id}`} className="hover:underline">{p.name}</Link>
            </span>
          ))}
        </nav>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="flex items-center gap-2 text-2xl font-semibold">
              <span className="size-3 shrink-0 rounded-full" style={{ backgroundColor: group.color || "#3b82f6" }} aria-hidden="true" />
              {group.name}
            </h1>
            {/* one line of facts instead of tiles */}
            <p className="mt-1 flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
              {group.is_dynamic
                ? <span className="inline-flex items-center gap-1 text-purple-400"><Sparkles className="size-3.5" aria-hidden="true" />{g("typeDynamic")}</span>
                : <span>{g("typeStatic")}</span>}
              <span aria-hidden="true">·</span>
              <span>{t(group.members.length === 1 ? "groupsPage.membersOne" : "groupsPage.members", { count: group.members.length })}</span>
              {children.length > 0 && <><span aria-hidden="true">·</span><span>{t("groupsPage.subgroups", { count: children.length })}</span></>}
              <span aria-hidden="true">·</span>
              <span>{g("createdOn", { date: formatDateTime(group.created_at) })}</span>
            </p>
            {group.description && <p className="mt-1 text-sm">{group.description}</p>}
            {notice && <p role="status" className="mt-2 text-sm text-green-500">{notice}</p>}
          </div>
          {/* a short action bar; deleting in red, last */}
          {canWrite && <div className="flex flex-wrap gap-2">
            {group.is_dynamic && (
              <Button size="sm" variant="outline" onClick={handleEvaluate} disabled={evaluating}>
                <RefreshCw className={evaluating ? "animate-spin" : ""} aria-hidden="true" />{evaluating ? g("evaluating") : g("evaluate")}
              </Button>
            )}
            <Button size="sm" variant="outline" onClick={() => setEditing(true)}><Pencil aria-hidden="true" />{t("common.edit")}</Button>
            <Button size="sm" variant="outline" className="text-red-500" onClick={() => setDeleting(true)}><Trash2 aria-hidden="true" />{t("common.delete")}</Button>
          </div>}
        </div>
      </header>

      {/* the rule of a dynamic group, as words */}
      {group.is_dynamic && group.dynamic_rule && (
        <Section title={g("ruleTitle")} icon={ListFilter}
          action={canWrite ? <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>{g("editRule")}</Button> : undefined}>
          <RuleText rule={group.dynamic_rule} />
        </Section>
      )}

      {/* the group's update settings: "Include driver updates" for its nodes (and its sub-groups' nodes) */}
      {hasPermission("packages:read") && (
        <Section title={t("driverSetting.groupSection")} icon={Download} testId="group-update-settings">
          <DriverSetting level="group" id={group.id} canEdit={hasPermission("packages:write")} />
          <GroupAuOptions groupId={group.id} canEdit={hasPermission("packages:write")} />
          <p className="text-xs text-muted-foreground">{t("driverSetting.groupHint")}</p>
        </Section>
      )}

      {/* the maintenance windows that apply to the group's nodes: its own, its parent groups', all nodes - they decide
          when "Only in maintenance windows" deployments install and, in that mode, deadline restarts */}
      {hasPermission("settings:read") && (
        <Section title={t("maintenancePage.title")} icon={CalendarClock} testId="group-maintenance-windows">
          <ApplyingWindows scope="group" id={group.id} />
          <p className="text-xs text-muted-foreground">{g("maintenanceHint")}</p>
        </Section>
      )}

      {/* device notifications for the group's nodes: one line (what is in effect and where it comes from) and the
          switch "Own settings for this group"; the table opens when the group has its own (#device-notifications) */}
      {hasPermission("settings:read") && (
        <Section id="device-notifications" title={t("deviceNotifications.title")} icon={BellRing} testId="group-device-notifications">
          <DeviceNotificationSection scope="group" id={group.id} canEdit={hasPermission("settings:write")} />
        </Section>
      )}

      <Section title={g("subgroups", { count: children.length })} icon={FolderTree}
        action={canWrite ? <Button size="sm" variant="outline" onClick={() => setCreatingChild(true)}
          disabled={(group.parents?.length ?? 0) + 1 >= MAX_GROUP_LEVELS}
          title={(group.parents?.length ?? 0) + 1 >= MAX_GROUP_LEVELS ? t("groupForm.depthHint", { levels: MAX_GROUP_LEVELS }) : undefined}>
          <FolderPlus aria-hidden="true" />{g("addSubgroup")}</Button> : undefined}>
        {children.length === 0 ? (
          <p className="text-sm text-muted-foreground">{g("noSubgroups")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("common.name")}</TableHead>
                <TableHead>{t("groupsPage.type")}</TableHead>
                <TableHead className="text-right">{t("groupsPage.membersColumn")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {children.map((c) => (
                <TableRow key={c.id} className="cursor-pointer" onClick={() => router.push(`/groups/${c.id}`)}>
                  <TableCell>
                    <span className="inline-flex items-center gap-2">
                      <span className="size-2.5 rounded-full" style={{ backgroundColor: c.color || "#3b82f6" }} aria-hidden="true" />
                      <Link href={`/groups/${c.id}`} onClick={(e) => e.stopPropagation()} className="font-medium hover:underline">{c.name}</Link>
                    </span>
                  </TableCell>
                  <TableCell className={c.is_dynamic ? "text-purple-400" : "text-muted-foreground"}>{c.is_dynamic ? t("groupsPage.dynamic") : t("groupsPage.static")}</TableCell>
                  <TableCell className="text-right tabular-nums">{c.member_count}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <p className="mt-2 text-xs text-muted-foreground">{g("subgroupsHint")}</p>
      </Section>

      <Section title={g("membersCount", { count: group.members.length })} icon={Users}
        action={!group.is_dynamic && canWrite ? <AddDevicesDialog groupId={groupId} onMembersAdded={fetchGroup} /> : undefined}>
        <p className="mb-3 text-sm text-muted-foreground">{group.is_dynamic ? g("membersDynamic") : g("membersStatic")}</p>
        {group.members.length === 0 ? (
          <p className="text-sm text-muted-foreground">{group.is_dynamic ? g("noMembersDynamic") : g("noMembersStatic")}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("nodes.hostname")}</TableHead>
                <TableHead>{t("nodeDetail.headerTags")}</TableHead>
                <TableHead>{t("common.status")}</TableHead>
                <TableHead>{t("nodes.os")}</TableHead>
                <TableHead>{t("nodes.lastSeen")}</TableHead>
                <TableHead>{t("groupDetail.columns.membership")}</TableHead>
                {!group.is_dynamic && canWrite && <TableHead />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {group.members.map((m) => {
                const state = contact(m.last_seen);
                return (
                  <TableRow key={m.id} className="cursor-pointer" onClick={() => router.push(`/nodes/${m.id}`)}>
                    <TableCell>
                      <Link href={`/nodes/${m.id}`} onClick={(e) => e.stopPropagation()} className="font-medium hover:underline">{m.hostname}</Link>
                    </TableCell>
                    <TableCell>
                      {(m.tags ?? []).length === 0 ? <span className="text-muted-foreground">-</span> : (
                        <span className="flex flex-wrap gap-x-2">
                          {(m.tags ?? []).map((tag) => (
                            <Link key={tag.id} href={`/nodes?tag=${encodeURIComponent(String(tag.id))}`} onClick={(e) => e.stopPropagation()}
                              className="hover:underline" style={tag.color ? { color: tag.color } : undefined}>{tag.name}</Link>
                          ))}
                        </span>
                      )}
                    </TableCell>
                    <TableCell className={CONTACT_TEXT[state]}>{t(state === "away" ? "groupDetail.away" : `common.${state}`)}</TableCell>
                    <TableCell className="text-muted-foreground">
                      <span className="inline-flex items-center gap-1.5"><OsIcon os={m.os_name} className="size-4" />{m.os_name || "-"}</span>
                    </TableCell>
                    <TableCell className="text-muted-foreground whitespace-nowrap">{formatDateTime(m.last_seen)}</TableCell>
                    <TableCell className="text-muted-foreground whitespace-nowrap" title={m.assigned_by || undefined}>
                      {m.direct ? t("groupDetail.directSince", { date: formatDateTime(m.assigned_at) })
                        : t("groupDetail.viaGroups", { groups: m.via.join(", ") })}
                    </TableCell>
                    {!group.is_dynamic && canWrite && (
                      <TableCell className="text-right">
                        {m.direct && <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); handleRemoveMember(m.id); }}
                          aria-label={g("removeMember", { name: m.hostname })}>{g("remove")}</Button>}
                      </TableCell>
                    )}
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Section>

      {editing && (
        <GroupFormDialog
          group={{ id: group.id, name: group.name, description: group.description, color: group.color, parent_id: group.parent_id,
                   is_dynamic: group.is_dynamic, dynamic_rule: group.dynamic_rule }}
          onClose={() => setEditing(false)}
          onSaved={async (_id, text) => { setEditing(false); setNotice(text); await fetchGroup(); }} />
      )}
      {creatingChild && (
        <GroupFormDialog parentId={group.id} onClose={() => setCreatingChild(false)}
          onSaved={(id, text) => { setCreatingChild(false); passGroupNotice(text); router.push(`/groups/${id}`); }} />
      )}
      {deleting && (
        <GroupDeleteDialog group={group} onClose={() => setDeleting(false)}
          onDeleted={(text) => { passGroupNotice(text); router.push("/groups"); }} />
      )}
    </main>
  );
}

/** A rule as sentences: "Members are the nodes that match all of these conditions:" and one line per condition */
function RuleText({ rule }: { rule: GroupRule }) {
  const { t } = useI18n();
  const r = (key: string) => t(`groupRule.${key}`);
  const conditions = rule.conditions ?? [];
  if (conditions.length === 0) return <p className="text-sm text-muted-foreground">{t("groupDetail.rule.none")}</p>;
  return (
    <div className="space-y-1.5 text-sm">
      <p className="text-muted-foreground">{r("match")} {r(rule.operator === "OR" ? "any" : "all")} {r("ofTheseConditions")}</p>
      <ul className="border-t">
        {conditions.map((c, i) => (
          <li key={i} className="border-b py-1.5">
            <span className="font-medium">{r(`fields.${c.field}`)}</span>{" "}
            <span className="text-muted-foreground">{r(`ops.${c.op}`)}</span>{" "}
            <span className="font-mono">{typeof c.value === "boolean" ? r(c.value ? "yes" : "no") : String(c.value)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
