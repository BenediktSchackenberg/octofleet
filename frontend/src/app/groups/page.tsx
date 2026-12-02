"use client";
import { apiClient } from "@/lib/api-client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Section } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { LoadingSpinner } from "@/components/ui-components";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ChevronDown, ChevronRight, FolderPlus, FolderTree, Pencil, Plus, Sparkles, Tag, Trash2 } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import { TagsManager } from "@/components/tags-manager";
import { ListPager, ListSearch, PAGE_SIZE, matchesWords } from "@/components/list-pager";
import { GroupFormDialog, MAX_GROUP_LEVELS, groupLevel, passGroupNotice, takeGroupNotice, type GroupFormValue } from "@/components/group-form-dialog";
import { GroupDeleteDialog } from "@/components/group-delete-dialog";

interface Group {
  id: string;
  name: string;
  description: string | null;
  parent_id: string | null;
  is_dynamic: boolean;
  color: string | null;
  member_count: number;
  dynamic_rule: GroupFormValue["dynamic_rule"];
}

interface TagInfo { id: string }

/** The groups as a tree: top-level groups first, each followed by its sub-groups (any depth), by name;
 *  `roots` limits it to some top-level groups (a page of them) */
function treeRows(groups: Group[], collapsed: Set<string>, roots?: Set<string>): Array<{ group: Group; depth: number; children: number }> {
  const byParent = new Map<string | null, Group[]>();
  const ids = new Set(groups.map((g) => g.id));
  for (const g of groups) {
    const parent = g.parent_id && ids.has(g.parent_id) ? g.parent_id : null;
    byParent.set(parent, [...(byParent.get(parent) ?? []), g]);
  }
  for (const list of byParent.values()) list.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
  const rows: Array<{ group: Group; depth: number; children: number }> = [];
  const walk = (parent: string | null, depth: number) => {
    for (const g of byParent.get(parent) ?? []) {
      if (parent === null && roots && !roots.has(g.id)) continue;
      const children = (byParent.get(g.id) ?? []).length;
      rows.push({ group: g, depth, children });
      if (!collapsed.has(g.id) && depth < 20) walk(g.id, depth + 1);
    }
  };
  walk(null, 0);
  return rows;
}

export default function GroupsPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("groups:write");
  const router = useRouter();
  const [groups, setGroups] = useState<Group[]>([]);
  const [tags, setTags] = useState<TagInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  // the new-group dialog; parentId set when it was opened from a group's row (a sub-group)
  const [creating, setCreating] = useState<{ parentId: string | null } | null>(null);
  // a group edited or about to be deleted from its row
  const [editing, setEditing] = useState<Group | null>(null);
  const [deleting, setDeleting] = useState<Group | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // a message from the page before (a group deleted on its own page)
  useEffect(() => { fetchData(); setNotice(takeGroupNotice("/groups")); }, []);

  async function fetchData() {
    try {
      const [groupsRes, tagsRes] = await Promise.all([
        apiClient.get<{ groups: Group[] }>(`/groups`, { showErrorToast: false }),
        apiClient.get<{ tags: TagInfo[] }>(`/tags`, { showErrorToast: false }),
      ]);
      if (groupsRes) setGroups(groupsRes.groups || []);
      if (tagsRes) setTags(tagsRes.tags || []);
    } catch (e) {
      console.error("Failed to fetch groups:", e);
    } finally {
      setLoading(false);
    }
  }

  // thousands of groups: a page of top-level groups with their sub-groups; a search lists the matches
  // (name, path or description) flat, with their path
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const byId = useMemo(() => new Map(groups.map((g) => [g.id, g])), [groups]);
  const pathOf = useMemo(() => (g: Group) => {
    const names: string[] = [];
    let p = g.parent_id ? byId.get(g.parent_id) : undefined;
    for (let i = 0; p && i < 20; i++) { names.unshift(p.name); p = p.parent_id ? byId.get(p.parent_id) : undefined; }
    return names.join(" › ");
  }, [byId]);
  const roots = useMemo(() => groups.filter((g) => !g.parent_id || !byId.has(g.parent_id))
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" })), [groups, byId]);
  const matches = useMemo(() => query.trim() === "" ? null
    : groups.filter((g) => matchesWords(`${pathOf(g)} ${g.name} ${g.description ?? ""}`, query))
        .sort((a, b) => `${pathOf(a)} ${a.name}`.localeCompare(`${pathOf(b)} ${b.name}`, undefined, { sensitivity: "base" })),
    [groups, query, pathOf]);
  const total = matches ? matches.length : roots.length;
  const rows = useMemo(() => {
    if (matches) {
      const childCount = (id: string) => groups.filter((g) => g.parent_id === id).length;
      return matches.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map((g) => ({ group: g, depth: 0, children: 0, path: pathOf(g), subgroups: childCount(g.id) }));
    }
    const pageRoots = new Set(roots.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map((g) => g.id));
    return treeRows(groups, collapsed, pageRoots).map((r) => ({ ...r, path: "", subgroups: r.children }));
  }, [matches, roots, groups, collapsed, page, pathOf]);
  useEffect(() => { setPage(0); }, [query]);
  // the expand/collapse column only when there is a sub-group; otherwise the names start at the left like the tags
  const nested = useMemo(() => groups.some((g) => g.parent_id && groups.some((p) => p.id === g.parent_id)), [groups]);


  const toggle = (id: string) => setCollapsed((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  if (loading) {
    return <div className="flex justify-center py-12"><LoadingSpinner size="lg" /></div>;
  }

  return (
    <div className="p-6 space-y-10">
      {/* title, one line, the one main action */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">{t("groupsPage.title")}</h1>
          <p className="text-sm text-muted-foreground">{t("groupsPage.summary", { groups: groups.length, tags: tags.length })}</p>
        </div>
        {canWrite && (
          <Button size="sm" onClick={() => setCreating({ parentId: null })}>
            <Plus aria-hidden="true" /> {t("groupsPage.create")}
          </Button>
        )}
      </div>

      {notice && <p role="status" className="text-sm text-muted-foreground">{notice}</p>}

      {/* Groups as a tree: sub-groups under their parent; a row opens the group */}
      <Section title={t("groupsPage.groupsSection", { count: groups.length })} icon={FolderTree}>
          {groups.length > 0 && (
            <div className="mb-3"><ListSearch value={query} onChange={setQuery} label={t("groupsPage.searchGroups")} /></div>
          )}
          {groups.length > 0 && total === 0 && <p className="text-sm text-muted-foreground">{t("groupsPage.noMatch")}</p>}
          {groups.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("groupsPage.none")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("common.name")}</TableHead>
                  <TableHead>{t("groupsPage.type")}</TableHead>
                  <TableHead className="text-right">{t("groupsPage.membersColumn")}</TableHead>
                  <TableHead>{t("common.description")}</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map(({ group, depth, children, path, subgroups }) => {
                  const open = !collapsed.has(group.id);
                  const Chevron = open ? ChevronDown : ChevronRight;
                  return (
                    <TableRow key={group.id} className="cursor-pointer" onClick={() => router.push(`/groups/${group.id}`)}>
                      <TableCell>
                        <span className="inline-flex items-center gap-2" style={{ paddingLeft: `${depth * 1.25}rem` }}>
                          {children > 0 ? (
                            <button type="button" onClick={(e) => { e.stopPropagation(); toggle(group.id); }}
                              aria-expanded={open} aria-label={t(open ? "groupsPage.collapse" : "groupsPage.expand", { name: group.name })}
                              className="rounded p-0.5 text-muted-foreground hover:text-foreground">
                              <Chevron className="size-4" aria-hidden="true" />
                            </button>
                          ) : nested ? <span className="inline-block w-5" /> : null}
                          <span className="size-2.5 rounded-full" style={{ backgroundColor: group.color || "#3b82f6" }} aria-hidden="true" />
                          <Link href={`/groups/${group.id}`} onClick={(e) => e.stopPropagation()} className="font-medium hover:underline">{group.name}</Link>
                          {subgroups > 0 && <span className="text-xs text-muted-foreground">{t("groupsPage.subgroups", { count: subgroups })}</span>}
                          {path && <span className="text-xs text-muted-foreground">{t("groupsPage.inPath", { path })}</span>}
                        </span>
                      </TableCell>
                      <TableCell>
                        {group.is_dynamic
                          ? <span className="inline-flex items-center gap-1 text-purple-400"><Sparkles className="size-3.5" aria-hidden="true" />{t("groupsPage.dynamic")}</span>
                          : <span className="text-muted-foreground">{t("groupsPage.static")}</span>}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{group.member_count}</TableCell>
                      <TableCell className="max-w-md truncate text-muted-foreground" title={group.description ?? undefined}>{group.description || "-"}</TableCell>
                      <TableCell className="text-right whitespace-nowrap">
                        {canWrite && (<>
                        <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setCreating({ parentId: group.id }); }}
                          disabled={groupLevel(groups, group.id) >= MAX_GROUP_LEVELS}
                          aria-label={t("groupsPage.addSubgroup", { name: group.name })}
                          title={groupLevel(groups, group.id) >= MAX_GROUP_LEVELS ? t("groupForm.depthHint", { levels: MAX_GROUP_LEVELS }) : t("groupsPage.addSubgroup", { name: group.name })}>
                          <FolderPlus aria-hidden="true" />
                        </Button>
                        <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setEditing(group); }}
                          aria-label={t("groupsPage.edit", { name: group.name })} title={t("groupsPage.edit", { name: group.name })}>
                          <Pencil aria-hidden="true" />
                        </Button>
                        <Button size="sm" variant="ghost" className="text-red-500" onClick={(e) => { e.stopPropagation(); setDeleting(group); }}
                          aria-label={t("groupsPage.delete", { name: group.name })} title={t("groupsPage.delete", { name: group.name })}>
                          <Trash2 aria-hidden="true" />
                        </Button>
                        </>)}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
          <ListPager page={page} total={total} onPage={setPage} />
          <p className="mt-3 text-xs text-muted-foreground">{t("groupsPage.treeHint")}</p>
      </Section>

      {/* Tags: rename, colour, delete - with where each is used */}
      <Section title={t("groupsPage.tagsSection", { count: tags.length })} icon={Tag}>
        <TagsManager onChanged={fetchData} />
      </Section>

      {creating && (
        <GroupFormDialog parentId={creating.parentId} onClose={() => setCreating(null)}
          onSaved={(id, text) => { setCreating(null); passGroupNotice(text); router.push(`/groups/${id}`); }} />
      )}
      {editing && (
        <GroupFormDialog group={editing} onClose={() => setEditing(null)}
          onSaved={(_id, text) => { setEditing(null); setNotice(text); fetchData(); }} />
      )}
      {deleting && (
        <GroupDeleteDialog group={deleting} onClose={() => setDeleting(null)}
          onDeleted={(text) => { setDeleting(null); setNotice(text); fetchData(); }} />
      )}
    </div>
  );
}
