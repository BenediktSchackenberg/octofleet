"use client";
import { BackToSettings } from "@/components/ui/BackToSettings";

import Link from "next/link";
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";
import { PERMISSION_CATEGORIES } from "@/lib/permissions";
import { useEffect, useState, useCallback } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LoadingSpinner } from "@/components/ui-components";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { toast } from "sonner";
import { motion, AnimatePresence } from "framer-motion";
import { Shield, Users, ScrollText, Lock, Unlock, Plus, Pencil, Trash2, Filter, User as UserIcon, Eye, X } from "lucide-react";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { useAuth } from "@/lib/auth-context";
import { PasswordRuleList } from "@/components/PasswordRuleList";
import { checkPassword, firstBrokenRule, translatePasswordError, usePasswordRules } from "@/lib/password-rules";
import { SearchInput } from "@/components/ui/search-input";
import { BusyButton } from "@/components/ui/busy-button";

/** The audit log page, filtered to users and roles */
const USERS_AUDIT_HREF = "/audit?resource_type=user,role";

// ─── Types ───────────────────────────────────────────────────────────

interface User {
  id: string;
  username: string;
  email: string | null;
  displayName: string | null;
  isActive: boolean;
  isSuperuser: boolean;
  createdAt: string;
  lastLogin: string | null;
  roles: string[];
}

interface Role {
  id: string;
  name: string;
  description: string | null;
  permissions: string[];
  isSystem: boolean;
  userCount?: number;
}

interface ScopeEntry {
  id: string;
  roleId: string;
  roleName: string;
  groupId: string | null;
  groupName: string | null;
  createdAt: string;
}

// ─── Helpers ─────────────────────────────────────────────────────────

function formatDate(dateStr: string | null) {
  if (!dateStr) return "-";
  return formatDateTime(dateStr, {
    day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

// ─── Permission Picker Component ─────────────────────────────────────

/** Locale key of a permission's label and description: "api-keys:read" -> rolePermissions.api-keys.read */
function permissionKey(perm: string) {
  const [resource, action] = perm.split(":");
  return `rolePermissions.${resource}.${action}`;
}

function PermissionPicker({ selected, onChange }: { selected: string[]; onChange: (p: string[]) => void }) {
  const { t } = useI18n();
  const toggle = (perm: string) => {
    onChange(selected.includes(perm) ? selected.filter(p => p !== perm) : [...selected, perm]);
  };
  const toggleCategory = (perms: string[]) => {
    const allSelected = perms.every(p => selected.includes(p));
    if (allSelected) {
      onChange(selected.filter(p => !perms.includes(p)));
    } else {
      onChange([...new Set([...selected, ...perms])]);
    }
  };

  return (
    <div className="space-y-3 max-h-[400px] overflow-y-auto pr-2">
      {Object.entries(PERMISSION_CATEGORIES).map(([key, permissions]) => (
        <div key={key} className="space-y-1">
          <div
            className="flex items-center gap-2 cursor-pointer select-none"
            onClick={() => toggleCategory(permissions)}
          >
            <Checkbox
              checked={permissions.every(p => selected.includes(p))}
              className="pointer-events-none"
            />
            <span className="text-sm font-medium">{t(`permissionCategories.${key}`)}</span>
          </div>
          <div className="ml-6 flex flex-wrap gap-1">
            {permissions.map(perm => (
              <Badge
                key={perm}
                data-permission={perm}
                variant={selected.includes(perm) ? "default" : "outline"}
                className="cursor-pointer text-xs"
                onClick={() => toggle(perm)}
                title={`${t(`${permissionKey(perm)}.description`)} (${perm})`}
              >
                {t(`${permissionKey(perm)}.label`)}
              </Badge>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

// ═════════════════════════════════════════════════════════════════════
// Main Page
// ═════════════════════════════════════════════════════════════════════

export default function UsersPage() {
  const [tab, setTab] = useTabParam<"users" | "roles">("users", ["users", "roles"]);
  const { t } = useI18n();

  // The audit log has its own page; old links to ?tab=audit open it with the users and roles filter
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("tab") === "audit") window.location.replace(USERS_AUDIT_HREF);
  }, []);
  const [users, setUsers] = useState<User[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [loading, setLoading] = useState(true);

  const fetchData = useCallback(async () => {
    try {
      const [usersRes, rolesRes] = await Promise.all([
        apiClient.get<{ users: User[] }>("/users", { camelCase: true, showErrorToast: false }),
        apiClient.get<{ roles: Role[] }>("/roles", { camelCase: true, showErrorToast: false }),
      ]);
      if (usersRes) setUsers(usersRes.users || []);
      if (rolesRes) setRoles(rolesRes.roles || []);
    } catch (e) {
      console.error("Fetch failed:", e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  if (loading) {
    return (
      <div className="min-h-screen bg-background p-6">
        <BackToSettings />
        <h1 className="text-2xl font-bold mb-6">{t("users.pageTitle")}</h1>
        <div className="flex justify-center py-12"><LoadingSpinner size="lg" /></div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background p-6">
      <div className="mb-6">
        <BackToSettings />
        <h1 className="text-2xl font-bold">{t("users.pageTitle")}</h1>
        <p className="text-muted-foreground">{t("users.pageSubtitle")}</p>
      </div>

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4">
          <TabsTrigger value="users" className="gap-2"><Users className="h-4 w-4" /> {t("users.title")}</TabsTrigger>
          <TabsTrigger value="roles" className="gap-2"><Shield className="h-4 w-4" /> {t("users.roles")}</TabsTrigger>
        </TabsList>
        <Button variant="outline" size="sm" asChild className="ml-2 mb-4 align-top">
          <Link href={USERS_AUDIT_HREF}><ScrollText className="h-4 w-4 mr-2" /> {t("audit.usersAndRolesLink")}</Link>
        </Button>

        <AnimatePresence mode="wait">
          <motion.div key={tab} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.15 }}>
            <TabsContent value="users" forceMount={tab === "users" ? true : undefined} className={tab !== "users" ? "hidden" : ""}>
              <UsersTab users={users} roles={roles} refresh={fetchData} />
            </TabsContent>
            <TabsContent value="roles" forceMount={tab === "roles" ? true : undefined} className={tab !== "roles" ? "hidden" : ""}>
              <RolesTab roles={roles} refresh={fetchData} />
            </TabsContent>
          </motion.div>
        </AnimatePresence>
      </Tabs>
    </div>
  );
}

// ═════════════════════════════════════════════════════════════════════
// Tab 1: Users
// ═════════════════════════════════════════════════════════════════════

function UsersTab({ users, roles, refresh }: { users: User[]; roles: Role[]; refresh: () => void }) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("users:write");
  const [showCreate, setShowCreate] = useState(false);
  const [newUser, setNewUser] = useState({ username: "", password: "", email: "", display_name: "" });
  const rules = usePasswordRules();
  const newUserChecks = checkPassword(rules, newUser.password, { username: newUser.username });
  const [selectedUser, setSelectedUser] = useState<User | null>(null);
  const [search, setSearch] = useState("");
  const [sortField, setSortField] = useState<string>("username");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");

  const filtered = users
    .filter(u => !search || u.username.toLowerCase().includes(search.toLowerCase()) || (u.displayName || "").toLowerCase().includes(search.toLowerCase()))
    .sort((a, b) => {
      const av = (a as unknown as Record<string, unknown>)[sortField] ?? "";
      const bv = (b as unknown as Record<string, unknown>)[sortField] ?? "";
      const cmp = String(av).localeCompare(String(bv));
      return sortDir === "asc" ? cmp : -cmp;
    });

  const toggleSort = (field: string) => {
    if (sortField === field) setSortDir(d => d === "asc" ? "desc" : "asc");
    else { setSortField(field); setSortDir("asc"); }
  };

  async function createUser() {
    const res = await apiClient.post("/users", newUser, { showErrorToast: true });
    if (res) {
      toast.success(t("users.userCreated"));
      setShowCreate(false);
      setNewUser({ username: "", password: "", email: "", display_name: "" });
      refresh();
    }
  }

  async function deleteUser(userId: string, name: string) {
    if (!(await confirm({ title: t("users.deleteConfirm", { name }), confirmLabel: t("common.delete"), tone: "danger",
      testId: "user-delete-confirm" }))) return;
    const res = await apiClient.delete(`/users/${userId}`);
    if (res) { toast.success(t("users.userDeleted")); refresh(); }
  }

  async function toggleActive(userId: string, isActive: boolean) {
    await apiClient.put(`/users/${userId}`, { is_active: !isActive });
    toast.success(isActive ? t("users.userDisabled") : t("users.userEnabled"));
    refresh();
  }

  async function assignRole(userId: string, roleName: string) {
    await apiClient.post(`/users/${userId}/roles/${roleName}`, {});
    toast.success(t("users.roleAssigned", { role: roleName }));
    refresh();
  }

  async function removeRole(userId: string, roleName: string) {
    await apiClient.delete(`/users/${userId}/roles/${roleName}`);
    toast.success(t("users.roleRemoved", { role: roleName }));
    refresh();
  }

  return (
    <>
      {dialog}
      {/* Toolbar */}
      <div className="flex items-center justify-between mb-4">
        <SearchInput value={search} onChange={setSearch} label={t("common.search")} className="w-64" testId="users-search" />
        {canWrite && <Dialog open={showCreate} onOpenChange={setShowCreate}>
          <DialogTrigger asChild>
            <Button><Plus className="h-4 w-4 mr-2" /> {t("users.createUser")}</Button>
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{t("users.createDialogTitle")}</DialogTitle>
              <DialogDescription>{t("users.createDialogDescription")}</DialogDescription>
            </DialogHeader>
            <div className="grid gap-4 py-4">
              <div className="grid gap-2">
                <Label>{t("users.username")} *</Label>
                <Input value={newUser.username} onChange={e => setNewUser({ ...newUser, username: e.target.value })} placeholder="john.doe" />{/* i18n-ignore: example user name */}
              </div>
              <div className="grid gap-2">
                <Label>{t("users.password")} *</Label>
                <Input type="password" autoComplete="new-password" value={newUser.password} onChange={e => setNewUser({ ...newUser, password: e.target.value })} />
                <PasswordRuleList checks={newUserChecks} typed={newUser.password.length > 0} />
              </div>
              <div className="grid gap-2">
                <Label>{t("users.email")}</Label>
                <Input value={newUser.email} onChange={e => setNewUser({ ...newUser, email: e.target.value })} placeholder="john@example.com" />{/* i18n-ignore: example email address */}
              </div>
              <div className="grid gap-2">
                <Label>{t("users.displayName")}</Label>
                <Input value={newUser.display_name} onChange={e => setNewUser({ ...newUser, display_name: e.target.value })} />
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setShowCreate(false)}>{t("common.cancel")}</Button>
              <BusyButton onAction={createUser} disabled={!newUser.username || !newUser.password || firstBrokenRule(newUserChecks) !== null}>{t("common.create")}</BusyButton>
            </DialogFooter>
          </DialogContent>
        </Dialog>}
      </div>

      {/* Users Table */}
      <Card>
        <CardContent className="pt-6">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="cursor-pointer select-none" onClick={() => toggleSort("username")}>{t("users.user")} {sortField === "username" && (sortDir === "asc" ? "↑" : "↓")}</TableHead>
                <TableHead>{t("users.email")}</TableHead>
                <TableHead>{t("users.roles")}</TableHead>
                <TableHead className="cursor-pointer select-none" onClick={() => toggleSort("isActive")}>{t("users.status")}</TableHead>
                <TableHead className="cursor-pointer select-none" onClick={() => toggleSort("lastLogin")}>{t("users.lastLogin")}</TableHead>
                <TableHead className="text-right">{t("common.actions")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map(user => (
                <TableRow key={user.id} className="cursor-pointer" onClick={() => setSelectedUser(user)}>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <UserIcon className="h-4 w-4 text-muted-foreground" />
                      <div>
                        <div className="font-medium">{user.displayName || user.username}</div>
                        <div className="text-xs text-muted-foreground">@{user.username}</div>
                      </div>
                      {user.isSuperuser && <Badge variant="default" className="ml-2">{t("users.superuser")}</Badge>}
                    </div>
                  </TableCell>
                  <TableCell className="text-muted-foreground">{user.email || "-"}</TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      {user.roles.map(r => <Badge key={r} variant="default" className="text-xs">{r}</Badge>)}
                      {user.roles.length === 0 && <span className="text-xs text-muted-foreground">{t("users.noRoles")}</span>}
                    </div>
                  </TableCell>
                  <TableCell>
                    <Badge variant={user.isActive ? "default" : "destructive"} className={canWrite ? "cursor-pointer" : undefined} onClick={canWrite ? e => { e.stopPropagation(); toggleActive(user.id, user.isActive); } : undefined}>
                      {user.isActive ? <><Unlock className="h-3 w-3 mr-1" />{t("users.active")}</> : <><Lock className="h-3 w-3 mr-1" />{t("users.disabled")}</>}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-muted-foreground text-sm">{formatDate(user.lastLogin)}</TableCell>
                  <TableCell className="text-right" onClick={e => e.stopPropagation()}>
                    <Button variant="ghost" size="sm" onClick={() => setSelectedUser(user)}><Eye className="h-4 w-4" /></Button>
                    <Button variant="ghost" size="sm" asChild title={t("audit.actionsByUser")}>
                      <Link href={`/audit?user=${user.id}`}><ScrollText className="h-4 w-4" /></Link>
                    </Button>
                    {canWrite && <BusyButton variant="ghost" size="sm" onAction={() => deleteUser(user.id, user.username)} aria-label={t("users.deleteUser", { name: user.username })} className="text-red-500 hover:text-red-400"><Trash2 className="h-4 w-4" /></BusyButton>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* User Detail Sheet */}
      <Sheet open={!!selectedUser} onOpenChange={open => { if (!open) setSelectedUser(null); }}>
        <SheetContent className="w-[480px] sm:max-w-lg overflow-y-auto">
          {selectedUser && (
            <UserDetailPanel user={selectedUser} roles={roles} refresh={() => { refresh(); setSelectedUser(null); }} assignRole={assignRole} removeRole={removeRole} />
          )}
        </SheetContent>
      </Sheet>
    </>
  );
}

function UserDetailPanel({ user, roles, refresh, assignRole, removeRole }: {
  user: User; roles: Role[]; refresh: () => void;
  assignRole: (uid: string, role: string) => void;
  removeRole: (uid: string, role: string) => void;
}) {
  const [scopes, setScopes] = useState<ScopeEntry[]>([]);
  const [resetPassword, setResetPassword] = useState("");
  const [mustChangePassword, setMustChangePassword] = useState(true);
  const [resetting, setResetting] = useState(false);
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("users:write");
  const rules = usePasswordRules();
  const resetChecks = checkPassword(rules, resetPassword, { username: user.username, history: true });

  async function resetAccountPassword() {
    setResetting(true);
    try {
      const result = await apiClient.request<{ status: string }>(`/users/${user.id}/password`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ new_password: resetPassword, must_change_password: mustChangePassword }),
        showErrorToast: false,
      });
      if (result.ok) {
        setResetPassword("");
        toast.success(t("users.passwordResetDone"));
        refresh();
      } else toast.error(translatePasswordError(t, result.error));
    } finally { setResetting(false); }
  }

  useEffect(() => {
    apiClient.get<{ scopes: ScopeEntry[] }>(`/users/${user.id}/scopes`, { camelCase: true, showErrorToast: false })
      .then(r => { if (r) setScopes(r.scopes || []); });
  }, [user.id]);

  return (
    <>
      <SheetHeader>
        <SheetTitle className="flex items-center gap-2">
          <UserIcon className="h-5 w-5" /> {user.displayName || user.username}
        </SheetTitle>
      </SheetHeader>
      <div className="mt-6 space-y-6">
        <div className="grid grid-cols-2 gap-4 text-sm">
          <div><span className="text-muted-foreground">{t("users.username")}</span><p className="font-medium">@{user.username}</p></div>
          <div><span className="text-muted-foreground">{t("users.email")}</span><p className="font-medium">{user.email || "-"}</p></div>
          <div><span className="text-muted-foreground">{t("users.status")}</span><p>{user.isActive ? t("users.active") : t("users.disabled")}</p></div>
          <div><span className="text-muted-foreground">{t("users.created")}</span><p>{formatDate(user.createdAt)}</p></div>
          <div><span className="text-muted-foreground">{t("users.lastLogin")}</span><p>{formatDate(user.lastLogin)}</p></div>
        </div>

        {canWrite && <div className="space-y-3 border-t border-zinc-800 pt-4">
          <h3 className="text-sm font-medium">{t("users.resetPassword")}</h3>
          <p className="text-xs text-muted-foreground">{t("users.resetPasswordHint")}</p>
          <Input type="password" autoComplete="new-password" placeholder={t("users.newPassword")} value={resetPassword}
            onChange={e => setResetPassword(e.target.value)} />
          <PasswordRuleList checks={resetChecks} typed={resetPassword.length > 0} />
          <label className="flex items-center gap-2 text-sm">
            <Checkbox checked={mustChangePassword} onCheckedChange={value => setMustChangePassword(value === true)} />
            {t("users.requireChange")}
          </label>
          <Button onClick={resetAccountPassword} disabled={resetting || !resetPassword || firstBrokenRule(resetChecks) !== null}>{t("users.resetPassword")}</Button>
        </div>}

        {/* Global Roles */}
        <div>
          <h3 className="text-sm font-medium mb-2">{t("users.globalRoles")}</h3>
          <div className="flex flex-wrap gap-2">
            {roles.map(role => {
              const has = user.roles.includes(role.name);
              return (
                <Badge
                  key={role.id}
                  variant={has ? "default" : "outline"}
                  className={`${canWrite ? "cursor-pointer" : ""} ${has ? "" : "opacity-50"}`}
                  onClick={canWrite ? () => has ? removeRole(user.id, role.name) : assignRole(user.id, role.name) : undefined}
                >
                  {canWrite && (has ? <X className="h-3 w-3 mr-1" /> : <Plus className="h-3 w-3 mr-1" />)}
                  {role.name}
                </Badge>
              );
            })}
          </div>
        </div>

        {/* Scoped Roles */}
        {scopes.length > 0 && (
          <div>
            <h3 className="text-sm font-medium mb-2">{t("users.scopedRoles")}</h3>
            <div className="space-y-2">
              {scopes.map(s => (
                <div key={s.id} className="flex items-center justify-between bg-secondary rounded-md px-3 py-2 text-sm">
                  <div>
                    <Badge variant="default" className="mr-2">{s.roleName}</Badge>
                    {s.groupName ? <span className="text-muted-foreground">→ {s.groupName}</span> : <span className="text-muted-foreground">{t("users.global")}</span>}
                  </div>
                  <span className="text-xs text-muted-foreground">{formatDate(s.createdAt)}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </>
  );
}

// ═════════════════════════════════════════════════════════════════════
// Tab 2: Roles
// ═════════════════════════════════════════════════════════════════════

function RolesTab({ roles, refresh }: { roles: Role[]; refresh: () => void }) {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("roles:write");
  const [showCreate, setShowCreate] = useState(false);
  const [editRole, setEditRole] = useState<Role | null>(null);
  const [newRole, setNewRole] = useState({ name: "", description: "", permissions: [] as string[] });
  const [editPerms, setEditPerms] = useState<string[]>([]);
  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [roleUsers, setRoleUsers] = useState<{ id: string; username: string; displayName: string | null }[]>([]);

  useEffect(() => {
    if (editRole) {
      setEditPerms(editRole.permissions || []);
      setEditName(editRole.name);
      setEditDesc(editRole.description || "");
      apiClient.get<{ users: { id: string; username: string; displayName: string | null }[] }>(`/roles/${editRole.id}/users`, { camelCase: true, showErrorToast: false })
        .then(r => { if (r) setRoleUsers(r.users || []); });
    }
  }, [editRole]);

  async function createRole() {
    const res = await apiClient.post("/roles", { name: newRole.name, description: newRole.description, permissions: newRole.permissions });
    if (res) {
      toast.success(t("users.roleEditor.roleCreated"));
      setShowCreate(false);
      setNewRole({ name: "", description: "", permissions: [] });
      refresh();
    }
  }

  async function updateRole() {
    if (!editRole) return;
    const res = await apiClient.put(`/roles/${editRole.id}`, { name: editName, description: editDesc, permissions: editPerms });
    if (res) {
      toast.success(t("users.roleEditor.roleUpdated"));
      setEditRole(null);
      refresh();
    }
  }

  async function deleteRole(roleId: string, name: string) {
    if (!(await confirm({ title: t("users.roleEditor.deleteConfirm", { name }), confirmLabel: t("common.delete"), tone: "danger",
      testId: "role-delete-confirm" }))) return;
    const res = await apiClient.delete(`/roles/${roleId}`);
    if (res) { toast.success(t("users.roleEditor.roleDeleted")); refresh(); }
  }

  return (
    <>
      {dialog}
      <div className="flex items-center justify-between mb-4">
        <p className="text-sm text-muted-foreground">{t(roles.length === 1 ? "users.roleEditor.countOne" : "users.roleEditor.count", { count: formatNumber(roles.length) })}</p>
        {canWrite && <Dialog open={showCreate} onOpenChange={setShowCreate}>
          <DialogTrigger asChild>
            <Button><Plus className="h-4 w-4 mr-2" /> {t("users.roleEditor.createRole")}</Button>
          </DialogTrigger>
          <DialogContent className="max-w-lg">
            <DialogHeader>
              <DialogTitle>{t("users.roleEditor.createRole")}</DialogTitle>
            </DialogHeader>
            <div className="grid gap-4 py-4">
              <div className="grid gap-2"><Label>{t("common.name")} *</Label><Input value={newRole.name} onChange={e => setNewRole({ ...newRole, name: e.target.value })} /></div>
              <div className="grid gap-2"><Label>{t("common.description")}</Label><Input value={newRole.description} onChange={e => setNewRole({ ...newRole, description: e.target.value })} /></div>
              <div className="grid gap-2">
                <Label>{t("users.roleEditor.permissions")}</Label>
                <PermissionPicker selected={newRole.permissions} onChange={p => setNewRole({ ...newRole, permissions: p })} />
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setShowCreate(false)}>{t("common.cancel")}</Button>
              <BusyButton onAction={createRole} disabled={!newRole.name}>{t("common.create")}</BusyButton>
            </DialogFooter>
          </DialogContent>
        </Dialog>}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        {roles.map(role => (
          <Card key={role.id} className={canWrite ? "cursor-pointer hover:border-primary/50 transition-colors" : undefined} onClick={() => canWrite && !role.isSystem && setEditRole(role)}>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between">
                <CardTitle className="text-base flex items-center gap-2">
                  <Shield className="h-4 w-4" /> {role.name}
                </CardTitle>
                <div className="flex items-center gap-2">
                  {role.isSystem && <Badge variant="outline">{t("users.roleEditor.system")}</Badge>}
                  {canWrite && !role.isSystem && (
                    <BusyButton variant="ghost" size="sm" onAction={e => { e.stopPropagation(); return deleteRole(role.id, role.name); }} aria-label={t("users.roleEditor.deleteRole")} className="text-red-500 hover:text-red-400">
                      <Trash2 className="h-4 w-4" />
                    </BusyButton>
                  )}
                </div>
              </div>
              <CardDescription>{role.description || t("users.roleEditor.noDescription")}</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="flex flex-wrap gap-1">
                {(role.permissions || []).slice(0, 6).map(p => <Badge key={p} variant="secondary" className="text-xs">{p}</Badge>)}
                {(role.permissions || []).length > 6 && <Badge variant="secondary" className="text-xs">{t("users.roleEditor.more", { count: formatNumber(role.permissions.length - 6) })}</Badge>}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      {/* Edit Role Sheet */}
      <Sheet open={!!editRole} onOpenChange={open => { if (!open) setEditRole(null); }}>
        <SheetContent className="w-[500px] sm:max-w-xl overflow-y-auto">
          {editRole && (
            <>
              <SheetHeader>
                <SheetTitle className="flex items-center gap-2"><Pencil className="h-4 w-4" /> {t("users.roleEditor.editTitle", { name: editRole.name })}</SheetTitle>
              </SheetHeader>
              <div className="mt-6 space-y-4">
                <div className="grid gap-2"><Label>{t("common.name")}</Label><Input value={editName} onChange={e => setEditName(e.target.value)} /></div>
                <div className="grid gap-2"><Label>{t("common.description")}</Label><Input value={editDesc} onChange={e => setEditDesc(e.target.value)} /></div>
                <div className="grid gap-2">
                  <Label>{t("users.roleEditor.permissionsCount", { count: formatNumber(editPerms.length) })}</Label>
                  <PermissionPicker selected={editPerms} onChange={setEditPerms} />
                </div>
                <BusyButton onAction={updateRole} className="w-full">{t("users.roleEditor.saveChanges")}</BusyButton>

                {roleUsers.length > 0 && (
                  <div>
                    <h3 className="text-sm font-medium mb-2">{t("users.roleEditor.usersWithRole", { count: formatNumber(roleUsers.length) })}</h3>
                    <div className="space-y-1">
                      {roleUsers.map(u => (
                        <div key={u.id} className="flex items-center gap-2 text-sm bg-secondary rounded px-3 py-1.5">
                          <UserIcon className="h-3 w-3" /> {u.displayName || u.username}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </>
  );
}
