"use client";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Database, Server, HardDrive, Play, CheckCircle, XCircle, Clock, Loader2, RefreshCw, Plus, Link, Trash2 } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";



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

const statusColors: Record<string, string> = {
  running: "bg-green-500",
  pending: "bg-yellow-500",
  disk_prep: "bg-blue-500",
  installing: "bg-blue-500",
  not_installed: "bg-muted/500",
  failed: "bg-red-500",
};

export default function MssqlAssignmentsPage() {
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("settings:write");
  const statusLabel = (status: string) => (status in statusColors ? t(`mssqlDeployments.status.${status}`) : status);
  const [assignments, setAssignments] = useState<Assignment[]>([]);
  const [configs, setConfigs] = useState<MssqlConfig[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [editions, setEditions] = useState<Edition[]>([]);
  const [loading, setLoading] = useState(true);
  const [reconciling, setReconciling] = useState<string | null>(null);
  const [selectedAssignment, setSelectedAssignment] = useState<AssignmentDetail | null>(null);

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
      alert(t("mssqlDeployments.fillAllFields"));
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
        alert(t("mssqlDeployments.jobsCreated", { count: data.nodesProcessed }));
        fetchData();
        if (selectedAssignment?.id === assignmentId) {
          loadAssignmentDetail(assignmentId);
        }
      }
    } finally {
      setReconciling(null);
    }
  };

  const handleDeleteAssignment = async (assignmentId: string) => {
    if (!confirm(t("mssqlDeployments.deleteConfirm"))) return;
    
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

  if (loading) {
    return (
      <div className="container mx-auto p-6">
        <div className="flex items-center justify-center h-64">
          <Loader2 className="h-8 w-8 animate-spin" />
        </div>
      </div>
    );
  }

  return (
    <div className="container mx-auto p-6 space-y-6">
<div className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-bold flex items-center gap-2">
            <Database className="h-8 w-8" />
            {t("mssqlDeployments.title")}
          </h1>
          <p className="text-muted-foreground mt-1">
            {t("mssqlDeployments.description")}
          </p>
        </div>
        <Button variant="outline" onClick={fetchData}>
          <RefreshCw className="h-4 w-4 mr-2" />
          {t("common.refresh")}
        </Button>
      </div>

      <Tabs defaultValue="assignments">
        <TabsList>
          <TabsTrigger value="assignments">{t("mssqlDeployments.tabAssignments")}</TabsTrigger>
          <TabsTrigger value="configs">{t("mssqlDeployments.tabProfiles")}</TabsTrigger>
        </TabsList>

        {/* Assignments Tab */}
        <TabsContent value="assignments" className="space-y-4">
          {canWrite && (
            <div className="flex justify-end">
              <Button onClick={() => setShowNewAssignment(true)}>
                <Link className="h-4 w-4 mr-2" />
                {t("mssqlDeployments.newAssignment")}
              </Button>
            </div>
          )}

          {/* New Assignment Form */}
          {showNewAssignment && (
            <Card>
              <CardHeader>
                <CardTitle>{t("mssqlDeployments.newAssignment")}</CardTitle>
                <CardDescription>{t("mssqlDeployments.newAssignmentText")}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-3 gap-4">
                  <div className="space-y-2">
                    <Label>{t("mssqlDeployments.profile")}</Label>
                    <Select value={newAssignment.configId} onValueChange={v => setNewAssignment({...newAssignment, configId: v})}>
                      <SelectTrigger><SelectValue placeholder={t("mssqlDeployments.selectProfile")} /></SelectTrigger>
                      <SelectContent>
                        {configs.map(c => (
                          <SelectItem key={c.id} value={c.id}>
                            {c.name} ({c.edition} {c.version})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <Label>{t("mssqlDeployments.group")}</Label>
                    <Select value={newAssignment.groupId} onValueChange={v => setNewAssignment({...newAssignment, groupId: v})}>
                      <SelectTrigger><SelectValue placeholder={t("mssqlDeployments.selectGroup")} /></SelectTrigger>
                      <SelectContent>
                        {groups.map(g => (
                          <SelectItem key={g.id} value={g.id}>
                            {g.name} ({t("mssqlDeployments.servers", { count: g.member_count })})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <Label>{t("mssqlDeployments.saPassword")}</Label>
                    <Input 
                      type="password" 
                      value={newAssignment.saPassword}
                      onChange={e => setNewAssignment({...newAssignment, saPassword: e.target.value})}
                      placeholder={t("mssqlDeployments.saPasswordPlaceholder")}
                    />
                  </div>
                </div>
                <div className="flex gap-2">
                  <Button onClick={handleCreateAssignment}>{t("mssqlDeployments.assign")}</Button>
                  <Button variant="outline" onClick={() => setShowNewAssignment(false)}>{t("common.cancel")}</Button>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Assignments List */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card>
              <CardHeader>
                <CardTitle>{t("mssqlDeployments.activeAssignments")}</CardTitle>
                <CardDescription>{t("mssqlDeployments.assignmentCount", { count: assignments.length })}</CardDescription>
              </CardHeader>
              <CardContent>
                {assignments.length === 0 ? (
                  <p className="text-muted-foreground text-center py-8">
                    {t("mssqlDeployments.noAssignments")}
                  </p>
                ) : (
                  <div className="space-y-2">
                    {assignments.map(a => (
                      <div 
                        key={a.id}
                        className={`p-3 border rounded cursor-pointer transition-colors ${
                          selectedAssignment?.id === a.id ? "border-primary bg-primary/5" : "hover:border-primary/50"
                        }`}
                        onClick={() => loadAssignmentDetail(a.id)}
                      >
                        <div className="flex items-center justify-between">
                          <div>
                            <p className="font-medium">{a.configName}</p>
                            <p className="text-sm text-muted-foreground">
                              → {a.groupName} ({t("mssqlDeployments.servers", { count: a.memberCount })})
                            </p>
                          </div>
                          <div className="flex items-center gap-2">
                            <Badge variant="secondary">{a.edition} {a.version}</Badge>
                            <div className="text-xs">
                              <span className="text-green-500">{a.installedCount}✓</span>
                              {a.pendingCount > 0 && <span className="text-yellow-500 ml-1">{a.pendingCount}⏳</span>}
                            </div>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Assignment Detail */}
            <Card>
              <CardHeader>
                <CardTitle>
                  {selectedAssignment ? selectedAssignment.configName : t("mssqlDeployments.details")}
                </CardTitle>
                <CardDescription>
                  {selectedAssignment ? t("mssqlDeployments.groupName", { name: selectedAssignment.groupName }) : t("mssqlDeployments.selectAssignment")}
                </CardDescription>
              </CardHeader>
              <CardContent>
                {selectedAssignment ? (
                  <div className="space-y-4">
                    {/* Summary */}
                    <div className="grid grid-cols-4 gap-2 text-center">
                      <div className="p-2 bg-muted rounded">
                        <p className="text-2xl font-bold">{selectedAssignment.summary.total}</p>
                        <p className="text-xs text-muted-foreground">{t("mssqlDeployments.summary.total")}</p>
                      </div>
                      <div className="p-2 bg-green-500/10 rounded">
                        <p className="text-2xl font-bold text-green-500">{selectedAssignment.summary.installed}</p>
                        <p className="text-xs text-muted-foreground">{t("mssqlDeployments.summary.installed")}</p>
                      </div>
                      <div className="p-2 bg-yellow-500/10 rounded">
                        <p className="text-2xl font-bold text-yellow-500">{selectedAssignment.summary.pending}</p>
                        <p className="text-xs text-muted-foreground">{t("mssqlDeployments.summary.pending")}</p>
                      </div>
                      <div className="p-2 bg-muted/500/10 rounded">
                        <p className="text-2xl font-bold text-muted-foreground">{selectedAssignment.summary.notInstalled}</p>
                        <p className="text-xs text-muted-foreground">{t("mssqlDeployments.summary.missing")}</p>
                      </div>
                    </div>

                    {/* Node List */}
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
                            <TableCell>
                              {n.isOnline ? (
                                <Badge className="bg-green-500">{t("common.online")}</Badge>
                              ) : (
                                <Badge variant="secondary">{t("common.offline")}</Badge>
                              )}
                            </TableCell>
                            <TableCell>
                              <Badge className={statusColors[n.installStatus] || "bg-muted/500"}>
                                {statusLabel(n.installStatus)}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>

                    {/* Actions */}
                    {canWrite && <div className="flex gap-2">
                      <Button 
                        onClick={() => handleReconcile(selectedAssignment.id)}
                        disabled={reconciling === selectedAssignment.id}
                      >
                        {reconciling === selectedAssignment.id ? (
                          <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                        ) : (
                          <Play className="h-4 w-4 mr-2" />
                        )}
                        {t("mssqlDeployments.reconcile")}
                      </Button>
                      <Button 
                        variant="destructive" 
                        size="icon"
                        onClick={() => handleDeleteAssignment(selectedAssignment.id)}
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>}
                  </div>
                ) : (
                  <p className="text-muted-foreground text-center py-8">
                    {t("mssqlDeployments.selectAssignmentLeft")}
                  </p>
                )}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* Configs Tab */}
        <TabsContent value="configs" className="space-y-4">
          {canWrite && (
            <div className="flex justify-end">
              <Button onClick={() => setShowNewConfig(true)}>
                <Plus className="h-4 w-4 mr-2" />
                {t("mssqlDeployments.newProfile")}
              </Button>
            </div>
          )}

          {/* New Config Form */}
          {showNewConfig && (
            <Card>
              <CardHeader>
                <CardTitle>{t("mssqlDeployments.newProfileTitle")}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid grid-cols-2 gap-4">
                  <div className="space-y-2">
                    <Label>{t("common.name")}</Label>
                    <Input 
                      value={newConfig.name}
                      onChange={e => setNewConfig({...newConfig, name: e.target.value})}
                      placeholder={t("mssqlDeployments.profileNamePlaceholder")}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label>{t("mssqlDeployments.columns.edition")}</Label>
                    <Select value={newConfig.edition} onValueChange={v => setNewConfig({...newConfig, edition: v})}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {editions.map(e => (
                          <SelectItem key={e.id} value={e.id}>
                            {e.name} {e.free && `(${t("mssqlDeployments.free")})`}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <Label>{t("mssqlDeployments.columns.version")}</Label>
                    <Select value={newConfig.version} onValueChange={v => setNewConfig({...newConfig, version: v})}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="2019">SQL Server 2019</SelectItem>{/* i18n-ignore */}
                        <SelectItem value="2022">SQL Server 2022</SelectItem>{/* i18n-ignore */}
                        <SelectItem value="2025">SQL Server 2025</SelectItem>{/* i18n-ignore */}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <Label>{t("mssqlDeployments.columns.port")}</Label>
                    <Input 
                      type="number"
                      value={newConfig.port}
                      onChange={e => setNewConfig({...newConfig, port: parseInt(e.target.value)})}
                    />
                  </div>
                </div>
                <div className="flex gap-2">
                  <Button onClick={handleCreateConfig}>{t("common.create")}</Button>
                  <Button variant="outline" onClick={() => setShowNewConfig(false)}>{t("common.cancel")}</Button>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Configs List */}
          <Card>
            <CardHeader>
              <CardTitle>{t("mssqlDeployments.profilesTitle")}</CardTitle>
              <CardDescription>{t("mssqlDeployments.profileCount", { count: configs.length })}</CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("common.name")}</TableHead>
                    <TableHead>{t("mssqlDeployments.columns.edition")}</TableHead>
                    <TableHead>{t("mssqlDeployments.columns.version")}</TableHead>
                    <TableHead>{t("mssqlDeployments.columns.port")}</TableHead>
                    <TableHead>{t("mssqlDeployments.columns.disks")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {configs.map(c => (
                    <TableRow key={c.id}>
                      <TableCell className="font-medium">{c.name}</TableCell>
                      <TableCell>
                        <Badge variant="secondary" className="capitalize">{c.edition}</Badge>
                      </TableCell>
                      <TableCell>{c.version}</TableCell>
                      <TableCell>{c.port}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {c.diskConfigs?.map(d => `${d.driveLetter}:\\${d.folder}`).join(", ")}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
