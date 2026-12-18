'use client';
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, useMemo } from 'react';
import { useRouter } from 'next/navigation';
import CuManagement from './CuManagement';
import { Database, Plus, RefreshCw, Settings2, Users } from 'lucide-react';
import { toast } from 'sonner';
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { PageHeader } from "@/components/ui/PageHeader";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SearchSelect, groupOptions } from "@/components/search-select";



interface DiskConfig {
  purpose: 'data' | 'log' | 'tempdb';
  diskNumber: number | null;
  driveLetter: string;
  volumeLabel: string;
  folder: string;
}

interface MssqlConfig {
  id: string;
  name: string;
  description: string | null;
  edition: string;
  version: string;
  instanceName: string;
  features: string[];
  collation: string;
  port: number;
  maxMemoryMb: number | null;
  tempDbFileCount: number;
  tempDbFileSizeMb: number;
  includeSsms: boolean;
  diskConfigs: DiskConfig[];
  createdAt: string;
}

interface MssqlAssignment {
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
  createdAt: string;
}

interface MssqlInstance {
  id: string;
  nodeId: string;
  nodeName: string;
  configId: string;
  configName: string;
  instanceName: string;
  version: string;
  edition: string;
  status: string;
  installPath: string | null;
  dataPath: string | null;
  logPath: string | null;
  tempDbPath: string | null;
  installedAt: string | null;
  lastChecked: string | null;
}

interface Group {
  id: string;
  name: string;
  parent_id: string | null;
  color?: string | null;
  member_count?: number;
}

type TabType = 'configs' | 'assignments' | 'instances' | 'updates';

export default function SqlPage() {
  const { t } = useI18n();
  const tx = (key: string, vars?: Record<string, string | number>) => t(`sqlPage.${key}`, vars);
  const { confirm, dialog } = useConfirm();
  const router = useRouter();
  const [activeTab, setActiveTab] = useTabParam<TabType>('configs', ['configs', 'assignments', 'instances', 'updates']);
  const [configs, setConfigs] = useState<MssqlConfig[]>([]);
  const [assignments, setAssignments] = useState<MssqlAssignment[]>([]);
  const [instances, setInstances] = useState<MssqlInstance[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const groupChoices = useMemo(() => groupOptions(groups, (g) => g.member_count === undefined ? undefined : t("sqlPage.membersCount", { count: g.member_count })), [groups, t]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  
  // Modal states
  const [showConfigModal, setShowConfigModal] = useState(false);
  const [showAssignModal, setShowAssignModal] = useState(false);
  const [editingConfig, setEditingConfig] = useState<MssqlConfig | null>(null);
  
  // Form state for new config
  const [configForm, setConfigForm] = useState({
    name: '',
    description: '',
    edition: 'developer',
    version: '2022',
    instanceName: 'MSSQLSERVER',
    features: ['SQLENGINE'],
    collation: 'Latin1_General_CI_AS',
    port: 1433,
    maxMemoryMb: 8192,
    tempDbFileCount: 4,
    tempDbFileSizeMb: 1024,
    includeSsms: true,
    diskConfigs: [
      { purpose: 'data', diskNumber: null, driveLetter: 'D', volumeLabel: 'SQL_Data', folder: 'Data' },
      { purpose: 'log', diskNumber: null, driveLetter: 'E', volumeLabel: 'SQL_Logs', folder: 'Logs' },
      { purpose: 'tempdb', diskNumber: null, driveLetter: 'F', volumeLabel: 'SQL_TempDB', folder: 'TempDB' },
    ] as DiskConfig[]
  });
  
  // Assignment form
  const [assignForm, setAssignForm] = useState({
    configId: '',
    groupId: '',
    saPassword: ''
  });

  const getToken = () => {
    if (typeof window !== 'undefined') {
      return localStorage.getItem('token');
    }
    return null;
  };

  const getAuthHeaders = (): Record<string, string> => {
    const token = getToken();
    return token ? { 'Authorization': `Bearer ${token}` } : {};
  };

  const fetchData = async () => {
    const token = getToken();
    if (!token) {
      router.push('/login');
      return;
    }

    setLoading(true);
    try {
      const headers = { 'Authorization': `Bearer ${token}` };
      
      const [configsData, assignmentsData, instancesData, groupsData] = await Promise.all([
        apiClient.get<{ configs: any[] }>(`/mssql/configs`, { showErrorToast: false }),
        apiClient.get<{ assignments: any[] }>(`/mssql/assignments`, { showErrorToast: false }),
        apiClient.get<{ instances: any[] }>(`/mssql/instances`, { showErrorToast: false }),
        apiClient.get<{ groups: any[] }>(`/groups`, { showErrorToast: false })
      ]);

      if (!configsData || !assignmentsData || !instancesData) {
        throw new Error('Failed to fetch data');
      }

      setConfigs(configsData.configs || []);
      setAssignments(assignmentsData.assignments || []);
      setInstances(instancesData.instances || []);
      setGroups(groupsData?.groups || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : tx('loadError'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchData();
  }, []);

  const createConfig = async () => {
    const token = getToken();
    if (!token) return;

    try {
      const res = await apiClient.post(`/mssql/configs`, {
          name: configForm.name,
          description: configForm.description || null,
          edition: configForm.edition,
          version: configForm.version,
          instance_name: configForm.instanceName,
          features: configForm.features,
          collation: configForm.collation,
          port: configForm.port,
          max_memory_mb: configForm.maxMemoryMb,
          tempdb_file_count: configForm.tempDbFileCount,
          tempdb_file_size_mb: configForm.tempDbFileSizeMb,
          include_ssms: configForm.includeSsms,
          disk_configs: configForm.diskConfigs.map(d => ({
            purpose: d.purpose,
            disk_number: d.diskNumber,
            drive_letter: d.driveLetter,
            volume_label: d.volumeLabel,
            folder: d.folder
          }))
        }, { showErrorToast: false });

      if (!res) {
        throw new Error('Failed to create config');
      }

      setShowConfigModal(false);
      resetConfigForm();
      fetchData();
    } catch (err) {
      setError(err instanceof Error ? err.message : tx('createError'));
    }
  };

  const deleteConfig = async (id: string, name: string) => {
    if (!(await confirm({ title: tx('confirmDeleteConfig', { name }), confirmLabel: t('common.delete'), tone: 'danger',
      testId: 'sql-config-delete-confirm' }))) return;
    
    const token = getToken();
    if (!token) return;

    try {
      const res = await apiClient.delete(`/mssql/configs/${id}`, { showErrorToast: false });

      if (!res) throw new Error('Failed to delete');
      fetchData();
    } catch (err) {
      setError(tx('deleteError'));
    }
  };

  const createAssignment = async () => {
    const token = getToken();
    if (!token) return;

    try {
      const res = await apiClient.post(`/mssql/assignments`, {
          configId: assignForm.configId,
          groupId: assignForm.groupId,
          saPassword: assignForm.saPassword
        }, { showErrorToast: false });

      if (!res) {
        throw new Error('Failed to create assignment');
      }

      setShowAssignModal(false);
      setAssignForm({ configId: '', groupId: '', saPassword: '' });
      fetchData();
    } catch (err) {
      setError(err instanceof Error ? err.message : tx('assignError'));
    }
  };

  const deleteAssignment = async (id: string, config: string, group: string) => {
    if (!(await confirm({ title: tx('confirmDeleteAssignment', { config, group }), confirmLabel: t('common.delete'),
      tone: 'danger', testId: 'sql-assignment-delete-confirm' }))) return;
    
    const token = getToken();
    if (!token) return;

    try {
      const res = await apiClient.delete(`/mssql/assignments/${id}`, { showErrorToast: false });

      if (!res) throw new Error('Failed to delete');
      fetchData();
    } catch (err) {
      setError(tx('deleteError'));
    }
  };

  const triggerReconcile = async (assignmentId: string) => {
    const token = getToken();
    if (!token) return;

    try {
      const data = await apiClient.post(`/mssql/assignments/${assignmentId}/reconcile`, {}, { showErrorToast: false });

      if (!data) {
        throw new Error('Failed to trigger reconcile');
      }

      toast.success(tx('reconciled', { count: (data as { jobsCreated?: number }).jobsCreated || 0 }));
      fetchData();
    } catch (err) {
      setError(err instanceof Error ? err.message : tx('reconcileError'));
    }
  };

  const resetConfigForm = () => {
    setConfigForm({
      name: '',
      description: '',
      edition: 'developer',
      version: '2022',
      instanceName: 'MSSQLSERVER',
      features: ['SQLENGINE'],
      collation: 'Latin1_General_CI_AS',
      port: 1433,
      maxMemoryMb: 8192,
      tempDbFileCount: 4,
      tempDbFileSizeMb: 1024,
      includeSsms: true,
      diskConfigs: [
        { purpose: 'data', diskNumber: null, driveLetter: 'D', volumeLabel: 'SQL_Data', folder: 'Data' },
        { purpose: 'log', diskNumber: null, driveLetter: 'E', volumeLabel: 'SQL_Logs', folder: 'Logs' },
        { purpose: 'tempdb', diskNumber: null, driveLetter: 'F', volumeLabel: 'SQL_TempDB', folder: 'TempDB' },
      ]
    });
    setEditingConfig(null);
  };

  const getStatusBadge = (status: string) => {
    const colors: Record<string, string> = {
      installed: 'bg-green-500/20 text-green-400',
      pending: 'bg-yellow-500/20 text-yellow-400',
      failed: 'bg-red-500/20 text-red-400',
      running: 'bg-blue-500/20 text-blue-400'
    };
    return colors[status] || 'bg-muted text-foreground';
  };

  const getEditionBadge = (edition: string) => {
    const colors: Record<string, string> = {
      developer: 'bg-purple-500/20 text-purple-400',
      express: 'bg-muted text-foreground',
      standard: 'bg-blue-500/20 text-blue-400',
      enterprise: 'bg-amber-500/20 text-amber-400'
    };
    return colors[edition] || 'bg-muted text-foreground';
  };

  if (loading) {
    return (
      <div className="p-6">
        <PageHeader title={tx("title")} />
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      </div>
    );
  }

  return (
    <div className="p-6">
      {dialog}
      <PageHeader title={tx("title")} description={tx("pageDescription")} />
      <div>
        <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as TabType)}>
          <TabsList variant="line">
            {([
              { id: 'configs', count: configs.length, icon: Settings2 },
              { id: 'assignments', count: assignments.length, icon: Users },
              { id: 'instances', count: instances.length, icon: Database },
              { id: 'updates', count: null, icon: RefreshCw },
            ] as const).map((tab) => (
              <TabsTrigger key={tab.id} value={tab.id}>
                <tab.icon aria-hidden="true" />{tx(`tabs.${tab.id}`)}
                {tab.count !== null && <span className="text-muted-foreground">{tab.count}</span>}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {/* Content */}
        <div className="mt-6 pb-12">
          {error && (
            <div role="alert" className="mb-4 text-sm text-red-500">
              {error}
            </div>
          )}

          {/* Configs Tab */}
          {activeTab === 'configs' && (
            <div>
              <div className="flex justify-between items-center mb-4">
                <h2 className="text-lg font-medium">{tx("deploymentProfiles")}</h2>
                <button
                  onClick={() => { resetConfigForm(); setShowConfigModal(true); }}
                  className="inline-flex items-center gap-1.5 whitespace-nowrap border bg-background px-3 py-1.5 text-sm rounded-md hover:bg-muted"
                >
                  <Plus className="h-4 w-4" aria-hidden="true" />{tx('newConfig')}
                </button>
              </div>
              
              <div className="grid gap-4">
                {configs.map((config) => (
                  <div key={config.id} className="border-t border-foreground/25 pt-4">
                    <div className="flex justify-between items-start">
                      <div>
                        <div className="flex items-center gap-3">
                          <h3 className="text-lg font-semibold">{config.name}</h3>
                          <span className={`px-2 py-1 rounded text-xs font-medium ${getEditionBadge(config.edition)}`}>
                            {config.edition}
                          </span>
                          <span className="px-2 py-1 rounded text-xs font-medium bg-muted text-foreground">
                            {config.version}
                          </span>
                        </div>
                        {config.description && (
                          <p className="text-muted-foreground mt-1">{config.description}</p>
                        )}
                      </div>
                      <button
                        onClick={() => deleteConfig(config.id, config.name)}
                        className="text-red-400 hover:text-red-300 text-sm"
                      >
                        {tx("delete")}
                      </button>
                    </div>
                    
                    <div className="mt-4 grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
                      <div>
                        <span className="text-muted-foreground">{tx("instance")}</span>
                        <span className="ml-2 font-mono">{config.instanceName}</span>
                      </div>
                      <div>
                        <span className="text-muted-foreground">{tx("port")}</span>
                        <span className="ml-2">{config.port}</span>
                      </div>
                      <div>
                        <span className="text-muted-foreground">{tx("memory")}</span>
                        <span className="ml-2">{config.maxMemoryMb ? `${config.maxMemoryMb} MB` : tx('auto')}</span>
                      </div>
                      <div>
                        <span className="text-muted-foreground">{tx("tempdb")}</span>
                        <span className="ml-2">{tx('tempDbFiles', { count: config.tempDbFileCount, size: config.tempDbFileSizeMb })}</span>
                      </div>
                    </div>

                    <div className="mt-4 flex gap-2 text-xs">
                      <span className="text-muted-foreground">{tx("diskLayout")}</span>
                      {config.diskConfigs.map((d) => (
                        <span key={d.purpose} className="bg-muted px-2 py-1 rounded">
                          {d.driveLetter}: → {d.purpose}
                        </span>
                      ))}
                    </div>

                    <div className="mt-3 text-xs text-muted-foreground">
                      {tx('featuresLine', { features: config.features.join(', '), collation: config.collation })}
                    </div>
                  </div>
                ))}
                
                {configs.length === 0 && (
                  <div className="py-2 text-sm text-muted-foreground">
                    {tx("noConfigurationsYetCreateOneTo")}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Assignments Tab */}
          {activeTab === 'assignments' && (
            <div>
              <div className="flex justify-between items-center mb-4">
                <h2 className="text-lg font-medium">{tx("groupAssignments")}</h2>
                <button
                  onClick={() => setShowAssignModal(true)}
                  className="inline-flex items-center gap-1.5 whitespace-nowrap border bg-background px-3 py-1.5 text-sm rounded-md hover:bg-muted"
                >
                  <Plus className="h-4 w-4" aria-hidden="true" />{tx('assignToGroup')}
                </button>
              </div>
              
              <div className="overflow-hidden">
                <table className="min-w-full divide-y divide-border">
                  <thead className="bg-muted/50">
                    <tr>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("config")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("group")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("members")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("status")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("actions")}</th>
                    </tr>
                  </thead>
                  <tbody className="bg-card divide-y divide-border">
                    {assignments.map((a) => (
                      <tr key={a.id}>
                        <td className="px-6 py-4">
                          <div className="font-medium">{a.configName}</div>
                          <div className="text-sm text-muted-foreground">
                            <span className={`inline-block px-2 py-0.5 rounded text-xs ${getEditionBadge(a.edition)}`}>
                              {a.edition}
                            </span>
                            <span className="ml-2">{a.version}</span>
                          </div>
                        </td>
                        <td className="px-6 py-4 font-medium">{a.groupName}</td>
                        <td className="px-6 py-4">
                          <div className="flex gap-2">
                            <span className="text-xs text-muted-foreground">{tx("membersTotal", { count: a.memberCount })}</span>
                            {a.installedCount > 0 && (
                              <span className="text-xs text-green-600 dark:text-green-500">
                                {tx("installedCount", { count: a.installedCount })}
                              </span>
                            )}
                            {a.pendingCount > 0 && (
                              <span className="text-xs text-amber-600 dark:text-amber-500">
                                {tx("pendingCount", { count: a.pendingCount })}
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-6 py-4">
                          <span className={a.enabled ? 'text-green-600 dark:text-green-500' : 'text-muted-foreground'}>
                            {a.enabled ? tx('enabled') : tx('disabled')}
                          </span>
                        </td>
                        <td className="px-6 py-4">
                          <div className="flex gap-2">
                            <button
                              onClick={() => triggerReconcile(a.id)}
                              className="text-blue-400 hover:text-blue-300 text-sm font-medium"
                            >
                              {tx("deploy")}
                            </button>
                            <button
                              onClick={() => deleteAssignment(a.id, a.configName, a.groupName)}
                              className="text-red-400 hover:text-red-300 text-sm"
                            >
                              {tx("delete")}
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                
                {assignments.length === 0 && (
                  <div className="p-8 text-center text-muted-foreground">
                    {tx("noAssignmentsYetAssignAConfig")}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Instances Tab */}
          {activeTab === 'instances' && (
            <div>
              <div className="flex justify-between items-center mb-4">
                <h2 className="text-lg font-medium">{tx("installedInstances")}</h2>
                <button
                  onClick={fetchData}
                  className="text-blue-400 hover:text-blue-300 text-sm"
                >
                  <RefreshCw className="inline h-3.5 w-3.5" aria-hidden="true" /> {t('common.refresh')}
                </button>
              </div>
              
              <div className="overflow-hidden">
                <table className="min-w-full divide-y divide-border">
                  <thead className="bg-muted/50">
                    <tr>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("node")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("instance2")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("version")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("status")}</th>
                      <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("paths")}</th>
                    </tr>
                  </thead>
                  <tbody className="bg-card divide-y divide-border">
                    {instances.map((inst) => (
                      <tr key={inst.id}>
                        <td className="px-6 py-4 font-medium">{inst.nodeName}</td>
                        <td className="px-6 py-4 font-mono">{inst.instanceName}</td>
                        <td className="px-6 py-4">
                          <span className={`inline-block px-2 py-0.5 rounded text-xs ${getEditionBadge(inst.edition)}`}>
                            {inst.edition}
                          </span>
                          <span className="ml-2">{inst.version}</span>
                        </td>
                        <td className="px-6 py-4">
                          <span className={`px-2 py-1 rounded text-xs ${getStatusBadge(inst.status)}`}>
                            {inst.status}
                          </span>
                        </td>
                        <td className="px-6 py-4 text-xs text-muted-foreground">
                          {inst.dataPath && <div>{tx('pathData', { path: inst.dataPath })}</div>}
                          {inst.logPath && <div>{tx('pathLog', { path: inst.logPath })}</div>}
                          {inst.tempDbPath && <div>{tx('pathTempDb', { path: inst.tempDbPath })}</div>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                
                {instances.length === 0 && (
                  <div className="p-8 text-center text-muted-foreground">
                    {tx("noSqlServerInstancesInstalledYet")}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Updates Tab (Issue #52) */}
          {activeTab === 'updates' && (
            <CuManagement getAuthHeaders={getAuthHeaders} />
          )}
        </div>
      </div>

      {/* Config Modal */}
      {showConfigModal && (
        <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
          <div className="bg-card rounded-lg shadow-xl max-w-2xl w-full max-h-[90vh] overflow-y-auto m-4">
            <div className="p-6">
              <h2 className="text-xl font-bold mb-4">
                {editingConfig ? tx('editConfig') : tx('newConfigTitle')}
              </h2>
              
              <div className="space-y-4">
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("name")}</label>
                    <input
                      type="text"
                      value={configForm.name}
                      onChange={(e) => setConfigForm({...configForm, name: e.target.value})}
                      className="w-full border rounded-md px-3 py-2"
                      placeholder={tx("eGProductionStandard2022")}
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("instanceName")}</label>
                    <input
                      type="text"
                      value={configForm.instanceName}
                      onChange={(e) => setConfigForm({...configForm, instanceName: e.target.value})}
                      className="w-full border rounded-md px-3 py-2"
                      placeholder={tx("mssqlserver")}
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-sm font-medium text-foreground mb-1">{tx("description")}</label>
                  <input
                    type="text"
                    value={configForm.description}
                    onChange={(e) => setConfigForm({...configForm, description: e.target.value})}
                    className="w-full border rounded-md px-3 py-2"
                    placeholder={tx("optionalDescription")}
                  />
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("version")}</label>
                    <select
                      value={configForm.version}
                      onChange={(e) => setConfigForm({...configForm, version: e.target.value})}
                      className="w-full border rounded-md px-3 py-2"
                    >
                      <option value="2019">{tx("sqlServer2019")}</option>
                      <option value="2022">{tx("sqlServer2022")}</option>
                      <option value="2025">{tx("sqlServer2025")}</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("edition")}</label>
                    <select
                      value={configForm.edition}
                      onChange={(e) => setConfigForm({...configForm, edition: e.target.value})}
                      className="w-full border rounded-md px-3 py-2"
                    >
                      <option value="developer">{tx("developer")}</option>
                      <option value="express">{tx("express")}</option>
                      <option value="standard">{tx("standard")}</option>
                      <option value="enterprise">{tx("enterprise")}</option>
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("port2")}</label>
                    <input
                      type="number"
                      value={configForm.port}
                      onChange={(e) => setConfigForm({...configForm, port: parseInt(e.target.value)})}
                      className="w-full border rounded-md px-3 py-2"
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("maxMemoryMb")}</label>
                    <input
                      type="number"
                      value={configForm.maxMemoryMb || ''}
                      onChange={(e) => setConfigForm({...configForm, maxMemoryMb: e.target.value ? parseInt(e.target.value) : 0})}
                      className="w-full border rounded-md px-3 py-2"
                      placeholder={tx("auto")}
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("collation")}</label>
                    <input
                      type="text"
                      value={configForm.collation}
                      onChange={(e) => setConfigForm({...configForm, collation: e.target.value})}
                      className="w-full border rounded-md px-3 py-2"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("tempdbFiles")}</label>
                    <input
                      type="number"
                      value={configForm.tempDbFileCount}
                      onChange={(e) => setConfigForm({...configForm, tempDbFileCount: parseInt(e.target.value)})}
                      className="w-full border rounded-md px-3 py-2"
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-foreground mb-1">{tx("tempdbSizeMb")}</label>
                    <input
                      type="number"
                      value={configForm.tempDbFileSizeMb}
                      onChange={(e) => setConfigForm({...configForm, tempDbFileSizeMb: parseInt(e.target.value)})}
                      className="w-full border rounded-md px-3 py-2"
                    />
                  </div>
                </div>

                <div className="border-t pt-4 mt-4">
                  <h3 className="font-medium mb-2">{tx("diskLayout2")}</h3>
                  <div className="grid grid-cols-3 gap-4 text-sm">
                    {configForm.diskConfigs.map((disk, idx) => (
                      <div key={disk.purpose} className="border rounded p-3">
                        <div className="font-medium capitalize mb-2">{disk.purpose}</div>
                        <div className="space-y-2">
                          <div>
                            <label className="text-xs text-muted-foreground">{tx("driveLetter")}</label>
                            <input
                              type="text"
                              value={disk.driveLetter}
                              onChange={(e) => {
                                const newDisks = [...configForm.diskConfigs];
                                newDisks[idx].driveLetter = e.target.value.toUpperCase();
                                setConfigForm({...configForm, diskConfigs: newDisks});
                              }}
                              className="w-full border rounded px-2 py-1"
                              maxLength={1}
                            />
                          </div>
                          <div>
                            <label className="text-xs text-muted-foreground">{tx("folder")}</label>
                            <input
                              type="text"
                              value={disk.folder}
                              onChange={(e) => {
                                const newDisks = [...configForm.diskConfigs];
                                newDisks[idx].folder = e.target.value;
                                setConfigForm({...configForm, diskConfigs: newDisks});
                              }}
                              className="w-full border rounded px-2 py-1"
                            />
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="flex items-center">
                  <input
                    type="checkbox"
                    id="includeSsms"
                    checked={configForm.includeSsms}
                    onChange={(e) => setConfigForm({...configForm, includeSsms: e.target.checked})}
                    className="mr-2"
                  />
                  <label htmlFor="includeSsms" className="text-sm">{tx("installSqlServerManagementStudioSsms")}</label>
                </div>
              </div>

              <div className="flex justify-end gap-3 mt-6 pt-4 border-t">
                <button
                  onClick={() => { setShowConfigModal(false); resetConfigForm(); }}
                  className="px-4 py-2 border rounded-md hover:bg-muted/50"
                >
                  {tx("cancel")}
                </button>
                <button
                  onClick={createConfig}
                  disabled={!configForm.name}
                  className="px-4 py-2 bg-blue-600 text-white rounded-md hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted"
                >
                  {tx("createConfig")}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Assignment Modal */}
      {showAssignModal && (
        <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
          <div className="bg-card rounded-lg shadow-xl max-w-md w-full m-4">
            <div className="p-6">
              <h2 className="text-xl font-bold mb-4">{tx("assignConfigToGroup")}</h2>
              
              <div className="space-y-4">
                <div>
                  <label className="block text-sm font-medium text-foreground mb-1">{tx("configuration")}</label>
                  <select
                    value={assignForm.configId}
                    onChange={(e) => setAssignForm({...assignForm, configId: e.target.value})}
                    className="w-full border rounded-md px-3 py-2"
                  >
                    <option value="">{tx("selectAConfig")}</option>
                    {configs.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name} ({c.edition} {c.version})
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <span className="block text-sm font-medium text-foreground mb-1">{tx("group2")}</span>
                  <SearchSelect options={groupChoices} value={assignForm.groupId || null}
                    onChange={(id) => setAssignForm({...assignForm, groupId: id ?? ""})}
                    label={tx("group")} placeholder={t("searchSelect.placeholderGroup")} />
                </div>

                <div>
                  <label className="block text-sm font-medium text-foreground mb-1">{tx("saPassword")}</label>
                  <input
                    type="password"
                    value={assignForm.saPassword}
                    onChange={(e) => setAssignForm({...assignForm, saPassword: e.target.value})}
                    className="w-full border rounded-md px-3 py-2"
                    placeholder={tx("sqlServerSaPassword")}
                  />
                  <p className="text-xs text-muted-foreground mt-1">{tx("passwordForTheSqlServerSa")}</p>
                </div>
              </div>

              <div className="flex justify-end gap-3 mt-6 pt-4 border-t">
                <button
                  onClick={() => { setShowAssignModal(false); setAssignForm({ configId: '', groupId: '', saPassword: '' }); }}
                  className="px-4 py-2 border rounded-md hover:bg-muted/50"
                >
                  {tx("cancel")}
                </button>
                <button
                  onClick={createAssignment}
                  disabled={!assignForm.configId || !assignForm.groupId || !assignForm.saPassword}
                  className="px-4 py-2 bg-blue-600 text-white rounded-md hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted"
                >
                  {tx("createAssignment")}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
