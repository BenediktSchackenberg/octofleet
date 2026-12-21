"use client";
import { useTabParam } from "@/hooks/useTabParam";
import { apiClient } from "@/lib/api-client";

import { useEffect, useState, useCallback } from "react";
import {
  Archive,
  Box,
  Camera,
  ChevronRight,
  Clock,
  Database,
  FolderSync,
  GitBranch,
  GitCompare,
  Globe,
  History,
  Layers,
  Loader2,
  Package,
  Plus,
  RefreshCw,
  Rocket,
  RotateCcw,
  Search,
  Settings,
  Shield,
  Trash2,
  X,
  AlertTriangle,
  CheckCircle2,
  ArrowRight,
  Eye,
  Edit,
  Filter,
  Download,
  ClipboardCheck,
  FileText,
  ScrollText,
  ShieldCheck,
  ShieldAlert,
  XCircle,
  Check,
  Ban,
  Activity,
} from "lucide-react";
import { formatDateTime } from "@/lib/format";
import { translate } from "@/lib/i18n-context";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { PageHeader } from "@/components/ui/PageHeader";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { OsIcon } from "@/components/ui/os-icon";
import { FactGroup } from "@/components/ui/facts";

// ─── Types ───────────────────────────────────────────────────────────

interface Repository {
  id: string;
  name: string;
  description: string | null;
  repoType: string;
  upstreamUrl: string | null;
  syncEnabled: boolean;
  syncIntervalHours: number;
  lastSyncedAt: string | null;
  itemCount?: number;
  totalSize?: number;
  createdAt: string;
}

interface ContentItem {
  id: string;
  repositoryId: string;
  name: string;
  version: string;
  architecture: string | null;
  description: string | null;
  fileSize: number | null;
  sha256Hash: string | null;
  sourceUrl: string | null;
  createdAt: string;
}

interface Snapshot {
  id: string;
  repositoryId: string;
  repositoryName?: string;
  name: string;
  description: string | null;
  snapshotType: string;
  itemCount: number;
  totalSize: number;
  createdAt: string;
  createdBy: string | null;
}

interface Environment {
  id: string;
  name: string;
  description: string | null;
  sortOrder: number;
  color: string;
  activeSnapshotId: string | null;
  activeSnapshotName?: string | null;
  promotedAt: string | null;
  promotedBy: string | null;
}

interface DiffResult {
  added: ContentItem[];
  removed: ContentItem[];
  snapshot1: string;
  snapshot2: string;
}

interface DashboardData {
  repositoryCount: number;
  itemCount: number;
  snapshotCount: number;
  totalSize: number;
  environments: Environment[];
  recentPromotions: { environment: string; snapshot: string; promotedAt: string; promotedBy: string }[];
  reposByType: { type: string; count: number }[];
}

interface PromotionRequest {
  id: string;
  environmentId: string;
  environmentName?: string;
  snapshotId: string;
  snapshotName?: string;
  status: "pending" | "approved" | "rejected" | "cancelled";
  requestedBy: string;
  comment: string | null;
  reviewedBy?: string | null;
  reviewComment?: string | null;
  rejectionReason?: string | null;
  createdAt: string;
  reviewedAt?: string | null;
}

interface ApprovalRule {
  environmentId: string;
  environmentName?: string;
  requiredApprovals: number;
  allowSelfApproval: boolean;
}

interface ContentPolicy {
  id: string;
  name: string;
  description: string | null;
  policyType: string;
  config: Record<string, any>;
  enforcementMode: "enforce" | "warn" | "audit";
  enabled: boolean;
  assignedEnvironments?: { id: string; name: string; color: string }[];
  createdAt: string;
}

interface AuditLogEntry {
  id: string;
  actionType: string;
  environmentId: string | null;
  environmentName?: string;
  snapshotId: string | null;
  snapshotName?: string;
  actor: string;
  details?: string | null;
  createdAt: string;
}

interface ValidationResult {
  environmentId: string;
  snapshotId: string;
  passed: boolean;
  results: { policyId: string; policyName: string; passed: boolean; message: string }[];
}

// ─── Helpers ─────────────────────────────────────────────────────────

const REPO_TYPES = [
  { value: "apt", label: "APT (Debian/Ubuntu)" }, // i18n-ignore
  { value: "yum", label: "YUM/DNF (RHEL/CentOS)" }, // i18n-ignore
  { value: "chocolatey", label: "Chocolatey" }, // i18n-ignore
  { value: "nuget", label: "NuGet" }, // i18n-ignore
  { value: "winget", label: "WinGet" }, // i18n-ignore
  { value: "generic", label: "" }, // shown as contentPage.repoGeneric
];

// Shown as contentPage.policyTypes.<value>
const POLICY_TYPES = ["minimum_age", "required_packages", "blocked_packages", "size_limit", "vulnerability_check", "custom"];

function formatSize(bytes: number | null | undefined): string {
  if (!bytes) return "-";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let size = bytes;
  while (size >= 1024 && i < units.length - 1) { size /= 1024; i++; }
  return `${size.toFixed(i > 0 ? 1 : 0)} ${units[i]}`;
}

/** "3 hours ago" in the reader's language, "never" without a date */
function timeAgo(date: string | null): string {
  if (!date) return translate("contentPage.never");
  const minutes = Math.max(0, Math.floor((Date.now() - new Date(date).getTime()) / 60000));
  if (minutes < 60) return translate("time.minutesAgo", { minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return translate("time.hoursAgo", { hours });
  return translate("time.daysAgo", { days: Math.floor(hours / 24) });
}

function formatDate(date: string | null): string {
  if (!date) return "-";
  return formatDateTime(date);
}

/** The repository type's mark: the OS for OS repositories, a package otherwise */
function RepoTypeIcon({ type }: { type: string }) {
  const os = type === "winget" || type === "chocolatey" || type === "nuget" ? "windows" : ["apt", "yum"].includes(type) ? "linux" : null;
  return os ? <OsIcon os={os} /> : <Package className="inline h-4 w-4 text-muted-foreground" aria-hidden="true" />;
}

const statusColors: Record<string, { bg: string; text: string }> = {
  pending: { bg: "bg-amber-500/20", text: "text-amber-400" },
  approved: { bg: "bg-green-500/20", text: "text-green-400" },
  rejected: { bg: "bg-red-500/20", text: "text-red-400" },
  cancelled: { bg: "bg-zinc-500/20", text: "text-muted-foreground" },
};

const actionColors: Record<string, { bg: string; text: string }> = {
  promoted: { bg: "bg-green-500/20", text: "text-green-400" },
  rolled_back: { bg: "bg-amber-500/20", text: "text-amber-400" },
  request_created: { bg: "bg-blue-500/20", text: "text-blue-400" },
  approved: { bg: "bg-green-500/20", text: "text-green-400" },
  rejected: { bg: "bg-red-500/20", text: "text-red-400" },
  policy_violated: { bg: "bg-red-500/20", text: "text-red-400" },
};

const enforcementColors: Record<string, { bg: string; text: string }> = {
  enforce: { bg: "bg-red-500/20", text: "text-red-400" },
  warn: { bg: "bg-amber-500/20", text: "text-amber-400" },
  audit: { bg: "bg-blue-500/20", text: "text-blue-400" },
};

// ─── Component ───────────────────────────────────────────────────────

type TabId = "pipeline" | "repositories" | "snapshots" | "items" | "approvals" | "policies" | "auditlog";

export default function ContentLifecyclePage() {
  const { t } = useI18n();
  const tx = (key: string, vars?: Record<string, string | number>) => t(`contentPage.${key}`, vars);
  const { confirm, dialog } = useConfirm();
  const ask = (title: string, confirmLabel: string, testId: string) => confirm({ title, confirmLabel, tone: "danger", testId });
  const [activeTab, setActiveTab] = useTabParam<TabId>("pipeline", ["pipeline", "repositories", "snapshots", "items", "approvals", "policies", "auditlog"]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Dashboard / Pipeline
  const [dashboard, setDashboard] = useState<DashboardData | null>(null);
  const [environments, setEnvironments] = useState<Environment[]>([]);

  // Repositories
  const [repos, setRepos] = useState<Repository[]>([]);
  const [repoSearch, setRepoSearch] = useState("");
  const [showRepoForm, setShowRepoForm] = useState(false);
  const [repoForm, setRepoForm] = useState({ name: "", description: "", repo_type: "generic", upstream_url: "", sync_enabled: false, sync_interval_hours: 24 });
  const [selectedRepo, setSelectedRepo] = useState<Repository | null>(null);

  // Items
  const [items, setItems] = useState<ContentItem[]>([]);
  const [itemSearch, setItemSearch] = useState("");
  const [showItemForm, setShowItemForm] = useState(false);
  const [itemForm, setItemForm] = useState({ name: "", version: "", architecture: "", description: "", source_url: "" });

  // Snapshots
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [showSnapshotForm, setShowSnapshotForm] = useState(false);
  const [snapshotForm, setSnapshotForm] = useState({ name: "", description: "", repository_id: "" });
  const [selectedSnapshot, setSelectedSnapshot] = useState<Snapshot | null>(null);
  const [snapshotItems, setSnapshotItems] = useState<ContentItem[]>([]);

  // Diff
  const [showDiff, setShowDiff] = useState(false);
  const [diffSnapshot1, setDiffSnapshot1] = useState("");
  const [diffSnapshot2, setDiffSnapshot2] = useState("");
  const [diffResult, setDiffResult] = useState<DiffResult | null>(null);

  // Promote (legacy direct)
  const [showPromote, setShowPromote] = useState(false);
  const [promoteEnvId, setPromoteEnvId] = useState("");
  const [promoteSnapshotId, setPromoteSnapshotId] = useState("");

  // Approvals
  const [promotionRequests, setPromotionRequests] = useState<PromotionRequest[]>([]);
  const [approvalRules, setApprovalRules] = useState<ApprovalRule[]>([]);
  const [showRequestPromotion, setShowRequestPromotion] = useState(false);
  const [requestForm, setRequestForm] = useState({ environment_id: "", snapshot_id: "", comment: "" });
  const [approveModal, setApproveModal] = useState<{ id: string; action: "approve" | "reject" } | null>(null);
  const [reviewInput, setReviewInput] = useState("");
  const [approvalFilter, setApprovalFilter] = useState<string>("all");

  // Policies
  const [policies, setPolicies] = useState<ContentPolicy[]>([]);
  const [showPolicyForm, setShowPolicyForm] = useState(false);
  const [policyForm, setPolicyForm] = useState({ name: "", description: "", policy_type: "minimum_age", config: "{}", enforcement_mode: "warn", enabled: true });
  const [assignModal, setAssignModal] = useState<ContentPolicy | null>(null);
  const [assignEnvId, setAssignEnvId] = useState("");
  const [validationResult, setValidationResult] = useState<ValidationResult | null>(null);
  const [validatingEnvId, setValidatingEnvId] = useState<string | null>(null);

  // Audit Log
  const [auditLog, setAuditLog] = useState<AuditLogEntry[]>([]);
  const [auditFilterEnv, setAuditFilterEnv] = useState("");
  const [auditFilterAction, setAuditFilterAction] = useState("");
  const [auditFilterFrom, setAuditFilterFrom] = useState("");
  const [auditFilterTo, setAuditFilterTo] = useState("");

  // Pipeline extras
  const [pendingCounts, setPendingCounts] = useState<Record<string, number>>({});
  const [policyCounts, setPolicyCounts] = useState<Record<string, number>>({});

  // ─── API ─────────────────────────────────────────────────────────

  // Every call went out as a GET (the options were dropped), so creating, deleting, promoting and
  // approving did nothing; method and body are passed on now, and the server's message is kept.
  const api = useCallback(async (path: string, opts?: RequestInit): Promise<any> => {
    const res = await apiClient.request(`/content${path}`, {
      ...opts,
      headers: { "Content-Type": "application/json", ...(opts?.headers ?? {}) },
      showErrorToast: false,
    });
    if (!res.ok) throw new Error(res.error || translate("contentPage.requestFailed"));
    return res.data;
  }, []);

  // ─── Loaders ─────────────────────────────────────────────────────

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    try {
      const [dash, envs] = await Promise.all([api("/dashboard"), api("/environments")]);
      setDashboard(dash);
      setEnvironments(Array.isArray(envs) ? envs : envs.environments || []);
    } catch (e: any) { setError(e.message); }
    setLoading(false);
  }, [api]);

  const loadRepos = useCallback(async () => {
    try {
      const res = await api("/repositories");
      setRepos(Array.isArray(res) ? res : res.repositories || []);
    } catch (e: any) { setError(e.message); }
  }, [api]);

  const loadItems = useCallback(async (repoId: string) => {
    try {
      const res = await api(`/repositories/${repoId}/items`);
      setItems(Array.isArray(res) ? res : res.items || []);
    } catch (e: any) { setError(e.message); }
  }, [api]);

  const loadSnapshots = useCallback(async () => {
    try {
      const res = await api("/snapshots");
      setSnapshots(Array.isArray(res) ? res : res.snapshots || []);
    } catch (e: any) { setError(e.message); }
  }, [api]);

  const loadSnapshotDetail = useCallback(async (id: string) => {
    try {
      const res = await api(`/snapshots/${id}`);
      setSnapshotItems(res.items || []);
    } catch (e: any) { setError(e.message); }
  }, [api]);

  const loadPromotionRequests = useCallback(async () => {
    try {
      const res = await api("/promotion-requests");
      setPromotionRequests(Array.isArray(res) ? res : res.requests || []);
    } catch (e: any) { setError(e.message); }
  }, [api]);

  const loadApprovalRules = useCallback(async () => {
    try {
      const res = await api("/approval-rules");
      setApprovalRules(Array.isArray(res) ? res : res.rules || []);
    } catch (e: any) { setError(e.message); }
  }, [api]);

  const loadPolicies = useCallback(async () => {
    try {
      const res = await api("/policies");
      setPolicies(Array.isArray(res) ? res : res.policies || []);
    } catch (e: any) { setError(e.message); }
  }, [api]);

  const loadAuditLog = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (auditFilterEnv) params.set("environment_id", auditFilterEnv);
      if (auditFilterAction) params.set("action_type", auditFilterAction);
      if (auditFilterFrom) params.set("from", auditFilterFrom);
      if (auditFilterTo) params.set("to", auditFilterTo);
      const qs = params.toString();
      const res = await api(`/promotion-log${qs ? `?${qs}` : ""}`);
      setAuditLog(Array.isArray(res) ? res : res.entries || res.log || []);
    } catch (e: any) { setError(e.message); }
  }, [api, auditFilterEnv, auditFilterAction, auditFilterFrom, auditFilterTo]);

  const loadPipelineExtras = useCallback(async () => {
    try {
      const [requests, pols] = await Promise.all([
        api("/promotion-requests?status=pending").catch(() => []),
        api("/policies").catch(() => []),
      ]);
      const reqs = Array.isArray(requests) ? requests : requests?.requests || [];
      const counts: Record<string, number> = {};
      reqs.forEach((r: PromotionRequest) => { counts[r.environmentId] = (counts[r.environmentId] || 0) + 1; });
      setPendingCounts(counts);

      const allPolicies = Array.isArray(pols) ? pols : pols?.policies || [];
      const pCounts: Record<string, number> = {};
      allPolicies.forEach((p: ContentPolicy) => {
        (p.assignedEnvironments || []).forEach((e) => { pCounts[e.id] = (pCounts[e.id] || 0) + 1; });
      });
      setPolicyCounts(pCounts);
    } catch { /* ignore */ }
  }, [api]);

  useEffect(() => { loadDashboard(); }, [loadDashboard]);

  useEffect(() => {
    if (activeTab === "repositories") loadRepos();
    if (activeTab === "snapshots") { loadSnapshots(); loadRepos(); }
    if (activeTab === "pipeline") { loadDashboard(); loadPipelineExtras(); }
    if (activeTab === "approvals") { loadPromotionRequests(); loadApprovalRules(); loadSnapshots(); }
    if (activeTab === "policies") { loadPolicies(); loadSnapshots(); }
    if (activeTab === "auditlog") { loadAuditLog(); }
  }, [activeTab, loadRepos, loadSnapshots, loadDashboard, loadPromotionRequests, loadApprovalRules, loadPolicies, loadAuditLog, loadPipelineExtras]);

  useEffect(() => {
    if (selectedRepo) loadItems(selectedRepo.id);
  }, [selectedRepo, loadItems]);

  // ─── CRUD ────────────────────────────────────────────────────────

  const saveRepo = async () => {
    try {
      await api("/repositories", { method: "POST", body: JSON.stringify(repoForm) });
      setShowRepoForm(false);
      setRepoForm({ name: "", description: "", repo_type: "generic", upstream_url: "", sync_enabled: false, sync_interval_hours: 24 });
      loadRepos();
    } catch (e: any) { setError(e.message); }
  };

  const deleteRepo = async (id: string, name: string) => {
    if (!(await ask(tx("confirmDeleteRepo", { name }), t("common.delete"), "repository-delete-confirm"))) return;
    try { await api(`/repositories/${id}`, { method: "DELETE" }); loadRepos(); setSelectedRepo(null); } catch (e: any) { setError(e.message); }
  };

  const syncRepo = async (id: string) => {
    try { await api(`/repositories/${id}/sync`, { method: "POST" }); loadRepos(); } catch (e: any) { setError(e.message); }
  };

  const saveItem = async () => {
    if (!selectedRepo) return;
    try {
      await api(`/repositories/${selectedRepo.id}/items`, { method: "POST", body: JSON.stringify(itemForm) });
      setShowItemForm(false);
      setItemForm({ name: "", version: "", architecture: "", description: "", source_url: "" });
      loadItems(selectedRepo.id);
    } catch (e: any) { setError(e.message); }
  };

  const deleteItem = async (id: string) => {
    if (!selectedRepo) return;
    try { await api(`/items/${id}`, { method: "DELETE" }); loadItems(selectedRepo.id); } catch (e: any) { setError(e.message); }
  };

  const createSnapshot = async () => {
    try {
      await api(`/repositories/${snapshotForm.repository_id}/snapshots`, {
        method: "POST",
        body: JSON.stringify({ name: snapshotForm.name, description: snapshotForm.description }),
      });
      setShowSnapshotForm(false);
      setSnapshotForm({ name: "", description: "", repository_id: "" });
      loadSnapshots();
    } catch (e: any) { setError(e.message); }
  };

  const deleteSnapshot = async (id: string, name: string) => {
    if (!(await ask(tx("confirmDeleteSnapshot", { name }), t("common.delete"), "snapshot-delete-confirm"))) return;
    try { await api(`/snapshots/${id}`, { method: "DELETE" }); loadSnapshots(); } catch (e: any) { setError(e.message); }
  };

  const runDiff = async () => {
    try {
      const res = await api(`/snapshots/${diffSnapshot1}/diff/${diffSnapshot2}`);
      setDiffResult(res);
    } catch (e: any) { setError(e.message); }
  };

  const promote = async () => {
    try {
      await api(`/environments/${promoteEnvId}/promote`, {
        method: "POST",
        body: JSON.stringify({ snapshot_id: promoteSnapshotId }),
      });
      setShowPromote(false);
      loadDashboard();
    } catch (e: any) { setError(e.message); }
  };

  const rollback = async (envId: string, name: string) => {
    if (!(await ask(tx("confirmRollback", { name }), tx("rollback"), "rollback-confirm"))) return;
    try { await api(`/environments/${envId}/rollback`, { method: "POST" }); loadDashboard(); } catch (e: any) { setError(e.message); }
  };

  // Approvals
  const requestPromotion = async () => {
    try {
      await api(`/environments/${requestForm.environment_id}/request-promotion`, {
        method: "POST",
        body: JSON.stringify({ snapshot_id: requestForm.snapshot_id, comment: requestForm.comment }),
      });
      setShowRequestPromotion(false);
      setRequestForm({ environment_id: "", snapshot_id: "", comment: "" });
      loadPromotionRequests();
    } catch (e: any) { setError(e.message); }
  };

  const handleApproveReject = async () => {
    if (!approveModal) return;
    try {
      if (approveModal.action === "approve") {
        await api(`/promotion-requests/${approveModal.id}/approve`, { method: "POST", body: JSON.stringify({ comment: reviewInput }) });
      } else {
        await api(`/promotion-requests/${approveModal.id}/reject`, { method: "POST", body: JSON.stringify({ reason: reviewInput }) });
      }
      setApproveModal(null);
      setReviewInput("");
      loadPromotionRequests();
    } catch (e: any) { setError(e.message); }
  };

  const cancelRequest = async (id: string) => {
    try {
      await api(`/promotion-requests/${id}/cancel`, { method: "POST", body: JSON.stringify({}) });
      loadPromotionRequests();
    } catch (e: any) { setError(e.message); }
  };

  // Policies
  const createPolicy = async () => {
    try {
      let config;
      try { config = JSON.parse(policyForm.config); } catch { setError(tx("invalidJson")); return; }
      await api("/policies", {
        method: "POST",
        body: JSON.stringify({ ...policyForm, config }),
      });
      setShowPolicyForm(false);
      setPolicyForm({ name: "", description: "", policy_type: "minimum_age", config: "{}", enforcement_mode: "warn", enabled: true });
      loadPolicies();
    } catch (e: any) { setError(e.message); }
  };

  const togglePolicy = async (policy: ContentPolicy) => {
    try {
      await api(`/policies/${policy.id}`, { method: "PUT", body: JSON.stringify({ enabled: !policy.enabled }) });
      loadPolicies();
    } catch (e: any) { setError(e.message); }
  };

  const deletePolicy = async (id: string, name: string) => {
    if (!(await ask(tx("confirmDeletePolicy", { name }), t("common.delete"), "policy-delete-confirm"))) return;
    try { await api(`/policies/${id}`, { method: "DELETE" }); loadPolicies(); } catch (e: any) { setError(e.message); }
  };

  const assignPolicy = async (policyId: string, envId: string) => {
    try {
      await api(`/policies/${policyId}/assign`, { method: "POST", body: JSON.stringify({ environment_id: envId }) });
      setAssignModal(null);
      setAssignEnvId("");
      loadPolicies();
    } catch (e: any) { setError(e.message); }
  };

  const unassignPolicy = async (policyId: string, envId: string) => {
    try {
      await api(`/policies/${policyId}/unassign/${envId}`, { method: "DELETE" });
      loadPolicies();
    } catch (e: any) { setError(e.message); }
  };

  const validateEnvironment = async (envId: string, snapshotId: string) => {
    setValidatingEnvId(envId);
    try {
      const res = await api(`/environments/${envId}/validate`, { method: "POST", body: JSON.stringify({ snapshot_id: snapshotId }) });
      setValidationResult(res);
    } catch (e: any) { setError(e.message); }
    setValidatingEnvId(null);
  };

  // ─── Render ──────────────────────────────────────────────────────

  const filteredRepos = (Array.isArray(repos) ? repos : []).filter(
    (r) => !repoSearch || r.name.toLowerCase().includes(repoSearch.toLowerCase())
  );

  const filteredItems = (Array.isArray(items) ? items : []).filter(
    (i) => !itemSearch || i.name.toLowerCase().includes(itemSearch.toLowerCase())
  );

  const filteredRequests = promotionRequests.filter(
    (r) => approvalFilter === "all" || r.status === approvalFilter
  );

  const rulesMap = new Map(approvalRules.map((r) => [r.environmentId, r]));

  return (
    <div className="p-6">
      {dialog}
      <div>
        <PageHeader title={tx("title")} description={tx("pageDescription")} />

        <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as TabId)} className="mb-6">
          <TabsList variant="line">
            {([
              { id: "pipeline" as TabId, icon: GitBranch },
              { id: "repositories" as TabId, icon: Database },
              { id: "snapshots" as TabId, icon: Camera },
              { id: "items" as TabId, icon: Package },
              { id: "approvals" as TabId, icon: ClipboardCheck },
              { id: "policies" as TabId, icon: Shield },
              { id: "auditlog" as TabId, icon: ScrollText },
            ]).map((tab) => (
              <TabsTrigger key={tab.id} value={tab.id}><tab.icon aria-hidden="true" />{tx(`tabs.${tab.id}`)}</TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {error && (
          <div className="mb-4 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-red-400" />
            <span className="text-sm text-red-400">{error}</span>
            <button onClick={() => setError(null)} className="ml-auto text-red-400 hover:text-red-300"><X className="h-4 w-4" /></button>
          </div>
        )}

        {/* ═══ Pipeline Tab ═══ */}
        {activeTab === "pipeline" && (
          <div className="space-y-6">
            {/* KPI Cards */}
            {dashboard && (
              <div className="max-w-xl">
                <FactGroup title={tx("contentTitle")} items={[
                  [tx("kpi.repositories"), String(dashboard.repositoryCount)],
                  [tx("kpi.items"), String(dashboard.itemCount)],
                  [tx("kpi.snapshots"), String(dashboard.snapshotCount)],
                  [tx("kpi.size"), formatSize(dashboard.totalSize)],
                ]} />
              </div>
            )}

            {/* Environment Pipeline */}
            <div className="overflow-hidden border-t border-foreground/25">
              <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <GitBranch className="h-4 w-4 text-amber-400" />
                  <span className="text-sm font-semibold">{tx("environmentPipeline")}</span>
                </div>
                <div className="flex gap-2">
                  <button onClick={() => { setShowRequestPromotion(true); loadSnapshots(); }} className="flex items-center gap-1.5 bg-muted hover:bg-muted text-foreground px-3 py-1.5 rounded text-xs font-medium">
                    <ClipboardCheck className="h-3.5 w-3.5" /> {tx("requestPromotion")}
                  </button>
                  <button onClick={() => { setShowPromote(true); loadSnapshots(); }} className="flex items-center gap-1.5 bg-primary hover:bg-primary/90 text-primary-foreground px-3 py-1.5 rounded text-xs font-medium">
                    <Rocket className="h-3.5 w-3.5" /> {tx("promote")}
                  </button>
                </div>
              </div>

              <div className="p-6">
                <div className="flex items-center gap-4">
                  {environments.map((env, i) => (
                    <div key={env.id} className="flex items-center gap-4 flex-1">
                      <div className="flex-1 bg-muted/50 border border-border rounded-lg p-4 relative">
                        <div className="flex items-center gap-2 mb-3">
                          <div className="w-3 h-3 rounded-full" style={{ backgroundColor: env.color }} />
                          <span className="font-semibold">{env.name}</span>
                          {(pendingCounts[env.id] || 0) > 0 && (
                            <span className="text-xs text-amber-600 dark:text-amber-500">{tx("pendingCount", { count: pendingCounts[env.id] })}</span>
                          )}
                          {(policyCounts[env.id] || 0) > 0 && (
                            <span className="text-xs text-muted-foreground">{tx("policyCount", { count: policyCounts[env.id] })}</span>
                          )}
                        </div>
                        {env.activeSnapshotName || env.activeSnapshotId ? (
                          <div className="space-y-2">
                            <div className="flex items-center gap-2">
                              <Camera className="h-3.5 w-3.5 text-muted-foreground" />
                              <span className="text-sm text-foreground">{env.activeSnapshotName || env.activeSnapshotId?.slice(0, 8)}</span>
                            </div>
                            {env.promotedAt && (
                              <div className="flex items-center gap-2">
                                <Clock className="h-3.5 w-3.5 text-muted-foreground" />
                                <span className="text-xs text-muted-foreground">{timeAgo(env.promotedAt)}</span>
                              </div>
                            )}
                            <div className="flex items-center gap-2 mt-2">
                              <button onClick={() => rollback(env.id, env.name)} className="flex items-center gap-1 text-xs text-muted-foreground hover:text-amber-400">
                                <RotateCcw className="h-3 w-3" /> {tx("rollback")}
                              </button>
                              {env.activeSnapshotId && (
                                <button
                                  onClick={() => validateEnvironment(env.id, env.activeSnapshotId!)}
                                  disabled={validatingEnvId === env.id}
                                  className="flex items-center gap-1 text-xs text-muted-foreground hover:text-blue-400"
                                >
                                  {validatingEnvId === env.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <ShieldCheck className="h-3 w-3" />} {tx("validate")}
                                </button>
                              )}
                              {rulesMap.has(env.id) && (
                                <button
                                  onClick={() => { setShowRequestPromotion(true); setRequestForm({ ...requestForm, environment_id: env.id }); loadSnapshots(); }}
                                  className="flex items-center gap-1 text-xs text-muted-foreground hover:text-amber-400"
                                >
                                  <ClipboardCheck className="h-3 w-3" /> {tx("request")}
                                </button>
                              )}
                            </div>
                          </div>
                        ) : (
                          <div>
                            <p className="text-xs text-muted-foreground/70 mb-2">{tx("noSnapshotPromoted")}</p>
                            {rulesMap.has(env.id) && (
                              <button
                                onClick={() => { setShowRequestPromotion(true); setRequestForm({ ...requestForm, environment_id: env.id }); loadSnapshots(); }}
                                className="flex items-center gap-1 text-xs text-muted-foreground hover:text-amber-400"
                              >
                                <ClipboardCheck className="h-3 w-3" /> {tx("requestPromotion")}
                              </button>
                            )}
                          </div>
                        )}
                        {rulesMap.has(env.id) && (
                          <div className="mt-2 text-xs text-muted-foreground/70 flex items-center gap-1">
                            <Shield className="h-3 w-3" /> {tx("approvalsNeeded", { count: rulesMap.get(env.id)!.requiredApprovals })}
                          </div>
                        )}
                      </div>
                      {i < environments.length - 1 && (
                        <ArrowRight className="h-5 w-5 text-muted-foreground/70 flex-shrink-0" />
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </div>

            {/* Validation Result */}
            {validationResult && (
              <div className={`border rounded-lg p-4 ${validationResult.passed ? "bg-green-500/5 border-green-500/30" : "bg-red-500/5 border-red-500/30"}`}>
                <div className="flex items-center justify-between mb-3">
                  <h3 className="text-sm font-semibold flex items-center gap-2">
                    {validationResult.passed ? <CheckCircle2 className="h-4 w-4 text-green-400" /> : <XCircle className="h-4 w-4 text-red-400" />}
                    {validationResult.passed ? tx("validationPassed") : tx("validationFailed")}
                  </h3>
                  <button onClick={() => setValidationResult(null)} className="text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /></button>
                </div>
                <div className="space-y-1">
                  {validationResult.results.map((r, i) => (
                    <div key={i} className="flex items-center gap-2 text-sm">
                      {r.passed ? <Check className="h-3.5 w-3.5 text-green-400" /> : <X className="h-3.5 w-3.5 text-red-400" />}
                      <span className="text-foreground">{r.policyName}</span>
                      <span className="text-xs text-muted-foreground">{r.message}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Repos by Type + Recent Promotions */}
            {dashboard && (
              <div className="grid grid-cols-2 gap-6">
                <div className="overflow-hidden border-t border-foreground/25">
                  <div className="px-4 py-3 border-b border-border flex items-center gap-2">
                    <Database className="h-4 w-4 text-amber-400" />
                    <span className="text-sm font-semibold">{tx("repositoriesByType")}</span>
                  </div>
                  <div className="divide-y divide-border/50">
                    {(dashboard.reposByType || []).map((r, i) => (
                      <div key={i} className="flex items-center justify-between px-4 py-2.5">
                        <span className="text-sm"><RepoTypeIcon type={r.type} /> {r.type}</span>
                        <span className="text-sm font-mono text-amber-400">{r.count}</span>
                      </div>
                    ))}
                    {(!dashboard.reposByType || dashboard.reposByType.length === 0) && (
                      <p className="text-sm text-muted-foreground/70 text-center py-4">{tx("noRepositoriesCreatedYet")}</p>
                    )}
                  </div>
                </div>

                <div className="overflow-hidden border-t border-foreground/25">
                  <div className="px-4 py-3 border-b border-border flex items-center gap-2">
                    <History className="h-4 w-4 text-emerald-400" />
                    <span className="text-sm font-semibold">{tx("recentPromotions")}</span>
                  </div>
                  <div className="divide-y divide-border/50">
                    {(dashboard.recentPromotions || []).map((p, i) => (
                      <div key={i} className="flex items-center justify-between px-4 py-2.5">
                        <div>
                          <span className="text-xs bg-emerald-500/20 text-emerald-400 px-2 py-0.5 rounded mr-2">{p.environment}</span>
                          <span className="text-sm text-foreground">{p.snapshot}</span>
                        </div>
                        <span className="text-xs text-muted-foreground">{timeAgo(p.promotedAt)}</span>
                      </div>
                    ))}
                    {(!dashboard.recentPromotions || dashboard.recentPromotions.length === 0) && (
                      <p className="text-sm text-muted-foreground/70 text-center py-4">{tx("noPromotionsYet")}</p>
                    )}
                  </div>
                </div>
              </div>
            )}

            {loading && (
              <div className="flex items-center justify-center py-12">
                <Loader2 className="h-8 w-8 animate-spin text-amber-400" />
              </div>
            )}
          </div>
        )}

        {/* ═══ Repositories Tab ═══ */}
        {activeTab === "repositories" && (
          <div className="grid grid-cols-12 gap-6">
            {/* Repo List */}
            <div className={selectedRepo ? "col-span-5" : "col-span-12"}>
              <div className="flex items-center gap-3 mb-4">
                <div className="relative flex-1">
                  <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                  <input
                    type="text"
                    value={repoSearch}
                    onChange={(e) => setRepoSearch(e.target.value)}
                    placeholder={tx("searchRepositories")}
                    className="w-full rounded-md border bg-background py-2 pl-10 pr-4 text-sm"
                  />
                </div>
                <button onClick={() => setShowRepoForm(true)} className="flex items-center gap-2 bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2.5 rounded-lg text-sm font-medium">
                  <Plus className="h-4 w-4" /> {tx("newRepo")}
                </button>
              </div>

              {showRepoForm && (
                <div className="mb-4 space-y-3 border-t border-foreground/25 pt-4">
                  <h3 className="text-sm font-semibold">{tx("newRepository")}</h3>
                  <div className="grid grid-cols-2 gap-3">
                    <input type="text" placeholder={tx("name")} value={repoForm.name} onChange={(e) => setRepoForm({ ...repoForm, name: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                    <select value={repoForm.repo_type} onChange={(e) => setRepoForm({ ...repoForm, repo_type: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                      {REPO_TYPES.map((rt) => <option key={rt.value} value={rt.value}>{rt.value === "generic" ? tx("repoGeneric") : rt.label}</option>)}
                    </select>
                    <input type="text" placeholder={tx("upstreamUrlOptional")} value={repoForm.upstream_url} onChange={(e) => setRepoForm({ ...repoForm, upstream_url: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground col-span-2" />
                    <input type="text" placeholder={tx("description")} value={repoForm.description} onChange={(e) => setRepoForm({ ...repoForm, description: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground col-span-2" />
                  </div>
                  <div className="flex gap-2">
                    <button onClick={saveRepo} className="bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2 rounded text-sm">{tx("create")}</button>
                    <button onClick={() => setShowRepoForm(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                  </div>
                </div>
              )}

              <div className="space-y-2">
                {filteredRepos.map((r) => (
                  <div
                    key={r.id}
                    onClick={() => setSelectedRepo(r)}
                    className={`bg-card border rounded-lg p-4 cursor-pointer transition-colors ${
                      selectedRepo?.id === r.id ? "border-amber-500/50 bg-amber-500/5" : "border-border hover:border-border"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-3">
                        <span className="text-xl"><RepoTypeIcon type={r.repoType} /></span>
                        <div>
                          <div className="font-medium text-foreground">{r.name}</div>
                          <div className="text-xs text-muted-foreground">{r.description || r.repoType}</div>
                        </div>
                      </div>
                      <div className="flex items-center gap-3 text-right">
                        <div>
                          <div className="text-sm font-mono">{r.itemCount ?? 0}</div>
                          <div className="text-xs text-muted-foreground/70">{tx("items")}</div>
                        </div>
                        <div>
                          <div className="text-sm font-mono">{formatSize(r.totalSize)}</div>
                          <div className="text-xs text-muted-foreground/70">{tx("size")}</div>
                        </div>
                        <div className="flex gap-1">
                          {r.syncEnabled && (
                            <button onClick={(e) => { e.stopPropagation(); syncRepo(r.id); }} className="text-muted-foreground hover:text-amber-400 p-1" title={tx("sync")}>
                              <FolderSync className="h-4 w-4" />
                            </button>
                          )}
                          <button onClick={(e) => { e.stopPropagation(); deleteRepo(r.id, r.name); }} className="text-muted-foreground hover:text-red-400 p-1">
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      </div>
                    </div>
                    {r.lastSyncedAt && (
                      <div className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground/70">
                        <RefreshCw className="h-3 w-3" /> {tx("synced", { time: timeAgo(r.lastSyncedAt) })}
                      </div>
                    )}
                  </div>
                ))}
                {filteredRepos.length === 0 && (
                  <div className="py-12 text-center">
                    <Database className="h-12 w-12 text-zinc-700 mx-auto mb-3" />
                    <p className="text-muted-foreground">{tx("noRepositoriesYet")}</p>
                    <p className="text-xs text-muted-foreground/70 mt-1">{tx("createARepositoryToStartManaging")}</p>
                  </div>
                )}
              </div>
            </div>

            {/* Repo Detail / Items */}
            {selectedRepo && (
              <div className="col-span-7">
                <div className="overflow-hidden border-t border-foreground/25">
                  <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="text-lg"><RepoTypeIcon type={selectedRepo.repoType} /></span>
                      <span className="font-semibold">{selectedRepo.name}</span>
                      <span className="text-xs text-muted-foreground">- {tx("itemCount", { count: items.length })}</span>
                    </div>
                    <div className="flex gap-2">
                      <button onClick={() => setShowItemForm(true)} className="flex items-center gap-1.5 bg-muted hover:bg-muted text-foreground px-3 py-1.5 rounded text-xs">
                        <Plus className="h-3.5 w-3.5" /> {tx("addItem")}
                      </button>
                      <button onClick={() => setSelectedRepo(null)} className="text-muted-foreground hover:text-foreground p-1">
                        <X className="h-4 w-4" />
                      </button>
                    </div>
                  </div>

                  {showItemForm && (
                    <div className="p-4 border-b border-border bg-muted/30 space-y-3">
                      <div className="grid grid-cols-3 gap-3">
                        <input type="text" placeholder={tx("packageName")} value={itemForm.name} onChange={(e) => setItemForm({ ...itemForm, name: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                        <input type="text" placeholder={tx("version")} value={itemForm.version} onChange={(e) => setItemForm({ ...itemForm, version: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                        <input type="text" placeholder={tx("architectureX64Arm64")} value={itemForm.architecture} onChange={(e) => setItemForm({ ...itemForm, architecture: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                      </div>
                      <div className="flex gap-2">
                        <button onClick={saveItem} className="bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2 rounded text-sm">{tx("add")}</button>
                        <button onClick={() => setShowItemForm(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                      </div>
                    </div>
                  )}

                  <div className="p-2">
                    <div className="relative mb-2">
                      <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
                      <input
                        type="text"
                        value={itemSearch}
                        onChange={(e) => setItemSearch(e.target.value)}
                        placeholder={tx("filterItems")}
                        className="w-full bg-background border rounded-md pl-9 pr-3 py-1.5 text-xs text-foreground"
                      />
                    </div>
                  </div>

                  <div className="max-h-[600px] overflow-y-auto">
                    <table className="w-full text-sm">
                      <thead className="bg-muted/50 sticky top-0">
                        <tr>
                          <th className="px-4 py-2 text-left text-xs text-muted-foreground">{tx("package")}</th>
                          <th className="px-4 py-2 text-left text-xs text-muted-foreground">{tx("version")}</th>
                          <th className="px-4 py-2 text-left text-xs text-muted-foreground">{tx("arch")}</th>
                          <th className="px-4 py-2 text-right text-xs text-muted-foreground">{tx("size2")}</th>
                          <th className="px-4 py-2 text-right text-xs text-muted-foreground"></th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border/50">
                        {filteredItems.map((item) => (
                          <tr key={item.id} className="hover:bg-muted/30">
                            <td className="px-4 py-2 text-foreground">{item.name}</td>
                            <td className="px-4 py-2 font-mono text-xs text-muted-foreground">{item.version}</td>
                            <td className="px-4 py-2 text-xs text-muted-foreground">{item.architecture || "-"}</td>
                            <td className="px-4 py-2 text-right text-xs text-muted-foreground">{formatSize(item.fileSize)}</td>
                            <td className="px-4 py-2 text-right">
                              <button onClick={() => deleteItem(item.id)} className="text-muted-foreground/70 hover:text-red-400 p-1"><Trash2 className="h-3.5 w-3.5" /></button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {filteredItems.length === 0 && (
                      <div className="py-8 text-center">
                        <Package className="h-8 w-8 text-zinc-700 mx-auto mb-2" />
                        <p className="text-xs text-muted-foreground/70">{tx("noItemsInThisRepository")}</p>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {/* ═══ Snapshots Tab ═══ */}
        {activeTab === "snapshots" && (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex gap-2">
                <button onClick={() => { setShowSnapshotForm(true); loadRepos(); }} className="flex items-center gap-2 bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2.5 rounded-lg text-sm font-medium">
                  <Camera className="h-4 w-4" /> {tx("createSnapshot")}
                </button>
                <button onClick={() => { setShowDiff(true); }} className="flex items-center gap-2 bg-muted hover:bg-muted text-foreground px-4 py-2.5 rounded-lg text-sm">
                  <GitCompare className="h-4 w-4" /> {tx("compare")}
                </button>
              </div>
            </div>

            {showSnapshotForm && (
              <div className="space-y-3 border-t border-foreground/25 pt-4">
                <h3 className="text-sm font-semibold">{tx("createSnapshot")}</h3>
                <div className="grid grid-cols-3 gap-3">
                  <select value={snapshotForm.repository_id} onChange={(e) => setSnapshotForm({ ...snapshotForm, repository_id: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="">{tx("selectRepository")}</option>
                    {repos.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                  </select>
                  <input type="text" placeholder={tx("snapshotName")} value={snapshotForm.name} onChange={(e) => setSnapshotForm({ ...snapshotForm, name: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                  <input type="text" placeholder={tx("description")} value={snapshotForm.description} onChange={(e) => setSnapshotForm({ ...snapshotForm, description: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                </div>
                <div className="flex gap-2">
                  <button onClick={createSnapshot} className="bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2 rounded text-sm">{tx("create")}</button>
                  <button onClick={() => setShowSnapshotForm(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                </div>
              </div>
            )}

            {showDiff && (
              <div className="space-y-3 border-t border-foreground/25 pt-4">
                <h3 className="text-sm font-semibold">{tx("compareSnapshots")}</h3>
                <div className="grid grid-cols-3 gap-3">
                  <select value={diffSnapshot1} onChange={(e) => setDiffSnapshot1(e.target.value)} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="">{tx("snapshotA")}</option>
                    {snapshots.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.repositoryName})</option>)}
                  </select>
                  <select value={diffSnapshot2} onChange={(e) => setDiffSnapshot2(e.target.value)} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="">{tx("snapshotB")}</option>
                    {snapshots.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.repositoryName})</option>)}
                  </select>
                  <div className="flex gap-2">
                    <button onClick={runDiff} disabled={!diffSnapshot1 || !diffSnapshot2} className="bg-violet-600 hover:bg-violet-500 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-white px-4 py-2 rounded text-sm">{tx("compare")}</button>
                    <button onClick={() => { setShowDiff(false); setDiffResult(null); }} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("close")}</button>
                  </div>
                </div>
                {diffResult && (
                  <div className="grid grid-cols-2 gap-4 mt-3">
                    <div>
                      <h4 className="text-xs text-green-600 dark:text-green-500 font-medium mb-2">{tx("added", { count: diffResult.added.length })}</h4>
                      <div className="space-y-1 max-h-48 overflow-y-auto">
                        {diffResult.added.map((i) => (
                          <div key={i.id} className="text-xs text-foreground bg-green-500/10 rounded px-2 py-1">{i.name} {i.version}</div>
                        ))}
                        {diffResult.added.length === 0 && <p className="text-xs text-muted-foreground/70">{tx("noAdditions")}</p>}
                      </div>
                    </div>
                    <div>
                      <h4 className="text-xs text-red-600 dark:text-red-500 font-medium mb-2">{tx("removed", { count: diffResult.removed.length })}</h4>
                      <div className="space-y-1 max-h-48 overflow-y-auto">
                        {diffResult.removed.map((i) => (
                          <div key={i.id} className="text-xs text-foreground bg-red-500/10 rounded px-2 py-1">{i.name} {i.version}</div>
                        ))}
                        {diffResult.removed.length === 0 && <p className="text-xs text-muted-foreground/70">{tx("noRemovals")}</p>}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Snapshot List */}
            <div className="grid grid-cols-3 gap-4">
              {snapshots.map((s) => (
                <div key={s.id} className="border-b py-3">
                  <div className="flex items-center justify-between mb-3">
                    <div className="flex items-center gap-2">
                      <Camera className="h-4 w-4 text-violet-400" />
                      <span className="font-medium">{s.name}</span>
                    </div>
                    <button onClick={() => deleteSnapshot(s.id, s.name)} className="text-muted-foreground/70 hover:text-red-400 p-1">
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  {s.repositoryName && <p className="text-xs text-muted-foreground mb-2">{s.repositoryName}</p>}
                  <div className="flex items-center gap-4 text-xs text-muted-foreground">
                    <span>{tx("itemCount", { count: s.itemCount })}</span>
                    <span>{formatSize(s.totalSize)}</span>
                    <span className={`px-1.5 py-0.5 rounded ${s.snapshotType === "auto" ? "bg-blue-500/20 text-blue-400" : "bg-muted text-muted-foreground"}`}>{s.snapshotType}</span>
                  </div>
                  <div className="mt-2 text-xs text-muted-foreground/70">
                    {timeAgo(s.createdAt)} {s.createdBy && `by ${s.createdBy}`}
                  </div>
                  <button
                    onClick={() => { setSelectedSnapshot(s); loadSnapshotDetail(s.id); }}
                    className="mt-3 flex items-center gap-1 text-xs text-amber-400 hover:text-amber-300"
                  >
                    <Eye className="h-3 w-3" /> {tx("viewItems")}
                  </button>
                </div>
              ))}
            </div>

            {snapshots.length === 0 && (
              <div className="py-12 text-center">
                <Camera className="h-12 w-12 text-zinc-700 mx-auto mb-3" />
                <p className="text-muted-foreground">{tx("noSnapshotsYet")}</p>
                <p className="text-xs text-muted-foreground/70 mt-1">{tx("createASnapshotToFreezeA")}</p>
              </div>
            )}

            {/* Snapshot Detail Modal */}
            {selectedSnapshot && (
              <div className="border-t border-foreground/25 pt-4">
                <div className="flex items-center justify-between mb-3">
                  <h3 className="text-sm font-semibold flex items-center gap-2">
                    <Camera className="h-4 w-4 text-violet-400" />
                    {selectedSnapshot.name} - {tx("itemCount", { count: snapshotItems.length })}
                  </h3>
                  <button onClick={() => setSelectedSnapshot(null)} className="text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /></button>
                </div>
                <div className="max-h-64 overflow-y-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-muted/50">
                      <tr>
                        <th className="px-3 py-1.5 text-left text-muted-foreground">{tx("package")}</th>
                        <th className="px-3 py-1.5 text-left text-muted-foreground">{tx("version")}</th>
                        <th className="px-3 py-1.5 text-left text-muted-foreground">{tx("arch")}</th>
                        <th className="px-3 py-1.5 text-right text-muted-foreground">{tx("size2")}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/50">
                      {snapshotItems.map((item) => (
                        <tr key={item.id}>
                          <td className="px-3 py-1.5 text-foreground">{item.name}</td>
                          <td className="px-3 py-1.5 font-mono text-muted-foreground">{item.version}</td>
                          <td className="px-3 py-1.5 text-muted-foreground">{item.architecture || "-"}</td>
                          <td className="px-3 py-1.5 text-right text-muted-foreground">{formatSize(item.fileSize)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}

        {/* ═══ Browse Tab ═══ */}
        {activeTab === "items" && (
          <div className="space-y-4">
            <p className="text-sm text-muted-foreground">{tx("selectARepositoryInTheRepositories")}</p>
            <button onClick={() => setActiveTab("repositories")} className="flex items-center gap-2 bg-muted hover:bg-muted text-foreground px-4 py-2.5 rounded-lg text-sm">
              <Database className="h-4 w-4" /> {tx("goToRepositories")}
            </button>
          </div>
        )}

        {/* ═══ Approvals Tab ═══ */}
        {activeTab === "approvals" && (
          <div className="space-y-6">
            {/* Header */}
            <div className="flex items-center justify-between">
              <div className="flex gap-2">
                {["all", "pending", "approved", "rejected", "cancelled"].map((f) => (
                  <button
                    key={f}
                    onClick={() => setApprovalFilter(f)}
                    className={`px-3 py-1.5 rounded text-xs font-medium transition-colors ${
                      approvalFilter === f ? "bg-amber-500/20 text-amber-400" : "bg-muted text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {f.charAt(0).toUpperCase() + f.slice(1)}
                  </button>
                ))}
              </div>
              <button
                onClick={() => { setShowRequestPromotion(true); loadSnapshots(); }}
                className="flex items-center gap-2 bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2.5 rounded-lg text-sm font-medium"
              >
                <Rocket className="h-4 w-4" /> {tx("requestPromotion")}
              </button>
            </div>

            {/* Approval Rules */}
            {approvalRules.length > 0 && (
              <div className="overflow-hidden border-t border-foreground/25">
                <div className="px-4 py-3 border-b border-border flex items-center gap-2">
                  <Shield className="h-4 w-4 text-amber-400" />
                  <span className="text-sm font-semibold">{tx("approvalRules")}</span>
                </div>
                <div className="divide-y divide-border/50">
                  {approvalRules.map((rule) => (
                    <div key={rule.environmentId} className="flex items-center justify-between px-4 py-3">
                      <span className="text-sm text-foreground">{rule.environmentName || rule.environmentId}</span>
                      <div className="flex items-center gap-3">
                        <span className="text-xs bg-amber-500/20 text-amber-400 px-2 py-0.5 rounded">
                          {tx("approvalsNeeded", { count: rule.requiredApprovals })}
                        </span>
                        {rule.allowSelfApproval && (
                          <span className="text-xs bg-zinc-500/20 text-muted-foreground px-2 py-0.5 rounded">{tx("selfApproveOk")}</span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Requests List */}
            <div className="space-y-3">
              {filteredRequests.map((req) => {
                const sc = statusColors[req.status] || statusColors.cancelled;
                return (
                  <div key={req.id} className="border-t border-foreground/25 pt-4">
                    <div className="flex items-center justify-between mb-2">
                      <div className="flex items-center gap-3">
                        <span className={`${sc.bg} ${sc.text} px-2 py-0.5 rounded text-xs font-medium`}>
                          {req.status}
                        </span>
                        <span className="text-sm font-medium text-foreground">{req.environmentName || req.environmentId}</span>
                        <ArrowRight className="h-3.5 w-3.5 text-muted-foreground/70" />
                        <span className="text-sm text-foreground">{req.snapshotName || req.snapshotId?.slice(0, 8)}</span>
                      </div>
                      <span className="text-xs text-muted-foreground">{timeAgo(req.createdAt)}</span>
                    </div>
                    <div className="flex items-center gap-4 text-xs text-muted-foreground">
                      <span>{tx("requestedBy", { name: req.requestedBy })}</span>
                      {req.comment && <span className="text-muted-foreground">"{req.comment}"</span>}
                    </div>
                    {req.reviewedBy && (
                      <div className="mt-1 text-xs text-muted-foreground">
                        {tx("reviewedBy", { name: req.reviewedBy })} {req.reviewedAt && `· ${timeAgo(req.reviewedAt)}`}
                        {req.reviewComment && <span className="text-muted-foreground ml-1">"{req.reviewComment}"</span>}
                        {req.rejectionReason && <span className="text-red-600 dark:text-red-500 ml-1">{tx("reason", { reason: req.rejectionReason })}</span>}
                      </div>
                    )}
                    {req.status === "pending" && (
                      <div className="flex gap-2 mt-3">
                        <button
                          onClick={() => { setApproveModal({ id: req.id, action: "approve" }); setReviewInput(""); }}
                          className="flex items-center gap-1.5 bg-green-600 hover:bg-green-500 text-white px-3 py-1.5 rounded text-xs font-medium"
                        >
                          <Check className="h-3.5 w-3.5" /> {tx("approve")}
                        </button>
                        <button
                          onClick={() => { setApproveModal({ id: req.id, action: "reject" }); setReviewInput(""); }}
                          className="flex items-center gap-1.5 bg-red-600 hover:bg-red-500 text-white px-3 py-1.5 rounded text-xs font-medium"
                        >
                          <Ban className="h-3.5 w-3.5" /> {tx("reject")}
                        </button>
                        <button
                          onClick={() => cancelRequest(req.id)}
                          className="flex items-center gap-1.5 bg-muted hover:bg-muted text-foreground px-3 py-1.5 rounded text-xs"
                        >
                          <X className="h-3.5 w-3.5" /> {tx("cancel")}
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
              {filteredRequests.length === 0 && (
                <div className="py-12 text-center">
                  <ClipboardCheck className="h-12 w-12 text-zinc-700 mx-auto mb-3" />
                  <p className="text-muted-foreground">{tx("noPromotionRequests")}</p>
                  <p className="text-xs text-muted-foreground/70 mt-1">{tx("requestAPromotionToGetStarted")}</p>
                </div>
              )}
            </div>
          </div>
        )}

        {/* ═══ Policies Tab ═══ */}
        {activeTab === "policies" && (
          <div className="space-y-6">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-muted-foreground">{tx("policyCount", { count: policies.length })}</h2>
              <button
                onClick={() => setShowPolicyForm(true)}
                className="flex items-center gap-2 bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2.5 rounded-lg text-sm font-medium"
              >
                <Plus className="h-4 w-4" /> {tx("createPolicy")}
              </button>
            </div>

            {showPolicyForm && (
              <div className="space-y-3 border-t border-foreground/25 pt-4">
                <h3 className="text-sm font-semibold">{tx("newPolicy")}</h3>
                <div className="grid grid-cols-2 gap-3">
                  <input type="text" placeholder={tx("policyName")} value={policyForm.name} onChange={(e) => setPolicyForm({ ...policyForm, name: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                  <select value={policyForm.policy_type} onChange={(e) => setPolicyForm({ ...policyForm, policy_type: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    {POLICY_TYPES.map((pt) => <option key={pt} value={pt}>{tx(`policyTypes.${pt}`)}</option>)}
                  </select>
                  <input type="text" placeholder={tx("description")} value={policyForm.description} onChange={(e) => setPolicyForm({ ...policyForm, description: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground col-span-2" />
                  <textarea
                    placeholder='{"min_days": 7}' /* i18n-ignore */
                    value={policyForm.config}
                    onChange={(e) => setPolicyForm({ ...policyForm, config: e.target.value })}
                    rows={3}
                    className="bg-background border rounded-md px-3 py-2 text-sm text-foreground font-mono col-span-2"
                  />
                  <select value={policyForm.enforcement_mode} onChange={(e) => setPolicyForm({ ...policyForm, enforcement_mode: e.target.value })} className="bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="enforce">{tx("enforce")}</option>
                    <option value="warn">{tx("warn")}</option>
                    <option value="audit">{tx("audit")}</option>
                  </select>
                </div>
                <div className="flex gap-2">
                  <button onClick={createPolicy} className="bg-primary hover:bg-primary/90 text-primary-foreground px-4 py-2 rounded text-sm">{tx("create")}</button>
                  <button onClick={() => setShowPolicyForm(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                </div>
              </div>
            )}

            <div className="space-y-3">
              {policies.map((policy) => {
                const ec = enforcementColors[policy.enforcementMode] || enforcementColors.audit;
                return (
                  <div key={policy.id} className="border-t border-foreground/25 pt-4">
                    <div className="flex items-center justify-between mb-2">
                      <div className="flex items-center gap-3">
                        <Shield className="h-4 w-4 text-amber-400" />
                        <span className="font-medium text-foreground">{policy.name}</span>
                        <span className="bg-violet-500/20 text-violet-400 px-2 py-0.5 rounded text-xs">{policy.policyType}</span>
                        <span className={`${ec.bg} ${ec.text} px-2 py-0.5 rounded text-xs`}>{policy.enforcementMode}</span>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          onClick={() => togglePolicy(policy)}
                          className={`px-3 py-1 rounded text-xs font-medium ${
                            policy.enabled ? "bg-green-500/20 text-green-400" : "bg-muted text-muted-foreground"
                          }`}
                        >
                          {policy.enabled ? tx("enabled") : tx("disabled")}
                        </button>
                        <button
                          onClick={() => { setAssignModal(policy); setAssignEnvId(""); }}
                          className="text-muted-foreground hover:text-amber-400 p-1" title={tx("assignToEnvironment")}
                        >
                          <Plus className="h-4 w-4" />
                        </button>
                        <button onClick={() => deletePolicy(policy.id, policy.name)} className="text-muted-foreground hover:text-red-400 p-1">
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </div>
                    </div>
                    {policy.description && <p className="text-xs text-muted-foreground mb-2">{policy.description}</p>}
                    {policy.assignedEnvironments && policy.assignedEnvironments.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 mt-2">
                        {policy.assignedEnvironments.map((env) => (
                          <span key={env.id} className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-xs" style={{ backgroundColor: `${env.color}20`, color: env.color }}>
                            {env.name}
                            <button onClick={() => unassignPolicy(policy.id, env.id)} className="hover:opacity-70">
                              <X className="h-3 w-3" />
                            </button>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
              {policies.length === 0 && (
                <div className="py-12 text-center">
                  <Shield className="h-12 w-12 text-zinc-700 mx-auto mb-3" />
                  <p className="text-muted-foreground">{tx("noPoliciesDefined")}</p>
                  <p className="text-xs text-muted-foreground/70 mt-1">{tx("createAPolicyToEnforceContent")}</p>
                </div>
              )}
            </div>
          </div>
        )}

        {/* ═══ Audit Log Tab ═══ */}
        {activeTab === "auditlog" && (
          <div className="space-y-4">
            {/* Filters */}
            <div className="flex items-center gap-3 flex-wrap">
              <div className="flex items-center gap-2">
                <Filter className="h-4 w-4 text-muted-foreground" />
                <select value={auditFilterEnv} onChange={(e) => setAuditFilterEnv(e.target.value)} className="rounded-md border bg-background px-3 py-2 text-sm">
                  <option value="">{tx("allEnvironments")}</option>
                  {environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                </select>
              </div>
              <select value={auditFilterAction} onChange={(e) => setAuditFilterAction(e.target.value)} className="rounded-md border bg-background px-3 py-2 text-sm">
                <option value="">{tx("allActions")}</option>
                {["promoted", "rolled_back", "request_created", "approved", "rejected", "policy_violated"].map((a) => (
                  <option key={a} value={a}>{a}</option>
                ))}
              </select>
              <input type="date" value={auditFilterFrom} onChange={(e) => setAuditFilterFrom(e.target.value)} className="rounded-md border bg-background px-3 py-2 text-sm" placeholder={tx("from")} />
              <input type="date" value={auditFilterTo} onChange={(e) => setAuditFilterTo(e.target.value)} className="rounded-md border bg-background px-3 py-2 text-sm" placeholder={tx("to")} />
              <button onClick={loadAuditLog} className="bg-muted hover:bg-muted text-foreground px-3 py-2 rounded text-sm">{tx("apply")}</button>
            </div>

            {/* Log Entries */}
            <div className="space-y-2">
              {auditLog.map((entry) => {
                const ac = actionColors[entry.actionType] || { bg: "bg-zinc-500/20", text: "text-muted-foreground" };
                return (
                  <div key={entry.id} className="flex items-center gap-4 border-b py-3">
                    <span className={`${ac.bg} ${ac.text} px-2 py-0.5 rounded text-xs font-medium whitespace-nowrap`}>
                      {entry.actionType}
                    </span>
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 text-sm">
                        {entry.environmentName && <span className="text-foreground">{entry.environmentName}</span>}
                        {entry.snapshotName && (
                          <>
                            <ArrowRight className="h-3 w-3 text-muted-foreground/70" />
                            <span className="text-muted-foreground">{entry.snapshotName}</span>
                          </>
                        )}
                      </div>
                      {entry.details && <p className="text-xs text-muted-foreground/70 truncate">{entry.details}</p>}
                    </div>
                    <span className="text-xs text-muted-foreground whitespace-nowrap">{entry.actor}</span>
                    <span className="text-xs text-muted-foreground/70 whitespace-nowrap">{formatDate(entry.createdAt)}</span>
                  </div>
                );
              })}
              {auditLog.length === 0 && (
                <div className="py-12 text-center">
                  <ScrollText className="h-12 w-12 text-zinc-700 mx-auto mb-3" />
                  <p className="text-muted-foreground">{tx("noAuditLogEntries")}</p>
                  <p className="text-xs text-muted-foreground/70 mt-1">{tx("promotionActionsWillAppearHere")}</p>
                </div>
              )}
            </div>
          </div>
        )}

        {/* ═══ Promote Modal ═══ */}
        {showPromote && (
          <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50" onClick={() => setShowPromote(false)}>
            <div className="bg-card border border-border rounded-xl p-6 w-[480px] space-y-4" onClick={(e) => e.stopPropagation()}>
              <h2 className="text-lg font-semibold flex items-center gap-2">
                <Rocket className="h-5 w-5 text-amber-400" />
                {tx("promoteSnapshot")}
              </h2>
              <div className="space-y-3">
                <div>
                  <label className="text-xs text-muted-foreground block mb-1">{tx("targetEnvironment")}</label>
                  <select value={promoteEnvId} onChange={(e) => setPromoteEnvId(e.target.value)} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="">{tx("selectEnvironment")}</option>
                    {environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                  </select>
                </div>
                <div>
                  <label className="text-xs text-muted-foreground block mb-1">{tx("snapshot")}</label>
                  <select value={promoteSnapshotId} onChange={(e) => setPromoteSnapshotId(e.target.value)} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="">{tx("selectSnapshot")}</option>
                    {snapshots.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.repositoryName}) - {tx("itemCount", { count: s.itemCount })}</option>)}
                  </select>
                </div>
              </div>
              <div className="flex gap-2 justify-end">
                <button onClick={() => setShowPromote(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                <button onClick={promote} disabled={!promoteEnvId || !promoteSnapshotId} className="bg-amber-600 hover:bg-amber-500 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-white px-4 py-2 rounded text-sm">{tx("promote")}</button>
              </div>
            </div>
          </div>
        )}

        {/* ═══ Request Promotion Modal ═══ */}
        {showRequestPromotion && (
          <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50" onClick={() => setShowRequestPromotion(false)}>
            <div className="bg-card border border-border rounded-xl p-6 w-[480px] space-y-4" onClick={(e) => e.stopPropagation()}>
              <h2 className="text-lg font-semibold flex items-center gap-2">
                <ClipboardCheck className="h-5 w-5 text-amber-400" />
                {tx("requestPromotion")}
              </h2>
              <div className="space-y-3">
                <div>
                  <label className="text-xs text-muted-foreground block mb-1">{tx("targetEnvironment")}</label>
                  <select value={requestForm.environment_id} onChange={(e) => setRequestForm({ ...requestForm, environment_id: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="">{tx("selectEnvironment")}</option>
                    {environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
                  </select>
                </div>
                <div>
                  <label className="text-xs text-muted-foreground block mb-1">{tx("snapshot")}</label>
                  <select value={requestForm.snapshot_id} onChange={(e) => setRequestForm({ ...requestForm, snapshot_id: e.target.value })} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                    <option value="">{tx("selectSnapshot")}</option>
                    {snapshots.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.repositoryName}) - {tx("itemCount", { count: s.itemCount })}</option>)}
                  </select>
                </div>
                <div>
                  <label className="text-xs text-muted-foreground block mb-1">{tx("comment")}</label>
                  <input type="text" value={requestForm.comment} onChange={(e) => setRequestForm({ ...requestForm, comment: e.target.value })} placeholder={tx("whyShouldThisBePromoted")} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground" />
                </div>
              </div>
              <div className="flex gap-2 justify-end">
                <button onClick={() => setShowRequestPromotion(false)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                <button onClick={requestPromotion} disabled={!requestForm.environment_id || !requestForm.snapshot_id} className="bg-amber-600 hover:bg-amber-500 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-white px-4 py-2 rounded text-sm">{tx("submitRequest")}</button>
              </div>
            </div>
          </div>
        )}

        {/* ═══ Approve/Reject Modal ═══ */}
        {approveModal && (
          <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50" onClick={() => setApproveModal(null)}>
            <div className="bg-card border border-border rounded-xl p-6 w-[420px] space-y-4" onClick={(e) => e.stopPropagation()}>
              <h2 className="text-lg font-semibold flex items-center gap-2">
                {approveModal.action === "approve" ? (
                  <><CheckCircle2 className="h-5 w-5 text-green-400" /> {tx("approveRequest")}</>
                ) : (
                  <><XCircle className="h-5 w-5 text-red-400" /> {tx("rejectRequest")}</>
                )}
              </h2>
              <div>
                <label className="text-xs text-muted-foreground block mb-1">
                  {approveModal.action === "approve" ? tx("commentOptional") : tx("rejectReason")}
                </label>
                <input
                  type="text"
                  value={reviewInput}
                  onChange={(e) => setReviewInput(e.target.value)}
                  placeholder={approveModal.action === "approve" ? tx("commentPlaceholder") : tx("reasonPlaceholder")}
                  className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground"
                />
              </div>
              <div className="flex gap-2 justify-end">
                <button onClick={() => setApproveModal(null)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                <button
                  onClick={handleApproveReject}
                  className={`text-white px-4 py-2 rounded text-sm ${
                    approveModal.action === "approve" ? "bg-green-600 hover:bg-green-500" : "bg-red-600 hover:bg-red-500"
                  }`}
                >
                  {approveModal.action === "approve" ? tx("approve") : tx("reject")}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* ═══ Assign Policy Modal ═══ */}
        {assignModal && (
          <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50" onClick={() => setAssignModal(null)}>
            <div className="bg-card border border-border rounded-xl p-6 w-[420px] space-y-4" onClick={(e) => e.stopPropagation()}>
              <h2 className="text-lg font-semibold flex items-center gap-2">
                <Shield className="h-5 w-5 text-amber-400" />
                {tx("assignTo", { name: assignModal.name })}
              </h2>
              <select value={assignEnvId} onChange={(e) => setAssignEnvId(e.target.value)} className="w-full bg-background border rounded-md px-3 py-2 text-sm text-foreground">
                <option value="">{tx("selectEnvironment")}</option>
                {environments.filter((e) => !(assignModal.assignedEnvironments || []).some((ae) => ae.id === e.id)).map((e) => (
                  <option key={e.id} value={e.id}>{e.name}</option>
                ))}
              </select>
              <div className="flex gap-2 justify-end">
                <button onClick={() => setAssignModal(null)} className="bg-muted hover:bg-muted text-foreground px-4 py-2 rounded text-sm">{tx("cancel")}</button>
                <button onClick={() => assignPolicy(assignModal.id, assignEnvId)} disabled={!assignEnvId} className="bg-amber-600 hover:bg-amber-500 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted text-white px-4 py-2 rounded text-sm">{tx("assign")}</button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
