"use client";
import { apiClient } from "@/lib/api-client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { LoadingSpinner } from "@/components/ui-components";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { AlertCircle, AlertTriangle, ArrowUpCircle, Check, X, Clock, Monitor, LayoutGrid, List, Plus, Server, FolderTree, Tag as TagIcon } from "lucide-react";
import { INLINE_ICON, ColorDot } from "@/components/ui/inline-icon";
import { OsIcon } from "@/components/ui/os-icon";
import { OnboardingDialog } from "@/components/onboarding-dialog";
import { StandardPage } from "@/components/ui/StandardPage";
import { NodeRemovalStatus } from "@/components/node-removal";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { useAuth } from "@/lib/auth-context";
import { useFleetTree } from "@/components/fleet/FleetTree";
import { STATUS_DOT, STATUS_LABEL, STATUS_VARIANT, statusFromSearch, statusToUrl, type NodeStatus } from "@/lib/node-status";
import { ALL_NODES, rememberNodesList, scopeLabel as labelOfScope, scopeNodeIds } from "@/lib/fleet-scope";
import { DEFAULT_DIR, NODE_SORTS, sortFromSearch, sortNodes, sortToUrl, type NodeSort, type SortDir } from "@/lib/node-sort";
import { BulkActionsBar, TagChips, type TagInfo } from "@/components/nodes-bulk-actions";

type Translate = ReturnType<typeof useI18n>["t"];



interface Node {
  id: string;
  node_id: string;
  hostname: string;
  os_name: string;
  os_version: string;
  is_online: boolean;
  /** online / away / offline by last contact (the dashboard's rule); is_online stays true once a node reported */
  status: NodeStatus;
  last_seen: string;
  agent_version: string;
  cpu_name: string | null;
  total_memory_gb: number | null;
  health_status?: 'healthy' | 'warning' | 'critical';
  alert_count?: number;
  removal_state?: 'uninstall_pending' | 'uninstall_failed' | 'uninstalled' | null;
  tags?: TagInfo[];
  /** behind what this server serves (absent from older servers) */
  agent_outdated?: boolean;
  agent_latest?: string | null;
  current_users?: { user: string; session: string | null }[];
}

interface PendingNode {
  id: string;
  hostname: string;
  osName: string;
  osVersion: string;
  ipAddress: string;
  agentVersion: string;
  machineId: string | null;
  createdAt: string;
}

/** A column header of the list that sorts by its column (again: the other direction) */
function SortHeader({ sort, label, className = "", order, onSort }: {
  sort: NodeSort; label: string; className?: string; order: { sort: NodeSort; dir: SortDir }; onSort: (sort: NodeSort) => void;
}) {
  const active = order.sort === sort;
  return (
    <TableHead className={className} aria-sort={active ? (order.dir === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" onClick={() => onSort(sort)} className={`inline-flex items-center gap-1 uppercase hover:text-foreground ${active ? "text-foreground" : ""}`}>
        {label}{active && <span aria-hidden>{order.dir === "asc" ? "\u25b2" : "\u25bc"}</span>}
      </button>
    </TableHead>
  );
}

function StatusDot({ online }: { online: boolean }) {
  return (
    <span
      className={`inline-block w-2 h-2 rounded-full ${
        online ? "bg-green-500" : "bg-zinc-500"
      }`}
    />
  );
}

function HealthBadge({ status, count }: { status?: string; count?: number }) {
  if (!status || status === 'healthy') return null;
  
  const colors = {
    warning: 'bg-yellow-500/20 text-yellow-400 border-yellow-500/50',
    critical: 'bg-red-500/20 text-red-400 border-red-500/50'
  };
  
  const icons = { warning: <AlertTriangle className="size-3" aria-hidden="true" />, critical: <ColorDot className="bg-red-500" /> };
  
  return (
    <span className={`ml-2 inline-flex items-center gap-1 px-2 py-0.5 text-xs rounded border ${colors[status as keyof typeof colors] || ''}`}>
      {icons[status as keyof typeof icons]} {count || 1}
    </span>
  );
}

function formatLastSeen(dateStr: string, t: Translate): string {
  const date = new Date(dateStr);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMin = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMin < 1) return t("time.now");
  if (diffMin < 60) return t("time.minutesAgo", { minutes: diffMin });
  if (diffHours < 24) return t("time.hoursAgo", { hours: diffHours });
  return t("time.daysAgo", { days: diffDays });
}

function PendingNodesSection({ 
  pendingNodes, 
  onApprove, 
  onReject,
  approving 
}: { 
  pendingNodes: PendingNode[];
  onApprove: (id: string) => void;
  onReject: (id: string) => void;
  approving: string | null;
}) {
  const { t } = useI18n();
  if (pendingNodes.length === 0) return null;

  return (
    <div className="mb-6 bg-amber-500/10 border border-amber-500/30 rounded-lg p-4">
      <div className="flex items-center gap-2 mb-4">
        <Clock className="h-5 w-5 text-amber-400" />
        <h2 className="text-lg font-semibold text-amber-400">
          {t("nodes.pendingApprovals", { count: pendingNodes.length })}
        </h2>
      </div>
      
      <div className="space-y-3">
        {pendingNodes.map((node) => (
          <div 
            key={node.id}
            className="bg-zinc-900/80 rounded-lg p-4 flex items-center justify-between"
          >
            <div className="flex items-center gap-4">
              <Monitor className="h-8 w-8 text-amber-400" />
              <div>
                <div className="font-medium text-zinc-100">{node.hostname}</div>
                <div className="text-sm text-zinc-400">
                  {node.osName} • {node.ipAddress} • {t("nodes.agentVersionShort", { version: node.agentVersion || "?" })}
                </div>
                <div className="text-xs text-zinc-500">
                  {t("nodes.registered", { time: formatLastSeen(node.createdAt, t) })}
                </div>
              </div>
            </div>
            
            <div className="flex gap-2">
              <button
                onClick={() => onApprove(node.id)}
                disabled={approving === node.id}
                className="flex items-center gap-2 px-4 py-2 bg-green-600 hover:bg-green-500 disabled:bg-green-800 text-white rounded-lg transition-colors"
              >
                {approving === node.id ? (
                  <LoadingSpinner size="sm" />
                ) : (
                  <Check className="h-4 w-4" />
                )}
                {t("nodes.approve")}
              </button>
              <button
                onClick={() => onReject(node.id)}
                disabled={approving === node.id}
                className="flex items-center gap-2 px-4 py-2 bg-zinc-700 hover:bg-red-600 text-zinc-300 hover:text-white rounded-lg transition-colors"
              >
                <X className="h-4 w-4" />
                {t("nodes.reject")}
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function NodesPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  const [nodes, setNodes] = useState<Node[]>([]);
  const [pendingNodes, setPendingNodes] = useState<PendingNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [userKind, setUserKind] = useState<"" | "logged_on" | "profile">("");
  const [userQuery, setUserQuery] = useState("");
  const [userMatches, setUserMatches] = useState<Set<string> | null>(null);
  const [userSearchError, setUserSearchError] = useState(false);
  const [userSearchTick, setUserSearchTick] = useState(0);
  const [showOnlyIssues, setShowOnlyIssues] = useState(false);
  const [approving, setApproving] = useState<string | null>(null);
  // Nodes picked for a bulk action (list view), by UUID; only those still shown count
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [viewMode, setViewMode] = useState<"list" | "grid">(() => {
    if (typeof window !== "undefined") return (localStorage.getItem("octofleet-nodes-view") as "list" | "grid") || "grid";
    return "grid";
  });
  const router = useRouter();
  // The order the user picked (?sort=&dir=); read after mounting, Back/Forward follow the URL
  const [order, setOrder] = useState<{ sort: NodeSort; dir: SortDir }>({ sort: "name", dir: "asc" });
  useEffect(() => {
    const read = () => setOrder(sortFromSearch(window.location.search));
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);
  /** Sort by a column: the same column again flips the direction; each change is a history entry */
  function sortBy(sort: NodeSort, dir?: SortDir) {
    const next = { sort, dir: dir ?? (sort === order.sort ? (order.dir === "asc" ? "desc" : "asc") : DEFAULT_DIR[sort]) };
    setOrder(next);
    const url = sortToUrl(window.location.href, next.sort, next.dir);
    if (url !== window.location.href) window.history.pushState(window.history.state, "", url);
    // Next keeps its search params for a pushState with its own state, so remember the sort here
    rememberNodesList(new URL(url).search.slice(1));
  }

  useEffect(() => {
    fetchNodes();
    fetchPendingNodes();
  }, []);

  // Follow open removal requests until the agent answers (#160)
  const removalPending = nodes.some((n) => n.removal_state === "uninstall_pending");
  useEffect(() => {
    if (!removalPending) return;
    const timer = setInterval(fetchNodes, 10000);
    return () => clearInterval(timer);
  }, [removalPending]);

  async function fetchNodes() {
    try {
      const data = await apiClient.get<{ nodes: Node[] }>(`/nodes`, { showErrorToast: false });
      setNodes(data?.nodes || []);
    } catch (err) {
      console.error("Failed to fetch nodes:", err);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const timer = setInterval(() => {
      if (document.visibilityState !== "visible") return;
      setUserSearchTick((tick) => tick + 1);
      apiClient.get<{ users: Record<string, { user: string; session: string | null }[]> }>(
        "/nodes/current-users", { showErrorToast: false })
        .then((result) => {
          if (result) setNodes((previous) => previous.map((node) => ({
            ...node, current_users: result.users[node.id] ?? [],
          })));
        }).catch(() => undefined);
    }, 60_000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    const query = userQuery.trim();
    if (!userKind || query.length < 2) {
      setUserMatches(null);
      setUserSearchError(false);
      return;
    }
    let active = true;
    setUserMatches(null);
    const timer = setTimeout(() => {
      apiClient.get<{ ids: string[] }>(`/nodes/user-search?kind=${userKind}&q=${encodeURIComponent(query)}`, { showErrorToast: false })
        .then((result) => {
          if (!active) return;
          setUserMatches(new Set(result?.ids ?? []));
          setUserSearchError(!result);
        })
        .catch(() => { if (active) { setUserMatches(new Set()); setUserSearchError(true); } });
    }, 300);
    return () => { active = false; clearTimeout(timer); };
  }, [userKind, userQuery, userSearchTick]);

  async function fetchPendingNodes() {
    try {
      const data = await apiClient.get<{ pending: PendingNode[] }>(`/pending-nodes`, { showErrorToast: false });
      setPendingNodes(data?.pending || []);
    } catch (err) {
      console.error("Failed to fetch pending nodes:", err);
    }
  }

  async function handleApprove(pendingId: string) {
    setApproving(pendingId);
    try {
      const res = await apiClient.post(`/pending-nodes/${pendingId}/approve`, {}, { showErrorToast: false });
      
      if (res) {
        // Refresh both lists
        await fetchPendingNodes();
        await fetchNodes();
      } else {
        console.error("Failed to approve node");
      }
    } catch (err) {
      console.error("Failed to approve node:", err);
    } finally {
      setApproving(null);
    }
  }

  async function handleReject(pendingId: string) {
    const pending = pendingNodes.find((node) => node.id === pendingId);
    const agent = pending ? (pending.ipAddress ? `${pending.hostname} (${pending.ipAddress})` : pending.hostname) : pendingId;
    if (!(await confirm({ title: t("tasksPage.rejectConfirm", { agent }), body: t("tasksPage.rejectConfirmBody"),
      confirmLabel: t("nodes.reject"), tone: "danger", testId: "pending-reject-confirm" }))) return;
    
    setApproving(pendingId);
    try {
      const res = await apiClient.delete(`/pending-nodes/${pendingId}/reject`, { showErrorToast: false });
      
      if (res) {
        await fetchPendingNodes();
      }
    } catch (err) {
      console.error("Failed to reject node:", err);
    } finally {
      setApproving(null);
    }
  }

  // The branch picked in the Fleet tree (?group=&os=&release=); null: all nodes
  const { tree, loading: treeLoading, scope, selectScope } = useFleetTree();
  // ?status=online|away|offline - from the dashboard's Fleet status card
  const searchParams = useSearchParams();
  const statusFilter = statusFromSearch(searchParams.toString());
  // ?tag=<tag id> - from a tag on the node page, the Groups page or the tag manager. By id, so the
  // link still works after the tag is renamed; links from before match the tag's name.
  const tagFilter = searchParams.get("tag");
  const tagMatches = (tag: { id: string | number; name: string }) =>
    !!tagFilter && (String(tag.id) === tagFilter || tag.name.toLowerCase() === tagFilter.toLowerCase());
  // the chip shows the tag's current name, not its id
  const tagFilterName = useMemo(() => {
    if (!tagFilter) return null;
    for (const n of nodes) for (const tag of n.tags ?? []) if (String(tag.id) === tagFilter) return tag.name;
    return tagFilter;
  }, [nodes, tagFilter]);
  const clearTag = () => {
    const url = new URL(window.location.href);
    url.searchParams.delete("tag");
    window.history.pushState(null, "", url.toString());
  };
  const clearStatus = () => window.history.pushState(null, "", statusToUrl(window.location.href, null));
  // ?agent=outdated - nodes whose agent is behind what this server serves (from Admin -> Agents as well)
  const outdatedFilter = searchParams.get("agent") === "outdated";
  const setOutdatedFilter = (on: boolean) => {
    const url = new URL(window.location.href);
    if (on) url.searchParams.set("agent", "outdated"); else url.searchParams.delete("agent");
    window.history.pushState(null, "", url.toString());
  };
  const inScope = useMemo(() => scopeNodeIds(tree, scope), [tree, scope]);
  const scopedNodes = inScope ? nodes.filter((n) => inScope.has(String(n.id))) : nodes;
  const scopeLabel = labelOfScope(tree, scope, { unassigned: t("fleetTree.unassigned"), unknownGroup: t("fleetTree.unknownGroup") });
  // the node page's back link returns to exactly this list (branch, status, sort)
  const listQuery = searchParams.toString();
  useEffect(() => { rememberNodesList(listQuery); }, [listQuery]);

  const filteredNodes = sortNodes(scopedNodes.filter(
    (node) => {
      const matchesSearch = node.hostname.toLowerCase().includes(search.toLowerCase()) ||
        node.node_id.toLowerCase().includes(search.toLowerCase()) ||
        (node.os_name && node.os_name.toLowerCase().includes(search.toLowerCase())) ||
        (node.tags ?? []).some((tag) => tag.name.toLowerCase().includes(search.toLowerCase()));
      const matchesTag = !tagFilter || (node.tags ?? []).some(tagMatches);
      
      const matchesIssueFilter = !showOnlyIssues || 
        (node.health_status && node.health_status !== 'healthy');
      
      const matchesStatus = !statusFilter || node.status === statusFilter;
      const matchesAgent = !outdatedFilter || !!node.agent_outdated;
      const matchesUser = !userKind || userQuery.trim().length < 2 || !!userMatches?.has(node.id);

      return matchesSearch && matchesIssueFilter && matchesStatus && matchesTag && matchesAgent && matchesUser;
    }
  ), order.sort, order.dir);
  // the selection among the nodes shown (a filter change narrows it, it never acts on hidden nodes)
  const selectedIds = filteredNodes.filter((n) => selected.has(n.id)).map((n) => n.id);
  const allSelected = filteredNodes.length > 0 && selectedIds.length === filteredNodes.length;
  const toggle = (id: string) => setSelected((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(filteredNodes.map((n) => n.id)));

  const onlineCount = scopedNodes.filter((n) => n.status === "online").length;
  const issueCount = scopedNodes.filter((n) => n.health_status && n.health_status !== 'healthy').length;
  const outdatedCount = scopedNodes.filter((n) => n.agent_outdated).length;

  return (
    <StandardPage
      title={scopeLabel ?? t("nodes.devices")}
      description={`${t("nodes.onlineSummary", { online: onlineCount, total: scopedNodes.length })}${!scopeLabel && pendingNodes.length > 0 ? ` • ${t("nodes.pendingSummary", { count: pendingNodes.length })}` : ""}`}
      icon={<Server className="h-6 w-6" />}
      loading={loading || (!!scope.group && !tree && treeLoading)}
      actions={
        <div className="flex gap-2">
          {/* the install command needs settings:write */}
          {hasPermission("settings:write") && <OnboardingDialog trigger={
            <button className="flex items-center gap-1.5 px-3 py-2 rounded-lg border border-purple-500/30 bg-purple-500/10 text-purple-300 hover:bg-purple-500/20 transition-colors text-sm font-medium">
              <Plus className="h-4 w-4" /> {t("nodes.addDevice")}
            </button>
          } />}
          <button
            onClick={() => { setViewMode("list"); localStorage.setItem("octofleet-nodes-view", "list"); }}
            className={`p-2 rounded-lg border transition-colors ${viewMode === "list" ? "bg-zinc-700 border-zinc-600 text-white" : "bg-zinc-900 border-zinc-700 text-zinc-400 hover:text-white"}`}
            title={t("nodes.listView")}
          >
            <List className="h-4 w-4" />
          </button>
          <button
            onClick={() => { setViewMode("grid"); localStorage.setItem("octofleet-nodes-view", "grid"); }}
            className={`p-2 rounded-lg border transition-colors ${viewMode === "grid" ? "bg-zinc-700 border-zinc-600 text-white" : "bg-zinc-900 border-zinc-700 text-zinc-400 hover:text-white"}`}
            title={t("nodes.gridView")}
          >
            <LayoutGrid className="h-4 w-4" />
          </button>
        </div>
      }
      filters={
        <div className="flex flex-wrap gap-4 items-center">
          {statusFilter && (
            <span className="inline-flex items-center gap-1.5 pl-3 pr-1 py-1 rounded-full border border-zinc-700 bg-zinc-800/50 text-sm text-zinc-200">
              <span className={`w-2 h-2 rounded-full ${STATUS_DOT[statusFilter]}`} /> {t(STATUS_LABEL[statusFilter])}
              <button type="button" onClick={clearStatus} title={t("fleetTree.anyStatus")} aria-label={t("fleetTree.anyStatus")}
                className="p-1 rounded-full text-zinc-400 hover:text-white hover:bg-zinc-700">
                <X className="h-3.5 w-3.5" />
              </button>
            </span>
          )}
          {tagFilter && (
            <span className="inline-flex items-center gap-1.5 pl-3 pr-1 py-1 rounded-full border border-zinc-700 bg-zinc-800/50 text-sm text-zinc-200">
              <TagIcon className="h-3.5 w-3.5 text-zinc-400" aria-hidden="true" /> {tagFilterName}
              <button type="button" onClick={clearTag} title={t("nodes.bulk.anyTag")} aria-label={t("nodes.bulk.anyTag")}
                className="p-1 rounded-full text-zinc-400 hover:text-white hover:bg-zinc-700">
                <X className="h-3.5 w-3.5" />
              </button>
            </span>
          )}
          {scopeLabel && (
            <span className="inline-flex items-center gap-1.5 pl-3 pr-1 py-1 rounded-full border border-zinc-700 bg-zinc-800/50 text-sm text-zinc-200">
              <FolderTree className="h-3.5 w-3.5 text-zinc-400" /> {scopeLabel}
              <button type="button" onClick={() => selectScope(ALL_NODES)} title={t("fleetTree.showAll")} aria-label={t("fleetTree.showAll")}
                className="p-1 rounded-full text-zinc-400 hover:text-white hover:bg-zinc-700">
                <X className="h-3.5 w-3.5" />
              </button>
            </span>
          )}
          <input
            type="text"
            placeholder={`${t("common.search")}...`}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full md:w-80 px-4 py-2 bg-zinc-900 border border-zinc-700 rounded-lg text-zinc-100 placeholder-zinc-500 focus:outline-none focus:border-blue-500"
          />
          <label className="flex items-center gap-2 text-sm text-zinc-400">
            {t("nodes.userSearch")}
            <select value={userKind} onChange={(e) => setUserKind(e.target.value as typeof userKind)}
              className="px-3 py-2 bg-zinc-900 border border-zinc-700 rounded-lg text-zinc-100">
              <option value="">{t("nodes.userSearchOff")}</option>
              <option value="logged_on">{t("nodes.userSearchLoggedOn")}</option>
              <option value="profile">{t("nodes.userSearchProfile")}</option>
            </select>
            {userKind && <input type="search" value={userQuery} onChange={(e) => setUserQuery(e.target.value)}
              placeholder={t("nodes.userSearchPlaceholder")} aria-label={t("nodes.userSearchPlaceholder")}
              className="w-full md:w-52 px-3 py-2 bg-zinc-900 border border-zinc-700 rounded-lg text-zinc-100" />}
          </label>
          {userSearchError && <span role="alert" className="text-sm text-red-400">{t("nodes.userSearchError")}</span>}
          <label className="flex items-center gap-2 text-sm text-zinc-400">
            {t("nodes.sortBy")}
            <select value={order.sort} onChange={(e) => sortBy(e.target.value as NodeSort, DEFAULT_DIR[e.target.value as NodeSort])}
              className="px-3 py-2 bg-zinc-900 border border-zinc-700 rounded-lg text-zinc-100">
              {NODE_SORTS.map((s) => <option key={s} value={s}>{t(`nodes.sort.${s}`)}</option>)}
            </select>
            <button type="button" onClick={() => sortBy(order.sort, order.dir === "asc" ? "desc" : "asc")}
              title={t(order.dir === "asc" ? "nodes.sortAscending" : "nodes.sortDescending")}
              aria-label={t(order.dir === "asc" ? "nodes.sortAscending" : "nodes.sortDescending")}
              className="px-3 py-2 bg-zinc-900 border border-zinc-700 rounded-lg text-zinc-100 hover:border-zinc-500">
              {order.dir === "asc" ? "▲" : "▼"}
            </button>
          </label>
          {issueCount > 0 && (
            <button
              onClick={() => setShowOnlyIssues(!showOnlyIssues)}
              className={`px-4 py-2 rounded-lg border transition-colors ${
                showOnlyIssues 
                  ? 'bg-red-500/20 border-red-500 text-red-400' 
                  : 'bg-zinc-900 border-zinc-700 text-zinc-400 hover:border-red-500'
              }`}
            >
              <AlertCircle className={INLINE_ICON} aria-hidden="true" />{t("nodes.onlyProblems", { count: issueCount })}
            </button>
          )}
          {(outdatedCount > 0 || outdatedFilter) && (
            <button
              onClick={() => setOutdatedFilter(!outdatedFilter)}
              aria-pressed={outdatedFilter}
              data-testid="nodes-agent-outdated-filter"
              title={t("nodes.agentOutdatedHint")}
              className={`px-4 py-2 rounded-lg border transition-colors ${
                outdatedFilter
                  ? 'bg-amber-500/20 border-amber-500 text-amber-400'
                  : 'bg-zinc-900 border-zinc-700 text-zinc-400 hover:border-amber-500'
              }`}
            >
              <ArrowUpCircle className={INLINE_ICON} aria-hidden="true" />{t("nodes.agentOutdated", { count: outdatedCount })}
            </button>
          )}
        </div>
      }
    >
      {dialog}
        {/* Pending Nodes Section (on the whole fleet only: waiting nodes are in no branch yet) */}
        <PendingNodesSection 
          pendingNodes={scopeLabel ? [] : pendingNodes}
          onApprove={handleApprove}
          onReject={handleReject}
          approving={approving}
        />

        {/* Nodes View */}
        {viewMode === "grid" ? (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {filteredNodes.map((node) => {
              const healthColor = node.health_status === "critical" ? "border-l-red-500" : node.health_status === "warning" ? "border-l-yellow-500" : "border-l-green-500";
              return (
                <div
                  key={node.id}
                  onClick={() => router.push(`/nodes/${node.id}`)}
                  className={`bg-zinc-900 border border-zinc-800 border-l-4 ${healthColor} rounded-lg p-4 cursor-pointer transition-all hover:-translate-y-0.5 hover:shadow-lg hover:shadow-black/30`}
                >
                  <div className="flex items-start justify-between mb-2">
                    <div className="flex items-center gap-2">
                      <OsIcon os={node.os_name} className="size-5" />
                      <span className="font-semibold text-zinc-100">{node.hostname}</span>
                    </div>
                    <span className={`w-2.5 h-2.5 rounded-full mt-1 ${STATUS_DOT[node.status] ?? STATUS_DOT.offline}`} title={t(STATUS_LABEL[node.status] ?? STATUS_LABEL.offline)} />
                  </div>
                  <div className="text-xs text-zinc-400 space-y-1">
                    <div>{node.os_name}</div>
                    {!!node.current_users?.length && <div>{t("nodes.currentUsers")}: {node.current_users.map((u) => u.user).join(", ")}</div>}
                    <TagChips tags={node.tags} />
                    <div className="flex justify-between">
                      <span className={node.agent_outdated && node.agent_latest ? "text-amber-500" : undefined}
                        title={node.agent_outdated && node.agent_latest ? t("nodes.agentUpdateAvailable", { version: node.agent_latest }) : undefined}>
                        {t("nodes.agentVersionShort", { version: node.agent_version || "-" })}
                      </span>
                      <span>{formatLastSeen(node.last_seen, t)}</span>
                    </div>
                  </div>
                  {node.health_status && node.health_status !== "healthy" && (
                    <HealthBadge status={node.health_status} count={node.alert_count} />
                  )}
                  <NodeRemovalStatus nodeId={node.node_id} state={node.removal_state} onChanged={fetchNodes} />
                </div>
              );
            })}
            {filteredNodes.length === 0 && (
              <div className="col-span-full text-center py-8 text-zinc-500">
                {search ? t("nodes.noNodes") : statusFilter ? t(`fleetTree.noneWithStatus.${statusFilter}`) : scopeLabel ? t("fleetTree.emptyBranch") : t("nodes.noNodesYet")}
              </div>
            )}
          </div>
        ) : (
        <div className="space-y-3">
        <BulkActionsBar nodeIds={selectedIds} allMatching={allSelected && filteredNodes.length > 1}
          onDone={fetchNodes} onClear={() => setSelected(new Set())} />
        <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-10">
                  <input type="checkbox" checked={allSelected} onChange={toggleAll}
                    ref={(el) => { if (el) el.indeterminate = selectedIds.length > 0 && !allSelected; }}
                    aria-label={t("nodes.bulk.selectAll", { count: filteredNodes.length })} title={t("nodes.bulk.selectAll", { count: filteredNodes.length })} />
                </TableHead>
                <SortHeader order={order} onSort={sortBy} sort="status" label={t("common.status")} />
                <SortHeader order={order} onSort={sortBy} sort="name" label={t("nodes.hostname")} />
                <SortHeader order={order} onSort={sortBy} sort="os" label={t("nodes.os")} className="hidden md:table-cell" />
                <SortHeader order={order} onSort={sortBy} sort="agent" label={t("nodes.agent")} className="hidden lg:table-cell" />
                <SortHeader order={order} onSort={sortBy} sort="last_seen" label={t("nodes.lastSeen")} />
              </TableRow>
            </TableHeader>
            <TableBody>
              {filteredNodes.map((node) => (
                <TableRow key={node.id} data-state={selected.has(node.id) ? "selected" : undefined}>
                  <TableCell className="w-10">
                    <input type="checkbox" checked={selected.has(node.id)} onChange={() => toggle(node.id)}
                      aria-label={t("nodes.bulk.selectNode", { name: node.hostname })} />
                  </TableCell>
                  <TableCell>
                    <StatusBadge variant={STATUS_VARIANT[node.status] ?? STATUS_VARIANT.offline} dot>
                      {t(STATUS_LABEL[node.status] ?? STATUS_LABEL.offline)}
                    </StatusBadge>
                  </TableCell>
                  <TableCell>
                    <Link
                      href={`/nodes/${node.id}`}
                      className="font-medium text-primary hover:underline"
                    >
                      {node.hostname}
                    </Link>
                    {!!node.current_users?.length && <div className="text-xs text-muted-foreground">{t("nodes.currentUsers")}: {node.current_users.map((u) => u.user).join(", ")}</div>}
                    <HealthBadge status={node.health_status} count={node.alert_count} />
                    <NodeRemovalStatus nodeId={node.node_id} state={node.removal_state} onChanged={fetchNodes} />
                    <TagChips tags={node.tags} className="mt-1 flex" />
                  </TableCell>
                  <TableCell className="hidden md:table-cell text-muted-foreground">
                    {node.os_name}
                  </TableCell>
                  <TableCell className="hidden lg:table-cell text-muted-foreground">
                    {node.agent_outdated && node.agent_latest
                      ? <span className="text-amber-500" title={t("nodes.agentUpdateAvailable", { version: node.agent_latest })}>{node.agent_version || "-"}</span>
                      : node.agent_version || "-"}
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {formatLastSeen(node.last_seen, t)}
                  </TableCell>
                </TableRow>
              ))}

              {filteredNodes.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="py-8 text-center text-muted-foreground">
                    {search ? t("nodes.noNodes") : statusFilter ? t(`fleetTree.noneWithStatus.${statusFilter}`) : scopeLabel ? t("fleetTree.emptyBranch") : t("nodes.noNodesYet")}
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
        </Table>
        </div>
        )}
    </StandardPage>
  );
}
