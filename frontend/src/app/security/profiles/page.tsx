"use client";
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";
import { useCallback, useMemo, useState, useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { AlertTriangle, Plus, Edit, Trash2, Shield, Link2, Monitor, Users } from "lucide-react";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/button";
import { Section } from "@/components/ui/facts";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { SearchSelect, groupOptions, type SearchOption } from "@/components/search-select";
import { formatLocalDate } from "@/lib/format";

interface Profile {
  id: string;
  name: string;
  description: string;
  version: number;
  sensors: Record<string, boolean> | string;
  sampling: Record<string, unknown> | string;
  include_paths: string[] | string;
  exclude_paths: string[] | string;
  created_at: string;
}

interface Assignment {
  id: string;
  target_type: string;
  target_id: string;
  profile_id: string;
  profile_name: string;
  priority: number;
  status: string;
  created_at: string;
}

interface Node { id: string; hostname: string; node_id?: string; }
interface PickedNode { id: string; node_id: string; hostname: string | null; os_name: string | null }
interface PickAnswer { nodes: PickedNode[]; total: number; matched: number }
interface Group { id: string; name: string; parent_id: string | null; color?: string | null }

function parseSensors(s: unknown): Record<string, boolean> {
  if (!s) return {};
  if (typeof s === "string") { try { return JSON.parse(s); } catch { return {}; } }
  return s as Record<string, boolean>;
}

/** A profile's sampling settings (stored as JSON text by older servers) */
function parseSampling(s: unknown): Record<string, unknown> {
  if (typeof s === "string") {
    try { const v = JSON.parse(s); return v && typeof v === "object" ? v : {}; } catch { return {}; }
  }
  return s && typeof s === "object" ? (s as Record<string, unknown>) : {};
}

/** Performance data interval limits (backend monitoring_defaults: 10-3600 s, 60 s when set nowhere) */
const PERF_MIN = 10, PERF_MAX = 3600, PERF_DEFAULT = 60;
const perfValid = (v: string) => v.trim() === "" || (/^\d+$/.test(v.trim()) && +v >= PERF_MIN && +v <= PERF_MAX);

function parsePaths(p: unknown): string[] {
  if (!p) return [];
  if (typeof p === "string") { try { return JSON.parse(p); } catch { return []; } }
  return p as string[];
}

const defaultSensors = ["file_audit", "process_monitor", "network_monitor", "network_connections", "registry_monitor", "logon_events", "service_changes"];


export default function MonitoringProfilesPage() {
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [assignments, setAssignments] = useState<Assignment[]>([]);
  const [nodes, setNodes] = useState<Node[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const groupChoices = useMemo(() => groupOptions(groups), [groups]);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  const [editProfile, setEditProfile] = useState<Profile | null>(null);
  const [showAssign, setShowAssign] = useState<Profile | null>(null);
  const [assignType, setAssignType] = useState<"node" | "group">("node");
  const [assignTarget, setAssignTarget] = useState("");
  const [tab, setTab] = useTabParam<"profiles" | "assignments">("profiles", ["profiles", "assignments"]);
  const [form, setForm] = useState({ name: "", description: "", sensors: {} as Record<string, boolean>, include_paths: "", exclude_paths: "", performance_seconds: "" });
  const { token } = useAuth();
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const [fleetDefaults, setFleetDefaults] = useState<Record<string, boolean> | null>(null);
  const [fleetPerf, setFleetPerf] = useState<number | null>(null);
  const [fleetPerfInput, setFleetPerfInput] = useState("");
  const [savingDefaults, setSavingDefaults] = useState(false);

  const sensorLabel = (sensor: string) =>
    sensor === "network_connections" ? t("monitoringProfiles.networkConnections")
      : defaultSensors.includes(sensor) ? t(`monitoringProfiles.sensors.${sensor}`) : sensor.replace(/_/g, " ");
  // the node picker of the assign dialog searches the server, 20 at a time
  const [nodeHits, setNodeHits] = useState<{ options: SearchOption[]; more: number }>({ options: [], more: 0 });
  const searchNodes = useCallback((q: string) => {
    apiClient.get<PickAnswer>(`/nodes/pick?limit=20&q=${encodeURIComponent(q.trim())}`, { showErrorToast: false })
      .then((res) => res && setNodeHits({ options: res.nodes.map((n) => ({ id: n.id, label: n.hostname || n.node_id, hint: n.os_name ?? undefined })), more: Math.max(0, res.matched - res.nodes.length) }))
      .catch(() => undefined);
  }, []);

  async function fetchDefaults() {
    const data = await apiClient.get<{ sensors: Record<string, boolean>; sampling?: { performance_seconds?: number } }>("/monitoring/defaults", { showErrorToast: false });
    setFleetDefaults(data?.sensors || null);
    const perf = data?.sampling?.performance_seconds ?? null;
    setFleetPerf(perf);
    setFleetPerfInput(perf != null ? String(perf) : "");
  }

  async function savePerformanceDefault() {
    if (!perfValid(fleetPerfInput)) return;
    setSavingDefaults(true);
    const value = fleetPerfInput.trim() === "" ? null : Number(fleetPerfInput);
    const data = await apiClient.put<{ sampling?: { performance_seconds?: number } }>("/monitoring/defaults", { sampling: { performance_seconds: value } });
    if (data) {
      const perf = data.sampling?.performance_seconds ?? null;
      setFleetPerf(perf);
      setFleetPerfInput(perf != null ? String(perf) : "");
    }
    setSavingDefaults(false);
  }

  async function setConnectionsDefault(enabled: boolean) {
    setSavingDefaults(true);
    const data = await apiClient.put<{ sensors: Record<string, boolean> }>("/monitoring/defaults", { sensors: { network_connections: enabled } });
    if (data) setFleetDefaults(data.sensors);
    setSavingDefaults(false);
  }

  async function fetchAll() {
    const [profData, assignData, groupData] = await Promise.all([
      apiClient.get<{ profiles: Profile[] }>("/monitoring/profiles", { showErrorToast: false }),
      apiClient.get<{ assignments: Assignment[] }>("/monitoring/assignments", { showErrorToast: false }),
      apiClient.get<{ groups: Group[] }>("/groups", { showErrorToast: false }),
    ]);
    const list = assignData?.assignments || [];
    setProfiles(profData?.profiles || []);
    setAssignments(list);
    setGroups(groupData?.groups || []);
    // the names of the assigned nodes only (never the whole fleet's node list)
    const ids = [...new Set(list.filter((a) => a.target_type === "node").map((a) => a.target_id))].slice(0, 200);
    const found = await Promise.all(ids.map((id) => apiClient.get<PickAnswer>(`/nodes/pick?id=${encodeURIComponent(id)}`, { showErrorToast: false }).catch(() => null)));
    setNodes(found.flatMap((r) => r?.nodes ?? []).map((n) => ({ id: n.id, hostname: n.hostname || n.node_id, node_id: n.node_id })));
    setLoading(false);
  }

  useEffect(() => { if (token) { fetchAll(); fetchDefaults(); } }, [token]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!perfValid(form.performance_seconds)) return;
    // other sampling settings of the profile stay as they are
    const sampling = { ...parseSampling(editProfile?.sampling) };
    if (form.performance_seconds.trim() === "") delete sampling.performance_seconds;
    else sampling.performance_seconds = Number(form.performance_seconds);
    const body = {
      name: form.name,
      description: form.description,
      sensors: form.sensors,
      sampling,
      include_paths: form.include_paths.split("\n").filter(Boolean),
      exclude_paths: form.exclude_paths.split("\n").filter(Boolean),
    };
    if (editProfile) {
      await apiClient.put(`/monitoring/profiles/${editProfile.id}`, body);
    } else {
      await apiClient.post(`/monitoring/profiles`, body);
    }
    setShowCreate(false);
    setEditProfile(null);
    setForm({ name: "", description: "", sensors: {}, include_paths: "", exclude_paths: "", performance_seconds: "" });
    fetchAll();
  }

  async function handleDelete(id: string, name: string) {
    if (!(await confirm({ title: t("monitoringProfiles.confirmDelete", { name }), confirmLabel: t("common.delete"),
      tone: "danger", testId: "profile-delete-confirm" }))) return;
    await apiClient.delete(`/monitoring/profiles/${id}`);
    fetchAll();
  }

  async function handleAssign(e: React.FormEvent) {
    e.preventDefault();
    if (!showAssign || !assignTarget) return;
    await apiClient.post("/monitoring/assignments", {
      target_type: assignType,
      target_id: assignTarget,
      profile_id: showAssign.id,
      priority: 0,
      status: "active",
    });
    setShowAssign(null);
    setAssignTarget("");
    fetchAll();
  }

  async function handleUnassign(id: string, profile: string, target: string) {
    if (!(await confirm({ title: t("monitoringProfiles.confirmUnassign", { profile, target }), confirmLabel: t("common.remove"),
      tone: "danger", testId: "profile-unassign-confirm" }))) return;
    await apiClient.delete(`/monitoring/assignments/${id}`);
    fetchAll();
  }

  function openEdit(p: Profile) {
    setEditProfile(p);
    setForm({
      name: p.name,
      description: p.description || "",
      sensors: parseSensors(p.sensors),
      include_paths: parsePaths(p.include_paths).join("\n"),
      exclude_paths: parsePaths(p.exclude_paths).join("\n"),
      performance_seconds: typeof parseSampling(p.sampling).performance_seconds === "number"
        ? String(parseSampling(p.sampling).performance_seconds) : "",
    });
    setShowCreate(true);
  }

  function openCreate() {
    setEditProfile(null);
    setForm({ name: "", description: "", sensors: {}, include_paths: "", exclude_paths: "", performance_seconds: "" });
    setShowCreate(true);
  }

  function getTargetName(type: string, id: string): string {
    if (type === "node") {
      const n = nodes.find(n => n.id === id || n.hostname === id || n.node_id === id);
      return n?.hostname || id;
    }
    const g = groups.find(g => g.id === id);
    return g?.name || id;
  }

  const profileAssignments = (profileId: string) => assignments.filter(a => a.profile_id === profileId);

  const FIELD = "w-full rounded-md border bg-background px-3 py-2 text-sm";

  return (
    <div className="p-6 space-y-8">
      {dialog}
      <PageHeader title={t("monitoringProfiles.title")} description={t("monitoringProfiles.description")}
        actions={<Button size="sm" variant="outline" onClick={openCreate}><Plus aria-hidden="true" />{t("monitoringProfiles.newProfile")}</Button>} />

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList variant="line">
          <TabsTrigger value="profiles"><Shield aria-hidden="true" />{t("monitoringProfiles.tabs.profiles")} <span className="text-muted-foreground">{profiles.length}</span></TabsTrigger>
          <TabsTrigger value="assignments"><Link2 aria-hidden="true" />{t("monitoringProfiles.tabs.assignments")} <span className="text-muted-foreground">{assignments.length}</span></TabsTrigger>
        </TabsList>
      </Tabs>

      {/* Fleet defaults: one settings table row per setting */}
      {tab === "profiles" && fleetDefaults && (
        <Section title={t("monitoringProfiles.fleetDefault.title")}>
          <Table>
            <TableBody>
              <TableRow>
                <TableCell className="whitespace-normal">
                  <div className="font-medium">{t("monitoringProfiles.networkConnections")}</div>
                  <div className="text-muted-foreground">{t("monitoringProfiles.fleetDefault.connectionsHelp")}</div>
                </TableCell>
                <TableCell className="text-right">
                  <Button size="sm" variant="outline" onClick={() => setConnectionsDefault(!fleetDefaults.network_connections)} disabled={savingDefaults}
                    className={fleetDefaults.network_connections ? "text-green-600 dark:text-green-500" : ""}>
                    {fleetDefaults.network_connections ? t("monitoringProfiles.fleetDefault.connectionsOn") : t("monitoringProfiles.fleetDefault.connectionsOff")}
                  </Button>
                </TableCell>
              </TableRow>
              <TableRow data-testid="fleet-performance-default">
                <TableCell className="whitespace-normal">
                  <div className="font-medium">{t("monitoringProfiles.performance.fleetTitle")}</div>
                  <div className="text-muted-foreground">{t("monitoringProfiles.performance.help", { min: PERF_MIN, max: PERF_MAX, def: PERF_DEFAULT })}</div>
                </TableCell>
                <TableCell className="text-right">
                  <form className="inline-flex items-center gap-2" onSubmit={e => { e.preventDefault(); savePerformanceDefault(); }}>
                    <input value={fleetPerfInput} onChange={e => setFleetPerfInput(e.target.value)} inputMode="numeric"
                      placeholder={String(PERF_DEFAULT)} aria-label={t("monitoringProfiles.performance.fleetTitle")} data-testid="fleet-performance-seconds"
                      aria-invalid={!perfValid(fleetPerfInput)}
                      className={`h-8 w-20 rounded-md border bg-background px-2 text-sm ${perfValid(fleetPerfInput) ? "" : "border-red-500"}`} />
                    <span className="text-muted-foreground">{t("monitoringProfiles.performance.seconds")}</span>
                    <Button type="submit" size="sm" disabled={savingDefaults || !perfValid(fleetPerfInput) || fleetPerfInput.trim() === (fleetPerf != null ? String(fleetPerf) : "")}>
                      {t("monitoringProfiles.performance.save")}
                    </Button>
                  </form>
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </Section>
      )}

      {/* Create / edit */}
      <Dialog open={showCreate} onOpenChange={setShowCreate}>
        <DialogContent className="max-h-[90vh] overflow-y-auto">
          <DialogHeader><DialogTitle>{editProfile ? t("monitoringProfiles.editProfile") : t("monitoringProfiles.newProfile")}</DialogTitle></DialogHeader>
          <form onSubmit={handleSubmit} className="space-y-4 text-sm">
            <label className="grid gap-1">{t("monitoringProfiles.name")}
              <input value={form.name} onChange={e => setForm({...form, name: e.target.value})} required className={FIELD} placeholder={t("monitoringProfiles.namePlaceholder")} /></label>
            <label className="grid gap-1">{t("monitoringProfiles.descriptionLabel")}
              <textarea value={form.description} onChange={e => setForm({...form, description: e.target.value})} className={FIELD} rows={2} /></label>
            <fieldset>
              <legend className="mb-1">{t("monitoringProfiles.sensorsLabel")}</legend>
              <div className="grid grid-cols-2 gap-x-4 gap-y-1">
                {defaultSensors.map(sensor => (
                  <label key={sensor} className="flex items-center gap-2">
                    <input type="checkbox" checked={form.sensors[sensor] || false}
                      onChange={e => setForm({...form, sensors: {...form.sensors, [sensor]: e.target.checked}})} />
                    {sensorLabel(sensor)}
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="grid gap-1">
              <label htmlFor="profile-performance-seconds">{t("monitoringProfiles.performance.profileLabel")}</label>
              <input id="profile-performance-seconds" value={form.performance_seconds} inputMode="numeric"
                onChange={e => setForm({...form, performance_seconds: e.target.value})}
                placeholder={t("monitoringProfiles.performance.profilePlaceholder", { def: fleetPerf ?? PERF_DEFAULT })}
                className={`${FIELD} ${perfValid(form.performance_seconds) ? "" : "border-red-500"}`} />
              <p className="text-xs text-muted-foreground">{t("monitoringProfiles.performance.profileHelp", { min: PERF_MIN, max: PERF_MAX })}</p>
            </div>
            <label className="grid gap-1">{t("monitoringProfiles.includePaths")}
              <textarea value={form.include_paths} onChange={e => setForm({...form, include_paths: e.target.value})}
                placeholder={"C:\\Users\\**\\Documents\\**\n/home/*/Documents/**"} className={`${FIELD} font-mono`} rows={3} /></label>{/* i18n-ignore: example paths */}
            <label className="grid gap-1">{t("monitoringProfiles.excludePaths")}
              <textarea value={form.exclude_paths} onChange={e => setForm({...form, exclude_paths: e.target.value})}
                placeholder={"C:\\Windows\\Temp\\**\n/tmp/**"} className={`${FIELD} font-mono`} rows={3} /></label>{/* i18n-ignore: example paths */}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setShowCreate(false)}>{t("common.cancel")}</Button>
              <Button type="submit">{editProfile ? t("common.save") : t("common.create")}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Assign */}
      <Dialog open={!!showAssign} onOpenChange={(open) => { if (!open) setShowAssign(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("monitoringProfiles.assignTitle", { name: showAssign?.name ?? "" })}</DialogTitle>
          </DialogHeader>
          {showAssign && (
            <form onSubmit={handleAssign} className="space-y-4 text-sm">
              <div role="radiogroup" aria-label={t("monitoringProfiles.targetType")} className="inline-flex rounded-md border p-0.5">
                {(["node", "group"] as const).map((type) => (
                  <button key={type} type="button" role="radio" aria-checked={assignType === type}
                    onClick={() => { setAssignType(type); setAssignTarget(""); if (type === "node") searchNodes(""); }}
                    className={`flex items-center gap-1.5 rounded px-3 py-1 ${assignType === type ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground"}`}>
                    {type === "node" ? <Monitor className="h-4 w-4" aria-hidden="true" /> : <Users className="h-4 w-4" aria-hidden="true" />}
                    {t(`monitoringProfiles.target.${type}`)}
                  </button>
                ))}
              </div>
              {assignType === "node" ? (
                <SearchSelect options={nodeHits.options} value={assignTarget || null} onChange={(id) => setAssignTarget(id ?? "")}
                  onQuery={searchNodes} more={nodeHits.more} label={t("monitoringProfiles.target.node")} placeholder={t("monitoringProfiles.chooseNode")} />
              ) : (
                <SearchSelect options={groupChoices} value={assignTarget || null} onChange={(id) => setAssignTarget(id ?? "")}
                  label={t("monitoringProfiles.target.group")} placeholder={t("searchSelect.placeholderGroup")}
                  emptyText={loading ? t("common.loading") : undefined} />
              )}
              {assignTarget && profileAssignments(showAssign.id).some(a => a.target_id === assignTarget) && (
                <p className="flex items-center gap-2 text-amber-600 dark:text-amber-500"><AlertTriangle className="h-4 w-4" aria-hidden="true" />{t("monitoringProfiles.alreadyAssigned")}</p>
              )}
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setShowAssign(null)}>{t("common.cancel")}</Button>
                <Button type="submit" disabled={!assignTarget}>{t("monitoringProfiles.assign")}</Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>

      {loading ? (
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      ) : tab === "profiles" ? (
        <Section title={t("monitoringProfiles.profilesTitle", { count: profiles.length })}>
          {profiles.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("monitoringProfiles.emptyProfiles")}</p>
          ) : (
            <Table>
              <TableHeader><TableRow>
                <TableHead>{t("monitoringProfiles.name")}</TableHead>
                <TableHead>{t("monitoringProfiles.sensorsLabel")}</TableHead>
                <TableHead>{t("monitoringProfiles.interval")}</TableHead>
                <TableHead>{t("monitoringProfiles.assignedTo")}</TableHead>
                <TableHead className="text-right">{t("monitoringProfiles.version")}</TableHead>
                <TableHead>{t("monitoringProfiles.created")}</TableHead>
                <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {profiles.map((p) => {
                  const sensors = parseSensors(p.sensors);
                  const on = Object.entries(sensors).filter(([, v]) => v).map(([k]) => sensorLabel(k));
                  const perf = parseSampling(p.sampling).performance_seconds;
                  const pAssignments = profileAssignments(p.id);
                  return (
                    <TableRow key={p.id} className="align-top">
                      <TableCell className="whitespace-normal">
                        <div className="font-medium">{p.name}</div>
                        {p.description && <div className="text-muted-foreground">{p.description}</div>}
                      </TableCell>
                      <TableCell className="whitespace-normal">{on.length ? on.join(", ") : <span className="text-muted-foreground">{t("monitoringProfiles.noSensors")}</span>}</TableCell>
                      <TableCell>{typeof perf === "number" ? t("monitoringProfiles.performance.card", { seconds: perf }) : <span className="text-muted-foreground">{t("monitoringProfiles.fleetInterval")}</span>}</TableCell>
                      <TableCell className="whitespace-normal">
                        {pAssignments.length === 0 ? <span className="text-muted-foreground">-</span> : pAssignments.map((a) => (
                          <span key={a.id} className="mr-3 inline-flex items-center gap-1">
                            {a.target_type === "node" ? <Monitor className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" /> : <Users className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />}
                            {getTargetName(a.target_type, a.target_id)}
                          </span>
                        ))}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{p.version}</TableCell>
                      <TableCell>{formatLocalDate(p.created_at)}</TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-1">
                          <Button size="sm" variant="outline" onClick={() => { setShowAssign(p); setAssignTarget(""); setAssignType("node"); searchNodes(""); }}>
                            <Link2 aria-hidden="true" />{t("monitoringProfiles.assign")}
                          </Button>
                          <Button size="sm" variant="ghost" onClick={() => openEdit(p)} aria-label={t("monitoringProfiles.editNamed", { name: p.name })}><Edit aria-hidden="true" /></Button>
                          <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onClick={() => handleDelete(p.id, p.name)} aria-label={t("monitoringProfiles.deleteNamed", { name: p.name })}><Trash2 aria-hidden="true" /></Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </Section>
      ) : (
        assignments.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("monitoringProfiles.emptyAssignments")}</p>
        ) : (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{t("monitoringProfiles.profile")}</TableHead>
              <TableHead>{t("monitoringProfiles.targetType")}</TableHead>
              <TableHead>{t("monitoringProfiles.targetCol")}</TableHead>
              <TableHead>{t("monitoringProfiles.state")}</TableHead>
              <TableHead>{t("monitoringProfiles.created")}</TableHead>
              <TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {assignments.map(a => (
                <TableRow key={a.id}>
                  <TableCell className="font-medium">{a.profile_name || a.profile_id.slice(0, 8)}</TableCell>
                  <TableCell>
                    <span className="inline-flex items-center gap-1">
                      {a.target_type === "node" ? <Monitor className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" /> : <Users className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />}
                      {a.target_type === "node" || a.target_type === "group" ? t(`monitoringProfiles.target.${a.target_type}`) : a.target_type}
                    </span>
                  </TableCell>
                  <TableCell>{getTargetName(a.target_type, a.target_id)}</TableCell>
                  <TableCell>{a.status === "active"
                    ? <span className="text-green-600 dark:text-green-500">{t("monitoringProfiles.active")}</span>
                    : <span className="text-muted-foreground">{a.status}</span>}</TableCell>
                  <TableCell>{formatLocalDate(a.created_at)}</TableCell>
                  <TableCell className="text-right">
                    <Button size="sm" variant="ghost" className="text-red-600 dark:text-red-500" onClick={() => handleUnassign(a.id, a.profile_name || a.profile_id.slice(0, 8), getTargetName(a.target_type, a.target_id))}
                      aria-label={t("monitoringProfiles.unassignNamed", { name: getTargetName(a.target_type, a.target_id) })}><Trash2 aria-hidden="true" /></Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )
      )}
    </div>
  );
}
