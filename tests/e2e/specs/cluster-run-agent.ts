import { expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

/** A cluster and its nodes' agents for the cluster run specs: the agents' answers as the real ones send them */
export type Job = { commandType: string; instanceId: string; jobId: string; commandPayload: string };

/** A 2-node file server cluster (no S2D) whose role prefers node 1, agents with run protocol 2, a maintenance window
 *  open now for both nodes (invented names). Returns its id, the node the run takes first, and the windows to delete. */
export async function cluster(request: APIRequestContext, tag: string, options: { window?: 'open' | 'closed'; local?: object } = {}) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const name = `E2E-CONF-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2] = ['a', 'b'].map((x) => `e2e-cf${x}-${tag}`);
  const parts = {
    nodes: { ok: true, ms: 8, items: [{ name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 0, stateName: 'Up' }] },
    roles: { ok: true, ms: 12, items: [
      { name: 'FS-DATA', type: 100, typeName: 'File server', isCore: false, state: 0, stateName: 'Online', ownerNode: n1,
        preferredOwners: [n1, n2], resources: [] }] },
  };
  const windows: string[] = [];
  for (const hostname of [n1, n2]) {
    // run protocol 6; the node's own values (read now, memory free, no VM: the capacity check passes; no Exchange, a
    // normal access point; a restart pending: the node has something to do)
    const local = { readAt: new Date().toISOString(), totalMb: 262144, freeMb: 131072, vms: [],
                    policy: { locked: false, reason: 'full language mode' }, hyperV: false, exchange: false, accessPoint: 1,
                    restartPending: true, restartReasons: ['Windows Update: RebootRequired'], build: '20348.2849',
                    ...options.local };
    const c = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local,
                inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster: c } } })).ok()).toBeTruthy();
    const id = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id as string;
    const w = await request.post(`${API_URL}/api/v1/maintenance-windows`, { headers, data: {
      name: `e2e-crun-${tag}-${hostname.slice(-1)}`, startTime: '00:00', endTime: '23:59:59',
      // closed: open on another day of the week only
      daysOfWeek: options.window === 'closed' ? [((new Date().getUTCDay() + 3) % 7) + 1] : [1, 2, 3, 4, 5, 6, 7],
      timezone: 'UTC', targetType: 'node', targetId: id } });
    expect(w.ok()).toBeTruthy();
    windows.push((await w.json()).id);
  }
  return { headers, clusterId, name, first: n2, windows };
}

/** The node's agent: takes its next job of this kind */
export async function take(request: APIRequestContext, hostname: string, kind: string): Promise<Job> {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  let job: Job | undefined;
  await expect.poll(async () => {
    const res = await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers });
    job = ((await res.json()).jobs as Job[]).find((j) => j.commandType === kind);
    return !!job;
  }, { timeout: 15_000 }).toBe(true);
  return job!;
}

export async function reply(request: APIRequestContext, job: Job, body: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/start`, { headers })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
    success: true, exitCode: 0, stdout: JSON.stringify(body), stderr: '' } })).ok()).toBeTruthy();
}

/** The agent's fresh check before a step (cluster_pretend with `from`); `values`: the node's values that differ */
export async function check(request: APIRequestContext, hostname: string, decision: 'would_do' | 'skip' = 'would_do', values: object = {}) {
  const job = await take(request, hostname, 'cluster_pretend');
  const p = JSON.parse(job.commandPayload);
  await reply(request, job, {
    kind: 'cluster_run_report', version: 2, runId: p.runId, mode: 'pretend', node: hostname, from: p.from,
    readAt: new Date().toISOString(), bootedAt: '2026-01-01T00:00:00Z', stopStep: null, stopReason: null,
    readMs: 310, planMs: 1, cpuMs: 9, agentVersion: '0.12.2.0', log: [], error: null,
    // the node's values now: no restart pending (with nothing installed, the restart is skipped)
    local: { readAt: new Date().toISOString(), totalMb: 262144, freeMb: 131072, vms: [],
             policy: { locked: false, reason: 'full language mode' }, build: '20348.2849', restartPending: false, ...values },
    manualContinue: [`Resume-ClusterNode -Name '${hostname}' -Failback NoFailBack`], manualRollback: [`# nothing to roll back on ${hostname}`],
    // Q1: before the drain the cluster checks of the pretend run come first
    steps: [...(p.from === 'drain' ? [{ step: 'precheck', action: `would check the cluster before touching ${hostname}: 16 checks ok`,
              command: null, decision: 'would_do', reason: 'every check passed', details: null,
              checks: [{ id: 'nodes_up', label: 'Every node is Up', reads: 'MSCluster_Node.State', value: '2 of 2 Up',
                         expected: 'every node Up', ok: true }] }] : []),
            { step: p.from, action: decision === 'skip' ? `nothing to do for ${p.from}` : `would ${p.from} ${hostname}`,
              command: p.from === 'drain' ? `Suspend-ClusterNode -Name '${hostname}' -Drain -Wait -ErrorAction Stop | Out-Null` : null,
              decision, reason: decision === 'skip' ? 'not S2D: no storage maintenance' : 'every check passed', details: null,
              checks: [{ id: 'others_up', label: 'Every other node is Up', reads: 'MSCluster_Node.State', value: '1 of 1 Up',
                         expected: 'every other node Up', ok: true }] }],
  });
  return p.from as string;
}

/** The agent runs the step (cluster_step) and answers with the state before and after */
export async function act(request: APIRequestContext, hostname: string, result: 'done' | 'failed' = 'done', extra: object = {}) {
  const job = await take(request, hostname, 'cluster_step');
  const p = JSON.parse(job.commandPayload);
  const before = { nodes: '2 of 2 Up', rolesOnTarget: 1, readAt: new Date().toISOString() };
  const after = { nodes: '2 of 2 Up', rolesOnTarget: result === 'done' ? 0 : 1, readAt: new Date().toISOString() };
  await reply(request, job, {
    kind: 'cluster_step_result', runId: p.runId, node: hostname, step: p.step, result,
    reason: result === 'done' ? 'no role left on the node' : 'the node is still Paused after 600 s (fixture)',
    command: `${p.step} (fixture)`, exitCode: result === 'done' ? 0 : 1, output: '', checks: [], doneValue: 'ok', before, after,
    error: result === 'done' ? null : `${p.step}: the node is not in a state to do this (fixture)`,
    drained: p.step === 'drain' ? [{ name: 'Cluster Group', type: 1, core: true, state: 0 }] : undefined,
    manualContinue: [`Resume-ClusterNode -Name '${hostname}' -Failback NoFailBack -ErrorAction Stop`],
    manualRollback: [`Resume-ClusterNode -Name '${hostname}' -Failback Immediate -ErrorAction Stop`],
    durationMs: 1800, readMs: 300, cpuMs: 12, agentVersion: '0.12.2.0', log: [], ...extra,
  });
  return p.step as string;
}
