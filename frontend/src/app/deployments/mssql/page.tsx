"use client";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageHeader } from "@/components/ui/PageHeader";
import { Section } from "@/components/ui/facts";
import { FormField } from "@/components/ui/form-field";
import { SearchSelect, groupOptions } from "@/components/search-select";
import { useTabParam } from "@/hooks/useTabParam";
import { ArrowLeft, Database, Server, Play, Loader2, RefreshCw, Plus, Link2, Trash2, Layers } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import { BusyButton } from "@/components/ui/busy-button";



interface Edition {
  id: string;
  name: string;
  free: boolean;
  limits: string;
}

interface MssqlConfig {
  id: string;
  name: string;
  description: string;
  edition: string;
  version: string;
  instanceName: string;
  port: number;
  diskConfigs: Array<{
    purpose: string;
    driveLetter: string;
    folder: string;
  }>;
}

interface Group {
  id: string;
  name: string;
  parent_id: string | null;
  color?: string | null;
  member_count: number;
}

interface Assignment {
  id: string;
  configId: string;
  configName: string;
  edition: string;
  version: string;
  groupId: string;
  groupName: string;
  enabled: boolean;
  memberCount: number;
  installedCount: number;
  pendingCount: number;
}

interface AssignmentDetail {
  id: string;
  configName: string;
  groupName: string;
  nodes: Array<{
    nodeId: string;
    hostname: string;
    isOnline: boolean;
    installStatus: string;
  }>;
  summary: {
    total: number;
    installed: number;
    pending: number;
    notInstalled: number;
    failed: number;
  };
}

/** An instance's install state as coloured text: running green, waiting amber, in progress blue, failed red */
const statusColors: Record<string, string> = {
  running: "text-green-600 dark:text-green-500",
  pending: "text-amber-600 dark:text-amber-500",
  disk_prep: "text-blue-600 dark:text-blue-400",
  installing: "text-blue-600 dark:text-blue-400",
  not_installed: "text-muted-foreground",
  failed: "text-red-600 dark:text-red-500",
};

const TABS = ["assignments", "configs"] as const;

export default function MssqlAssignmentsPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("settings:write");
  const statusLabel = (status: string) => (status in statusColors ? t(`mssqlDeployments.status.${status}`) : status);
  const [assignments, setAssignments] = useState<Assignment[]>([]);
  const [configs, setConfigs] = useState<MssqlConfig[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const groupChoices = useMemo(() => groupOptions(groups, (g) => t("mssqlDeployments.servers", { count: g.member_count ?? 0 })), [groups, t]);
  const [editions, setEditions] = useState<Edition[]>([]);
  const [loading, setLoading] = useState(true);
  const [reconciling, setReconciling] = useState<string | null>(null);
  const [selectedAssignment, setSelectedAssignment] = useState<AssignmentDetail | null>(null);
  const [tab, setTab] = useTabParam<typeof TABS[number]>("assignments", TABS);

  // New config form
  const [showNewConfig, setShowNewConfig] = useState(false);
  const [newConfig, setNewConfig] = useState({
    name: "",
    edition: "developer",
    version: "2022",
    instanceName: "MSSQLSERVER",
    port: 1433,
  });

  // New assignment form
  const [showNewAssignment, setShowNewAssignment] = useState(false);
  const [newAssignment, setNewAssignment] = useState({
    configId: "",
    groupId: "",
    saPassword: "",
  });

  useEffect(() => {
    fetchData();
  }, []);

  const fetchData = async () => {
    setLoading(true);
    try {
      
      const [assignmentsRes, configsRes, groupsRes, editionsRes] = await Promise.all([
        apiClient.get<{ assignments: Assignment[] }>(`/mssql/assignments`, { showErrorToast: false }),
        apiClient.get<{ configs: MssqlConfig[] }>(`/mssql/configs`, { showErrorToast: false }),
        apiClient.get<{ groups: Group[] }>(`/groups`, { showErrorToast: false }),
        apiClient.get<{ editions: Edition[] }>(`/mssql/editions`, { showErrorToast: false }),
      ]);

      setAssignments(assignmentsRes?.assignments || []);
      setConfigs(configsRes?.configs || []);
      setGroups(groupsRes?.groups || []);
      setEditions(editionsRes?.editions || []);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  const handleCreateConfig = async () => {
    
    const res = await apiClient.post(`/mssql/configs`, {
        ...newConfig,
        features: ["SQLEngine"],
        includeSsms: true,
        diskConfigs: [
          { purpose: "data", diskNumber: 1, driveLetter: "D", volumeLabel: "SQL_Data", folder: "Data" },
          { purpose: "log", diskNumber: 2, driveLetter: "E", volumeLabel: "SQL_Logs", folder: "Logs" },
          { purpose: "tempdb", diskNumber: 3, driveLetter: "F", volumeLabel: "SQL_TempDB", folder: "TempDB" },
        ],
      }, { showErrorToast: false });

    if (res) {
      setShowNewConfig(false);
      setNewConfig({ name: "", edition: "developer", version: "2022", instanceName: "MSSQLSERVER", port: 1433 });
      fetchData();
    }
  };

  const handleCreateAssignment = async () => {
    if (!newAssignment.configId || !newAssignment.groupId || !newAssignment.saPassword) {
      toast.error(t("mssqlDeployments.fillAllFields"));
      return;
    }

    
    const res = await apiClient.post(`/mssql/assignments`, newAssignment, { showErrorToast: false });

    if (res) {
      setShowNewAssignment(false);
      setNewAssignment({ configId: "", groupId: "", saPassword: "" });
      fetchData();
    }
  };

  const handleReconcile = async (assignmentId: string) => {
    setReconciling(assignmentId);
    
    try {
      const data = await apiClient.post<{ nodesProcessed: number }>(`/mssql/assignments/${assignmentId}/reconcile`, {}, { showErrorToast: false });
      
      if (data) {
        toast.success(t("mssqlDeployments.jobsCreated", { count: data.nodesProcessed }));
        fetchData();
        if (selectedAssignment?.id === assignmentId) {
          loadAssignmentDetail(assignmentId);
        }
      }
    } finally {
      setReconciling(null);
    }
  };

  const handleDeleteAssignment = async (assignmentId: string, config: string, group: string) => {
    if (!(await confirm({ title: t("mssqlDeployments.deleteConfirm", { config, group }), confirmLabel: t("common.delete"),
      tone: "danger", testId: "mssql-assignment-delete-confirm" }))) return;
    
    await apiClient.delete(`/mssql/assignments/${assignmentId}`, { showErrorToast: false });
    
    fetchData();
    if (selectedAssignment?.id === assignmentId) {
      setSelectedAssignment(null);
    }
  };

  const loadAssignmentDetail = async (assignmentId: string) => {
    const res = await apiClient.get<AssignmentDetail>(`/mssql/assignments/${assignmentId}`, { showErrorToast: false });
    if (res) {
      setSelectedAssignment(res);
    }
  };

  const backLink = (
    <Link href="/deployments" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-4 w-4" aria-hidden="true" />{t("deploymentsPage.title")}
    </Link>
  );

  if (loading) {
    return <div className="p-6 space-y-2">{backLink}<p className="text-sm text-muted-foreground">{t("common.loading")}</p></div>;
  }

  return (
    <div className="p-6">
      {dialog}
      <div className="max-w-7xl">
        <div className="mb-2">{backLink}</div>
        <PageHeader
          title={t("mssqlDeployments.title")}
          description={t("mssqlDeployments.description")}
          icon={Database}
          actions={
            <BusyButton size="sm" variant="outline" onAction={fetchData}>
              <RefreshCw aria-hidden="true" />{t("common.refresh")}
            </BusyButton>
          }
        />

        <Tabs value={tab} onValueChange={setTab} className="gap-6">
          <TabsList variant="line"
            className="flex w-full flex-wrap justify-start gap-x-1 gap-y-0 border-b p-0 group-data-[orientation=horizontal]/tabs:h-auto [&>[data-slot=tabs-trigger]]:flex-none">
            <TabsTrigger value="assignments">
              <Link2 aria-hidden="true" />{t("mssqlDeployments.tabAssignments")} <span className="text-muted-foreground">{assignments.length}</span>
            </TabsTrigger>
            <TabsTrigger value="configs">
              <Layers aria-hidden="true" />{t("mssqlDeployments.tabProfiles")} <span className="text-muted-foreground">{configs.length}</span>
            </TabsTrigger>
          </TabsList>

          {/* Assignments: which profile goes to which group */}
          <TabsContent value="assignments" className="space-y-10">
            <div className="flex items-center justify-between gap-4">
              <p className="text-sm text-muted-foreground">{t("mssqlDeployments.newAssignmentText")}</p>
              {canWrite && (
                <Button size="sm" onClick={() => setShowNewAssignment(true)}>
                  <Plus aria-hidden="true" />{t("mssqlDeployments.newAssignment")}
                </Button>
              )}
            </div>

            {showNewAssignment && (
              <Section title={t("mssqlDeployments.newAssignment")} testId="mssql-assignment-form">
                <div className="flex flex-wrap items-start gap-x-6 gap-y-4">
                  <FormField label={t("mssqlDeployments.profile")} help={t("mssqlDeployments.help.profile")} className="w-72">
                    <Select value={newAssignment.configId} onValueChange={v => setNewAssignment({...newAssignment, configId: v})}>
                      <SelectTrigger className="w-full" aria-label={t("mssqlDeployments.profile")}><SelectValue placeholder={t("mssqlDeployments.selectProfile")} /></SelectTrigger>
                      <SelectContent>
                        {configs.map(c => (
                          <SelectItem key={c.id} value={c.id}>
                            {c.name} ({c.edition} {c.version})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label={t("mssqlDeployments.group")} help={t("mssqlDeployments.help.group")} className="w-72">
                    <SearchSelect options={groupChoices} value={newAssignment.groupId || null}
                      onChange={id => setNewAssignment({...newAssignment, groupId: id ?? ""})}
                      label={t("mssqlDeployments.group")} placeholder={t("searchSelect.placeholderGroup")}
                      emptyText={loading ? t("common.loading") : undefined} />
                  </FormField>
                  <FormField label={t("mssqlDeployments.saPassword")} htmlFor="mssql-sa-password" help={t("mssqlDeployments.help.saPassword")} className="w-64">
                    <Input
                      id="mssql-sa-password"
                      type="password"
                      value={newAssignment.saPassword}
                      onChange={e => setNewAssignment({...newAssignment, saPassword: e.target.value})}
                      placeholder={t("mssqlDeployments.saPasswordPlaceholder")}
                    />
                  </FormField>
                </div>
                <div className="mt-5 flex gap-2">
                  <Button size="sm" onClick={handleCreateAssignment}>{t("mssqlDeployments.assign")}</Button>
                  <Button size="sm" variant="outline" onClick={() => setShowNewAssignment(false)}>{t("common.cancel")}</Button>
                </div>
              </Section>
            )}

            <Section title={t("mssqlDeployments.activeAssignments")} icon={Link2}>
              {assignments.length === 0 ? (
                <p className="border-t py-3 text-sm text-muted-foreground">{t("mssqlDeployments.noAssignments")}</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("mssqlDeployments.profile")}</TableHead>
                      <TableHead>{t("mssqlDeployments.group")}</TableHead>
                      <TableHead>{t("mssqlDeployments.columns.edition")}</TableHead>
                      <TableHead className="text-right">{t("mssqlDeployments.summary.installed")}</TableHead>
                      <TableHead className="text-right">{t("mssqlDeployments.summary.pending")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {/* a row opens the assignment below the list */}
                    {assignments.map(a => (
                      <TableRow key={a.id} className={`cursor-pointer ${selectedAssignment?.id === a.id ? "bg-muted" : ""}`}
                        data-state={selectedAssignment?.id === a.id ? "selected" : undefined}
                        onClick={() => loadAssignmentDetail(a.id)}>
                        <TableCell className="font-medium">{a.configName}</TableCell>
                        <TableCell>{a.groupName} <span className="text-muted-foreground">({t("mssqlDeployments.servers", { count: a.memberCount })})</span></TableCell>
                        <TableCell className="capitalize">{a.edition} {a.version}</TableCell>
                        <TableCell className={`text-right tabular-nums ${a.installedCount > 0 ? "text-green-600 dark:text-green-500" : ""}`}>{a.installedCount}</TableCell>
                        <TableCell className={`text-right tabular-nums ${a.pendingCount > 0 ? "text-amber-600 dark:text-amber-500" : "text-muted-foreground"}`}>{a.pendingCount}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </Section>

            <Section title={selectedAssignment ? selectedAssignment.configName : t("mssqlDeployments.details")} icon={Server}
              action={selectedAssignment && canWrite ? (
                <div className="flex gap-2">
                  <Button size="sm" variant="outline"
                    onClick={() => handleReconcile(selectedAssignment.id)}
                    disabled={reconciling === selectedAssignment.id}
                  >
                    {reconciling === selectedAssignment.id ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Play aria-hidden="true" />}
                    {t("mssqlDeployments.reconcile")}
                  </Button>
                  <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                    onClick={() => handleDeleteAssignment(selectedAssignment.id, selectedAssignment.configName, selectedAssignment.groupName)}
                  >
                    <Trash2 aria-hidden="true" />{t("common.delete")}
                  </Button>
                </div>
              ) : undefined}>
              {selectedAssignment ? (
                <div className="space-y-3">
                  <p className="text-sm text-muted-foreground">
                    {t("mssqlDeployments.groupName", { name: selectedAssignment.groupName })}
                    {" · "}{t("mssqlDeployments.summary.total")} {selectedAssignment.summary.total}
                    {" · "}<span className={selectedAssignment.summary.installed > 0 ? "text-green-600 dark:text-green-500" : ""}>{t("mssqlDeployments.summary.installed")} {selectedAssignment.summary.installed}</span>
                    {" · "}<span className={selectedAssignment.summary.pending > 0 ? "text-amber-600 dark:text-amber-500" : ""}>{t("mssqlDeployments.summary.pending")} {selectedAssignment.summary.pending}</span>
                    {" · "}{t("mssqlDeployments.summary.missing")} {selectedAssignment.summary.notInstalled}
                  </p>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t("mssqlDeployments.columns.server")}</TableHead>
                        <TableHead>{t("common.online")}</TableHead>
                        <TableHead>{t("common.status")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {selectedAssignment.nodes.map(n => (
                        <TableRow key={n.nodeId}>
                          <TableCell className="font-mono">{n.hostname}</TableCell>
                          <TableCell className={n.isOnline ? "text-green-600 dark:text-green-500" : "text-muted-foreground"}>
                            {n.isOnline ? t("common.online") : t("common.offline")}
                          </TableCell>
                          <TableCell className={statusColors[n.installStatus] || "text-muted-foreground"}>
                            {statusLabel(n.installStatus)}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">{t("mssqlDeployments.selectAssignmentAbove")}</p>
              )}
            </Section>
          </TabsContent>

          {/* Profiles: how an instance is installed */}
          <TabsContent value="configs" className="space-y-10">
            <div className="flex items-center justify-between gap-4">
              <p className="text-sm text-muted-foreground">{t("mssqlDeployments.profilesText")}</p>
              {canWrite && (
                <Button size="sm" onClick={() => setShowNewConfig(true)}>
                  <Plus aria-hidden="true" />{t("mssqlDeployments.newProfile")}
                </Button>
              )}
            </div>

            {showNewConfig && (
              <Section title={t("mssqlDeployments.newProfileTitle")} testId="mssql-profile-form">
                <div className="flex flex-wrap items-start gap-x-6 gap-y-4">
                  <FormField label={t("common.name")} htmlFor="mssql-profile-name" className="w-80">
                    <Input
                      id="mssql-profile-name"
                      value={newConfig.name}
                      onChange={e => setNewConfig({...newConfig, name: e.target.value})}
                      placeholder={t("mssqlDeployments.profileNamePlaceholder")}
                    />
                  </FormField>
                  <FormField label={t("mssqlDeployments.columns.edition")} help={t("mssqlDeployments.help.edition")} className="w-60">
                    <Select value={newConfig.edition} onValueChange={v => setNewConfig({...newConfig, edition: v})}>
                      <SelectTrigger className="w-full" aria-label={t("mssqlDeployments.columns.edition")}><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {editions.map(e => (
                          <SelectItem key={e.id} value={e.id}>
                            {e.name} {e.free && `(${t("mssqlDeployments.free")})`}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label={t("mssqlDeployments.columns.version")} className="w-48">
                    <Select value={newConfig.version} onValueChange={v => setNewConfig({...newConfig, version: v})}>
                      <SelectTrigger className="w-full" aria-label={t("mssqlDeployments.columns.version")}><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="2019">SQL Server 2019</SelectItem>{/* i18n-ignore */}
                        <SelectItem value="2022">SQL Server 2022</SelectItem>{/* i18n-ignore */}
                        <SelectItem value="2025">SQL Server 2025</SelectItem>{/* i18n-ignore */}
                      </SelectContent>
                    </Select>
                  </FormField>
                  <FormField label={t("mssqlDeployments.columns.port")} htmlFor="mssql-port" help={t("mssqlDeployments.help.port")} className="w-32">
                    <Input
                      id="mssql-port"
                      type="number"
                      value={newConfig.port}
                      onChange={e => setNewConfig({...newConfig, port: parseInt(e.target.value)})}
                    />
                  </FormField>
                </div>
                <p className="mt-4 text-xs text-muted-foreground">{t("mssqlDeployments.help.disks")}</p>
                <div className="mt-5 flex gap-2">
                  <Button size="sm" onClick={handleCreateConfig}>{t("common.create")}</Button>
                  <Button size="sm" variant="outline" onClick={() => setShowNewConfig(false)}>{t("common.cancel")}</Button>
                </div>
              </Section>
            )}

            <Section title={t("mssqlDeployments.profilesTitle")} icon={Layers}>
              {configs.length === 0 ? (
                <p className="border-t py-3 text-sm text-muted-foreground">{t("mssqlDeployments.noProfiles")}</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("common.name")}</TableHead>
                      <TableHead>{t("mssqlDeployments.columns.edition")}</TableHead>
                      <TableHead>{t("mssqlDeployments.columns.version")}</TableHead>
                      <TableHead className="text-right">{t("mssqlDeployments.columns.port")}</TableHead>
                      <TableHead>{t("mssqlDeployments.columns.disks")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {configs.map(c => (
                      <TableRow key={c.id}>
                        <TableCell className="font-medium">{c.name}</TableCell>
                        <TableCell className="capitalize">{c.edition}</TableCell>
                        <TableCell>{c.version}</TableCell>
                        <TableCell className="text-right tabular-nums">{c.port}</TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">
                          {c.diskConfigs?.map(d => `${d.driveLetter}:\\${d.folder}`).join(", ")}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </Section>
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
}
