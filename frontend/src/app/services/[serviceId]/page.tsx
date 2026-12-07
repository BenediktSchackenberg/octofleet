'use client';
import { apiClient } from "@/lib/api-client";

import { useState, useEffect } from 'react';
import { useParams, useRouter } from 'next/navigation';
import Link from 'next/link';
import { ArrowLeft } from "lucide-react";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n-context";
import { SearchSelect } from "@/components/search-select";
import { useNodePick } from "@/hooks/useNodePick";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";

interface Service {
  id: string;
  name: string;
  description: string;
  class_name: string;
  status: string;
  config_values: Record<string, any>;
  desired_state_version: number;
  available_roles: string[];
  nodes: {
    id: string;
    node_id: string;
    hostname: string;
    role: string;
    status: string;
    health_status: string;
    os_name: string;
  }[];
}

interface LogEntry {
  id: string;
  action: string;
  status: string;
  message: string;
  hostname: string;
  started_at: string;
}



const statusColors: Record<string, string> = {
  provisioning: 'bg-yellow-500/20 text-yellow-400',
  healthy: 'bg-green-500/20 text-green-400',
  degraded: 'bg-orange-500/20 text-orange-400',
  failed: 'bg-red-500/20 text-red-400',
  stopped: 'bg-muted text-foreground',
  pending: 'bg-muted text-foreground',
  active: 'bg-green-500/20 text-green-400',
  draining: 'bg-yellow-500/20 text-yellow-400',
  reconciling: 'bg-blue-500/20 text-blue-400',
};

const healthColors: Record<string, string> = {
  healthy: 'text-green-600',
  unhealthy: 'text-red-400',
  unknown: 'text-muted-foreground',
};

type Translate = (key: string, params?: Record<string, string | number>) => string;

/** Known states are translated, anything else from the server is shown as sent. */
const stateLabel = (t: Translate, state: string) => (state in statusColors ? t(`serviceDetail.states.${state}`) : state);
const healthLabel = (t: Translate, health: string) => (health in healthColors ? t(`serviceDetail.health.${health}`) : health);

export default function ServiceDetailPage() {
  const { t } = useI18n();
  const { confirm, dialog } = useConfirm();
  const { hasPermission } = useAuth();
  // What a service defines runs on its nodes: changing that needs jobs:create too (as the server checks)
  const canRunOnNodes = hasPermission("settings:write") && hasPermission("jobs:create");
  const canEdit = hasPermission("settings:write");
  const params = useParams();
  const router = useRouter();
  const serviceId = params.serviceId as string;
  
  const [service, setService] = useState<Service | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [showAddNodeModal, setShowAddNodeModal] = useState(false);
  const [reconciling, setReconciling] = useState(false);

  useEffect(() => {
    fetchService();
    fetchLogs();
  }, [serviceId]);

  const fetchService = async () => {
    try {
      const res = await apiClient.get<Service>(`/services/${serviceId}`, { showErrorToast: false });
      if (res) {
        setService(res);
      }
    } catch (error) {
      console.error('Failed to fetch service:', error);
    } finally {
      setLoading(false);
    }
  };

  const fetchLogs = async () => {
    try {
      const data = await apiClient.get<{ logs: any[] }>(`/services/${serviceId}/logs?limit=20`, { showErrorToast: false });
      if (data) {
        setLogs(data.logs || []);
      }
    } catch (error) {
      console.error('Failed to fetch logs:', error);
    }
  };

  const handleRemoveNode = async (nodeId: string, node: string) => {
    if (!(await confirm({ title: t('serviceDetail.confirmRemoveNode', { node, name: service?.name ?? '' }),
      confirmLabel: t('serviceDetail.remove'), tone: 'danger', testId: 'service-node-remove-confirm' }))) return;
    
    const res = await apiClient.request(`/services/${serviceId}/nodes/${nodeId}`, { method: 'DELETE', showErrorToast: false });
    if (res.ok) {
      fetchService();
      fetchLogs();
    } else {
      toast.error(t('serviceDetail.removeNodeFailed'), { description: res.error ?? undefined });
    }
  };

  const handleDeleteService = async () => {
    if (!(await confirm({ title: t('serviceDetail.confirmDelete', { name: service?.name ?? '' }), body: t('serviceDetail.confirmDeleteBody'),
      confirmLabel: t('common.delete'), tone: 'danger', testId: 'service-delete-confirm' }))) return;
    
    const res = await apiClient.request(`/services/${serviceId}`, { method: 'DELETE', showErrorToast: false });
    if (res.ok) {
      router.push('/services');
    } else {
      toast.error(t('serviceDetail.deleteFailed'), { description: res.error ?? undefined });
    }
  };

  const handleReconcile = async () => {
    if (service?.nodes.length === 0) {
      toast.error(t('serviceDetail.noNodesToReconcile'));
      return;
    }
    
    setReconciling(true);
    try {
      const res = await apiClient.richPost<{ jobsCreated: number }>(`/services/${serviceId}/reconcile`, {}, { showErrorToast: false });
      
      if (res.data) {
        toast.success(t('serviceDetail.reconcileStarted', { count: res.data.jobsCreated }));
        fetchLogs();
      } else {
        toast.error(t('serviceDetail.reconcileFailed'), { description: res.error ?? undefined });
      }
    } finally {
      setReconciling(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-screen">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-500"></div>
      </div>
    );
  }

  if (!service) {
    return (
      <div className="p-6 text-center">
        <p className="text-muted-foreground">{t("serviceDetail.notFound")}</p>
        <Link href="/services" className="inline-flex items-center gap-1 text-primary hover:underline"><ArrowLeft className="size-4" aria-hidden="true" /><span>{t("serviceDetail.backToServices")}</span></Link>
      </div>
    );
  }

  // the nodes already in the service are not offered again
  const assignedNodeIds = service.nodes.map(n => n.node_id);

  return (
    <div className="p-6">
      {dialog}
      {/* Breadcrumb */}
      <nav className="text-sm text-muted-foreground mb-4">
        <Link href="/services" className="hover:text-blue-400">{t("nav.services")}</Link>
        <span className="mx-2">/</span>
        <span>{service.name}</span>
      </nav>

      {/* Header */}
      <div className="flex justify-between items-start mb-6">
        <div>
          <h1 className="text-2xl font-bold">{service.name}</h1>
          <p className="text-muted-foreground">{service.description || t('serviceDetail.noDescription')}</p>
          <p className="text-muted-foreground text-sm mt-1">{t("serviceDetail.template", { name: service.class_name })}</p>
        </div>
        <div className="flex items-center space-x-3">
          <span className={`px-3 py-1 rounded text-sm font-medium ${statusColors[service.status]}`}>
            {stateLabel(t, service.status)}
          </span>
          {canRunOnNodes && <button
            onClick={handleReconcile}
            disabled={reconciling || service.nodes.length === 0}
            className="px-4 py-2 bg-green-600 text-white rounded hover:bg-green-700 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted disabled:cursor-not-allowed flex items-center"
          >
            {reconciling ? (
              <>
                <svg className="animate-spin -ml-1 mr-2 h-4 w-4 text-white" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4"></circle>
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                </svg>
                {t("serviceDetail.reconciling")}
              </>
            ) : (
              <>
                <svg className="mr-2 h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                </svg>
                {t("serviceDetail.reconcile")}
              </>
            )}
          </button>}
          {canEdit && <button
            onClick={handleDeleteService}
            className="px-3 py-1 text-red-400 border border-red-500/30 rounded hover:bg-red-500/10"
          >
            {t("common.delete")}
          </button>}
        </div>
      </div>

      {/* Stats */}
      <div className="grid grid-cols-3 gap-4 mb-6">
        <div className="bg-card rounded-lg border p-4">
          <p className="text-muted-foreground text-sm">{t("serviceDetail.activeNodes")}</p>
          <p className="text-2xl font-bold">{service.nodes.filter(n => n.status === 'active').length}</p>
        </div>
        <div className="bg-card rounded-lg border p-4">
          <p className="text-muted-foreground text-sm">{t("serviceDetail.configVersion")}</p>
          <p className="text-2xl font-bold">v{service.desired_state_version}</p>
        </div>
        <div className="bg-card rounded-lg border p-4">
          <p className="text-muted-foreground text-sm">{t("serviceDetail.totalNodes")}</p>
          <p className="text-2xl font-bold">{service.nodes.length}</p>
        </div>
      </div>

      {/* Nodes */}
      <div className="bg-card rounded-lg border mb-6">
        <div className="flex justify-between items-center p-4 border-b">
          <h2 className="font-semibold">{t("serviceDetail.assignedNodes")}</h2>
          {canRunOnNodes && <button
            onClick={() => setShowAddNodeModal(true)}
            className="px-3 py-1 bg-blue-600 text-white text-sm rounded hover:bg-blue-700"
          >
            + {t("serviceDetail.addNode")}
          </button>}
        </div>
        {service.nodes.length === 0 ? (
          <div className="p-8 text-center text-muted-foreground">
            {t("serviceDetail.noNodes")}
          </div>
        ) : (
          <table className="w-full">
            <thead className="bg-muted/50">
              <tr>
                <th className="text-left p-3 text-sm font-medium text-muted-foreground">{t("serviceDetail.hostname")}</th>
                <th className="text-left p-3 text-sm font-medium text-muted-foreground">{t("serviceDetail.role")}</th>
                <th className="text-left p-3 text-sm font-medium text-muted-foreground">{t("common.status")}</th>
                <th className="text-left p-3 text-sm font-medium text-muted-foreground">{t("serviceDetail.healthColumn")}</th>
                <th className="text-left p-3 text-sm font-medium text-muted-foreground">{t("serviceDetail.os")}</th>
                <th className="p-3"></th>
              </tr>
            </thead>
            <tbody>
              {service.nodes.map((node) => (
                <tr key={node.id} className="border-t hover:bg-muted/50">
                  <td className="p-3">
                    <Link href={`/nodes/${node.node_id}`} className="text-blue-400 hover:underline">
                      {node.hostname}
                    </Link>
                  </td>
                  <td className="p-3">
                    <span className="px-2 py-0.5 bg-muted rounded text-sm">{node.role}</span>
                  </td>
                  <td className="p-3">
                    <span className={`px-2 py-0.5 rounded text-sm ${statusColors[node.status]}`}>
                      {stateLabel(t, node.status)}
                    </span>
                  </td>
                  <td className="p-3">
                    <span className={healthColors[node.health_status]}>
                      {node.health_status === 'healthy' ? '●' : node.health_status === 'unhealthy' ? '○' : '◌'} {healthLabel(t, node.health_status)}
                    </span>
                  </td>
                  <td className="p-3 text-muted-foreground text-sm">{node.os_name}</td>
                  <td className="p-3 text-right">
                    <button
                      onClick={() => handleRemoveNode(node.node_id, node.hostname)}
                      className="text-red-400 hover:underline text-sm"
                    >
                      {t("serviceDetail.remove")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Reconciliation Log */}
      <div className="bg-card rounded-lg border">
        <div className="p-4 border-b">
          <h2 className="font-semibold">{t("serviceDetail.activityLog")}</h2>
        </div>
        {logs.length === 0 ? (
          <div className="p-8 text-center text-muted-foreground">{t("serviceDetail.noActivity")}</div>
        ) : (
          <div className="divide-y">
            {logs.map((log) => (
              <div key={log.id} className="p-3 flex items-start">
                <span className={`w-2 h-2 rounded-full mt-1.5 mr-3 ${
                  log.status === 'success' ? 'bg-green-500' : log.status === 'failed' ? 'bg-red-500' : 'bg-zinc-500'
                }`}></span>
                <div className="flex-1">
                  <p className="text-sm">
                    <span className="font-medium">{log.action}</span>
                    {log.hostname && <span className="text-muted-foreground"> {t("serviceDetail.onHost", { host: log.hostname })}</span>}
                  </p>
                  <p className="text-xs text-muted-foreground">{log.message}</p>
                </div>
                <span className="text-xs text-muted-foreground">
                  {formatDateTime(log.started_at)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Add Node Modal */}
      {showAddNodeModal && (
        <AddNodeModal
          serviceId={serviceId}
          assignedNodeIds={assignedNodeIds}
          roles={service.available_roles || ['primary']}
          onClose={() => setShowAddNodeModal(false)}
          onAdded={() => {
            setShowAddNodeModal(false);
            fetchService();
            fetchLogs();
          }}
        />
      )}
    </div>
  );
}

function AddNodeModal({
  serviceId,
  assignedNodeIds,
  roles,
  onClose,
  onAdded,
}: {
  serviceId: string;
  assignedNodeIds: string[];
  roles: string[];
  onClose: () => void;
  onAdded: () => void;
}) {
  const { t } = useI18n();
  // the node is chosen by search (/nodes/pick), never from the whole fleet
  const nodePick = useNodePick(true);
  const options = nodePick.options.filter((o) => !assignedNodeIds.includes(o.id));
  const allAssigned = nodePick.total !== null && nodePick.total <= assignedNodeIds.length;
  const [nodeId, setNodeId] = useState('');
  const [role, setRole] = useState(roles[0] || 'primary');
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!nodeId) return;
    setSaving(true);
    
    try {
      const res = await apiClient.richPost(`/services/${serviceId}/nodes`, { nodeId, role }, { showErrorToast: false });
      
      if (res.ok) {
        onAdded();
      } else {
        toast.error(t('serviceDetail.addNodeFailed'), { description: res.error ?? undefined });
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
      <div className="bg-card rounded-lg p-6 w-full max-w-md">
        <h2 className="text-xl font-bold mb-4">{t("serviceDetail.addNodeTitle")}</h2>
        {allAssigned ? (
          <div className="text-center py-8 text-muted-foreground">
            <p>{t("serviceDetail.allAssigned")}</p>
            <button onClick={onClose} className="mt-4 text-blue-400 hover:underline">{t("serviceDetail.close")}</button>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <span className="block text-sm font-medium mb-1">{t("serviceDetail.node")}</span>
              <SearchSelect options={options} value={nodeId || null} label={t("serviceDetail.node")}
                placeholder={t("searchSelect.placeholderNode")} onQuery={nodePick.search} more={nodePick.more}
                emptyText={nodePick.loading ? t("common.loading") : undefined}
                onChange={(id) => { setNodeId(id ?? ""); nodePick.pick(id); }} />
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">{t("serviceDetail.role")}</label>
              <select
                value={role}
                onChange={(e) => setRole(e.target.value)}
                className="w-full border rounded-lg p-2"
              >
                {roles.map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </select>
            </div>
            <div className="flex justify-end space-x-2 pt-4">
              <button type="button" onClick={onClose} className="px-4 py-2 border rounded-lg hover:bg-muted/50">
                {t("common.cancel")}
              </button>
              <button
                type="submit"
                disabled={saving || !nodeId}
                className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted"
              >
                {saving ? t('serviceDetail.adding') : t('serviceDetail.addNode')}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
