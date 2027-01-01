'use client';
/* eslint-disable react/jsx-key -- fact rows are [label, value] tuples, each value rendered once */
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";

import { useState, useEffect, useMemo } from 'react';
import { API_BASE } from '@/lib/api-config';
import { PageHeader } from "@/components/ui/PageHeader";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n-context";
import { PackageDialog, RuleDialog, type RemediationPackageForm, type RemediationRuleForm } from "@/components/remediation-forms";
import {
  Shield, Package, Plus, Play, Clock, RefreshCw,
  Wifi, WifiOff, Search, ArrowUpDown, ArrowUp, ArrowDown,
} from 'lucide-react';
import { Button } from "@/components/ui/button";
import { FactGroup, FactGroups, Section, StateText } from "@/components/ui/facts";
import Link from "next/link";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import { AutoFixSkipLine } from "@/components/autofix-skip";
import { AutoFixWindowLine } from "@/components/autofix-window";
import { CveLink, type CveSource } from "@/components/cve-link";
import {
  CLUSTER_WAIT_REASON, canInstallNow, ClusterInstallWaitLine, ForcedInstallNote, InstallNowButton, forcedOf, type ClusterInstallWait,
} from "@/components/cluster-install-wait";
import { BusyButton } from "@/components/ui/busy-button";

interface RemediationJob {
  id: number;
  vulnerability_id: number;
  remediation_package_id: number;
  node_id: string;
  /** The node's name (null once the node is deleted) */
  hostname?: string | null;
  software_name: string;
  software_version: string;
  cve_id: string;
  /** All CVEs the update closes (one job per node and update, #197); older jobs: just cve_id */
  cve_ids?: string[] | null;
  /** 'x86': a 32-bit installation, updated with winget --architecture x86 */
  architecture?: string | null;
  status: string;
  requires_approval: boolean;
  approved_at?: string | null;
  created_at: string;
  package_name?: string;
  fix_method?: string;
  /** a skipped job: why (see AutoFixSkip) */
  skip_reason?: string | null;
  catalog_version?: string | null;
  needed_version?: string | null;
  skip_count?: number | null;
  fix_source_behind?: boolean;
  /** cluster_maintenance_window: an approved fix that waits for the cluster node's maintenance window */
  waiting_reason?: string | null;
  waiting_detail?: ClusterInstallWait | null;
  /** an admin started it outside a maintenance window */
  forced_by?: string | null;
  forced_reason?: string | null;
  /** waits for a maintenance window: no_window (none applies to its node) or next_window */
  window_wait?: string | null;
}

interface RemediationPackage {
  id: number;
  name: string;
  description: string;
  target_software: string;
  min_fixed_version: string | null;
  fix_method: string;
  fix_command: string;
  winget_id?: string | null;
  package_id?: string | null;
  enabled: boolean;
}

interface RemediationRule {
  id: number;
  name: string;
  description: string;
  min_severity: string;
  software_pattern: string | null;
  auto_remediate: boolean;
  require_approval: boolean;
  maintenance_window_only?: boolean;
  enabled: boolean;
}

interface Summary {
  job_counts: Record<string, number>;
  recent_jobs: RemediationJob[];
  active_packages: number;
  active_rules: number;
  fixable_vulnerabilities: number;
  in_maintenance_window: boolean;
}

type SortField = 'id' | 'software_name' | 'cve_id' | 'status' | 'created_at';
type SortDir = 'asc' | 'desc';

const STATUS_OPTIONS = ['all', 'success', 'failed', 'pending', 'approved', 'running', 'skipped', 'rolled_back'] as const;

const jobCves = (job: RemediationJob) => (job.cve_ids?.length ? job.cve_ids : [job.cve_id]);

export default function RemediationPage() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [packages, setPackages] = useState<RemediationPackage[]>([]);
  const [rules, setRules] = useState<RemediationRule[]>([]);
  const [jobs, setJobs] = useState<RemediationJob[]>([]);
  // the source that reported each CVE (GET /remediation/jobs cve_sources): its link
  const [cveSources, setCveSources] = useState<Record<string, CveSource>>({});
  const [activeTab, setActiveTab] = useTabParam<'dashboard' | 'packages' | 'rules' | 'jobs'>('dashboard', ['dashboard', 'packages', 'rules', 'jobs']);
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [scanResult, setScanResult] = useState<any>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  const [liveConnected, setLiveConnected] = useState(false);

  // Filters & Sort
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [sortField, setSortField] = useState<SortField>('id');
  const [sortDir, setSortDir] = useState<SortDir>('desc');
  const { t } = useI18n();
  const { hasPermission } = useAuth();
  const canApprove = hasPermission('jobs:execute');
  const canEditPackages = hasPermission('packages:write');
  const canEditRules = hasPermission('settings:write');
  const canScan = hasPermission('jobs:create'); // POST /remediation/scan, also the dry run
  const [packageDialog, setPackageDialog] = useState<{ open: boolean; initial: RemediationPackageForm | null }>({ open: false, initial: null });
  const [ruleDialog, setRuleDialog] = useState<{ open: boolean; initial: RemediationRuleForm | null }>({ open: false, initial: null });
  const [selectedJobs, setSelectedJobs] = useState<Set<number>>(new Set());
  const [approving, setApproving] = useState(false);
  const approvable = (job: RemediationJob) => canApprove && job.status === 'pending' && job.requires_approval;
  const approveJobs = async (ids: number[]) => {
    if (!ids.length) return;
    setApproving(true);
    try {
      const result = await apiClient.post(`/remediation/jobs/approve`, { job_ids: ids });
      if (!result) return;
      setSelectedJobs(new Set());
      await fetchData();
    } finally {
      setApproving(false);
    }
  };
  const toggleJob = (id: number) => setSelectedJobs((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  const getToken = () => localStorage.getItem('token');

  const fetchData = async () => {
    const token = getToken();
    if (!token) { setLoading(false); return; }
    setLoading(true);
    try {
      const headers = { 'Authorization': `Bearer ${token}` };
      const [summaryRes, packagesRes, rulesRes, jobsRes] = await Promise.all([
        apiClient.get<Summary>(`/remediation/summary`, { showErrorToast: false }),
        apiClient.get<{ packages: RemediationPackage[] }>(`/remediation/packages`, { showErrorToast: false }),
        apiClient.get<{ rules: RemediationRule[] }>(`/remediation/rules`, { showErrorToast: false }),
        apiClient.get<{ jobs: RemediationJob[]; cve_sources?: Record<string, CveSource> }>(`/remediation/jobs?limit=500`, { showErrorToast: false }),
      ]);
      if (summaryRes) setSummary(summaryRes);
      if (packagesRes) { setPackages(packagesRes.packages || []); }
      if (rulesRes) { setRules(rulesRes.rules || []); }
      if (jobsRes) { setJobs(jobsRes.jobs || []); setCveSources(jobsRes.cve_sources || {}); }
    } catch (error) { console.error('Error fetching remediation data:', error); }
    setLoading(false);
  };

  const fetchSummary = async () => {
    const token = getToken();
    if (!token) return;
    try {
      const res = await apiClient.get<Summary>(`/remediation/summary`, { showErrorToast: false });
      if (res) setSummary(res);
    } catch (e) {}
  };

  // SSE for live job updates
  useEffect(() => {
    const token = getToken();
    if (!token) return;
    const eventSource = new EventSource(`${API_BASE}/remediation/live?token=${token}`);
    eventSource.onopen = () => setLiveConnected(true);
    eventSource.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === 'job_update') {
          setJobs(prev => {
            const idx = prev.findIndex(j => j.id === data.job.id);
            if (idx >= 0) { const u = [...prev]; u[idx] = { ...prev[idx], ...data.job }; return u; }
            return [data.job, ...prev];
          });
          fetchSummary();
        }
      } catch (e) { console.error('SSE parse error:', e); }
    };
    eventSource.onerror = () => { setLiveConnected(false); eventSource.close(); };
    return () => { eventSource.close(); setLiveConnected(false); };
  }, []);

  useEffect(() => {
    fetchData();
    const interval = setInterval(() => { if (!liveConnected) fetchData(); }, 30000);
    return () => clearInterval(interval);
  }, []);

  // Running jobs (always visible)
  const runningJobs = useMemo(() => jobs.filter(j => j.status === 'running'), [jobs]);

  // Filtered + sorted jobs for table
  const filteredJobs = useMemo(() => {
    let result = [...jobs];

    // Status filter
    if (statusFilter !== 'all') {
      result = result.filter(j => j.status === statusFilter);
    }

    // Search (software, CVE, ID)
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      result = result.filter(j =>
        j.software_name?.toLowerCase().includes(q) ||
        jobCves(j).some(cve => cve?.toLowerCase().includes(q)) ||
        String(j.id).includes(q) ||
        j.fix_method?.toLowerCase().includes(q) ||
        j.node_id?.toLowerCase().includes(q) ||
        j.hostname?.toLowerCase().includes(q)
      );
    }

    // Sort
    result.sort((a, b) => {
      let cmp = 0;
      if (sortField === 'id') cmp = a.id - b.id;
      else if (sortField === 'created_at') cmp = new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
      else {
        const aVal = (a[sortField] || '').toString().toLowerCase();
        const bVal = (b[sortField] || '').toString().toLowerCase();
        cmp = aVal.localeCompare(bVal);
      }
      return sortDir === 'desc' ? -cmp : cmp;
    });

    return result;
  }, [jobs, statusFilter, searchQuery, sortField, sortDir]);

  const toggleSort = (field: SortField) => {
    if (sortField === field) setSortDir(d => d === 'asc' ? 'desc' : 'asc');
    else { setSortField(field); setSortDir('desc'); }
  };

  const SortIcon = ({ field }: { field: SortField }) => {
    if (sortField !== field) return <ArrowUpDown className="h-3 w-3 opacity-30" />;
    return sortDir === 'asc' ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />;
  };

  const runScan = async (dryRun: boolean = true) => {
    const token = getToken();
    if (!token) return;
    setScanning(true);
    setScanResult(null);
    setScanError(null);
    const res = await apiClient.richPost(`/remediation/scan`, { severity_filter: ['CRITICAL', 'HIGH'], dry_run: dryRun }, { showErrorToast: false });
    if (res.ok) {
      setScanResult(res.data);
      if (!dryRun) fetchData();
    } else {
      setScanError(res.error || t("remediation.page.scanFailed"));
    }
    setScanning(false);
  };

  const STATUS_TEXT: Record<string, string> = {
    pending: 'text-amber-600 dark:text-amber-500', approved: 'text-blue-600 dark:text-blue-400', running: 'text-blue-600 dark:text-blue-400',
    success: 'text-green-600 dark:text-green-500', failed: 'text-red-600 dark:text-red-500', rolled_back: 'text-amber-600 dark:text-amber-500',
    skipped: 'text-muted-foreground',
  };
  const statusLabel = (s: string) => (STATUS_OPTIONS as readonly string[]).includes(s) ? t(`remediation.page.status.${s}`) : s;
  const statusCount = (s: string) => s === 'all' ? jobs.length : jobs.filter(j => j.status === s).length;
  const method = (m?: string) => m || '-';

  if (loading && !summary) {
    return (
      <div className="p-6">
        <PageHeader title={t("remediation.page.title")} />
        <p className="text-sm text-muted-foreground">{t("common.loading")}</p>
      </div>
    );
  }

  const SEVERITY_TEXT: Record<string, string> = {
    CRITICAL: 'text-red-600 dark:text-red-500', HIGH: 'text-orange-600 dark:text-orange-500', MEDIUM: 'text-amber-600 dark:text-amber-500',
  };

  return (
    <div>
      <div className="p-6 space-y-8">
        <PageHeader
          title={t("remediation.page.title")}
          description={t("remediation.page.description")}
          actions={
            <div className="flex items-center gap-2">
              <span className={`flex items-center gap-1 text-xs ${liveConnected ? 'text-green-600 dark:text-green-500' : 'text-muted-foreground'}`}
                title={liveConnected ? t("remediation.page.liveHint") : t("remediation.page.offlineHint")}>
                {liveConnected ? <Wifi className="h-3.5 w-3.5" aria-hidden="true" /> : <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />}
                {liveConnected ? t("remediation.page.live") : t("remediation.page.notLive")}
              </span>
              {canScan && <>
                <BusyButton size="sm" variant="outline" onAction={() => runScan(true)} disabled={scanning}>
                  <RefreshCw className={scanning ? 'animate-spin' : ''} aria-hidden="true" />{t("remediation.page.dryRun")}
                </BusyButton>
                <BusyButton size="sm" variant="outline" onAction={() => runScan(false)} disabled={scanning}>
                  <Play aria-hidden="true" />{t("remediation.page.run")}
                </BusyButton>
              </>}
            </div>
          }
        />

        {scanError && <p role="alert" className="text-sm text-red-500">{scanError}</p>}

        {/* The numbers once, as facts; a count with a list filters it */}
        <Section title={t("remediation.page.summaryTitle")} icon={Shield}>
          <FactGroups>
            <FactGroup title={t("remediation.page.jobsGroup")} items={[
              [t("remediation.page.status.success"), <button type="button" className="hover:underline" onClick={() => { setStatusFilter('success'); setActiveTab('dashboard'); }}><StateText tone={(summary?.job_counts?.success || 0) > 0 ? "good" : undefined}>{summary?.job_counts?.success || 0}</StateText></button>],
              [t("remediation.page.status.approved"), <button type="button" className="hover:underline" onClick={() => { setStatusFilter('approved'); setActiveTab('dashboard'); }}>{summary?.job_counts?.approved || 0}</button>],
              [t("remediation.page.status.failed"), <button type="button" className="hover:underline" onClick={() => { setStatusFilter('failed'); setActiveTab('dashboard'); }}><StateText tone={(summary?.job_counts?.failed || 0) > 0 ? "bad" : undefined}>{summary?.job_counts?.failed || 0}</StateText></button>],
              [t("remediation.page.status.running"), String(runningJobs.length)],
            ]} />
            <FactGroup title={t("remediation.page.fleetGroup")} items={[
              [t("remediation.page.fixable"), <StateText tone={(summary?.fixable_vulnerabilities || 0) > 0 ? "warn" : undefined}>{summary?.fixable_vulnerabilities || 0}</StateText>],
              [t("remediation.page.activePackages"), String(summary?.active_packages ?? packages.length)],
              [t("remediation.page.activeRules"), String(summary?.active_rules ?? rules.length)],
              [t("remediation.page.maintenance"), summary?.in_maintenance_window ? t("remediation.page.inWindow") : t("remediation.page.outsideWindow")],
            ]} />
          </FactGroups>
          {scanResult && (
            <div className="mt-10">
              <FactGroup title={scanResult.dry_run ? t("remediation.page.dryRunResult") : t("remediation.page.runResult")} items={[
                [t("remediation.page.scanned"), String(scanResult.scanned ?? 0)],
                [t("remediation.page.withFix"), String(scanResult.with_fix_available ?? 0)],
                [scanResult.dry_run ? t("remediation.page.wouldCreate") : t("remediation.page.created"), String(scanResult.dry_run ? (scanResult.would_create ?? scanResult.jobs_created ?? 0) : (scanResult.jobs_created ?? 0))],
                [t("remediation.page.skipped"), String(scanResult.jobs_skipped_existing ?? 0)],
              ]} />
            </div>
          )}
        </Section>

        <Tabs value={activeTab === 'jobs' ? 'dashboard' : activeTab} onValueChange={setActiveTab}>
          <TabsList variant="line">
            <TabsTrigger value="dashboard"><Clock aria-hidden="true" />{t("remediation.tabs.jobs")} <span className="text-muted-foreground">{jobs.length}</span></TabsTrigger>
            <TabsTrigger value="packages"><Package aria-hidden="true" />{t("remediation.tabs.packages")} <span className="text-muted-foreground">{packages.length}</span></TabsTrigger>
            <TabsTrigger value="rules"><Shield aria-hidden="true" />{t("remediation.tabs.rules")} <span className="text-muted-foreground">{rules.length}</span></TabsTrigger>
          </TabsList>
        </Tabs>

        {(activeTab === 'dashboard' || activeTab === 'jobs') && (
          <div className="space-y-4">
            {/* the state is the filter: one line tab per state with its count */}
            <Tabs value={statusFilter} onValueChange={setStatusFilter}>
              <TabsList variant="line" aria-label={t("remediation.page.statusFilter")} className="flex-wrap">
                {STATUS_OPTIONS.map(s => (
                  <TabsTrigger key={s} value={s} className={s === 'failed' && statusCount(s) > 0 ? 'text-red-600 dark:text-red-500' : ''}>
                    {s === 'all' ? t("remediation.page.all") : statusLabel(s)} <span className="text-muted-foreground">{statusCount(s)}</span>
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative w-full max-w-sm">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
                <input type="search" value={searchQuery} onChange={e => setSearchQuery(e.target.value)}
                  placeholder={t("remediation.page.search")} aria-label={t("remediation.page.search")}
                  className="h-9 w-full rounded-md border bg-background pl-8 pr-3 text-sm" />
              </div>
              {selectedJobs.size > 0 && (
                <BusyButton size="sm" variant="outline" className="h-9" onAction={() => approveJobs([...selectedJobs])} disabled={approving}>
                  {t("remediation.jobs.approveSelected", { count: selectedJobs.size })}
                </BusyButton>
              )}
              <span className="ml-auto text-sm text-muted-foreground">{t("remediation.page.shown", { shown: filteredJobs.length, total: jobs.length })}</span>
            </div>

            {filteredJobs.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("remediation.page.noJobs")}</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-8">
                      {canApprove && <input type="checkbox" aria-label={t("remediation.jobs.selectAll")}
                        checked={filteredJobs.some(approvable) && filteredJobs.filter(approvable).every(j => selectedJobs.has(j.id))}
                        onChange={(e) => setSelectedJobs(e.target.checked ? new Set(filteredJobs.filter(approvable).map(j => j.id)) : new Set())} />}
                    </TableHead>
                    {([
                      ['id', t("remediation.page.col.id")],
                      ['software_name', t("remediation.page.col.software")],
                      ['cve_id', 'CVE'],
                      ['status', t("remediation.page.col.state")],
                      ['created_at', t("remediation.page.col.created")],
                    ] as [SortField, string][]).map(([field, label]) => (
                      <TableHead key={field} aria-sort={sortField === field ? (sortDir === 'asc' ? 'ascending' : 'descending') : undefined}>
                        <button type="button" onClick={() => toggleSort(field)} className="flex items-center gap-1 hover:text-foreground">
                          {label}<SortIcon field={field} />
                        </button>
                      </TableHead>
                    ))}
                    <TableHead>{t("remediation.page.col.method")}</TableHead>
                    <TableHead>{t("remediation.page.col.node")}</TableHead>
                    <TableHead>{t("remediation.jobs.approval")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredJobs.map(job => (
                    <TableRow key={job.id} className="align-top">
                      <TableCell>
                        {approvable(job) && (
                          <input type="checkbox" aria-label={t("remediation.jobs.select")} checked={selectedJobs.has(job.id)} onChange={() => toggleJob(job.id)} />
                        )}
                      </TableCell>
                      <TableCell className="font-mono">{job.id}</TableCell>
                      <TableCell className="whitespace-normal">
                        <div className="font-medium">{job.software_name}</div>
                        <div className="text-xs text-muted-foreground">
                          {job.software_version}{job.architecture === 'x86' && <span className="ml-2">{t("remediation.jobs.x86")}</span>}
                        </div>
                      </TableCell>
                      <TableCell>
                        {jobCves(job).length > 1 ? (
                          <details>
                            <summary className="cursor-pointer font-mono text-primary" title={t("remediation.jobs.cveList")}>
                              {job.cve_id} {t("remediation.jobs.moreCves", { count: jobCves(job).length - 1 })}
                            </summary>
                            <div className="mt-1 flex flex-col gap-0.5">
                              {jobCves(job).map(cve => (
                                <CveLink key={cve} cveId={cve} source={cveSources[cve]} className="font-mono text-xs text-primary hover:underline" />
                              ))}
                            </div>
                          </details>
                        ) : (
                          <CveLink cveId={job.cve_id} source={cveSources[job.cve_id]} className="inline-flex items-center gap-1 font-mono text-primary hover:underline" />
                        )}
                      </TableCell>
                      <TableCell className="whitespace-normal">
                        <span className={STATUS_TEXT[job.status] ?? ''}>{statusLabel(job.status)}</span>
                        <AutoFixSkipLine job={job} />
                        <AutoFixWindowLine wait={job.window_wait} nodeId={job.node_id} />
                        {job.waiting_reason === CLUSTER_WAIT_REASON && job.waiting_detail && (
                          <div className="mt-0.5 flex max-w-xs flex-wrap items-center gap-2">
                            <ClusterInstallWaitLine detail={job.waiting_detail} />
                            {!forcedOf(job) && canInstallNow(job.waiting_detail) && (
                              <InstallNowButton nodeId={job.node_id} kind="remediation_job" id={job.id} onDone={fetchData} compact />
                            )}
                          </div>
                        )}
                        {forcedOf(job) && <div className="mt-0.5 max-w-xs"><ForcedInstallNote forced={forcedOf(job)!} /></div>}
                      </TableCell>
                      <TableCell>{formatDateTime(job.created_at)}</TableCell>
                      <TableCell>{method(job.fix_method)}</TableCell>
                      <TableCell>
                        {/* the name, linked by the node's ID (names change); a deleted node keeps its short ID */}
                        {job.hostname ? (
                          <Link href={`/nodes/${job.node_id}`} className="text-primary hover:underline" data-testid="autofix-node">{job.hostname}</Link>
                        ) : (
                          <span className="font-mono text-xs text-muted-foreground" title={job.node_id}>{job.node_id?.slice(0, 8)}…</span>
                        )}
                      </TableCell>
                      <TableCell>
                        {approvable(job) ? (
                          <BusyButton size="sm" variant="outline" onAction={() => approveJobs([job.id])} disabled={approving}>{t("remediation.jobs.approve")}</BusyButton>
                        ) : job.requires_approval && job.approved_at ? (
                          <span className="text-muted-foreground">{t("remediation.jobs.approved")}</span>
                        ) : null}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        )}

        {activeTab === 'packages' && (
          <Section title={t("remediation.page.packagesTitle")} icon={Package}
            action={canEditPackages && <Button size="sm" variant="outline" onClick={() => setPackageDialog({ open: true, initial: null })}><Plus aria-hidden="true" />{t("remediation.page.addPackage")}</Button>}>
            {packages.length === 0 ? <p className="text-sm text-muted-foreground">{t("remediation.page.noPackages")}</p> : (
              <Table>
                <TableHeader><TableRow>
                  <TableHead>{t("remediation.page.col.name")}</TableHead><TableHead>{t("remediation.page.col.target")}</TableHead>
                  <TableHead>{t("remediation.page.col.method")}</TableHead><TableHead>{t("remediation.page.col.command")}</TableHead>
                  <TableHead>{t("remediation.page.col.state")}</TableHead><TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {packages.map(pkg => (
                    <TableRow key={pkg.id}>
                      <TableCell className="font-medium">{pkg.name}</TableCell>
                      <TableCell>{pkg.target_software}</TableCell>
                      <TableCell>{method(pkg.fix_method)}</TableCell>
                      <TableCell className="max-w-md truncate font-mono text-xs" title={pkg.fix_command || undefined}>
                        {pkg.fix_command ? pkg.fix_command : pkg.winget_id ? `--id ${pkg.winget_id}` : ''}{/* i18n-ignore: winget option */}
                      </TableCell>
                      <TableCell>{pkg.enabled ? <span className="text-green-600 dark:text-green-500">{t("remediation.page.enabled")}</span> : <span className="text-muted-foreground">{t("remediation.page.disabled")}</span>}</TableCell>
                      <TableCell className="text-right">
                        {canEditPackages && <Button size="sm" variant="outline" onClick={() => setPackageDialog({ open: true, initial: {
                            id: pkg.id, name: pkg.name, description: pkg.description || '', target_software: pkg.target_software,
                            min_fixed_version: pkg.min_fixed_version || '', fix_method: pkg.fix_method as RemediationPackageForm['fix_method'],
                            fix_command: pkg.fix_command || '', winget_id: pkg.winget_id || '', package_id: pkg.package_id || '', enabled: pkg.enabled } })}>
                          {t("remediation.form.edit")}</Button>}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </Section>
        )}

        {activeTab === 'rules' && (
          <Section title={t("remediation.page.rulesTitle")} icon={Shield}
            action={canEditRules && <Button size="sm" variant="outline" onClick={() => setRuleDialog({ open: true, initial: null })}><Plus aria-hidden="true" />{t("remediation.page.addRule")}</Button>}>
            {rules.length === 0 ? <p className="text-sm text-muted-foreground">{t("remediation.page.noRules")}</p> : (
              <Table>
                <TableHeader><TableRow>
                  <TableHead>{t("remediation.page.col.name")}</TableHead><TableHead>{t("remediation.page.col.minSeverity")}</TableHead>
                  <TableHead>{t("remediation.page.col.autoFix")}</TableHead><TableHead>{t("remediation.jobs.approval")}</TableHead>
                  <TableHead>{t("remediation.page.col.state")}</TableHead><TableHead><span className="sr-only">{t("common.actions")}</span></TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {rules.map(rule => (
                    <TableRow key={rule.id} className="align-top">
                      <TableCell className="whitespace-normal">
                        <div className="font-medium">{rule.name}</div>
                        {rule.description && <div className="text-muted-foreground">{rule.description}</div>}
                      </TableCell>
                      <TableCell><span className={SEVERITY_TEXT[rule.min_severity] ?? ''}>{rule.min_severity}</span></TableCell>
                      <TableCell>{rule.auto_remediate ? <span className="text-green-600 dark:text-green-500">{t("remediation.page.yes")}</span> : <span className="text-muted-foreground">{t("remediation.page.no")}</span>}</TableCell>
                      <TableCell>{rule.require_approval ? <span className="text-amber-600 dark:text-amber-500">{t("remediation.page.required")}</span> : <span className="text-muted-foreground">{t("remediation.page.no")}</span>}</TableCell>
                      <TableCell>{rule.enabled ? <span className="text-green-600 dark:text-green-500">{t("remediation.page.enabled")}</span> : <span className="text-muted-foreground">{t("remediation.page.disabled")}</span>}</TableCell>
                      <TableCell className="text-right">
                        {canEditRules && <Button size="sm" variant="outline" onClick={() => setRuleDialog({ open: true, initial: {
                            id: rule.id, name: rule.name, description: rule.description || '',
                            min_severity: rule.min_severity as RemediationRuleForm['min_severity'],
                            software_pattern: rule.software_pattern || '', auto_remediate: rule.auto_remediate,
                            require_approval: rule.require_approval, maintenance_window_only: rule.maintenance_window_only ?? true,
                            enabled: rule.enabled } })}>{t("remediation.form.edit")}</Button>}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </Section>
        )}
      </div>
      <PackageDialog open={packageDialog.open} initial={packageDialog.initial}
        onClose={() => setPackageDialog({ open: false, initial: null })} onSaved={fetchData} />
      <RuleDialog open={ruleDialog.open} initial={ruleDialog.initial}
        onClose={() => setRuleDialog({ open: false, initial: null })} onSaved={fetchData} />
    </div>
  );
}
