"use client";
import { apiClient } from "@/lib/api-client";
import { useI18n } from "@/lib/i18n-context";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { LoadingSpinner } from "@/components/ui-components";
import { formatDateTime } from "@/lib/format";
import { JsonDetails, parseJsonValue } from "@/components/JsonDetails";
import { DecodedPowerShell } from "@/components/decoded-powershell";



interface JobInstance {
  id: string;
  nodeId: string;
  status: string;
  queuedAt: string;
  startedAt: string | null;
  completedAt: string | null;
  exitCode: number | null;
  stdout: string | null;
  stderr: string | null;
  errorMessage: string | null;
  durationMs: number | null;
  attempt: number;
}

interface JobDetail {
  id: string;
  name: string;
  description: string;
  targetType: string;
  targetId: string;
  targetTag: string | null;
  commandType: string;
  commandData: unknown;
  priority: number;
  scheduledAt: string | null;
  expiresAt: string | null;
  createdBy: string;
  createdAt: string;
  timeoutSeconds: number;
  instances: JobInstance[];
}

/** Why an instance failed: the error message, else stderr, else the agent's output (last lines) */
function failureReason(instance: JobInstance): string | null {
  const text = [instance.errorMessage, instance.stderr, instance.stdout]
    .map((x) => (x || "").trim()).find((x) => x.length > 0);
  if (!text) return null;
  const lines = text.split("\n");
  return lines.length > 8 ? ["…", ...lines.slice(-8)].join("\n") : text;
}

function StatusBadge({ status }: { status: string }) {
  const { t } = useI18n();
  const colors: Record<string, string> = {
    pending: "bg-yellow-500/20 text-yellow-400 border-yellow-500/30",
    queued: "bg-blue-500/20 text-blue-400 border-blue-500/30",
    running: "bg-purple-500/20 text-purple-400 border-purple-500/30 animate-pulse",
    success: "bg-green-500/20 text-green-400 border-green-500/30",
    failed: "bg-red-500/20 text-red-400 border-red-500/30",
    cancelled: "bg-muted/500/20 text-muted-foreground border-zinc-600/30",
  };

  const icons: Record<string, string> = {
    pending: "⏳",
    queued: "📋",
    running: "⚡",
    success: "✅",
    failed: "❌",
    cancelled: "🚫",
  };

  return (
    <span className={`px-3 py-1 rounded-full text-sm font-medium border ${colors[status] || "bg-muted/500/20 border-zinc-600/30"}`}>
      {icons[status]} {t(`jobsPage.status.${status}`)}
    </span>
  );
}

function CommandTypeBadge({ type }: { type: string }) {
  const { t } = useI18n();
  const labels: Record<string, { label: string; color: string }> = {
    run: { label: t("jobDetail.types.run"), color: "bg-blue-500/20 text-blue-400" },
    script: { label: t("jobDetail.types.script"), color: "bg-purple-500/20 text-purple-400" },
    install_package: { label: t("jobDetail.types.installPackage"), color: "bg-green-500/20 text-green-400" },
    uninstall_package: { label: t("jobDetail.types.uninstallPackage"), color: "bg-red-500/20 text-red-400" },
    inventory: { label: t("jobDetail.types.inventory"), color: "bg-yellow-500/20 text-yellow-400" },
  };

  const config = labels[type] || { label: type, color: "bg-muted/500/20 text-muted-foreground" };

  return (
    <span className={`px-2 py-1 rounded text-xs font-medium ${config.color}`}>
      {config.label}
    </span>
  );
}

function formatDate(dateStr: string | null): string {
  if (!dateStr) return "-";
  return formatDateTime(dateStr, {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatDuration(ms: number | null): string {
  if (!ms) return "-";
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.floor(ms / 60000)}m ${Math.floor((ms % 60000) / 1000)}s`;
}

export default function JobDetailPage() {
  const { t } = useI18n();
  const params = useParams();
  const router = useRouter();
  const jobId = params.id as string;

  const [job, setJob] = useState<JobDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedInstance, setExpandedInstance] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);
  // Instances name the node by its UUID: show the hostname
  const [nodeNames, setNodeNames] = useState<Map<string, string>>(new Map());
  useEffect(() => {
    apiClient.get<{ nodes: { id: string; hostname?: string }[] }>("/nodes", { showErrorToast: false })
      .then((res) => setNodeNames(new Map((res?.nodes ?? []).map((n) => [n.id, n.hostname || n.id]))))
      .catch(() => {});
  }, []);

  useEffect(() => {
    fetchJob();
    // Poll for updates every 5 seconds
    const interval = setInterval(fetchJob, 5000);
    return () => clearInterval(interval);
  }, [jobId]);

  async function fetchJob() {
    try {
      const data = await apiClient.get<Record<string, any>>(`/jobs/${jobId}`, { showErrorToast: false });
      if (!data) {
        setError(t("jobDetail.notFound"));
        return;
      }
      // Map snake_case API response to camelCase
      const mapped = {
        ...data,
        commandType: data.commandType || data.command_type,
        commandData: parseJsonValue(data.commandData ?? data.command_data),
        targetId: data.targetId || data.target_id,
        targetType: data.targetType || data.target_type,
        targetName: data.targetName || data.target_name,
        createdAt: data.createdAt || data.created_at,
        updatedAt: data.updatedAt || data.updated_at,
        scheduledAt: data.scheduledAt || data.scheduled_at,
        expiresAt: data.expiresAt || data.expires_at,
        timeoutSeconds: data.timeoutSeconds || data.timeout_seconds,
        instances: (data.instances || []).map((inst: Record<string, unknown>) => ({
          ...inst,
          jobId: inst.jobId || inst.job_id,
          nodeId: inst.nodeId || inst.node_id,
          exitCode: inst.exitCode ?? inst.exit_code,
          startedAt: inst.startedAt || inst.started_at,
          completedAt: inst.completedAt || inst.completed_at,
          queuedAt: inst.queuedAt || inst.queued_at,
          maxAttempts: inst.maxAttempts || inst.max_attempts,
          errorMessage: inst.errorMessage || inst.error_message,
          durationMs: inst.durationMs || inst.duration_ms,
        })),
      };
      setJob(mapped as unknown as JobDetail);
      setError(null);
    } catch (err) {
      setError(t("jobDetail.connectionFailed"));
    } finally {
      setLoading(false);
    }
  }

  async function retryInstance(instanceId: string) {
    setRetrying(instanceId);
    try {
      const res = await apiClient.post(`/jobs/instances/${instanceId}/retry`, {}, { showErrorToast: false });
      if (res) {
        await fetchJob();
      }
    } finally {
      setRetrying(null);
    }
  }

  async function retryAllFailed() {
    if (!job) return;
    const failedInstances = job.instances.filter((i) => i.status === "failed");
    for (const instance of failedInstances) {
      await retryInstance(instance.id);
    }
  }

  if (loading) {
    return (
      <div className="min-h-screen bg-zinc-950 text-zinc-100 flex items-center justify-center">
        <LoadingSpinner size="lg" />
      </div>
    );
  }

  if (error || !job) {
    return (
      <div className="min-h-screen bg-zinc-950 text-zinc-100 p-6">
        <div className="max-w-4xl mx-auto">
<div className="bg-red-500/10 border border-red-500/30 rounded-lg p-6 text-center">
            <p className="text-red-400">{error || t("jobDetail.notFound")}</p>
          </div>
        </div>
      </div>
    );
  }

  const successCount = job.instances.filter((i) => i.status === "success").length;
  const failedCount = job.instances.filter((i) => i.status === "failed").length;
  const runningCount = job.instances.filter((i) => i.status === "running").length;
  const pendingCount = job.instances.filter((i) => ["pending", "queued"].includes(i.status)).length;

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <div className="max-w-6xl mx-auto p-6">
        {/* Breadcrumb */}
{/* Header */}
        <div className="mb-6">
          <div className="flex items-start justify-between">
            <div>
              <h1 className="text-2xl font-bold flex items-center gap-3">
                {job.name}
                <CommandTypeBadge type={job.commandType} />
              </h1>
              {job.description && (
                <p className="text-zinc-400 mt-1">{job.description}</p>
              )}
            </div>
            {failedCount > 0 && (
              <button
                onClick={retryAllFailed}
                className="px-4 py-2 bg-orange-600 hover:bg-orange-500 text-white rounded-lg text-sm font-medium transition-colors"
              >
                🔄 {t("jobDetail.retryAllFailed", { count: failedCount })}
              </button>
            )}
          </div>
        </div>

        {/* Stats Cards */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
          <div className="bg-zinc-900 rounded-lg p-4 border border-zinc-800">
            <div className="text-3xl font-bold text-green-400">{successCount}</div>
            <div className="text-sm text-zinc-400">{t("jobsPage.status.success")}</div>
          </div>
          <div className="bg-zinc-900 rounded-lg p-4 border border-zinc-800">
            <div className="text-3xl font-bold text-red-400">{failedCount}</div>
            <div className="text-sm text-zinc-400">{t("jobsPage.status.failed")}</div>
          </div>
          <div className="bg-zinc-900 rounded-lg p-4 border border-zinc-800">
            <div className="text-3xl font-bold text-purple-400">{runningCount}</div>
            <div className="text-sm text-zinc-400">{t("jobsPage.status.running")}</div>
          </div>
          <div className="bg-zinc-900 rounded-lg p-4 border border-zinc-800">
            <div className="text-3xl font-bold text-yellow-400">{pendingCount}</div>
            <div className="text-sm text-zinc-400">{t("jobsPage.status.pending")}</div>
          </div>
        </div>

        {/* Job Info */}
        <div className="bg-zinc-900 rounded-lg border border-zinc-800 p-4 mb-6">
          <h2 className="text-lg font-semibold mb-3">{t("jobDetail.details")}</h2>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
            <div>
              <span className="text-zinc-500">{t("jobsPage.columns.created")}:</span>
              <div>{formatDate(job.createdAt)}</div>
            </div>
            <div>
              <span className="text-zinc-500">{t("jobsPage.columns.target")}:</span>
              <div>{job.targetType === "all" ? t("jobsPage.create.targetAll")
                : job.targetType === "device" && nodeNames.has(job.targetId)
                  ? <Link href={`/nodes/${job.targetId}`} className="text-blue-400 hover:text-blue-300">{nodeNames.get(job.targetId)}</Link>
                  : ((job as unknown as { targetName?: string }).targetName || job.targetType)}</div>
            </div>
            <div>
              <span className="text-zinc-500">{t("jobDetail.timeout")}:</span>
              <div>{job.timeoutSeconds}s</div>
            </div>
            <div>
              <span className="text-zinc-500">{t("jobDetail.priority")}:</span>
              <div>{job.priority}</div>
            </div>
          </div>
          {job.commandData !== null && job.commandData !== undefined && (
            <div className="mt-4 pt-4 border-t border-zinc-800">
              <div className="text-zinc-500 text-sm mb-2">{t("jobDetail.commandData")}:</div>
              <JsonDetails value={job.commandData} />
              <DecodedPowerShell command={job.commandData} className="mt-3" />
            </div>
          )}
        </div>

        {/* Instances */}
        <div className="bg-zinc-900 rounded-lg border border-zinc-800">
          <div className="p-4 border-b border-zinc-800">
            <h2 className="text-lg font-semibold">
              {t("jobsPage.detail.instances", { count: job.instances.length })}
            </h2>
          </div>
          <div className="divide-y divide-zinc-800">
            {job.instances.map((instance) => (
              <div key={instance.id} className="p-4">
                <div
                  className="flex items-center justify-between cursor-pointer"
                  onClick={() =>
                    setExpandedInstance(
                      expandedInstance === instance.id ? null : instance.id
                    )
                  }
                >
                  <div className="flex items-center gap-4">
                    <StatusBadge status={instance.status} />
                    <Link
                      href={`/nodes/${instance.nodeId}`}
                      className="font-medium text-blue-400 hover:text-blue-300"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {nodeNames.get(instance.nodeId) || instance.nodeId}
                    </Link>
                    {instance.attempt > 1 && (
                      <span className="text-xs text-zinc-500">
                        {t("jobDetail.attempt", { n: instance.attempt })}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-4">
                    {instance.exitCode !== null && (
                      <span
                        className={`text-sm ${
                          instance.exitCode === 0 ? "text-green-400" : "text-red-400"
                        }`}
                      >
                        {t("jobsPage.detail.exitCode")}: {instance.exitCode}
                      </span>
                    )}
                    <span className="text-sm text-zinc-500">
                      {formatDate(instance.completedAt || instance.startedAt || instance.queuedAt)}
                    </span>
                    {instance.status === "failed" && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          retryInstance(instance.id);
                        }}
                        disabled={retrying === instance.id}
                        className="px-3 py-1 bg-orange-600 hover:bg-orange-500 disabled:bg-orange-800 text-white rounded text-xs font-medium transition-colors"
                      >
                        {retrying === instance.id ? "…" : `🔄 ${t("jobsPage.detail.retry")}`}
                      </button>
                    )}
                    <span className="text-zinc-500">
                      {expandedInstance === instance.id ? "▼" : "▶"}
                    </span>
                  </div>
                </div>

                {instance.status === "failed" && expandedInstance !== instance.id && failureReason(instance) && (
                  <div className="mt-3">
                    <div className="text-sm text-zinc-500 mb-1">{t("jobDetail.failureReason")}:</div>
                    <pre className="bg-red-950/40 border border-red-500/30 rounded p-3 text-xs text-red-300 overflow-x-auto whitespace-pre-wrap">
                      {failureReason(instance)}
                    </pre>
                  </div>
                )}

                {expandedInstance === instance.id && (
                  <div className="mt-4 space-y-3">
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
                      <div>
                        <span className="text-zinc-500">{t("jobDetail.queued")}:</span>
                        <div>{formatDate(instance.queuedAt)}</div>
                      </div>
                      <div>
                        <span className="text-zinc-500">{t("jobDetail.started")}:</span>
                        <div>{formatDate(instance.startedAt)}</div>
                      </div>
                      <div>
                        <span className="text-zinc-500">{t("jobsPage.detail.finished")}:</span>
                        <div>{formatDate(instance.completedAt)}</div>
                      </div>
                      <div>
                        <span className="text-zinc-500">{t("jobDetail.duration")}:</span>
                        <div>{formatDuration(instance.durationMs)}</div>
                      </div>
                    </div>

                    {instance.stdout && (
                      <div>
                        <div className="text-sm text-zinc-500 mb-1">{t("jobDetail.output")}:</div>
                        <pre className="bg-zinc-950 rounded p-3 text-xs text-green-400 overflow-x-auto max-h-64 overflow-y-auto whitespace-pre-wrap">
                          {instance.stdout}
                        </pre>
                      </div>
                    )}

                    {instance.stderr && instance.stderr.trim() && (
                      <div>
                        <div className="text-sm text-zinc-500 mb-1">{t("jobDetail.errors")}:</div>
                        <pre className="bg-zinc-950 rounded p-3 text-xs text-red-400 overflow-x-auto max-h-64 overflow-y-auto whitespace-pre-wrap">
                          {instance.stderr}
                        </pre>
                      </div>
                    )}

                    {instance.errorMessage && (
                      <div>
                        <div className="text-sm text-zinc-500 mb-1">{t("jobDetail.errorMessage")}:</div>
                        <pre className="bg-red-950/50 border border-red-500/30 rounded p-3 text-xs text-red-400 overflow-x-auto">
                          {instance.errorMessage}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}

            {job.instances.length === 0 && (
              <div className="p-8 text-center text-zinc-500">
                {t("jobDetail.noInstances")}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
