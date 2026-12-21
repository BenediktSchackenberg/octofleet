import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone, answerPrompt } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

type Job = { commandType: string; instanceId: string; jobId: string; commandPayload: string };

/** A 2-node file server cluster (no S2D) whose role prefers node 1, agents with run protocol 2, a maintenance window
 *  open now for both nodes (invented names). Returns its id, the node the run takes first, and the windows to delete. */
async function cluster(request: APIRequestContext, tag: string) {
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
                    restartPending: true, restartReasons: ['Windows Update: RebootRequired'], build: '20348.2849' };
    const c = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local,
                inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster: c } } })).ok()).toBeTruthy();
    const id = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id as string;
    const w = await request.post(`${API_URL}/api/v1/maintenance-windows`, { headers, data: {
      name: `e2e-crun-${tag}-${hostname.slice(-1)}`, startTime: '00:00', endTime: '23:59:59', daysOfWeek: [1, 2, 3, 4, 5, 6, 7],
      timezone: 'UTC', targetType: 'node', targetId: id } });
    expect(w.ok()).toBeTruthy();
    windows.push((await w.json()).id);
  }
  return { headers, clusterId, name, first: n2, windows };
}

/** The node's agent: takes its next job of this kind */
async function take(request: APIRequestContext, hostname: string, kind: string): Promise<Job> {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  let job: Job | undefined;
  await expect.poll(async () => {
    const res = await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers });
    job = ((await res.json()).jobs as Job[]).find((j) => j.commandType === kind);
    return !!job;
  }, { timeout: 15_000 }).toBe(true);
  return job!;
}

async function reply(request: APIRequestContext, job: Job, body: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/start`, { headers })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
    success: true, exitCode: 0, stdout: JSON.stringify(body), stderr: '' } })).ok()).toBeTruthy();
}

/** The agent's fresh check before a step (cluster_pretend with `from`) */
async function check(request: APIRequestContext, hostname: string, decision: 'would_do' | 'skip' = 'would_do') {
  const job = await take(request, hostname, 'cluster_pretend');
  const p = JSON.parse(job.commandPayload);
  await reply(request, job, {
    kind: 'cluster_run_report', version: 2, runId: p.runId, mode: 'pretend', node: hostname, from: p.from,
    readAt: new Date().toISOString(), bootedAt: '2026-01-01T00:00:00Z', stopStep: null, stopReason: null,
    readMs: 310, planMs: 1, cpuMs: 9, agentVersion: '0.12.2.0', log: [], error: null,
    // the node's values now: no restart pending (with nothing installed, the restart is skipped)
    local: { readAt: new Date().toISOString(), totalMb: 262144, freeMb: 131072, vms: [],
             policy: { locked: false, reason: 'full language mode' }, build: '20348.2849', restartPending: false },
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
async function act(request: APIRequestContext, hostname: string, result: 'done' | 'failed' = 'done', extra: object = {}) {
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

// A confirmed run: the plan with its options, the fresh check of each changing step on the run page with the command
// and the checks, the click, the record with who clicked and the state before and after, and a step that fails: the
// run stops, the node is left as it is, the manual commands are shown and copyable. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster run: confirmed run, step by step, stops with the manual commands (${scheme})`, async ({ page, request, context }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `${scheme}-${Date.now()}`);
  try {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 1400, height: 1000 });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);

    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const section = page.getByTestId('cluster-runs');
    await expect(section.getByTestId('cluster-run-kill-cluster')).toContainText('Off');
    await section.getByTestId('cluster-run-confirm').click();
    const planPanel = section.getByTestId('cluster-run-plan');
    await expect(planPanel).toContainText('Plan of the confirmed run');
    await expect(planPanel).toContainText('the run waits for your click');
    await expect(planPanel.getByTestId('cluster-run-options')).toContainText('-MaxRetriesPerNode');
    await planPanel.getByTestId('cluster-run-maxRetriesPerNode').fill('1');
    // staged (install first, then the rolling restarts): off by default
    await expect(planPanel.getByTestId('cluster-run-staged')).not.toBeChecked();
    await expect(planPanel.getByTestId('cluster-run-staged-on-fail')).toHaveCount(0);
    await planPanel.screenshot({ path: `screenshots/cluster-run-confirm-plan-${scheme}.png` });
    await planPanel.getByTestId('cluster-run-start').click();
    await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));
    await expect(page.getByTestId('cluster-run-confirm-line')).toBeVisible();

    // drain: the fresh check, then the click
    expect(await check(request, first)).toBe('drain');
    const waiting = page.getByTestId('cluster-run-waiting');
    await expect(waiting).toContainText(`Waiting for you: Drain on ${first}`, { timeout: 15_000 });
    await expect(waiting.getByTestId('cluster-run-waiting-command')).toContainText(`Suspend-ClusterNode -Name '${first}' -Drain -Wait`);
    await expect(waiting.getByTestId('cluster-run-checks')).toContainText('Every other node is Up');
    await page.screenshot({ path: `screenshots/cluster-run-confirm-waiting-${scheme}.png`, fullPage: true });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    await expect(page.getByText(`Drain on ${first} confirmed`)).toBeVisible();
    await act(request, first);
    // storage maintenance: not S2D - skipped without a click; install: nothing waits - skipped after the click
    expect(await check(request, first, 'skip')).toBe('maintenance_on');
    expect(await check(request, first)).toBe('install');
    await expect(waiting).toContainText(`Install updates on ${first}`, { timeout: 15_000 });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    expect(await check(request, first, 'skip')).toBe('maintenance_off');
    expect(await check(request, first)).toBe('resume');
    await expect(waiting).toContainText(`Resume (roles stay where they are) on ${first}`, { timeout: 15_000 });
    await waiting.getByTestId('cluster-run-confirm-step').click();
    await act(request, first, 'failed');

    // stopped: the node is left as it is, the commands to go on by hand
    const stopped = page.getByTestId('cluster-run-stopped');
    await expect(stopped).toContainText(`Stopped at ${first}, step Resume (roles stay where they are)`, { timeout: 15_000 });
    await expect(stopped).toContainText('the node is still Paused after 600 s (fixture)');
    await expect(stopped.getByTestId('cluster-run-manual-continue')).toContainText(`Resume-ClusterNode -Name '${first}' -Failback NoFailBack`);
    await expect(stopped.getByTestId('cluster-run-manual-rollback')).toContainText(`-Failback Immediate`);
    await stopped.getByTestId('cluster-run-manual-continue').getByRole('button').click();
    await expect(page.getByText('The commands are in the clipboard')).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(`Resume-ClusterNode -Name '${first}' -Failback NoFailBack`);
    await expect(page.getByRole('heading', { level: 1 })).toContainText('failed');
    await expect(page.getByTestId('cluster-run-stop')).toHaveCount(0);

    // the record: who clicked, each step's result with the state before and after
    const node = page.getByTestId('cluster-run-node-1');
    await expect(node.getByTestId('cluster-run-done-confirm-drain')).toContainText('Confirmed by');
    await expect(node.getByTestId('cluster-run-done-step_result-drain')).toContainText('done');
    await expect(node.getByTestId('cluster-run-done-step_result-drain').getByTestId('cluster-run-before-after')).toContainText('roles on the node: 1');
    await expect(node.getByTestId('cluster-run-done-step_result-install')).toContainText('skipped');
    await expect(node.getByTestId('cluster-run-done-step_result-drain').getByTestId('cluster-run-drained')).toHaveText('Roles moved off the node (1): Cluster Group');
    await expect(node.getByTestId('cluster-run-done-step_result-resume')).toContainText('failed');
    await expect(node.getByTestId('cluster-run-done-step_result-resume').getByTestId('cluster-run-error-output'))
      .toContainText('resume: the node is not in a state to do this (fixture)');
    await expect(page.getByTestId('cluster-run-plan-order').getByRole('row').nth(1)).toContainText('Resume (roles stay where they are): failed');
    await expect(page.getByTestId('cluster-run-plan-order').getByRole('row').nth(2)).toContainText('not reached');
    // a failed result is red, not the text colour
    const textColor = await page.locator('body').evaluate((el) => getComputedStyle(el).color);
    const failed = node.getByTestId('cluster-run-done-step_result-resume').getByText('failed', { exact: true });
    expect(await failed.evaluate((el) => getComputedStyle(el).color)).not.toBe(textColor);
    await page.screenshot({ path: `screenshots/cluster-run-confirm-stopped-${scheme}.png`, fullPage: true });
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
}

// After the restart: the cluster healthy, then the update check - its values before -> after on the run page; a failed
// check stops the run before the roles move back (they stay where they are), with the commands to compare by hand
test('cluster run: the update check after the restart, its values, a failed check stops before the roles move back', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `upd-${Date.now()}`);
  try {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } });
    expect(started.ok()).toBeTruthy();
    const runId = (await started.json()).id as string;
    const click = async (step: string) => {
      const r = await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/confirm`, { headers, data: { step, position: 1 } });
      expect(r.ok()).toBeTruthy();
    };
    expect(await check(request, first)).toBe('drain');
    await click('drain');
    await act(request, first);
    expect(await check(request, first, 'skip')).toBe('maintenance_on');
    expect(await check(request, first)).toBe('install');
    await click('install');
    expect(await check(request, first, 'skip')).toBe('maintenance_off');
    expect(await check(request, first)).toBe('resume');
    await click('resume');
    expect(await act(request, first)).toBe('resume');
    expect(await act(request, first)).toBe('wait_healthy');
    expect(await act(request, first, 'failed', {
      reason: 'No restart is pending: yes - Windows Update: RebootRequired (expected no); the roles are not moved back, the node is left as it is',
      updateValues: ['build: 20348.2849 -> 20348.2849', 'installed by the run: none (restart only)', 'restart pending: yes',
                     'scan (WSUS https://wsus.example.test:8531): 0 pending, 412 installed, 38.0 s'],
    })).toBe('update_check');

    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    const stopped = page.getByTestId('cluster-run-stopped');
    await expect(stopped).toContainText(`Stopped at ${first}, step Check the updates`);
    await expect(stopped).toContainText('the roles are not moved back');
    const result = page.getByTestId('cluster-run-node-1').getByTestId('cluster-run-done-step_result-update_check');
    await expect(result.getByTestId('cluster-run-update-values')).toContainText('build: 20348.2849 -> 20348.2849');
    await expect(result.getByTestId('cluster-run-update-values')).toContainText('restart pending: yes');
    // the roles were not moved back: the failback is not reached
    await expect(page.getByTestId('cluster-run-plan-order').getByRole('row').nth(1)).toContainText('Check the updates: failed');
    await page.screenshot({ path: 'screenshots/cluster-run-update-check-failed.png', fullPage: true });
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// The kill switches: the cluster's on the cluster page (a reason asked for), shown in the plan as the reason a confirmed
// run may not start, and the global one in Settings -> Failover clusters, shown on every cluster page
test('cluster run: kill switches of the cluster and of all clusters', async ({ page, request }) => {
  const { headers, clusterId, windows } = await cluster(request, `kill-${Date.now()}`);
  try {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const line = page.getByTestId('cluster-run-kill-cluster');
    await line.getByTestId('cluster-run-kill-cluster-on').click();
    await answerPrompt(page, 'cluster-run-kill-cluster-prompt', 'storage alarm (e2e)', 'Turn on the kill switch of this cluster?');
    await expect(page.getByText('Kill switch on')).toBeVisible();
    await expect(line).toHaveAttribute('data-on', 'true');
    await expect(line).toContainText('storage alarm (e2e)');
    await page.getByTestId('cluster-run-confirm').click();
    await expect(page.getByTestId('cluster-run-refusals')).toContainText('A kill switch is on: no run that changes the cluster starts.');
    await expect(page.getByTestId('cluster-run-start')).toBeDisabled();
    await line.getByTestId('cluster-run-kill-cluster-off').click();
    await expect(line).toHaveAttribute('data-on', 'false');

    await page.goto('/settings/failover-clusters', { waitUntil: 'domcontentloaded' });
    const global = page.getByTestId('cluster-run-kill-global');
    await expect(global).toContainText('Kill switch of all clusters');
    await global.getByTestId('cluster-run-kill-global-on').click();
    await answerPrompt(page, 'cluster-run-kill-global-prompt', 'maintenance freeze (e2e)', 'Turn on the kill switch of all clusters?');
    await expect(global).toHaveAttribute('data-on', 'true');
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-kill-global-on')).toContainText('The kill switch of all clusters is on');
  } finally {
    await request.put(`${API_URL}/api/v1/settings/cluster-runs/kill-switch`, { headers, data: { on: false } });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// C8-14 / C8-15 (lab 2026-12-19): after the run's drain the cluster page says its read is older than the run's change;
// the run stopped after its drain holds every install of the cluster, the page says why, and whoever may run clusters
// releases the hold with a reason
test('cluster run: the cluster page says the read is older than the drain, the stopped run holds the installs', async ({ page, request }) => {
  const { headers, clusterId, first, windows } = await cluster(request, `hold-${Date.now()}`);
  try {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } });
    expect(started.ok()).toBeTruthy();
    const runId = (await started.json()).id as string;
    expect(await check(request, first)).toBe('drain');
    expect((await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/confirm`, { headers, data: { step: 'drain', position: 1 } })).ok()).toBeTruthy();
    expect(await act(request, first)).toBe('drain');

    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const age = page.getByTestId('cluster-read-age');
    await expect(age).toHaveAttribute('data-changed', 'true');
    await expect(age).toContainText(/Cluster read as of .+ \(\d+ min ago\)/);
    await expect(age).toContainText(`a cluster run changed the cluster since (Drain of ${first}`);
    await expect(age.getByRole('link')).toHaveAttribute('href', `/clusters/${clusterId}/runs/${runId}`);

    // the run stops after its drain: every install of the cluster is held until a read shows it healthy
    expect((await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers })).ok()).toBeTruthy();
    await page.reload({ waitUntil: 'domcontentloaded' });
    const hold = page.getByTestId('cluster-install-hold');
    await expect(hold).toContainText('Installs held on every node');
    await expect(hold).toContainText(`may have left ${first} changed`);
    await expect(hold.getByTestId('cluster-read-age')).toHaveAttribute('data-changed', 'true');
    await hold.getByTestId('cluster-install-hold-clear').click();
    await answerPrompt(page, 'cluster-hold-clear-prompt', 'NODE checked by hand: Up, storage healthy (e2e)', 'Release the hold of the run?');
    await expect(page.getByText('The run no longer holds the installs')).toBeVisible();
    await expect(page.getByTestId('cluster-install-hold')).toHaveCount(0);
    // the read is still older than the drain: the page keeps saying so
    await expect(page.getByTestId('cluster-read-age')).toHaveAttribute('data-changed', 'true');
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
