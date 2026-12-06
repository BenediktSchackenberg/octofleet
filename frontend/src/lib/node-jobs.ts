import { apiClient } from "@/lib/api-client";

export type NodeJobResult = (
  | { status: "success"; output?: string }
  | { status: "failed"; detail?: string; output?: string }
  | { status: "timeout" }
  | { status: "notCreated" }
  /** The server refused the job and said why (e.g. updates that are not approved) */
  | { status: "refused"; detail: string }
) & {
  /** The created job (the popup links to it); missing when no job was created */
  jobId?: string;
};

interface NodeJob {
  name: string;
  commandType: string;
  commandData?: Record<string, unknown>;
}

/**
 * Creates a job for one node and waits until its agent reports the result, polling every 5 s for up
 * to `waitMs` (agents pick up jobs about once a minute). "notCreated" when the job cannot be created,
 * e.g. without the jobs:create permission. `onCreated` is called once the job exists.
 */
export async function runNodeJob(nodeUuid: string, job: NodeJob, waitMs: number,
  onCreated?: (jobId: string) => void): Promise<NodeJobResult> {
  let created: { id?: string } | null;
  try {
    const res = await apiClient.request<{ id?: string }>(`/jobs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: job.name,
        targetType: "device",
        targetId: nodeUuid,
        commandType: job.commandType,
        commandData: job.commandData ?? {},
      }),
      showErrorToast: false,
    });
    // 400/403/409 carry the reason (e.g. updates that are not approved): shown instead of a guess
    if (!res.ok && [400, 403, 409].includes(res.status) && res.error) return { status: "refused", detail: res.error };
    created = res.data;
  } catch {
    return { status: "notCreated" };
  }
  if (!created?.id) return { status: "notCreated" };
  onCreated?.(created.id);

  const deadline = Date.now() + waitMs;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 5_000));
    try {
      const state = await apiClient.get<{ instances?: { status?: string; stderr?: string; stdout?: string }[] }>(
        `/jobs/${created.id}`, { showErrorToast: false });
      const instance = state?.instances?.[0];
      if (instance?.status === "success") return { status: "success", output: instance.stdout || undefined, jobId: created.id };
      if (instance?.status === "failed" || instance?.status === "cancelled") {
        return { status: "failed", detail: instance.stderr || instance.stdout || undefined, output: instance.stdout || undefined,
          jobId: created.id };
      }
    } catch {
      // a failed poll (network, server restart): try again until the deadline
    }
  }
  return { status: "timeout", jobId: created.id };
}
