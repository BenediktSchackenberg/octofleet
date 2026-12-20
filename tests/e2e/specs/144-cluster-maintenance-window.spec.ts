import { test, expect } from '@playwright/test';
import { API_URL, allowInstallsOutsideRuns, getAuthHeaders, healthyClusterInventory } from './helpers';

// Installs on a failover cluster node happen only in a maintenance window that applies to it: without one the node page
// says so under the cluster line with the link to add a window, and the job's run and the node's job list show why it
// waits. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster node: an install waits for a maintenance window, the node page and the job say why (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-cmw-${stamp}`;
  const cluster = `CLU-E2E-${String(Date.now()).slice(-6)}`;
  const clusterId = crypto.randomUUID();
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: {
      os: { name: 'Microsoft Windows Server 2025 Datacenter' },
      // healthy (C8-14): this spec is about the window, not the health hold
      cluster: { member: true, state: 'member', name: cluster, nodes: ['NODE-A', 'NODE-B'], s2d: true, error: null,
                 inventory: healthyClusterInventory(cluster, ['NODE-A', 'NODE-B'], true, clusterId) },
    } } })).ok()).toBeTruthy();
  // C8-11: S2D installs go only through cluster runs by default - this spec is about the window
  await allowInstallsOutsideRuns(request, headers, clusterId);
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `Install for ${hostname}`, targetType: 'device', targetId: node.id, commandType: 'install_package',
    commandData: { packageId: crypto.randomUUID(), versionId: crypto.randomUUID() } } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id;
  // the agent's poll: nothing is handed out, the run waits with the reason
  const poll = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  expect(poll.jobs.filter((j: { jobId: string }) => String(j.jobId) === jobId)).toHaveLength(0);

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}`, { waitUntil: 'domcontentloaded' });

  const line = page.getByTestId('cluster-install-window');
  await expect(line).toContainText('Waiting: cluster node - installs only in a maintenance window, none applies to this node');
  await expect(line).toContainText('(1 waiting)');
  await expect(line).toHaveClass(/text-amber-700/);   // the warning tone (dark: amber-400)
  const color = await line.evaluate((el) => getComputedStyle(el).color);
  expect(color).not.toBe(await page.locator('body').evaluate((el) => getComputedStyle(el).color));
  await expect(line.getByRole('link', { name: 'Add a maintenance window' })).toHaveAttribute('href', '/settings/maintenance-windows');
  await page.getByTestId('cluster-node').locator('xpath=..').screenshot({ path: `screenshots/cluster-install-window-node-${scheme}.png` });

  // the job's run: the reason and the link
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  const wait = page.getByTestId('cluster-install-wait');
  await expect(wait).toHaveAttribute('data-wait', 'no_window');
  await expect(wait).toContainText('Waiting: cluster node - installs only in a maintenance window, none applies to this node');
  await expect(wait.getByRole('link', { name: 'Add a maintenance window' })).toBeVisible();
  await page.getByRole('row').filter({ hasText: hostname }).screenshot({ path: `screenshots/cluster-install-window-run-${scheme}.png` });

  // the node's job list: the reason as the run's result
  await page.goto(`/jobs?node=${node.id}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: `Install for ${hostname}` });
  await expect(row.getByTestId('cluster-install-wait')).toHaveAttribute('title',
    'Waiting: cluster node - installs only in a maintenance window, none applies to this node');
  await row.screenshot({ path: `screenshots/cluster-install-window-jobs-${scheme}.png` });
});
}
