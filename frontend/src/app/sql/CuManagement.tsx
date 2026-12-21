'use client';
import { apiClient } from "@/lib/api-client";
import { toast } from "sonner";
import { AlertTriangle, Check, CheckCircle2, Download, Package, Plus, RefreshCw, Rocket, ShieldCheck, X } from "lucide-react";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { useState, useEffect } from 'react';
import { formatLocalDate } from "@/lib/format";



interface CumulativeUpdate {
  id: string;
  version: string;
  cuNumber: number;
  buildNumber: string;
  releaseDate: string;
  downloadUrl: string | null;
  kbArticle: string | null;
  fileHash: string | null;
  fileSizeMb: number | null;
  status: 'detected' | 'testing' | 'approved' | 'blocked' | 'deprecated';
  ring: 'pilot' | 'broad' | 'all';
  notes: string | null;
  approvedBy: string | null;
  approvedAt: string | null;
  createdAt: string;
}

interface ComplianceData {
  summary: {
    total: number;
    upToDate: number;
    outdated: number;
    unknown: number;
  };
  latestApproved: Record<string, { cuNumber: number; buildNumber: string }>;
  outdated: Array<{
    instanceId: string;
    hostname: string;
    instanceName: string;
    currentCu: number | null;
    latestCu: number;
    behindBy: number;
  }>;
}

interface CuManagementProps {
  getAuthHeaders: () => Record<string, string>;
}

export default function CuManagement({ getAuthHeaders }: CuManagementProps) {
  const { t } = useI18n();
  const tx = (key: string, vars?: Record<string, string | number>) => t(`sqlPage.cu.${key}`, vars);
  const { confirm, prompt, dialog } = useConfirm();
  const [cus, setCus] = useState<CumulativeUpdate[]>([]);
  const [compliance, setCompliance] = useState<ComplianceData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeView, setActiveView] = useState<'catalog' | 'compliance'>('catalog');
  const [versionFilter, setVersionFilter] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [showAddModal, setShowAddModal] = useState(false);
  const [showDeployModal, setShowDeployModal] = useState(false);
  const [selectedCu, setSelectedCu] = useState<CumulativeUpdate | null>(null);
  const [instances, setInstances] = useState<Array<{id: string; nodeId: string; hostname: string; instanceName: string; version: string}>>([]);
  const [selectedInstances, setSelectedInstances] = useState<string[]>([]);
  
  const [newCu, setNewCu] = useState({
    version: '2022',
    cuNumber: 1,
    buildNumber: '',
    releaseDate: '',
    downloadUrl: '',
    kbArticle: '',
    fileHash: '',
    fileSizeMb: 0,
    releaseNotes: ''
  });

  const [syncing, setSyncing] = useState(false);
  const [syncResult, setSyncResult] = useState<{ newCount: number; existingCount: number } | null>(null);

  const handleSyncFromMicrosoft = async () => {
    setSyncing(true);
    setSyncResult(null);
    try {
      const data = await apiClient.post<{ newCUs: any[]; existingCUs: any[] }>(`/mssql/sync-catalog`, {}, { showErrorToast: false });
      if (!data) throw new Error('Sync failed');
      setSyncResult({
        newCount: data.newCUs?.length || 0,
        existingCount: data.existingCUs?.length || 0
      });
      await fetchCus();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : tx('syncFailed'));
    } finally {
      setSyncing(false);
    }
  };

  const fetchCus = async () => {
    try {
      let endpoint = `/mssql/cumulative-updates`;
      const params = new URLSearchParams();
      if (versionFilter) params.append('version', versionFilter);
      if (statusFilter) params.append('status', statusFilter);
      if (params.toString()) endpoint += `?${params.toString()}`;
      
      const data = await apiClient.get<{ cumulativeUpdates: any[] }>(endpoint, { showErrorToast: false });
      if (!data) throw new Error('Failed to fetch CUs');
      setCus(data.cumulativeUpdates || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : tx('loadError'));
    }
  };

  const fetchCompliance = async () => {
    try {
      const data = await apiClient.get<ComplianceData>(`/mssql/cu-compliance`, { showErrorToast: false });
      if (!data) throw new Error('Failed to fetch compliance');
      setCompliance(data);
    } catch (err) {
      console.error('Compliance fetch error:', err);
    }
  };

  const fetchInstances = async () => {
    try {
      const data = await apiClient.get<{ instances: Array<{id: string; nodeId: string; hostname: string; instanceName: string; version: string}> }>(`/mssql/instances`, { showErrorToast: false });
      if (!data) return;
      setInstances(data.instances || []);
    } catch (err) {
      console.error('Instances fetch error:', err);
    }
  };

  const handleDeploy = async () => {
    if (!selectedCu || selectedInstances.length === 0) return;
    
    try {
      const data = await apiClient.post<{ jobsCreated: number }>(`/mssql/deploy-cu`, {
          cuId: selectedCu.id,
          instanceIds: selectedInstances
        }, { showErrorToast: false });
      if (!data) throw new Error('Failed to create deploy jobs');
      toast.success(tx('deployJobs', { count: data.jobsCreated }));
      setShowDeployModal(false);
      setSelectedInstances([]);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : tx('deployFailed'));
    }
  };

  const openDeployModal = (cu: CumulativeUpdate) => {
    setSelectedCu(cu);
    setSelectedInstances([]);
    fetchInstances();
    setShowDeployModal(true);
  };

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      await Promise.all([fetchCus(), fetchCompliance()]);
      setLoading(false);
    };
    load();
  }, [versionFilter, statusFilter]);

  const handleApprove = async (cuId: string, ring: string) => {
    try {
      const res = await apiClient.post(`/mssql/cumulative-updates/${cuId}/approve`, { ring }, { showErrorToast: false });
      if (!res) throw new Error('Failed to approve CU');
      await fetchCus();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : tx('approveFailed'));
    }
  };

  const handleBlock = async (cu: CumulativeUpdate) => {
    // the server has no block route with a limit of its own yet (POST .../block is a stub): 500 characters
    const reason = await prompt({ title: tx('blockTitle', { version: cu.version, cu: cu.cuNumber }), label: tx('blockReason'),
      maxLength: 500, confirmLabel: tx('block'), tone: 'danger', testId: 'cu-block-dialog' });
    if (!reason) return;
    const cuId = cu.id;
    
    try {
      const res = await apiClient.post(`/mssql/cumulative-updates/${cuId}/block`, { reason }, { showErrorToast: false });
      if (!res) throw new Error('Failed to block CU');
      await fetchCus();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : tx('blockFailed'));
    }
  };

  const handleAddCu = async () => {
    try {
      const res = await apiClient.post(`/mssql/cumulative-updates`, newCu, { showErrorToast: false });
      if (!res) throw new Error('Failed to add CU');
      setShowAddModal(false);
      await fetchCus();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : tx('addFailed'));
    }
  };

  const handlePatchOutdated = async () => {
    const count = compliance?.summary.outdated ?? 0;
    if (!(await confirm({ title: tx('confirmPatchAll', { count }), confirmLabel: tx('patchAll', { count }),
      testId: 'cu-patch-all-confirm' }))) return;
    
    try {
      const data = await apiClient.post<{ jobsCreated: number }>(`/mssql/patch-outdated`, {}, { showErrorToast: false });
      if (!data) throw new Error('Failed to create patch jobs');
      toast.success(tx('patchJobs', { count: data.jobsCreated }));
      await fetchCompliance();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : tx('patchFailed'));
    }
  };

  // states and rings as coloured text (style guide: badges only for the few attention markers)
  const STATE_TEXT: Record<string, string> = {
    detected: 'text-muted-foreground', testing: 'text-amber-600 dark:text-amber-500', approved: 'text-green-600 dark:text-green-500',
    blocked: 'text-red-600 dark:text-red-500', deprecated: 'text-muted-foreground',
  };
  const getStatusBadge = (status: string) => (
    <span className={STATE_TEXT[status] ?? ''}>{['detected', 'testing', 'approved', 'blocked'].includes(status) ? tx(status) : status}</span>
  );
  const getRingBadge = (ring: string) => (
    <span>{ring === 'pilot' ? tx('ringPilot') : ring === 'all' ? tx('ringAll') : ring}</span>
  );

  if (loading) {
    return <p className="text-sm text-muted-foreground">{t("common.loading")}</p>;
  }

  return (
    <div className="space-y-6">
      {dialog}
      {/* View Toggle */}
      <div className="flex items-center justify-between">
        <Tabs value={activeView} onValueChange={(v) => setActiveView(v as typeof activeView)}>
          <TabsList variant="line">
            <TabsTrigger value="catalog"><Package aria-hidden="true" />{tx("catalog")}</TabsTrigger>
            <TabsTrigger value="compliance"><ShieldCheck aria-hidden="true" />{tx("compliance")}</TabsTrigger>
          </TabsList>
        </Tabs>

        {activeView === 'catalog' && (
          <div className="flex gap-2">
            <button
              onClick={handleSyncFromMicrosoft}
              disabled={syncing}
              className="px-4 py-2 border bg-background rounded-md hover:bg-muted disabled:opacity-50 flex items-center gap-2"
            >
              <RefreshCw className={`h-4 w-4 ${syncing ? "animate-spin" : ""}`} aria-hidden="true" />
              {syncing ? tx("syncing") : tx("syncFromMicrosoft")}
            </button>
            <button
              onClick={() => setShowAddModal(true)}
              className="px-4 py-2 border bg-background rounded-md hover:bg-muted"
            >
              <Plus className="h-4 w-4" aria-hidden="true" />{tx('addCu')}
            </button>
          </div>
        )}
        
        {activeView === 'compliance' && compliance && compliance.summary.outdated > 0 && (
          <button
            onClick={handlePatchOutdated}
            className="px-4 py-2 border bg-background rounded-md hover:bg-muted"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />{tx("patchAll", { count: compliance.summary.outdated })}
          </button>
        )}
      </div>

      {/* Sync Result Banner */}
      {syncResult && (
        <div className="flex items-center justify-between text-sm">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 text-green-600 dark:text-green-500" aria-hidden="true" />
            <span>{tx("syncDone", { added: syncResult.newCount, existing: syncResult.existingCount })}</span>
          </div>
          <button
            onClick={() => setSyncResult(null)}
            className="text-muted-foreground hover:text-foreground"
            aria-label={tx("dismiss")}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Catalog View */}
      {activeView === 'catalog' && (
        <>
          {/* Filters */}
          <div className="flex gap-4">
            <select
              value={versionFilter}
              onChange={(e) => setVersionFilter(e.target.value)}
              className="rounded-md border bg-background px-3 py-2 text-sm"
            >
              <option value="">{tx("allVersions")}</option>
              <option value="2019">{tx("sqlServer2019")}</option>
              <option value="2022">{tx("sqlServer2022")}</option>
              <option value="2025">{tx("sqlServer2025")}</option>
            </select>
            
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="rounded-md border bg-background px-3 py-2 text-sm"
            >
              <option value="">{tx("allStatuses")}</option>
              <option value="detected">{tx("detected")}</option>
              <option value="testing">{tx("testing")}</option>
              <option value="approved">{tx("approved")}</option>
              <option value="blocked">{tx("blocked")}</option>
            </select>
          </div>

          {/* CU Table */}
          <div className="overflow-hidden">
            <table className="min-w-full divide-y divide-border">
              <thead className="bg-muted/50">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("version")}</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("cu")}</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("build")}</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("kb")}</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("releaseDate")}</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("status")}</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("ring")}</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("actions")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {cus.map((cu) => (
                  <tr key={cu.id} className="hover:bg-muted/50">
                    <td className="px-6 py-4 whitespace-nowrap font-medium">SQL Server {cu.version}</td>{/* i18n-ignore */}
                    <td className="px-6 py-4 whitespace-nowrap">CU{cu.cuNumber}</td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-muted-foreground">{cu.buildNumber}</td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm">
                      {cu.kbArticle ? (
                        <a
                          href={`https://support.microsoft.com/kb/${cu.kbArticle.replace('KB', '')}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-blue-400 hover:underline"
                        >
                          {cu.kbArticle}
                        </a>
                      ) : '-'}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-muted-foreground">
                      {cu.releaseDate ? formatLocalDate(cu.releaseDate) : '-'}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap">{getStatusBadge(cu.status)}</td>
                    <td className="px-6 py-4 whitespace-nowrap">{getRingBadge(cu.ring)}</td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <div className="flex gap-2">
                        {cu.status !== 'approved' && cu.status !== 'blocked' && (
                          <>
                            <button
                              onClick={() => handleApprove(cu.id, 'pilot')}
                              className="text-xs px-2 py-1 bg-green-500/20 text-green-400 rounded hover:bg-green-500/20"
                            >
                              <Check className="inline h-3.5 w-3.5" aria-hidden="true" /> {tx("ringPilot")}
                            </button>
                            <button
                              onClick={() => handleApprove(cu.id, 'all')}
                              className="text-xs px-2 py-1 bg-blue-500/20 text-blue-400 rounded hover:bg-blue-500/20"
                            >
                              <Check className="inline h-3.5 w-3.5" aria-hidden="true" /> {tx("ringAll")}
                            </button>
                          </>
                        )}
                        {cu.status === 'approved' && cu.ring !== 'all' && (
                          <button
                            onClick={() => handleApprove(cu.id, 'all')}
                            className="text-xs px-2 py-1 bg-purple-500/20 text-purple-400 rounded hover:bg-purple-500/20"
                          >
                            {tx('toAll')}
                          </button>
                        )}
                        {cu.status !== 'blocked' && (
                          <button
                            onClick={() => handleBlock(cu)}
                            className="text-xs px-2 py-1 bg-red-500/20 text-red-400 rounded hover:bg-red-200"
                          >
                            <X className="inline h-3.5 w-3.5" aria-hidden="true" /> {tx("block")}
                          </button>
                        )}
                        {cu.status === 'approved' && (
                          <button
                            onClick={() => openDeployModal(cu)}
                            className="text-xs px-2 py-1 bg-emerald-500/20 text-emerald-400 rounded hover:bg-emerald-500/20"
                          >
                            <Rocket className="inline h-3.5 w-3.5" aria-hidden="true" /> {tx('deploy')}
                          </button>
                        )}
                        {cu.kbArticle && (
                          <a
                            href={`https://www.catalog.update.microsoft.com/Search.aspx?q=${cu.kbArticle}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-xs px-2 py-1 bg-indigo-500/20 text-indigo-400 rounded hover:bg-indigo-500/20"
                          >
                            <Download className="inline h-3.5 w-3.5" aria-hidden="true" /> {tx('msCatalog')}
                          </a>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
                {cus.length === 0 && (
                  <tr>
                    <td colSpan={8} className="px-6 py-12 text-center text-muted-foreground">
                      {tx("noCumulativeUpdatesInCatalogAdd")}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </>
      )}

      {/* Compliance View */}
      {activeView === 'compliance' && compliance && (
        <>
          {/* Summary Cards */}
          <div className="grid grid-cols-4 gap-4">
            <div className="border-t border-foreground/25 pt-4">
              <div className="text-3xl font-bold">{compliance.summary.total}</div>
              <div className="text-muted-foreground">{tx("totalInstances")}</div>
            </div>
            <div className="border-t border-foreground/25 pt-4">
              <div className="text-3xl font-bold text-green-600">{compliance.summary.upToDate}</div>
              <div className="text-muted-foreground">{tx("upToDate")}</div>
            </div>
            <div className="border-t border-foreground/25 pt-4">
              <div className="text-3xl font-bold text-orange-600">{compliance.summary.outdated}</div>
              <div className="text-muted-foreground">{tx("outdated")}</div>
            </div>
            <div className="border-t border-foreground/25 pt-4">
              <div className="text-3xl font-bold text-muted-foreground">{compliance.summary.unknown}</div>
              <div className="text-muted-foreground">{tx("unknown")}</div>
            </div>
          </div>

          {/* Latest Approved */}
          <div className="border-t border-foreground/25 pt-4">
            <h3 className="font-semibold mb-4">{tx("latestApprovedCus")}</h3>
            <div className="flex gap-6">
              {Object.entries(compliance.latestApproved).map(([version, cu]) => (
                <div key={version} className="flex items-center gap-2">
                  <span className="font-medium">SQL Server {version}:</span>{/* i18n-ignore */}
                  <span className="bg-green-500/20 text-green-400 px-2 py-1 rounded">CU{cu.cuNumber}</span>
                  <span className="text-muted-foreground text-sm">({cu.buildNumber})</span>
                </div>
              ))}
              {Object.keys(compliance.latestApproved).length === 0 && (
                <span className="text-muted-foreground">{tx("noCusApprovedYet")}</span>
              )}
            </div>
          </div>

          {/* Outdated Instances */}
          {compliance.outdated.length > 0 && (
            <div className="overflow-hidden">
              <div className="p-4 border-b bg-orange-50">
                <h3 className="flex items-center gap-2 font-semibold text-amber-600 dark:text-amber-500"><AlertTriangle className="h-4 w-4" aria-hidden="true" />{tx("outdatedInstances")}</h3>
              </div>
              <table className="min-w-full divide-y divide-border">
                <thead className="bg-muted/50">
                  <tr>
                    <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("host")}</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("instance")}</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("currentCu")}</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("latestCu")}</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase">{tx("behind")}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {compliance.outdated.map((inst) => (
                    <tr key={inst.instanceId} className="hover:bg-muted/50">
                      <td className="px-6 py-4 whitespace-nowrap font-medium">{inst.hostname}</td>
                      <td className="px-6 py-4 whitespace-nowrap">{inst.instanceName}</td>
                      <td className="px-6 py-4 whitespace-nowrap">
                        <span className="bg-orange-500/20 text-orange-400 px-2 py-1 rounded">
                          CU{inst.currentCu ?? '?'}
                        </span>
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap">
                        <span className="bg-green-500/20 text-green-400 px-2 py-1 rounded">
                          CU{inst.latestCu}
                        </span>
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap">
                        <span className="text-red-400 font-medium">{inst.behindBy} CU(s)</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}

      {/* Add CU Modal */}
      {showAddModal && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
          <div className="bg-card rounded-xl shadow-xl w-full max-w-lg p-6">
            <h2 className="text-xl font-semibold mb-4">{tx("addCumulativeUpdate")}</h2>
            
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">{tx("sqlVersion")}</label>
                  <select
                    value={newCu.version}
                    onChange={(e) => setNewCu({ ...newCu, version: e.target.value })}
                    className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                  >
                    <option value="2019">{tx("sqlServer2019")}</option>
                    <option value="2022">{tx("sqlServer2022")}</option>
                    <option value="2025">{tx("sqlServer2025")}</option>
                  </select>
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">{tx("cuNumber")}</label>
                  <input
                    type="number"
                    value={newCu.cuNumber}
                    onChange={(e) => setNewCu({ ...newCu, cuNumber: parseInt(e.target.value) })}
                    className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                  />
                </div>
              </div>
              
              <div>
                <label className="block text-sm font-medium mb-1">{tx("buildNumber")}</label>
                <input
                  type="text"
                  placeholder="e.g., 16.0.4115.5"
                  value={newCu.buildNumber}
                  onChange={(e) => setNewCu({ ...newCu, buildNumber: e.target.value })}
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                />
              </div>
              
              <div>
                <label className="block text-sm font-medium mb-1">{tx("releaseDate2")}</label>
                <input
                  type="date"
                  value={newCu.releaseDate}
                  onChange={(e) => setNewCu({ ...newCu, releaseDate: e.target.value })}
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                />
              </div>
              
              <div>
                <label className="block text-sm font-medium mb-1">{tx("downloadUrl")}</label>
                <input
                  type="text"
                  placeholder="https://" /* i18n-ignore */
                  value={newCu.downloadUrl}
                  onChange={(e) => setNewCu({ ...newCu, downloadUrl: e.target.value })}
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                />
              </div>
              
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">{tx("kbArticle")}</label>
                  <input
                    type="text"
                    placeholder={tx("kb5029503")}
                    value={newCu.kbArticle}
                    onChange={(e) => setNewCu({ ...newCu, kbArticle: e.target.value })}
                    className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">{tx("fileSizeMb")}</label>
                  <input
                    type="number"
                    value={newCu.fileSizeMb}
                    onChange={(e) => setNewCu({ ...newCu, fileSizeMb: parseInt(e.target.value) })}
                    className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                  />
                </div>
              </div>
              
              <div>
                <label className="block text-sm font-medium mb-1">{tx("sha256Hash")}</label>
                <input
                  type="text"
                  placeholder={tx("optionalForVerification")}
                  value={newCu.fileHash}
                  onChange={(e) => setNewCu({ ...newCu, fileHash: e.target.value })}
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                />
              </div>
            </div>
            
            <div className="flex justify-end gap-3 mt-6">
              <button
                onClick={() => setShowAddModal(false)}
                className="px-4 py-2 text-muted-foreground hover:bg-muted rounded-lg"
              >
                {tx("cancel")}
              </button>
              <button
                onClick={handleAddCu}
                disabled={!newCu.buildNumber || !newCu.releaseDate}
                className="px-4 py-2 border bg-background rounded-md hover:bg-muted disabled:opacity-50"
              >
                {tx("addCu")}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Deploy Modal */}
      {showDeployModal && selectedCu && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
          <div className="bg-card rounded-xl shadow-xl w-full max-w-lg p-6">
            <h2 className="text-lg font-semibold mb-2">{tx("deployTitle", { cu: selectedCu.cuNumber })}</h2>
            <p className="text-muted-foreground mb-4">
              {tx('deployVersion', { version: selectedCu.version, build: selectedCu.buildNumber })}
            </p>
            
            <div className="mb-4">
              <label className="block text-sm font-medium mb-2">{tx("selectTargetInstances")}</label>
              <div className="border rounded-lg max-h-60 overflow-y-auto">
                {instances.length === 0 ? (
                  <div className="p-4 text-center text-muted-foreground">
                    {tx("noSqlInstancesFoundAddInstances")}
                  </div>
                ) : (
                  instances.map((inst) => (
                    <label
                      key={inst.id}
                      className="flex items-center gap-3 p-3 hover:bg-muted/50 cursor-pointer border-b last:border-b-0"
                    >
                      <input
                        type="checkbox"
                        checked={selectedInstances.includes(inst.id)}
                        onChange={(e) => {
                          if (e.target.checked) {
                            setSelectedInstances([...selectedInstances, inst.id]);
                          } else {
                            setSelectedInstances(selectedInstances.filter(id => id !== inst.id));
                          }
                        }}
                        className="w-4 h-4"
                      />
                      <div>
                        <div className="font-medium">{inst.hostname}</div>
                        <div className="text-sm text-muted-foreground">
                          {inst.instanceName} · {inst.version || tx('versionUnknown')}
                        </div>
                      </div>
                    </label>
                  ))
                )}
              </div>
            </div>
            
            {instances.length > 0 && (
              <div className="flex items-center gap-2 mb-4">
                <button
                  onClick={() => setSelectedInstances(instances.map(i => i.id))}
                  className="text-sm text-blue-400 hover:underline"
                >
                  {tx("selectAll")}
                </button>
                <span className="text-muted-foreground">|</span>
                <button
                  onClick={() => setSelectedInstances([])}
                  className="text-sm text-blue-400 hover:underline"
                >
                  {tx("clear")}
                </button>
                <span className="ml-auto text-sm text-muted-foreground">
                  {tx('selectedCount', { count: selectedInstances.length })}
                </span>
              </div>
            )}
            
            <div className="flex justify-end gap-3">
              <button
                onClick={() => setShowDeployModal(false)}
                className="px-4 py-2 text-muted-foreground hover:bg-muted rounded-lg"
              >
                {tx("cancel")}
              </button>
              <button
                onClick={handleDeploy}
                disabled={selectedInstances.length === 0}
                className="px-4 py-2 border bg-background rounded-md hover:bg-muted disabled:opacity-50"
              >
                <Rocket className="inline h-4 w-4" aria-hidden="true" /> {tx('deployTo', { count: selectedInstances.length })}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
