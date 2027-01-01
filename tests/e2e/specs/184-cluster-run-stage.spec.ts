import { test, expect, type Locator, type Page } from '@playwright/test';
import { act, check, cluster, installed, reply, take, update } from './cluster-run-agent';
import { API_URL, login, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

const AU7 = { autoInstall: false, pendingRollups: [], restartPending: false, autoUpdate: 'AUOptions 7: notify' };
const BOOTED = '2026-01-01T00:00:00Z';
const PENDING = { ...AU7, restartPending: true, pendingRollups: ['Package_for_RollupFix~x~amd64~~20348.2966.1.1'] };

/** No sideways scrolling at 1280 px, the page and its tables */
async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  for (const table of await page.locator('main table').all())
    expect(await table.evaluate((el) => el.scrollWidth <= el.parentElement!.clientWidth)).toBe(true);
}

async function shots(page: Page, target: Page | Locator, name: string) {
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.waitForTimeout(600);  // the colours change with a transition
    await target.screenshot({ path: `screenshots/${name}-${scheme}.png` });
  }
}

const row = (page: Page, node: string) => page.getByTestId('cluster-run-plan-order').getByRole('row').filter({ hasText: node }).getByTestId('node-run-status');

// Three nodes: the plan says how many install at once, one click names all of them, all three work at the same time, and the
// one that fails is named; no node restarts
test('cluster run: one click installs on every node at the same time', async ({ page, request }) => {
  test.setTimeout(150_000);
  const { headers, clusterId, order, windows } = await cluster(request, `all-${Date.now()}`, { local: AU7, nodes: 3 });
  const kbs = Object.fromEntries(await Promise.all(order.map(async (n) => [n, await update(request, headers, n)] as const)));
  try {
    await page.setViewportSize({ width: 1280, height: 1100 });
    await login(page);
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('cluster-run-confirm').click();
    const panel = page.getByTestId('cluster-run-plan');
    await panel.getByTestId('cluster-run-staged').check();
    await expect(panel).toContainText('All nodes install first, without a restart. Then one node after another restarts.');
    await expect(panel).not.toContainText('One node at a time, one step at a time');
    const outline = panel.getByTestId('cluster-run-outline');
    await expect(outline).toContainText('installed on all nodes at the same time');
    await expect(outline).toContainText('The next node starts only when the cluster is healthy again.');
    await expect(panel.getByTestId('cluster-run-stage-limit')).toContainText('An installation costs CPU and disk on a node that also carries VMs and storage');
    // another number for this cluster, then back to all
    const limit = panel.getByTestId('cluster-stage-limit');
    await limit.selectOption('n');
    await panel.getByTestId('cluster-stage-limit-save').click();
    await expect(outline).toContainText('installed on at most 2 nodes at the same time');
    await fits(page);
    await shots(page, panel, 'cluster-run-stage-plan');
    await limit.selectOption('');
    await panel.getByTestId('cluster-stage-limit-save').click();
    await expect(outline).toContainText('installed on all nodes at the same time');
    await panel.getByTestId('cluster-run-start').click();
    await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));

    await check(request, order[0], 'would_do', AU7);
    const waiting = page.getByTestId('cluster-run-waiting');
    await expect(waiting).toContainText('Waiting for you: install on 3 nodes', { timeout: 15_000 });
    for (const n of order) await expect(waiting.getByTestId('cluster-run-stage-node').filter({ hasText: n })).toContainText(kbs[n]);
    await fits(page);
    await shots(page, page, 'cluster-run-stage-confirm');
    await waiting.getByRole('button', { name: 'Install on all 3 nodes' }).click();
    await expect(page.getByText('The nodes install their updates. None restarts.')).toBeVisible();

    // every agent has its installation before one of them answers
    const jobs = await Promise.all(order.map((n) => take(request, n, 'patch_install')));
    for (const n of order) await expect(row(page, n)).toContainText('Installs updates', { timeout: 15_000 });
    await expect(page.getByTestId('cluster-run-reason')).toHaveText('Updates are being installed on 3 nodes at the same time; 0 of 3 nodes are through.');
    await installed(request, jobs[2]);
    await expect(row(page, order[2])).toContainText('Updates installed, restart pending', { timeout: 15_000 });
    await fits(page);
    await shots(page, page, 'cluster-run-stage-installing');

    // the same on the cluster page and in the list
    const runUrl = page.url();
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-now-step')).toHaveText('Updates are being installed on 2 nodes at the same time; 1 of 3 nodes are through.');
    await expect(page.getByTestId('cluster-node-row').filter({ hasText: 'Installs updates' })).toHaveCount(2);
    await shots(page, page, 'cluster-run-stage-cluster');
    await page.goto(`/clusters?search=${encodeURIComponent(order[0].split('-').slice(2).join('-'))}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-list-run').filter({ hasText: 'on 2 nodes at the same time' })).toBeVisible();

    // one fails: named with its reason, the other goes on to its end, then the run stops and no node restarts
    await reply(request, jobs[1], { installed: [], failed: [kbs[order[1]]], outcomes: { [kbs[order[1]]]: { outcome: 'failed' } } });
    await page.goto(runUrl, { waitUntil: 'domcontentloaded' });
    await expect(row(page, order[1])).toContainText('Failed: Install updates', { timeout: 15_000 });
    await expect(row(page, order[0])).toContainText('Installs updates');
    await installed(request, jobs[0]);
    await expect(page.getByTestId('cluster-run-stopped')).toContainText('no node restarts', { timeout: 15_000 });
    await expect(page.getByTestId('cluster-run-stopped')).toContainText(order[1]);
    await expect(page.getByTestId('cluster-run-stopped')).toContainText('Nothing was undone.');
    await expect(page.getByTestId('cluster-run-stopped')).not.toContainText('with these commands');
    await shots(page, page, 'cluster-run-stage-failed');
    await row(page, order[1]).getByTestId('node-run-details').click();
    await expect(page).toHaveURL(/#node-2$/);
    await expect(page.getByTestId('cluster-run-node-2')).toBeInViewport();
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// The plan is asked again with every choice: a slow answer to the choice before must not replace the plan of this one
test('cluster run: a late answer does not replace the plan of the last choice', async ({ page, request }) => {
  const { clusterId, windows, headers } = await cluster(request, `late-${Date.now()}`, { local: AU7, nodes: 3 });
  try {
    await login(page);
    let late: Promise<void> | undefined;
    await page.route('**/run-plan?*staged=false', async (route) => {
      const answer = await route.fetch();
      late = new Promise((done) => setTimeout(async () => { await route.fulfill({ response: answer }); done(); }, 2_000));
    });
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('cluster-run-confirm').click();
    const panel = page.getByTestId('cluster-run-plan');
    await panel.getByTestId('cluster-run-staged').check();
    await expect(panel.getByTestId('cluster-run-stage-limit')).toBeVisible();
    await expect.poll(() => !!late).toBe(true);
    await late;
    await page.waitForTimeout(500);  // the late answer is in the page now
    await expect(panel.getByTestId('cluster-run-stage-limit')).toBeVisible({ timeout: 1_000 });
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// Sixteen nodes, in German: the click names all of them, all install, and only then the run waits for the OK
test('cluster run: sixteen nodes install at the same time', async ({ page, context, request }) => {
  test.setTimeout(240_000);
  const { headers, clusterId, order, windows } = await cluster(request, `x16-${Date.now()}`, { local: AU7, nodes: 16 });
  for (const n of order) await update(request, headers, n);
  let runId = '';
  try {
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm', staged: true } });
    expect(started.ok(), await started.text()).toBeTruthy();
    runId = (await started.json()).id;
    await check(request, order[0], 'would_do', AU7);
    await page.setViewportSize({ width: 1280, height: 1400 });
    await login(page);
    await context.addInitScript(() => localStorage.setItem('locale', 'de'));
    await page.goto(`/clusters/${clusterId}/runs/${runId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-stage-node')).toHaveCount(16);
    await fits(page);
    await shots(page, page, 'cluster-run-stage-16');
    await page.getByRole('button', { name: 'Auf allen 16 Knoten installieren' }).click();
    const jobs = await Promise.all(order.map((n) => take(request, n, 'patch_install')));
    await expect(page.getByTestId('cluster-run-reason')).toHaveText('Auf 16 Knoten gleichzeitig werden Updates installiert; 0 von 16 Knoten sind fertig.', { timeout: 15_000 });
    await Promise.all(jobs.map((j) => installed(request, j)));  // sixteen results at once
    await act(request, order[0], 'done', { ...PENDING, bootedAt: BOOTED });
    await Promise.all(order.slice(1).map((n) => check(request, n, 'would_do', PENDING)));
    await expect(page.getByTestId('cluster-run-restart-wait')).toBeVisible({ timeout: 20_000 });
    await expect(page.getByTestId('cluster-run-progress')).toHaveText('16 von 16 Knoten installiert');
  } finally {
    if (runId) await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers, data: { reason: 'test end' } });
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});

// Settings: the number for every cluster, with the reason next to it
test('settings: how many nodes install at the same time', async ({ page, request }) => {
  const { headers } = await cluster(request, `lim-${Date.now()}`, { local: AU7 });
  const url = `${API_URL}/api/v1/settings/cluster-runs`;
  const before = await (await request.get(url, { headers })).json();
  try {
    await page.setViewportSize({ width: 1280, height: 1000 });
    await login(page);
    await page.goto('/settings/failover-clusters', { waitUntil: 'domcontentloaded' });
    const block = page.getByTestId('cluster-run-admin-settings');
    await expect(block.getByTestId('cluster-run-admin-stage-limit')).toHaveValue('0');
    await expect(block).toContainText('The restarts always go one node after another.');
    await block.getByTestId('cluster-run-admin-stage-limit').selectOption('n');
    await block.getByTestId('cluster-run-admin-stage-limit-count').fill('3');
    await shots(page, block, 'cluster-run-stage-settings');
    await block.getByTestId('cluster-run-admin-save').click();
    await expect.poll(async () => (await (await request.get(url, { headers })).json()).stageLimit).toBe(3);
  } finally {
    await request.put(url, { headers, data: { confirmedRunsRequired: before.confirmedRunsRequired, timeouts: before.timeouts, healthWait: before.healthWait, stageLimit: 0 } });
  }
});
