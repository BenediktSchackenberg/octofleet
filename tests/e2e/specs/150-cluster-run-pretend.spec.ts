import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

// A pretend run of a 2-node file server cluster whose role runs on node 1: the plan (node 2 first - the least to move -
// with the reason, what the run does with each node, the role types instead of the capacity: no Hyper-V) is shown before
// it starts; the agents are simulated through the agent API with fixture reports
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
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local: local(),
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
  // C6-4: no Hyper-V on the nodes - the reason names no VM
  await expect(order.nth(2)).toContainText('1 role to move (FS-DATA); the least to move first');
  await expect(order.nth(2)).not.toContainText('VM');
  await expect(order.nth(2).getByTestId('cluster-run-kinds')).toContainText('File Server 1');
  await expect(order.nth(1).getByTestId('cluster-run-touch')).toContainText('nothing to install, no restart pending: not touched');
  await expect(order.nth(1).getByTestId('cluster-run-touch')).toContainText('build 20348.2849');
  await expect(planPanel.getByTestId('cluster-run-capacity')).toHaveCount(0);
  await expect(planPanel.getByTestId('cluster-run-nothing')).toContainText('a run would do nothing');
  await expect(planPanel.getByTestId('cluster-run-fixed-order')).toContainText('Order by the rule: the node with the least to move first');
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
  await expect(first.getByTestId('cluster-run-node-cost')).toContainText('agent CPU 20 ms (the read\'s own queries <16 ms)');
  // C5-4: where the read's time goes - each query, costliest first
  const queries = first.getByTestId('cluster-run-node-queries');
  await expect(queries.locator('summary')).toHaveText('Queries of the read (2)');
  await queries.locator('summary').click();
  await expect(queries.getByRole('row').nth(1)).toContainText('MSCluster_Resource');
  await expect(queries.getByRole('row').nth(1)).toContainText('120');
  await expect(queries.getByRole('row').nth(2)).toContainText('MSCluster_Node');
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

// Round 4 (C4-2, C4-3): a node with nothing to install and no restart pending says once "not touched", its steps are
// greyed "skipped - not touched" (never "would drain / would restart"); a read below one Windows CPU tick shows "<16 ms"
for (const scheme of ['light', 'dark'] as const) {
test(`cluster run: a node that is not touched (${scheme})`, async ({ page, request }) => {
  const tag = `nt-${scheme}-${Date.now()}`;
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
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local: local(),
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('cluster-runs');
  await section.getByTestId('cluster-run-pretend').click();
  await section.getByTestId('cluster-run-plan').getByTestId('cluster-run-start').click();
  await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));
  await answer(request, n2, false, true);
  await answer(request, n1, false, true);

  const first = page.getByTestId('cluster-run-node-1');
  await expect(first.getByTestId('cluster-run-node-untouched')).toHaveText('Not touched: nothing to install, no restart pending', { timeout: 15_000 });
  await expect(first.getByTestId('cluster-run-node-cost')).toContainText('in 296 ms, agent CPU <16 ms');
  const drain = first.getByTestId('cluster-run-step-drain');
  await expect(drain).toHaveAttribute('data-untouched', 'true');
  await expect(drain).toContainText('skipped - not touched');
  await expect(drain).not.toContainText('would drain');
  await expect(drain).not.toContainText('Suspend-ClusterNode');
  // said once per node, not on every step
  await expect(first.getByText(/nothing to install/)).toHaveCount(1);
  await expect(first.getByTestId('cluster-run-step-restart')).not.toContainText('would restart');
  // the checks still run and are not greyed
  await expect(first.getByTestId('cluster-run-step-precheck')).not.toHaveAttribute('data-untouched', 'true');
  await expect(first.getByTestId('cluster-run-step-precheck')).toContainText('would do');
  // C5-2: its checks are read, nothing is done to it - never "before touching" (a round 4 agent's line, turned by the server)
  await expect(first.getByTestId('cluster-run-step-precheck')).toContainText('checks only - the node is not touched');
  await expect(first.getByTestId('cluster-run-step-precheck')).not.toContainText('before touching');
  await expect(first.getByTestId('cluster-run-node-queries')).toHaveCount(0);   // a round 4 agent sends no query costs
  // greyed: the muted text colour, not the body's
  const textColor = await page.locator('body').evaluate((el) => getComputedStyle(el).color);
  expect(await drain.evaluate((el) => getComputedStyle(el).color)).not.toBe(textColor);
  await page.getByTestId('cluster-run-timeline').getByText(/Show all \d+ entries/).click();
  await expect(page.getByTestId('cluster-run-timeline').getByRole('row')
    .filter({ hasText: /not touched: nothing to install, no restart pending \(read in 296 ms, agent CPU <16 ms\)/ })).toHaveCount(2);
  // C6-1: the planned order's result column says "not touched" - never the raw key
  const orderRows = page.getByTestId('cluster-run-plan-order').getByRole('row');
  await expect(orderRows.nth(1)).toContainText('not touched');
  // C6-3: the skipped drain and failback list no move - only under a closed "If this node were touched"
  const ifTouched = drain.getByTestId('cluster-run-if-touched');
  await expect(ifTouched).toHaveCount(1);
  await expect(ifTouched).not.toHaveAttribute('open', /.*/);
  await expect(ifTouched.getByText('If this node were touched (not in this run)')).toBeVisible();
  await expect(drain.getByText(/FS-DATA ->/)).toBeHidden();
  await expect(first.getByTestId('cluster-run-step-failback').getByText(/would move back/)).toBeHidden();
  await ifTouched.locator('summary').click();
  await expect(drain.getByText(/FS-DATA ->/)).toBeVisible();
  await page.screenshot({ path: `screenshots/cluster-run-untouched-${scheme}.png`, fullPage: true });
  await ifTouched.locator('summary').click();
  // C6-4: no Hyper-V on the nodes - no "VM" anywhere on the page, in English and in German, nor a raw key; and not in the text
  const runId = page.url().split('/').pop()!;
  for (const lang of ['en', 'de']) {
    await page.addInitScript((l) => localStorage.setItem('locale', l), lang);   // runs after the 'en' one above: wins
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-node-1').getByTestId('cluster-run-node-untouched')).toBeVisible({ timeout: 15_000 });
    await page.getByTestId('cluster-run-timeline').locator('summary').first().click();
    await expect(page.getByTestId('cluster-run-timeline').getByRole('row').nth(1)).toBeVisible();
    const shown = await page.locator('main').innerText();
    expect(shown.match(/\bVMs?\b|virtual machine|virtuelle Maschine|Msvm_/gi), `${lang}: VM wording`).toBeNull();
    expect(shown.match(/clusterRuns\.[a-zA-Z_.]+/g), `${lang}: a raw key`).toBeNull();
  }
  const text = await (await request.get(`${API_URL}/api/v1/cluster-runs/${runId}/text`, { headers })).text();
  expect(text.match(/\bVMs?\b|Msvm_/g)).toBeNull();
  expect(text).toContain('nothing moves: the node is not touched');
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
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local: local(),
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

// C9-2: a cluster where no node has anything to do says so once - in the pretend plan as a line, in the confirmed plan
// as the refusal (round 8 showed both there: "a run would do nothing." and "the run would do nothing.")
test('cluster run: nothing to do is said once in each plan (C9-2)', async ({ page, request }) => {
  const tag = `none-${Date.now()}`;
  const name = `E2E-NONE-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2] = ['a', 'b'].map((x) => `e2e-none${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const parts = {
    nodes: { ok: true, ms: 8, items: [{ name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 0, stateName: 'Up' }] },
    roles: { ok: true, ms: 12, items: [
      { name: 'FS-DATA', type: 100, typeName: 'File server', isCore: false, state: 0, stateName: 'Online', ownerNode: n1,
        preferredOwners: [n1, n2], resources: [] }] },
  };
  for (const hostname of [n1, n2]) {
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local: local(),
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('cluster-runs');
  const plan = section.getByTestId('cluster-run-plan');
  const said = async () => ((await plan.innerText()).match(/would do nothing/g) ?? []).length;

  await section.getByTestId('cluster-run-pretend').click();
  await expect(plan.getByTestId('cluster-run-nothing')).toContainText('a run would do nothing');
  await expect(plan.getByTestId('cluster-run-refusals')).toHaveCount(0);
  expect(await said()).toBe(1);
  await plan.getByRole('button', { name: 'Close' }).click();

  await section.getByTestId('cluster-run-confirm').click();
  await expect(plan.getByTestId('cluster-run-refusals')).toContainText('the run would do nothing');
  await expect(plan.getByTestId('cluster-run-nothing')).toHaveCount(0);
  expect(await said()).toBe(1);
  await expect(plan.getByTestId('cluster-run-start')).toBeDisabled();
  await expect(plan.getByTestId('cluster-run-start-blocked')).toHaveText('Cannot start: there is nothing to do.');
});

// A stop clicked after the run had ended (the page had not read the end yet - its last read is kept here): the page says
// the run had already ended instead of "Stop asked"; the run stays as it ended
test('cluster run: a stop after the run had ended says so', async ({ page, request }) => {
  const tag = `ended-${Date.now()}`;
  const name = `E2E-ENDED-${tag}`;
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
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local: local(),
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'pretend' } });
  expect(started.ok()).toBeTruthy();
  const runId = (await started.json()).id as string;

  // the page's reads of the run keep its first answer (running): it has not seen the end yet when the stop is clicked
  let seen: string | undefined;
  await page.route(new RegExp(`/cluster-runs/${runId}$`), async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    seen ??= await (await route.fetch()).text();
    await route.fulfill({ status: 200, contentType: 'application/json', body: seen });
  });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
  const stopButton = page.getByTestId('cluster-run-stop');
  await expect(stopButton).toBeVisible();

  // both agents answer: the run finishes
  await answer(request, n2, false);
  await answer(request, n1, false);
  await expect.poll(async () => (await (await request.get(`${API_URL}/api/v1/cluster-runs/${runId}`, { headers })).json()).state)
    .toBe('finished');

  await stopButton.click();
  await page.getByTestId('cluster-run-stop-confirm-confirm').click();
  await expect(page.getByText('The run had already ended (finished) - nothing to stop')).toBeVisible();
  await expect(page.getByText('Stop asked', { exact: true })).toHaveCount(0);
  const after = await (await request.get(`${API_URL}/api/v1/cluster-runs/${runId}`, { headers })).json();
  expect([after.state, after.outcome, after.stopRequestedBy ?? null]).toEqual(['finished', 'would_complete', null]);
});

// A Hyper-V cluster: node b runs a VM that is no cluster role. The plan says it goes down with the restart (its stop
// action), it is not counted on the others; ticked, the OK goes with the start and the run page shows it. An admin sets a
// fixed node order, which wins over the rule.
test('cluster run: a VM without role needs an OK, the capacity with its placement, a fixed order', async ({ page, request }) => {
  const tag = `hv-${Date.now()}`;
  const name = `E2E-HVCLU-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2] = ['a', 'b'].map((x) => `e2e-hv${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const parts = {
    nodes: { ok: true, ms: 8, items: [{ name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 0, stateName: 'Up' }] },
    roles: { ok: true, ms: 12, items: [
      { name: 'vm-app-01', type: 111, typeName: 'Virtual Machine', isCore: false, state: 0, stateName: 'Online', ownerNode: n2,
        preferredOwners: [n2, n1], resources: [] },
      { name: 'Cluster Group', type: 1, typeName: 'Cluster', isCore: true, state: 0, stateName: 'Online', ownerNode: n1,
        preferredOwners: [], resources: [] }] },
  };
  // C5-3: b restarts (a restart is pending) - its VM without role needs the OK; a is not touched - its VM is information
  const values: Record<string, ReturnType<typeof local>> = {
    [n1]: local([{ name: 'vm-tool-03', running: true, neededMb: 2048, stopAction: 3, stopActionName: 'save' }]),
    [n2]: { ...local([{ name: 'vm-app-01', running: true, neededMb: 8192, stopAction: 3, stopActionName: 'save' },
                      { name: 'vm-lab-02', running: true, neededMb: 4096, stopAction: 2, stopActionName: 'turn off' }]), restartPending: true },
  };
  for (const hostname of [n1, n2]) {
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 9, local: values[hostname],
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  await page.getByTestId('cluster-run-pretend').click();
  const planPanel = page.getByTestId('cluster-run-plan');
  const order = planPanel.getByTestId('cluster-run-order').getByRole('row');
  // b runs one VM role; a owns the Cluster Group: last
  await expect(order.nth(1)).toContainText(n2);
  await expect(order.nth(2)).toContainText("owns the cluster's core group (Cluster Group): last");
  const capacity = order.nth(1).getByTestId('cluster-run-capacity');
  await expect(capacity).toContainText(`fits on the others - once these VMs have moved: ${n1} keeps 56.0 GB free`);
  await expect(capacity).toContainText('the larger of assigned now and startup memory');
  await expect(capacity).toContainText('down with the restart: vm-lab-02 (stop action: turn off)');
  await capacity.locator('summary').click();
  await expect(capacity.getByTestId('cluster-run-placement')).toContainText(`vm-app-01 (8.0 GB) to ${n1}`);
  const accept = planPanel.getByTestId('cluster-run-accept');
  await expect(accept).toContainText(`VM vm-lab-02 on ${n2} is no cluster role: not moved by the drain - goes down with the restart (stop action: turn off)`);
  await expect(accept.getByRole('checkbox')).toHaveCount(1);
  await expect(accept).not.toContainText('vm-tool-03');
  const notAffected = planPanel.getByTestId('cluster-run-not-affected');
  await expect(notAffected).toContainText(`VM vm-tool-03 on ${n1} is no cluster role - not affected: the node is not restarted (nothing to install, no restart pending)`);
  await expect(notAffected.getByRole('checkbox')).toHaveCount(0);
  await expect(order.nth(2).getByTestId('cluster-run-capacity')).toHaveText('not drained: the node is not touched');
  await accept.getByRole('checkbox').check();

  // a fixed order: a first
  await planPanel.getByTestId('cluster-run-fixed-order-edit').click();
  await planPanel.getByTestId('cluster-run-fixed-order-input').fill(`${n1}, ${n2}`);
  await planPanel.getByRole('button', { name: 'Save' }).click();
  await expect(planPanel.getByTestId('cluster-run-fixed-order')).toContainText(`Fixed order for this cluster: ${n1}, ${n2}`);
  await expect(order.nth(1)).toContainText(n1);
  await expect(order.nth(1)).toContainText('fixed order (set for this cluster)');
  await expect(accept.getByRole('checkbox')).toBeChecked();   // the OK survives the reload of the plan
  await planPanel.getByTestId('cluster-run-start').click();
  await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));
  await expect(page.getByTestId('cluster-run-accepted')).toContainText(`Accepted at the start: ${n2.toLowerCase()}/vm-lab-02`);
  const runId = page.url().split('/').pop()!;
  expect((await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers, data: {} })).ok()).toBeTruthy();
  expect((await request.put(`${API_URL}/api/v1/clusters/${clusterId}/run-order`, { headers, data: { order: null } })).ok()).toBeTruthy();
});

// C5-1: the plan's table wraps: nothing cut, no sideways scroll, rows start at the top - a 3-node S2D-like cluster with
// long names and long reasons, at a laptop's 1280 px and at 1920 px, light and dark
for (const scheme of ['light', 'dark'] as const) {
for (const width of [1280, 1920]) {
test(`cluster run: the plan fits without sideways scroll (${width} px, ${scheme})`, async ({ page, request }) => {
  const tag = `w${width}-${scheme}-${Date.now()}`;
  const name = `E2E-S2DCLU-${tag}`;
  const clusterId = crypto.randomUUID();
  const nodes = ['a', 'b', 'c'].map((x) => `e2e-hyperconverged-node-${x}-${tag}.corp.example.test`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const vms = nodes.flatMap((n, i) => Array.from({ length: 6 }, (_, k) => ({ name: `vm-application-server-${i}${k}`, owner: n })));
  const parts = {
    nodes: { ok: true, ms: 8, items: nodes.map((n) => ({ name: n, state: 0, stateName: 'Up' })) },
    roles: { ok: true, ms: 12, items: [
      ...vms.map((v) => ({ name: v.name, type: 111, typeName: 'Virtual Machine', isCore: false, state: 0, stateName: 'Online',
                           ownerNode: v.owner, preferredOwners: nodes, resources: [] })),
      { name: 'Cluster Group', type: 1, typeName: 'Cluster', isCore: true, state: 0, stateName: 'Online', ownerNode: nodes[0], preferredOwners: [], resources: [] },
      { name: 'SDDC Group', type: 0, typeName: 'Unknown', isCore: false, state: 0, stateName: 'Online', ownerNode: nodes[1], preferredOwners: [], resources: [] }] },
  };
  for (const [i, hostname] of nodes.entries()) {
    const mine = vms.filter((v) => v.owner === hostname).map((v) => ({ name: v.name, running: true, neededMb: 16384, stopAction: 3, stopActionName: 'save' }));
    if (i === 2) mine.push({ name: 'wks-standalone-workstation-001', running: true, neededMb: 8192, stopAction: 3, stopActionName: 'save' });
    const cluster = { member: true, state: 'member', name, nodes, s2d: false, error: null, runVersion: 9,
                      local: { ...local(mine), freeMb: 300000, restartPending: i !== 2 },
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  await page.getByTestId('cluster-run-pretend').click();
  const planPanel = page.getByTestId('cluster-run-plan');
  const table = planPanel.getByTestId('cluster-run-order');
  await expect(table.getByRole('row')).toHaveCount(4);
  await expect(table.getByRole('row').nth(3)).toContainText('Cluster Group');
  // every column is in view: the table's box does not scroll, the page does not scroll sideways
  const box = table.locator('xpath=..');
  const sizes = await box.evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth }));
  expect(sizes.scroll, `the plan's table scrolls sideways (${sizes.scroll} > ${sizes.client})`).toBeLessThanOrEqual(sizes.client);
  const pageSizes = await page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, client: document.documentElement.clientWidth }));
  expect(pageSizes.scroll).toBeLessThanOrEqual(pageSizes.client);
  // the right columns are inside the panel, and their text is not cut
  const panelBox = (await planPanel.boundingBox())!;
  for (const id of ['cluster-run-touch', 'cluster-run-capacity']) {
    const cell = table.getByTestId(id).first();
    const b = (await cell.boundingBox())!;
    expect(b.x + b.width).toBeLessThanOrEqual(panelBox.x + panelBox.width + 1);
    expect(await cell.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  }
  // the cells start at the top: no blank space above a short cell in a tall row
  const firstRow = table.getByRole('row').nth(1);
  const tops = await firstRow.getByRole('cell').evaluateAll((cells) => cells.map((c) => getComputedStyle(c).verticalAlign));
  expect(new Set(tops)).toEqual(new Set(['top']));
  // the not touched node: its VM without role is information, not an OK (C5-3)
  await expect(planPanel.getByTestId('cluster-run-not-affected')).toContainText('wks-standalone-workstation-001');
  await planPanel.screenshot({ path: `screenshots/cluster-run-plan-${width}-${scheme}.png` });
});
}
}

type LocalVm = { name: string; running: boolean; neededMb: number; stopAction: number; stopActionName: string };

/** The node's own values as the agent sends them (cluster.local): 64 GB free, its VMs (none: a file server cluster), no
 *  Exchange, an access point, no restart pending */
function local(vms: LocalVm[] = []) {
  return { readAt: new Date().toISOString(), totalMb: 131072, freeMb: 65536, vms, policy: { locked: false, reason: 'full language mode' },
           hyperV: vms.length > 0, exchange: false, accessPoint: 1, restartPending: false, build: '20348.2849' };
}

/** The node's agent: takes its cluster_pretend job and answers with a fixture report */
async function answer(request: APIRequestContext, hostname: string, stop: boolean, untouched = false) {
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
    queryCpuMs: 15.6, queries: [{ query: 'MSCluster_Node', rows: 2, ms: 8, cpuMs: 0, error: null },
                                { query: 'MSCluster_Resource', rows: 120, ms: 40, cpuMs: 15.6, error: null }],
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
  if (untouched) {
    // a round 4/5 agent: nothing to install, no restart pending - every step but the checks skipped, a read below one tick;
    // its texts as it sent them on a node without Hyper-V (C6-4: the VM labels; C6-3: the moves of the skipped drain and
    // failback), which the server and the page must not show as VM wording or as what happens
    const why = 'nothing to install and no restart pending: not touched (no drain, no restart)';
    const precheck = { ...report.steps[0], checks: [...report.steps[0].checks,
      { id: 'node_memory', label: "This node's VMs and memory were read (for the capacity check)",
        reads: 'Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem', value: 'no Hyper-V: memory not needed for moves',
        expected: 'read', ok: true }] };
    const moves: Record<string, string[]> = { drain: [`role FS-DATA -> ${other} (preferred owners: ${hostname}, ${other})`],
                                              failback: [`role FS-DATA would move back to ${hostname}`] };
    Object.assign(report, { untouched: true, readMs: 296, cpuMs: 0, queryCpuMs: undefined, queries: undefined, steps: [precheck,
      ...['drain', 'maintenance_on', 'install', 'restart', 'maintenance_off', 'resume', 'wait_healthy', 'update_check', 'failback']
        .map((step) => ({ step, action: 'skipped - not touched', command: null, decision: 'skip', reason: why, details: moves[step] ?? null,
                          checks: step === 'drain' ? [{ id: 'non_clustered_vms', label: 'Running VMs that are no cluster role (a drain never moves them)',
                            reads: 'Msvm_ComputerSystem (running)', value: 'none', expected: 'none - or each accepted by an admin', ok: null }] : [] }))] });
  }
  const iid = job!.instanceId;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${iid}/start`, { headers })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${iid}/result`, { headers, data: {
    success: true, exitCode: 0, stdout: JSON.stringify(report), stderr: '' } })).ok()).toBeTruthy();
}
