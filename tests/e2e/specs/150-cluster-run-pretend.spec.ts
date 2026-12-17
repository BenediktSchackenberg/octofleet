import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

// A pretend run of a 2-node file server cluster whose role prefers node 1: the plan (node 2 first, the preferred owner
// last, with the reason) is shown before it starts; the agents are simulated through the agent API with fixture reports
// (invented names); the run page shows every node, step, check and value, the decision, the planned order, a would-stop
// and the text to copy; the node page links to the run. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster run: pretend run from the plan to its page (${scheme})`, async ({ page, request, context }) => {
  const tag = `${scheme}-${Date.now()}`;
  const name = `E2E-FSCLU-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2] = ['a', 'b'].map((x) => `e2e-fs${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const parts = {
    nodes: { ok: true, ms: 8, items: [{ name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 0, stateName: 'Up' }] },
    roles: { ok: true, ms: 12, items: [
      { name: 'FS-DATA', type: 100, typeName: 'File server', isCore: false, state: 0, stateName: 'Online', ownerNode: n1,
        preferredOwners: [n1, n2], resources: [] }] },
  };
  for (const hostname of [n1, n2]) {
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 2, local: local(),
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  const nodeId = (await (await request.get(`${API_URL}/api/v1/nodes/${n1}`, { headers })).json()).id as string;

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);

  // the cluster page: no run yet; the plan before it starts
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('cluster-runs');
  await expect(section.getByTestId('cluster-runs-none')).toBeVisible();
  await section.getByTestId('cluster-run-pretend').click();
  const planPanel = section.getByTestId('cluster-run-plan');
  await expect(planPanel).toContainText('Nothing is drained, paused, put into maintenance, installed or restarted');
  const order = planPanel.getByTestId('cluster-run-order').getByRole('row');
  await expect(order.nth(1)).toContainText(n2);
  await expect(order.nth(2)).toContainText(n1);
  await expect(order.nth(2)).toContainText('first preferred owner of 1 role(s) (FS-DATA)');
  await expect(order.nth(1).getByTestId('cluster-run-capacity')).toContainText(`${n2}: 0 running VM(s), 0.0 GB fit`);
  await expect(planPanel.getByTestId('cluster-run-refusals')).toHaveCount(0);
  await planPanel.screenshot({ path: `screenshots/cluster-run-plan-${scheme}.png` });
  await planPanel.getByTestId('cluster-run-start').click();
  await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));
  const runId = page.url().split('/').pop()!;
  await expect(page.getByTestId('cluster-run-pretend-line')).toContainText('Nothing on the cluster was changed');
  await expect(page.locator('nav').filter({ hasText: 'Runs' }).last()).toContainText(/Runs\s*Run$/);

  // the agents answer, one node at a time (node 2 first: it would go through; node 1: a would-stop)
  await answer(request, n2, false);
  await answer(request, n1, true);

  await expect(page.getByRole('heading', { level: 1 })).toContainText('would stop', { timeout: 15_000 });
  await expect(page.getByTestId('cluster-run-would-stop')).toContainText(`A real run would stop at ${n1}, step Checks: a fixture check failed`);
  const orderRows = page.getByTestId('cluster-run-plan-order').getByRole('row');
  await expect(orderRows.nth(1)).toContainText('would go through');
  await expect(orderRows.nth(2)).toContainText('would stop');
  await expect(page.getByTestId('cluster-run-stop')).toHaveCount(0);   // ended: nothing to stop

  const first = page.getByTestId('cluster-run-node-1');
  await expect(first).toContainText(`${n2} (1 of 2)`);
  await expect(first.getByTestId('cluster-run-node-cost')).toContainText('agent CPU 20 ms');
  const drain = first.getByTestId('cluster-run-step-drain');
  await expect(drain).toContainText('would do');
  await expect(drain).toContainText(`Suspend-ClusterNode -Name '${n2}' -Drain -Wait`);
  await expect(drain).toContainText(`File server FS-DATA would move to ${n1}`);
  const checks = first.getByTestId('cluster-run-step-precheck').getByTestId('cluster-run-checks');
  await expect(checks).toContainText('Every node is Up');
  await expect(checks).toContainText('2 of 2 Up');
  await expect(checks.getByTestId('cluster-run-check-expected').first()).toContainText('Expected: every node Up');
  // the server's capacity check joins the drain step
  await expect(drain.getByTestId('cluster-run-checks')).toContainText('checked by the server');
  const second = page.getByTestId('cluster-run-node-2');
  await expect(second.getByTestId('cluster-run-step-precheck')).toContainText('would stop');
  await expect(second.getByTestId('cluster-run-step-drain')).toContainText('not reached');
  // a failed check is red, an OK one green - not the text colour
  const textColor = await page.locator('body').evaluate((el) => getComputedStyle(el).color);
  const failed = second.getByTestId('cluster-run-checks').getByText('Failed');
  expect(await failed.evaluate((el) => getComputedStyle(el).color)).not.toBe(textColor);
  await page.screenshot({ path: `screenshots/cluster-run-page-${scheme}.png`, fullPage: true });

  // the timeline, paged; the text to compare with one's own scripts
  await page.getByTestId('cluster-run-timeline').getByText(/Show all \d+ entries/).click();
  await expect(page.getByTestId('cluster-run-timeline').getByRole('row').filter({ hasText: /read in 640 ms, agent CPU 20 ms/ })).toHaveCount(2);
  await page.getByTestId('cluster-run-copy').click();
  await expect(page.getByText('The run is in the clipboard as text')).toBeVisible();
  const text = await page.evaluate(() => navigator.clipboard.readText());
  expect(text).toContain('read-only: nothing on the cluster was changed');
  expect(text).toContain(`Suspend-ClusterNode -Name '${n2}' -Drain -Wait`);
  const download = page.waitForEvent('download');
  await page.getByTestId('cluster-run-diagnostics').click();
  expect((await download).suggestedFilename()).toBe(`cluster-run-${runId}.json`);

  // the cluster page lists it; the node page links to it
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('cluster-runs-table').getByRole('row').nth(1)).toContainText('Pretend run · finished · would stop');
  await page.goto(`/clusters/${clusterId}/runs`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('cluster-runs-page').getByRole('row')).toHaveCount(2);
  await expect(page.getByTestId('cluster-runs-page').getByRole('link', { name: name })).toBeVisible();
  await page.goto(`/nodes/${nodeId}`, { waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('node-cluster-run');
  await expect(line).toContainText(`Cluster run of ${name}`);
  await expect(line.getByRole('link')).toHaveAttribute('href', `/clusters/${clusterId}/runs/${runId}`);
});
}

// A viewer reads runs but has no "Pretend run" button; a cluster with Windows CAU configured shows why it is refused.
test('cluster run: viewer without the button, CAU configured refused in the plan', async ({ page, request }) => {
  const tag = `cau-${Date.now()}`;
  const name = `E2E-CAU-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2] = ['a', 'b'].map((x) => `e2e-cau${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const parts = {
    nodes: { ok: true, ms: 8, items: [{ name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 0, stateName: 'Up' }] },
    roles: { ok: true, ms: 12, items: [
      { name: 'CAUclu1', type: 117, typeName: 'Cluster-aware updating', isCore: false, state: 0, stateName: 'Online', ownerNode: n1,
        preferredOwners: [], resources: [] }] },
  };
  for (const hostname of [n1, n2]) {
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 2, local: local(),
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  await page.getByTestId('cluster-run-pretend').click();
  await expect(page.getByTestId('cluster-run-refusals')).toContainText('Windows Cluster-Aware Updating is configured on this cluster (CAUclu1)');
  await expect(page.getByTestId('cluster-run-start')).toBeDisabled();

  // a viewer (inventory:read, no clusters:run): the section, no button
  const username = `e2e-viewer-crun-${Date.now()}`;
  const password = `Viewer-${Date.now()}-x9!`;
  const created = await request.post(`${API_URL}/api/v1/users`, { headers, data: { username, password } });
  expect(created.ok()).toBeTruthy();
  const uid = (await created.json()).id;
  expect((await request.post(`${API_URL}/api/v1/users/${uid}/roles/viewer`, { headers })).ok()).toBeTruthy();
  await page.evaluate(() => localStorage.clear());
  await page.goto('/login');
  await page.locator('input[type="text"], input[name="username"]').first().fill(username);
  await page.locator('input[type="password"], input[name="password"]').first().fill(password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 15000 });
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('cluster-runs-none')).toBeVisible();
  await expect(page.getByTestId('cluster-runs')).toBeVisible();
  await expect(page.getByTestId('cluster-run-pretend')).toHaveCount(0);
});

/** The node's own values as the agent sends them (cluster.local): 64 GB free, no VM (a file server cluster) */
function local() {
  return { readAt: new Date().toISOString(), totalMb: 131072, freeMb: 65536, vms: [], policy: { locked: false, reason: 'full language mode' } };
}

/** The node's agent: takes its cluster_pretend job and answers with a fixture report */
async function answer(request: APIRequestContext, hostname: string, stop: boolean) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  let job: { instanceId: string; commandPayload: string } | undefined;
  await expect.poll(async () => {
    const res = await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers });
    job = ((await res.json()).jobs as { commandType: string; instanceId: string; commandPayload: string }[])
      .find((j) => j.commandType === 'cluster_pretend');
    return !!job;
  }, { timeout: 15_000 }).toBe(true);
  const payload = JSON.parse(job!.commandPayload);
  const other = payload.node === hostname && hostname.includes('fsa') ? hostname.replace('fsa', 'fsb') : hostname.replace('fsb', 'fsa');
  const report = {
    kind: 'cluster_run_report', version: 1, runId: payload.runId, mode: 'pretend', node: hostname, cluster: 'x',
    readAt: new Date().toISOString(), stopStep: stop ? 'precheck' : null, stopReason: stop ? 'a fixture check failed' : null,
    readMs: 640, planMs: 1, cpuMs: 20, partMs: { nodes: 8, roles: 12 }, agentVersion: '0.12.2.0', log: [`checks of ${hostname}`], error: null,
    steps: [
      { step: 'precheck', action: `would check the cluster before touching ${hostname}`, command: null, decision: stop ? 'would_stop' : 'would_do',
        reason: stop ? 'a fixture check failed' : 'every check passed', details: null,
        checks: [{ id: 'nodes_up', label: 'Every node is Up', reads: 'MSCluster_Node.State', value: stop ? '1 of 2 Up' : '2 of 2 Up',
                   expected: 'every node Up', ok: !stop }] },
      { step: 'drain', action: `would drain ${hostname}`, command: `Suspend-ClusterNode -Name '${hostname}' -Drain -Wait`,
        decision: stop ? 'not_reached' : 'would_do', reason: 'roles move to their next preferred owner', checks: [],
        details: [`File server FS-DATA would move to ${other} (preferred owners: ${other}, ${hostname})`] },
    ],
  };
  const iid = job!.instanceId;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${iid}/start`, { headers })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${iid}/result`, { headers, data: {
    success: true, exitCode: 0, stdout: JSON.stringify(report), stderr: '' } })).ok()).toBeTruthy();
}
