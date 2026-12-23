'use client';

import { useTabParam } from "@/hooks/useTabParam";
import { useState, useEffect, useCallback, useMemo } from 'react';
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { isKblessKey } from "@/lib/update-tables";
import { useAuth } from "@/lib/auth-context";
import Link from 'next/link';
import { toast } from "sonner";
import { BarChart3, Layers, ListChecks, Loader2, Rocket, Shield } from 'lucide-react';
import { formatLocalDate, formatNumber } from "@/lib/format";
import { StandardPage } from "@/components/ui/StandardPage";
import { FactGroup, FactGroups, Section, StateText } from "@/components/ui/facts";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SearchInput } from "@/components/ui/search-input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PatchCatalogBulkBar, type BulkSelection } from "@/components/patch-catalog-bulk";
import { SearchSelect, groupOptions } from "@/components/search-select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { BusyButton } from "@/components/ui/busy-button";

// Two units, as the API names them: patches (catalog KBs, like the table) and node entries (one per node and patch)
interface ComplianceData {
  total_patches: number;
  approved: number;
  excluded: number;
  required_patches: number;
  awaiting_approval: number;
  compliance_percent: number;
  installed: number;
  failed: number;
  pending: number;
  not_required: number;
  mttp_hours: number | null;
  active_deployments: number;
  rings: Array<{ id: string; name: string; total: number; installed: number }>;
}

interface PatchItem {
  id: string; kb_id: string; title: string; severity: string;
  category: string; is_approved: boolean; is_excluded: boolean; created_at: string;
  nodes?: { required: number; installed: number; failed: number; not_required: number };
}

interface Ring {
  id: string; name: string; description: string; priority: number; delay_hours: number;
  node_group_id?: string;
}

interface Deployment {
  id: string; name: string; status: string; ring_name: string; created_at: string;
  reboot_policy: string;
}

/** What withdrawing an approval (or excluding an approved update) stops - the server's dry run */
interface StopCounts { queued_installs: number; with_other_updates: number; running_installs: number; deployments: number }

/** The confirmation of an action that stops queued installations: withdraw approval, or exclude */
interface Confirm { patch: PatchItem; action: "withdraw-approval" | "exclude"; counts: StopCounts | null; error: string | null; busy: boolean }

const TABS = ['catalog', 'rings', 'deployments', 'compliance'] as const;
type Tab = typeof TABS[number];

const SEVERITY_TONE: Record<string, "bad" | "warn" | undefined> = { critical: "bad", important: "warn" };
const DEPLOYMENT_TONE: Record<string, "good" | "bad" | "warn" | undefined> = { completed: "good", cancelled: "bad", paused: "warn" };
const JSON_HEADERS = { "Content-Type": "application/json" };
const PAGE = 100;

export default function PatchesPage() {
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("packages:write");
  const canDeploy = hasPermission("packages:deploy");
  const { t } = useI18n();
  const { confirm: askConfirm, dialog } = useConfirm(); // `confirm` is the patch-action panel's state
  const [tab, setTab] = useTabParam<Tab>('catalog', TABS);
  const [compliance, setCompliance] = useState<ComplianceData|null>(null);
  const [patches, setPatches] = useState<PatchItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  // Selection: ticked rows, or every update that matches the filter (allMatching) minus the unticked ones,
  // so "select all" covers what is not loaded yet. A filter change clears it.
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [allMatching, setAllMatching] = useState(false);
  const [unticked, setUnticked] = useState<Set<string>>(new Set());
  const [rings, setRings] = useState<Ring[]>([]);
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  type GroupRow = { id: string; name: string; parent_id: string | null; color?: string | null };
  const [groups, setGroups] = useState<GroupRow[]>([]);
  const groupChoices = useMemo(() => groupOptions(groups), [groups]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [showRingForm, setShowRingForm] = useState(false);
  const [ringForm, setRingForm] = useState({ name: '', description: '', delay_hours: 0, group_id: '' });
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  // ?node=<node_id or UUID> (link from the node page): only the patches still open on that node.
  // Read after mounting like useTabParam; undefined = not read yet, so the catalog loads once.
  const [nodeFilter, setNodeFilter] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    const read = () => setNodeFilter(new URLSearchParams(window.location.search).get('node'));
    read();
  }, []);
  const clearNodeFilter = () => {
    const url = new URL(window.location.href);
    url.searchParams.delete('node');
    window.history.replaceState(window.history.state, '', url.toString());
    setNodeFilter(null);
  };

  const catalogParams = useCallback((offset: number) => {
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (search) params.set('search', search);
    if (severityFilter) params.set('severity', severityFilter);
    if (nodeFilter) params.set('node', nodeFilter);
    return params;
  }, [search, severityFilter, nodeFilter]);

  const fetchAll = useCallback(async () => {
    try {
      const params = catalogParams(0);
      const [compRes, catRes, ringRes, depRes, grpRes] = await Promise.all([
        apiClient.get<ComplianceData>(`/patches/compliance`, { showErrorToast: false }).catch(() => null),
        apiClient.get<{ items: PatchItem[]; total: number }>(`/patches/catalog?${params}`, { showErrorToast: false }).catch(() => null),
        apiClient.get<Ring[]>(`/patches/rings`, { showErrorToast: false }).catch(() => null),
        apiClient.get<Deployment[]>(`/patches/deployments?limit=50`, { showErrorToast: false }).catch(() => null),
        apiClient.get<{ groups: GroupRow[] }>(`/groups`, { showErrorToast: false }).catch(() => null),
      ]);
      if (compRes) setCompliance(compRes);
      if (catRes) { setPatches(catRes.items || []); setTotal(catRes.total ?? (catRes.items || []).length); }
      if (Array.isArray(ringRes)) setRings(ringRes);
      if (Array.isArray(depRes)) setDeployments(depRes);
      if (grpRes) setGroups(grpRes.groups || []);
    } finally {
      setLoading(false);
    }
  }, [catalogParams]);

  useEffect(() => { if (nodeFilter !== undefined) fetchAll(); }, [fetchAll, nodeFilter]);

  /** The next page of the catalog (limit + offset, never a growing limit) */
  const loadMore = async () => {
    setLoadingMore(true);
    const res = await apiClient.get<{ items: PatchItem[]; total: number }>(`/patches/catalog?${catalogParams(patches.length)}`,
      { showErrorToast: false }).catch(() => null);
    setLoadingMore(false);
    if (!res) return;
    setPatches((prev) => { const seen = new Set(prev.map((p) => p.id)); return [...prev, ...(res.items || []).filter((p) => !seen.has(p.id))]; });
    setTotal(res.total ?? total);
  };

  const clearSelection = useCallback(() => { setSelected(new Set()); setAllMatching(false); setUnticked(new Set()); }, []);
  // the selection belongs to the filter it was made in
  useEffect(() => { clearSelection(); }, [search, severityFilter, nodeFilter, clearSelection]);
  const isSelected = (id: string) => allMatching ? !unticked.has(id) : selected.has(id);
  const selectedCount = allMatching ? Math.max(0, total - unticked.size) : selected.size;
  const pageSelected = patches.length > 0 && patches.every((p) => isSelected(p.id));
  const someSelected = patches.some((p) => isSelected(p.id));
  const flip = (set: Set<string>, id: string) => { const next = new Set(set); if (next.has(id)) next.delete(id); else next.add(id); return next; };
  const toggleRow = (id: string) => allMatching ? setUnticked((u) => flip(u, id)) : setSelected((s) => flip(s, id));
  const togglePage = () => {
    if (allMatching) { clearSelection(); return; }
    setSelected((s) => {
      const next = new Set(s);
      patches.forEach((p) => { if (pageSelected) next.delete(p.id); else next.add(p.id); });
      return next;
    });
  };
  const selectAllMatching = () => { setAllMatching(true); setUnticked(new Set()); setSelected(new Set()); };
  const bulkSelection = (): BulkSelection => allMatching
    ? { filter: { search: search || undefined, severity: severityFilter || undefined, node: nodeFilter || undefined }, except_ids: [...unticked] }
    : { ids: [...selected] };

  const updateName = (p: PatchItem) => (p.kb_id && !isKblessKey(p.kb_id) ? p.kb_id : p.title);

  /** PATCH a catalog action; a toast on failure. Returns the answer, or null when it failed. */
  const catalogAction = async <T,>(patch: PatchItem, action: string, body: object = {}): Promise<T | null> => {
    const res = await apiClient.request<T>(`/patches/catalog/${patch.id}/${action}`, {
      method: "PATCH", body: JSON.stringify(body), headers: JSON_HEADERS, showErrorToast: false });
    if (!res.ok) {
      toast.error(t("patchesPage.actionFailed", { update: updateName(patch) }), { description: res.error ?? undefined });
      return null;
    }
    return (res.data ?? {}) as T;
  };

  const approvePatch = async (patch: PatchItem) => {
    if (await catalogAction(patch, "approve")) toast.success(t("patchesPage.approvedToast", { update: updateName(patch) }));
    fetchAll();
  };

  const excludeUnapproved = async (patch: PatchItem) => {
    if (await catalogAction(patch, "exclude")) toast.success(t("patchesPage.excludedToast", { update: updateName(patch) }));
    fetchAll();
  };

  const withdrawExclusion = async (patch: PatchItem) => {
    const r = await catalogAction<{ entries_waiting?: number }>(patch, "withdraw-exclusion");
    if (r) toast.success(t("patchesPage.exclusionWithdrawn", { update: updateName(patch), count: r.entries_waiting ?? 0 }));
    fetchAll();
  };

  /** Withdraw approval, or exclude an approved update: ask the server what it would stop (dry run), then confirm */
  const askToStop = async (patch: PatchItem, action: Confirm["action"]) => {
    setConfirm({ patch, action, counts: null, error: null, busy: false });
    const res = await apiClient.request<StopCounts>(`/patches/catalog/${patch.id}/${action}`, {
      method: "PATCH", body: JSON.stringify({ dry_run: true }), headers: JSON_HEADERS, showErrorToast: false });
    setConfirm((c) => c && c.patch.id === patch.id
      ? { ...c, counts: res.ok ? res.data : null, error: res.ok ? null : (res.error ?? "") } : c);
  };

  const confirmStop = async () => {
    if (!confirm) return;
    const { patch, action } = confirm;
    setConfirm({ ...confirm, busy: true });
    const r = await catalogAction<StopCounts>(patch, action);
    setConfirm(null);
    if (r) {
      toast.success(t(action === "exclude" ? "patchesPage.excludedToast" : "patchesPage.approvalWithdrawn", { update: updateName(patch) }),
        { description: t("patchesPage.stoppedResult", { count: r.queued_installs ?? 0, running: r.running_installs ?? 0 }) });
    }
    fetchAll();
  };

  const createRing = async () => {
    const res = await apiClient.request(`/patches/rings`, {
      method: "POST", headers: JSON_HEADERS, showErrorToast: false,
      body: JSON.stringify({ name: ringForm.name.trim(), description: ringForm.description, delay_hours: ringForm.delay_hours,
        sort_order: rings.length + 1, node_group_id: ringForm.group_id || null }) });
    if (!res.ok) { toast.error(t("patchesPage.rings.createFailed"), { description: res.error ?? undefined }); return; }
    setShowRingForm(false); setRingForm({ name: '', description: '', delay_hours: 0, group_id: '' }); fetchAll();
  };

  const deleteRing = async (ring: Ring) => {
    if (!(await askConfirm({ title: t("patchesPage.rings.confirmDelete", { name: ring.name }), confirmLabel: t("common.delete"),
      tone: "danger", testId: "ring-delete-confirm" }))) return;
    const res = await apiClient.request(`/patches/rings/${ring.id}`, { method: "DELETE", showErrorToast: false });
    if (!res.ok) toast.error(t("patchesPage.rings.deleteFailed"), { description: res.error ?? undefined });
    fetchAll();
  };

  const select = "rounded-md border border-input bg-background px-3 py-2 text-sm";
  const approval = (p: PatchItem) => p.is_excluded ? <StateText tone="bad">{t("patchesPage.excluded")}</StateText>
    : p.is_approved ? <StateText tone="good">{t("patchesPage.approved")}</StateText>
    : <StateText tone="warn">{t("patchesPage.notApproved")}</StateText>;

  return (
    <StandardPage
      title={t("patchesPage.title")}
      description={t("patchesPage.subtitle")}
      icon={<Shield className="h-6 w-6" />}
      loading={loading}
      actions={canDeploy ? (
        <Button asChild size="sm"><Link href="/patches/deployments/new"><Rocket aria-hidden="true" />{t("patchesPage.newDeployment")}</Link></Button>
      ) : undefined}
    >
      {dialog}
      <div className="space-y-8">
        <p className="text-sm text-muted-foreground">
          {t("patchesPage.linuxHint")}{' '}
          <Link href="/patches/updates" className="text-blue-500 hover:underline">{t("nav.fleetUpdates")}</Link>
        </p>

        {/* The numbers once, as facts: catalog updates (like the table), then node entries (node x update) */}
        {compliance && (
          <Section title={t("patchesPage.facts.summary")} icon={BarChart3}>
          <FactGroups>
            <FactGroup title={t("patchesPage.facts.catalog")} items={[
              [t("patchesPage.facts.updates"), String(compliance.total_patches)],
              [t("patchesPage.approved"), String(compliance.approved)],
              [t("patchesPage.excluded"), String(compliance.excluded ?? 0)],
              [t("patchesPage.cards.awaitingApproval"), (compliance.awaiting_approval ?? 0) > 0
                ? <StateText tone="warn">{t("patchesPage.facts.awaiting", { count: compliance.awaiting_approval, required: compliance.required_patches ?? 0 })}</StateText>
                : t("patchesPage.facts.awaiting", { count: 0, required: compliance.required_patches ?? 0 }),
                t("patchesPage.cards.awaitingApprovalDetail", { required: compliance.required_patches ?? 0 })],
              [t("patchesPage.facts.activeDeployments"), String(compliance.active_deployments)],
            ]} />
            <FactGroup title={t("patchesPage.facts.nodeEntries")} items={[
              [t("patchesPage.cards.compliance"), `${compliance.compliance_percent}%`, t("patchesPage.complianceHelp")],
              [t("patchesPage.state.installed"), String(compliance.installed)],
              [t("patchesPage.state.notRequired"), String(compliance.not_required ?? 0)],
              [t("patchesPage.state.notInstalled"), compliance.pending > 0 ? <StateText tone="warn">{compliance.pending}</StateText> : "0"],
              [t("patchesPage.state.failed"), compliance.failed > 0 ? <StateText tone="bad">{compliance.failed}</StateText> : "0"],
              [t("patchesPage.facts.mttp"), compliance.mttp_hours ? t("patchesPage.facts.hours", { hours: compliance.mttp_hours }) : null, t("patchesPage.facts.mttpHelp")],
            ]} />
          </FactGroups>
          </Section>
        )}

        <Tabs value={tab} onValueChange={setTab}>
          <TabsList variant="line" aria-label={t("patchesPage.tabsLabel")}>
            <TabsTrigger value="catalog"><ListChecks aria-hidden="true" />{t("patchesPage.tabs.catalog")}</TabsTrigger>
            <TabsTrigger value="rings"><Layers aria-hidden="true" />{t("patchesPage.tabs.rings")}<span className="text-muted-foreground">{rings.length}</span></TabsTrigger>
            <TabsTrigger value="deployments"><Rocket aria-hidden="true" />{t("patchesPage.tabs.deployments")}<span className="text-muted-foreground">{deployments.length}</span></TabsTrigger>
            <TabsTrigger value="compliance"><BarChart3 aria-hidden="true" />{t("patchesPage.tabs.compliance")}</TabsTrigger>
          </TabsList>
        </Tabs>

        {tab === 'catalog' && (
          <div className="space-y-4">
            {nodeFilter && (
              <p className="flex items-center gap-3 text-sm">
                <span>{t("patchesPage.openOnNode", { node: nodeFilter })}</span>
                <button onClick={clearNodeFilter} className="text-blue-500 hover:underline">{t("patchesPage.showAllPatches")}</button>
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <SearchInput value={search} onChange={setSearch} label={t("patchesPage.search")} className="w-72" testId="patches-search" />
              <select value={severityFilter} onChange={e => setSeverityFilter(e.target.value)} className={select} aria-label={t("patchesPage.col.severity")}>
                <option value="">{t("patchesPage.allSeverities")}</option>
                {["critical", "important", "moderate", "low"].map((s) => <option key={s} value={s}>{t(`patchesPage.severity.${s}`)}</option>)}
              </select>
            </div>
            {canWrite && (
              <PatchCatalogBulkBar count={selectedCount} allMatching={allMatching && unticked.size === 0} selection={bulkSelection}
                onDone={fetchAll} onClear={clearSelection} />
            )}
            {canWrite && !allMatching && pageSelected && total > patches.length && (
              <p className="text-sm" data-testid="patch-select-all-matching">
                {t("patchesPage.bulk.pageSelected", { count: formatNumber(patches.length) })}{' '}
                <button onClick={selectAllMatching} className="text-blue-500 hover:underline">
                  {t("patchesPage.bulk.selectAllMatching", { count: formatNumber(total) })}
                </button>
              </p>
            )}
            {patches.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("patchesPage.noPatches")}</p>
            ) : (
              <>
              <Table>
                <TableHeader>
                  <TableRow>
                    {canWrite && (
                      <TableHead className="w-8">
                        <input type="checkbox" checked={pageSelected} onChange={togglePage} data-testid="patch-select-page"
                          ref={(el) => { if (el) el.indeterminate = someSelected && !pageSelected; }}
                          aria-label={t("patchesPage.bulk.selectPage", { count: patches.length })} title={t("patchesPage.bulk.selectPage", { count: patches.length })} />
                      </TableHead>
                    )}
                    <TableHead>{t("patchesPage.col.kb")}</TableHead>
                    <TableHead>{t("patchesPage.col.title")}</TableHead>
                    <TableHead>{t("patchesPage.col.severity")}</TableHead>
                    <TableHead>{t("patchesPage.col.category")}</TableHead>
                    <TableHead>{t("patchesPage.approval")}</TableHead>
                    <TableHead title={t("patchesPage.nodesHelp")}>{t("patchesPage.nodes")}</TableHead>
                    {canWrite && <TableHead />}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {patches.map(p => (
                    <TableRow key={p.id} data-testid={`patch-row-${p.kb_id || p.id}`} data-state={isSelected(p.id) ? "selected" : undefined}>
                      {canWrite && (
                        <TableCell>
                          <input type="checkbox" checked={isSelected(p.id)} onChange={() => toggleRow(p.id)}
                            aria-label={t("patchesPage.bulk.selectRow", { update: updateName(p) })} />
                        </TableCell>
                      )}
                      <TableCell className="font-mono text-xs">{p.kb_id && !isKblessKey(p.kb_id) ? p.kb_id : <span className="text-muted-foreground">-</span>}</TableCell>
                      <TableCell className="max-w-md whitespace-normal">
                        <Link href={`/patches/catalog?id=${p.id}`} className="hover:underline">{p.title}</Link>
                      </TableCell>
                      <TableCell>{p.severity ? <StateText tone={SEVERITY_TONE[p.severity]}>{t(`patchesPage.severity.${p.severity}`)}</StateText> : <span className="text-muted-foreground">-</span>}</TableCell>
                      <TableCell className="text-muted-foreground">{p.category}</TableCell>
                      <TableCell>{approval(p)}</TableCell>
                      <TableCell className="text-xs whitespace-nowrap">
                        {p.nodes && (p.nodes.required + p.nodes.installed + p.nodes.failed + p.nodes.not_required) > 0 ? (
                          <span className="text-muted-foreground">
                            {p.nodes.required > 0 ? <StateText tone="warn">{t("patchesPage.nodesRequired", { count: p.nodes.required })}</StateText> : t("patchesPage.nodesRequired", { count: 0 })}
                            {' · '}{t("patchesPage.nodesInstalled", { count: p.nodes.installed })}
                            {p.nodes.failed > 0 && <>{' · '}<StateText tone="bad">{t("patchesPage.nodesFailed", { count: p.nodes.failed })}</StateText></>}
                            {p.nodes.not_required > 0 && <>{' · '}{t("patchesPage.nodesNotRequired", { count: p.nodes.not_required })}</>}
                          </span>
                        ) : <span className="text-muted-foreground">{t("patchesPage.noNodes")}</span>}
                      </TableCell>
                      {canWrite && (
                        <TableCell className="text-right">
                          <div className="flex justify-end gap-2">
                            {!p.is_approved && !p.is_excluded && (
                              <BusyButton size="sm" variant="outline" onAction={() => approvePatch(p)}>{t("patchesPage.approve")}</BusyButton>
                            )}
                            {p.is_approved && !p.is_excluded && (
                              <Button size="sm" variant="outline" onClick={() => askToStop(p, "withdraw-approval")}>{t("patchesPage.withdrawApproval")}</Button>
                            )}
                            {!p.is_excluded && (
                              <Button size="sm" variant="outline" className="text-red-600 dark:text-red-500"
                                onClick={() => p.is_approved ? askToStop(p, "exclude") : excludeUnapproved(p)}>{t("patchesPage.exclude")}</Button>
                            )}
                            {p.is_excluded && (
                              <Button size="sm" variant="outline" onClick={() => withdrawExclusion(p)}>{t("patchesPage.withdrawExclusion")}</Button>
                            )}
                          </div>
                        </TableCell>
                      )}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <div className="flex items-center gap-3 text-sm text-muted-foreground">
                <span data-testid="patch-shown">{t("patchesPage.bulk.shown", { count: formatNumber(patches.length), total: formatNumber(total) })}</span>
                {patches.length < total && (
                  <BusyButton size="sm" variant="outline" onAction={loadMore} disabled={loadingMore}>
                    {loadingMore && <Loader2 className="animate-spin" aria-hidden="true" />}{t("patchesPage.bulk.loadMore")}
                  </BusyButton>
                )}
              </div>
              </>
            )}
          </div>
        )}

        {tab === 'rings' && (
          <div className="space-y-4">
            <p className="text-sm text-muted-foreground">{t("patchesPage.rings.text")}</p>
            {canWrite && <Button size="sm" variant="outline" onClick={() => setShowRingForm(true)}>{t("patchesPage.rings.new")}</Button>}
            {rings.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("patchesPage.rings.none")}</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("patchesPage.rings.name")}</TableHead>
                    <TableHead>{t("patchesPage.rings.group")}</TableHead>
                    <TableHead>{t("patchesPage.rings.delay")}</TableHead>
                    <TableHead>{t("patchesPage.rings.priority")}</TableHead>
                    {canWrite && <TableHead />}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rings.map(r => (
                    <TableRow key={r.id}>
                      <TableCell className="whitespace-normal">
                        <div className="font-medium">{r.name}</div>
                        {r.description && <div className="text-xs text-muted-foreground">{r.description}</div>}
                      </TableCell>
                      <TableCell>{r.node_group_id
                        ? (groups.find(g => g.id === r.node_group_id)?.name ?? <span className="text-muted-foreground">-</span>)
                        : <span className="text-muted-foreground">{t("patchesPage.rings.noGroup")}</span>}</TableCell>
                      <TableCell>{t("patchesPage.facts.hours", { hours: r.delay_hours ?? 0 })}</TableCell>
                      <TableCell>{r.priority}</TableCell>
                      {canWrite && <TableCell className="text-right"><BusyButton size="sm" variant="outline" onAction={() => deleteRing(r)}>{t("common.delete")}</BusyButton></TableCell>}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        )}

        {tab === 'deployments' && (
          deployments.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("patchesPage.deployments.none")}</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("patchesPage.deployments.name")}</TableHead>
                  <TableHead>{t("patchesPage.deployments.ring")}</TableHead>
                  <TableHead>{t("patchesPage.deployments.status")}</TableHead>
                  <TableHead>{t("patchesPage.deployments.reboot")}</TableHead>
                  <TableHead>{t("patchesPage.deployments.created")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {deployments.map(d => (
                  <TableRow key={d.id}>
                    <TableCell className="font-medium"><Link href={`/patches/deployments/${d.id}`} className="hover:underline">{d.name}</Link></TableCell>
                    <TableCell className="text-muted-foreground">{d.ring_name || '-'}</TableCell>
                    <TableCell><StateText tone={DEPLOYMENT_TONE[d.status]}>{d.status}</StateText></TableCell>
                    <TableCell className="text-muted-foreground text-xs">{d.reboot_policy}</TableCell>
                    <TableCell className="text-muted-foreground text-xs">{formatLocalDate(d.created_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )
        )}

        {tab === 'compliance' && (
          <div className="space-y-4">
            <p className="max-w-3xl text-sm text-muted-foreground">{t("patchesPage.complianceHelp")}</p>
            {!compliance || compliance.rings.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t("patchesPage.rings.noCompliance")}</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("patchesPage.rings.name")}</TableHead>
                    <TableHead>{t("patchesPage.state.installed")}</TableHead>
                    <TableHead>{t("patchesPage.cards.compliance")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {compliance.rings.map(r => (
                    <TableRow key={r.id}>
                      <TableCell className="font-medium">{r.name}</TableCell>
                      <TableCell>{r.installed} / {r.total}</TableCell>
                      <TableCell>{r.total > 0 ? Math.round(r.installed / r.total * 100) : 0}%</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        )}
      </div>

      {/* Withdraw approval / exclude an approved update: what it stops, from the server's dry run */}
      <Dialog open={!!confirm} onOpenChange={(open) => { if (!open && !confirm?.busy) setConfirm(null); }}>
        <DialogContent data-testid="stop-installs-dialog">
          <DialogHeader>
            <DialogTitle>{confirm && t(confirm.action === "exclude" ? "patchesPage.confirmExcludeTitle" : "patchesPage.confirmWithdrawTitle",
              { update: updateName(confirm.patch) })}</DialogTitle>
            <DialogDescription>{confirm && t(confirm.action === "exclude" ? "patchesPage.confirmExcludeText" : "patchesPage.confirmWithdrawText")}</DialogDescription>
          </DialogHeader>
          {confirm && (confirm.error !== null ? (
            <p className="text-sm text-red-600 dark:text-red-500">{t("patchesPage.countFailed")} {confirm.error}</p>
          ) : !confirm.counts ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{t("patchesPage.counting")}</p>
          ) : (
            <ul className="list-disc space-y-1 pl-5 text-sm" data-testid="stop-installs-counts">
              <li>{confirm.counts.queued_installs > 0
                ? <StateText tone="warn">{t("patchesPage.stopsQueued", { count: confirm.counts.queued_installs })}</StateText>
                : t("patchesPage.stopsNone")}</li>
              {confirm.counts.with_other_updates > 0 && <li>{t("patchesPage.stopsWithOthers", { count: confirm.counts.with_other_updates })}</li>}
              {confirm.counts.running_installs > 0 && <li>{t("patchesPage.runningFinish", { count: confirm.counts.running_installs })}</li>}
            </ul>
          ))}
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(null)} disabled={confirm?.busy}>{t("common.cancel")}</Button>
            <Button variant="destructive" onClick={confirmStop} disabled={!confirm || confirm.busy || (!confirm.counts && confirm.error === null)}>
              {confirm?.busy && <Loader2 className="animate-spin" aria-hidden="true" />}
              {confirm && t(confirm.action === "exclude" ? "patchesPage.exclude" : "patchesPage.withdrawApproval")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* New deployment ring */}
      <Dialog open={showRingForm} onOpenChange={setShowRingForm}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("patchesPage.rings.newTitle")}</DialogTitle>
            <DialogDescription>{t("patchesPage.rings.text")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <label className="block space-y-1 text-sm"><span>{t("patchesPage.rings.name")}</span>
              <Input value={ringForm.name} onChange={e => setRingForm({ ...ringForm, name: e.target.value })} /></label>
            <label className="block space-y-1 text-sm"><span>{t("patchesPage.rings.description")}</span>
              <Input value={ringForm.description} onChange={e => setRingForm({ ...ringForm, description: e.target.value })} /></label>
            <label className="block space-y-1 text-sm"><span>{t("patchesPage.rings.delay")}</span>
              <Input type="number" min={0} value={ringForm.delay_hours} onChange={e => setRingForm({ ...ringForm, delay_hours: parseInt(e.target.value) || 0 })} /></label>
            <div className="space-y-1 text-sm"><span>{t("patchesPage.rings.group")}</span>
              <SearchSelect options={groupChoices} value={ringForm.group_id || null} onChange={id => setRingForm({ ...ringForm, group_id: id ?? "" })}
                label={t("patchesPage.rings.group")} placeholder={t("searchSelect.placeholderGroupOr", { none: t("patchesPage.rings.noGroup") })}
                emptyText={loading ? t("common.loading") : undefined} /></div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowRingForm(false)}>{t("common.cancel")}</Button>
            <BusyButton onAction={createRing} disabled={!ringForm.name.trim()}>{t("patchesPage.rings.create")}</BusyButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </StandardPage>
  );
}
