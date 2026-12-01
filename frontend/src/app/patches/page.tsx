'use client';

import { useTabParam } from "@/hooks/useTabParam";
import { useState, useEffect } from 'react';
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";
import { useAuth } from "@/lib/auth-context";
import Link from 'next/link';
import {
  Shield, Package, CheckCircle, XCircle, AlertTriangle, Clock,
  Layers, Rocket, BarChart3, RefreshCw, Plus, ChevronRight
} from 'lucide-react';
import { formatLocalDate } from "@/lib/format";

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

export default function PatchesPage() {
  const { hasPermission } = useAuth();
  const canWrite = hasPermission("packages:write");
  const canDeploy = hasPermission("packages:deploy");
  const [tab, setTab] = useTabParam<'catalog' | 'rings' | 'deployments' | 'compliance'>('catalog', ['catalog', 'rings', 'deployments', 'compliance']);
  const [compliance, setCompliance] = useState<ComplianceData|null>(null);
  const [patches, setPatches] = useState<PatchItem[]>([]);
  const [rings, setRings] = useState<Ring[]>([]);
  const [showRingForm, setShowRingForm] = useState(false);
  const [ringForm, setRingForm] = useState({ name: '', description: '', delay_hours: 0, group_ids: [] as string[] });
  const [groups, setGroups] = useState<{id:string;name:string}[]>([]);

  const createRing = async () => {
    try {
      const res = await apiClient.post(`/patches/rings`, { name: ringForm.name, description: ringForm.description, delay_hours: ringForm.delay_hours, sort_order: rings.length + 1, node_group_id: ringForm.group_ids[0] || null }, { showErrorToast: false });
      if (res) { setShowRingForm(false); setRingForm({ name: '', description: '', delay_hours: 0, group_ids: [] }); fetchAll(); }
    } catch (e) { console.error(e); }
  };

  const deleteRing = async (id: string) => {
    if (!confirm('Delete this ring?')) return;
    try {
      await apiClient.delete(`/patches/rings/${id}`, { showErrorToast: false });
      fetchAll();
    } catch (e) { console.error(e); }
  };
  const [deployments, setDeployments] = useState<Deployment[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const { t } = useI18n();
  // ?node=<node_id or UUID> (link from the node page): only the patches still open on that node.
  // Read after mounting like useTabParam; undefined = not read yet, so the catalog loads once.
  const [nodeFilter, setNodeFilter] = useState<string | null | undefined>(undefined);
  useEffect(() => { setNodeFilter(new URLSearchParams(window.location.search).get('node')); }, []);
  const clearNodeFilter = () => {
    const url = new URL(window.location.href);
    url.searchParams.delete('node');
    window.history.replaceState(window.history.state, '', url.toString());
    setNodeFilter(null);
  };

  const getToken = () => localStorage.getItem('token');

  const fetchAll = async () => {
    const token = getToken();
    if (!token) return;
    setLoading(true);
    const headers = { 'Authorization': `Bearer ${token}` };
    try {
      const [compRes, catRes, ringRes, depRes, grpRes] = await Promise.all([
        apiClient.get<ComplianceData>(`/patches/compliance`, { showErrorToast: false }),
        apiClient.get<{ items: PatchItem[] }>(`/patches/catalog?limit=100${search ? `&search=${search}` : ''}${severityFilter ? `&severity=${severityFilter}` : ''}${nodeFilter ? `&node=${encodeURIComponent(nodeFilter)}` : ''}`, { showErrorToast: false }),
        apiClient.get<Ring[]>(`/patches/rings`, { showErrorToast: false }),
        apiClient.get<Deployment[]>(`/patches/deployments?limit=50`, { showErrorToast: false }),
        apiClient.get<{ groups: Array<{ id: string; name: string }> }>(`/groups`, { showErrorToast: false }),
      ]);
      if (compRes) setCompliance(compRes);
      if (catRes) { setPatches(catRes.items || []); }
      if (ringRes) setRings(ringRes as Ring[]);
      if (depRes) setDeployments(depRes as Deployment[]);
      if (grpRes) { setGroups(grpRes.groups || (grpRes as any) || []); }
    } catch (e) { console.error(e); }
    setLoading(false);
  };

  useEffect(() => { if (nodeFilter !== undefined) fetchAll(); }, [search, severityFilter, nodeFilter]);

  const approvePatch = async (id: string) => {
    const token = getToken();
    await apiClient.patch(`/patches/catalog/${id}/approve`, {}, { showErrorToast: false });
    fetchAll();
  };

  const excludePatch = async (id: string) => {
    const token = getToken();
    await apiClient.patch(`/patches/catalog/${id}/exclude`, {}, { showErrorToast: false });
    fetchAll();
  };

  const severityColor = (s: string) => {
    switch(s) {
      case 'critical': return 'text-red-400 bg-red-500/10';
      case 'important': return 'text-orange-400 bg-orange-500/10';
      case 'moderate': return 'text-yellow-400 bg-yellow-500/10';
      default: return 'text-blue-400 bg-blue-500/10';
    }
  };

  const statusColor = (s: string) => {
    switch(s) {
      case 'completed': return 'text-green-400 bg-green-500/10';
      case 'in_progress': return 'text-blue-400 bg-blue-500/10';
      case 'paused': return 'text-yellow-400 bg-yellow-500/10';
      case 'cancelled': return 'text-red-400 bg-red-500/10';
      default: return 'text-muted-foreground bg-muted';
    }
  };

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-foreground flex items-center gap-2">
            <Shield className="h-7 w-7 text-cyan-400" /> Patch Management
          </h1>
          <p className="text-muted-foreground mt-1">{t("patchesPage.subtitle")}</p>
          <p className="text-xs text-muted-foreground mt-1">
            {t("patchesPage.linuxHint")}{' '}
            <Link href="/patches/updates" className="text-cyan-400 hover:text-cyan-300">{t("nav.fleetUpdates")}</Link>
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={fetchAll} className="px-3 py-2 bg-card border border-border rounded-lg hover:bg-muted transition-colors">
            <RefreshCw className="h-4 w-4" />
          </button>
          {canDeploy && (
            <Link href="/patches/deployments/new" className="px-4 py-2 bg-cyan-600 text-white rounded-lg hover:bg-cyan-700 transition-colors flex items-center gap-2">
              <Plus className="h-4 w-4" /> New Deployment
            </Link>
          )}
        </div>
      </div>

      {/* Summary Cards: the first two count catalog updates like the table, the next two node entries (node × update) */}
      {compliance && (
        <div className="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-5 gap-4">
          <div className="bg-card border border-border rounded-xl p-4">
            <div className="flex items-center gap-2 text-muted-foreground text-sm"><Package className="h-4 w-4" /> {t("patchesPage.cards.catalog")}</div>
            <div className="text-2xl font-bold mt-1 text-foreground">{compliance.total_patches}</div>
            <div className="text-xs text-muted-foreground">{t("patchesPage.cards.catalogDetail", { approved: compliance.approved, excluded: compliance.excluded ?? 0 })}</div>
          </div>
          <div className="bg-card border border-border rounded-xl p-4">
            <div className="flex items-center gap-2 text-muted-foreground text-sm"><AlertTriangle className="h-4 w-4" /> {t("patchesPage.cards.awaitingApproval")}</div>
            <div className="text-2xl font-bold mt-1 text-yellow-400">{compliance.awaiting_approval ?? 0}</div>
            <div className="text-xs text-muted-foreground">{t("patchesPage.cards.awaitingApprovalDetail", { required: compliance.required_patches ?? 0 })}</div>
          </div>
          <div className="bg-card border border-border rounded-xl p-4">
            <div className="flex items-center gap-2 text-muted-foreground text-sm"><Clock className="h-4 w-4" /> {t("patchesPage.cards.notInstalled")}</div>
            <div className="text-2xl font-bold mt-1 text-yellow-400">{compliance.pending}</div>
            <div className="text-xs text-muted-foreground">{t("patchesPage.cards.notInstalledDetail", { failed: compliance.failed })}</div>
          </div>
          <div className="bg-card border border-border rounded-xl p-4">
            <div className="flex items-center gap-2 text-muted-foreground text-sm"><BarChart3 className="h-4 w-4" /> {t("patchesPage.cards.compliance")}</div>
            <div className="text-2xl font-bold mt-1 text-green-400">{compliance.compliance_percent}%</div>
            <div className="text-xs text-muted-foreground">{t("patchesPage.cards.complianceDetail", { installed: compliance.installed, notRequired: compliance.not_required ?? 0 })}</div>
            <div className="text-xs text-muted-foreground">MTTP: {compliance.mttp_hours ? `${compliance.mttp_hours}h` : 'N/A'}</div>
          </div>
          <div className="bg-card border border-border rounded-xl p-4">
            <div className="flex items-center gap-2 text-muted-foreground text-sm"><Rocket className="h-4 w-4" /> Active Deployments</div>
            <div className="text-2xl font-bold mt-1 text-cyan-400">{compliance.active_deployments}</div>
          </div>
        </div>
      )}

      {/* Tabs */}
      <div className="flex gap-1 bg-card border border-border rounded-lg p-1">
        {(['catalog','rings','deployments','compliance'] as const).map(t => (
          <button key={t} onClick={() => setTab(t)}
            className={`px-4 py-2 rounded-md text-sm font-medium transition-colors capitalize ${
              tab === t ? 'bg-cyan-600 text-white' : 'text-muted-foreground hover:text-foreground hover:bg-muted'
            }`}>{t}</button>
        ))}
      </div>

      {/* Catalog Tab */}
      {tab === 'catalog' && (
        <div className="space-y-4">
          {nodeFilter && (
            <div className="flex items-center gap-3 text-sm">
              <span className="px-2 py-1 rounded bg-cyan-500/20 text-cyan-400">{t("patchesPage.openOnNode", { node: nodeFilter })}</span>
              <button onClick={clearNodeFilter} className="text-muted-foreground hover:text-foreground underline">{t("patchesPage.showAllPatches")}</button>
            </div>
          )}
          <div className="flex gap-3">
            <input value={search} onChange={e => setSearch(e.target.value)}
              placeholder="Search patches..." className="flex-1 px-3 py-2 bg-card border border-border rounded-lg text-foreground" />
            <select value={severityFilter} onChange={e => setSeverityFilter(e.target.value)}
              className="px-3 py-2 bg-card border border-border rounded-lg text-foreground">
              <option value="">All Severities</option>
              <option value="critical">Critical</option>
              <option value="important">Important</option>
              <option value="moderate">Moderate</option>
              <option value="low">Low</option>
            </select>
          </div>
          <div className="bg-card border border-border rounded-xl overflow-hidden">
            <table className="w-full text-sm">
              <thead><tr className="border-b border-border text-muted-foreground">
                <th className="text-left p-3">KB ID</th><th className="text-left p-3">Title</th>
                <th className="text-left p-3">Severity</th><th className="text-left p-3">Category</th>
                <th className="text-left p-3">{t("patchesPage.approval")}</th>
                <th className="text-left p-3" title={t("patchesPage.nodesHelp")}>{t("patchesPage.nodes")}</th>
                <th className="text-left p-3">Actions</th>
              </tr></thead>
              <tbody>
                {patches.map(p => (
                  <tr key={p.id} className="border-b border-border hover:bg-muted/50">
                    <td className="p-3 font-mono text-xs">{p.kb_id || '-'}</td>
                    <td className="p-3">
                      <Link href={`/patches/catalog?id=${p.id}`} className="text-foreground hover:text-cyan-400">{p.title}</Link>
                    </td>
                    <td className="p-3">{p.severity ? <span className={`px-2 py-0.5 rounded text-xs font-medium ${severityColor(p.severity)}`}>{p.severity}</span> : "-"}</td>
                    <td className="p-3 text-muted-foreground">{p.category}</td>
                    <td className="p-3">
                      {p.is_excluded ? <span className="text-red-400 text-xs">{t("patchesPage.excluded")}</span> :
                       p.is_approved ? <span className="text-green-400 text-xs">{t("patchesPage.approved")}</span> :
                       <span className="text-yellow-400 text-xs">{t("patchesPage.notApproved")}</span>}
                    </td>
                    <td className="p-3 text-xs whitespace-nowrap">
                      {p.nodes && (p.nodes.required + p.nodes.installed + p.nodes.failed + p.nodes.not_required) > 0 ? (
                        <span className="text-muted-foreground">
                          <span className={p.nodes.required > 0 ? 'text-yellow-400' : ''}>{t("patchesPage.nodesRequired", { count: p.nodes.required })}</span>
                          {' · '}{t("patchesPage.nodesInstalled", { count: p.nodes.installed })}
                          {p.nodes.failed > 0 && <>{' · '}<span className="text-red-400">{t("patchesPage.nodesFailed", { count: p.nodes.failed })}</span></>}
                          {p.nodes.not_required > 0 && <>{' · '}{t("patchesPage.nodesNotRequired", { count: p.nodes.not_required })}</>}
                        </span>
                      ) : <span className="text-muted-foreground">{t("patchesPage.noNodes")}</span>}
                    </td>
                    <td className="p-3 flex gap-2">
                      {canWrite && !p.is_approved && !p.is_excluded && (
                        <button onClick={() => approvePatch(p.id)} className="text-xs px-2 py-1 bg-green-600/20 text-green-400 rounded hover:bg-green-600/30">Approve</button>
                      )}
                      {canWrite && !p.is_excluded && (
                        <button onClick={() => excludePatch(p.id)} className="text-xs px-2 py-1 bg-red-600/20 text-red-400 rounded hover:bg-red-600/30">Exclude</button>
                      )}
                    </td>
                  </tr>
                ))}
                {patches.length === 0 && <tr><td colSpan={7} className="p-8 text-center text-muted-foreground">No patches found</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Rings Tab */}
      {tab === 'rings' && (
        <div className="space-y-4">
          {!canWrite ? null : !showRingForm ? (
            <button onClick={() => setShowRingForm(true)} className="flex items-center gap-2 bg-cyan-600 hover:bg-cyan-500 text-white px-4 py-2 rounded-lg text-sm font-medium">
              <Plus className="h-4 w-4" /> New Ring
            </button>
          ) : (
            <div className="bg-card border border-cyan-500/30 rounded-xl p-4 space-y-3">
              <h3 className="text-sm font-semibold text-foreground">Create Patch Ring</h3>
              <div className="grid grid-cols-3 gap-3">
                <input type="text" placeholder="Ring name" value={ringForm.name} onChange={e => setRingForm({...ringForm, name: e.target.value})} className="bg-background border border-border rounded px-3 py-2 text-sm text-foreground" />
                <input type="text" placeholder="Description" value={ringForm.description} onChange={e => setRingForm({...ringForm, description: e.target.value})} className="bg-background border border-border rounded px-3 py-2 text-sm text-foreground" />
                <input type="number" placeholder="Delay (hours)" value={ringForm.delay_hours} onChange={e => setRingForm({...ringForm, delay_hours: parseInt(e.target.value)||0})} className="bg-background border border-border rounded px-3 py-2 text-sm text-foreground" />
              </div>
              <div>
                <label className="text-xs text-muted-foreground mb-1 block">Assign Groups</label>
                <div className="flex flex-wrap gap-2">
                  {groups.map(g => (
                    <button key={g.id} type="button" onClick={() => setRingForm({...ringForm, group_ids: ringForm.group_ids.includes(g.id) ? ringForm.group_ids.filter(x=>x!==g.id) : [...ringForm.group_ids, g.id]})}
                      className={`px-3 py-1 rounded text-xs border ${ringForm.group_ids.includes(g.id) ? 'bg-cyan-500/20 text-cyan-400 border-cyan-500/50' : 'bg-background text-muted-foreground border-border hover:border-cyan-500/30'}`}>
                      {g.name}
                    </button>
                  ))}
                  {groups.length === 0 && <span className="text-xs text-muted-foreground">No groups yet - create one under Fleet → Groups</span>}
                </div>
              </div>
              <div className="flex gap-2">
                <button onClick={createRing} className="bg-cyan-600 hover:bg-cyan-500 text-white px-4 py-2 rounded text-sm">Create</button>
                <button onClick={() => setShowRingForm(false)} className="bg-muted hover:bg-muted/80 text-muted-foreground px-4 py-2 rounded text-sm">Cancel</button>
              </div>
            </div>
          )}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {rings.map(r => (
              <div key={r.id} className="bg-card border border-border rounded-xl p-4">
                <div className="flex items-center gap-2">
                  <Layers className="h-5 w-5 text-cyan-400" />
                  <h3 className="font-semibold text-foreground">{r.name}</h3>
                  <span className="text-xs text-muted-foreground ml-auto">Priority {r.priority}</span>
                </div>
                {r.description && <p className="text-sm text-muted-foreground mt-2">{r.description}</p>}
                {r.node_group_id && <div className="text-xs mt-2"><span className="bg-cyan-500/20 text-cyan-400 px-2 py-0.5 rounded">{groups.find(g=>g.id===r.node_group_id)?.name || 'Group'}</span></div>}
                <div className="text-xs text-muted-foreground mt-2">Delay: {r.delay_hours}h after previous ring</div>
                {canWrite && <button onClick={() => deleteRing(r.id)} className="mt-2 text-xs text-red-400 hover:text-red-300">Delete</button>}
              </div>
            ))}
            {rings.length === 0 && <div className="col-span-3 text-center text-muted-foreground py-8">No rings configured. Create rings to organize patch rollouts.</div>}
          </div>
        </div>
      )}

      {/* Deployments Tab */}
      {tab === 'deployments' && (
        <div className="space-y-4">
          <div className="bg-card border border-border rounded-xl overflow-hidden">
            <table className="w-full text-sm">
              <thead><tr className="border-b border-border text-muted-foreground">
                <th className="text-left p-3">Name</th><th className="text-left p-3">Ring</th>
                <th className="text-left p-3">Status</th><th className="text-left p-3">Reboot Policy</th>
                <th className="text-left p-3">Created</th><th className="text-left p-3"></th>
              </tr></thead>
              <tbody>
                {deployments.map(d => (
                  <tr key={d.id} className="border-b border-border hover:bg-muted/50">
                    <td className="p-3 font-medium text-foreground">{d.name}</td>
                    <td className="p-3 text-muted-foreground">{d.ring_name || '-'}</td>
                    <td className="p-3"><span className={`px-2 py-0.5 rounded text-xs font-medium ${statusColor(d.status)}`}>{d.status}</span></td>
                    <td className="p-3 text-muted-foreground text-xs">{d.reboot_policy}</td>
                    <td className="p-3 text-muted-foreground text-xs">{formatLocalDate(d.created_at)}</td>
                    <td className="p-3">
                      <Link href={`/patches/deployments/${d.id}`} className="text-cyan-400 hover:text-cyan-300">
                        <ChevronRight className="h-4 w-4" />
                      </Link>
                    </td>
                  </tr>
                ))}
                {deployments.length === 0 && <tr><td colSpan={6} className="p-8 text-center text-muted-foreground">No deployments yet</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Compliance Tab */}
      {tab === 'compliance' && compliance && (
        <div className="space-y-4">
          <div className="bg-card border border-border rounded-xl p-6">
            <h3 className="font-semibold text-foreground mb-4">Fleet Compliance Overview</h3>
            <div className="w-full bg-muted rounded-full h-4 mb-4">
              <div className="bg-green-500 h-4 rounded-full transition-all" style={{width: `${compliance.compliance_percent}%`}}></div>
            </div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-center">
              <div><div className="text-2xl font-bold text-green-400">{compliance.installed}</div><div className="text-xs text-muted-foreground">{t("patchesPage.state.installed")}</div></div>
              <div><div className="text-2xl font-bold text-muted-foreground">{compliance.not_required ?? 0}</div><div className="text-xs text-muted-foreground">{t("patchesPage.state.notRequired")}</div></div>
              <div><div className="text-2xl font-bold text-yellow-400">{compliance.pending}</div><div className="text-xs text-muted-foreground">{t("patchesPage.state.notInstalled")}</div></div>
              <div><div className="text-2xl font-bold text-red-400">{compliance.failed}</div><div className="text-xs text-muted-foreground">{t("patchesPage.state.failed")}</div></div>
            </div>
            <p className="text-xs text-muted-foreground mt-4">{t("patchesPage.complianceHelp")}</p>
          </div>
          {compliance.rings.length > 0 && (
            <div className="bg-card border border-border rounded-xl p-6">
              <h3 className="font-semibold text-foreground mb-4">Per-Ring Compliance</h3>
              {compliance.rings.map(r => (
                <div key={r.id} className="flex items-center gap-4 mb-3">
                  <span className="w-24 text-sm text-foreground">{r.name}</span>
                  <div className="flex-1 bg-muted rounded-full h-3">
                    <div className="bg-cyan-500 h-3 rounded-full" style={{width: `${r.total > 0 ? (r.installed/r.total*100) : 0}%`}}></div>
                  </div>
                  <span className="text-xs text-muted-foreground w-16 text-right">{r.total > 0 ? Math.round(r.installed/r.total*100) : 0}%</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
