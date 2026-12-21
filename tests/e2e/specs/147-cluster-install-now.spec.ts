import { test, expect } from '@playwright/test';
import { API_URL, allowInstallsOutsideRuns, getAuthHeaders, healthyClusterInventory } from './helpers';

// An admin starts a cluster node's waiting install outside a maintenance window: "Install now" on the node page's
// waiting line, the dialog names the node and its cluster (nodes, S2D) and says the node is not restarted, a reason is
// required; afterwards the job's run says who started it and why. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster node: an admin installs now, outside the maintenance window (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-cforce-${stamp}`;
  const cluster = `CLU-E2E-${String(Date.now()).slice(-6)}`;
  const clusterId = crypto.randomUUID();
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: {
      os: { name: 'Microsoft Windows Server 2025 Datacenter' },
      // healthy (C8-14): this spec is about the window, not the health hold
      cluster: { member: true, state: 'member', name: cluster, nodes: ['NODE-A', 'NODE-B', 'NODE-C'], s2d: true, error: null,
                 inventory: healthyClusterInventory(cluster, ['NODE-A', 'NODE-B', 'NODE-C'], true, clusterId) },
    } } })).ok()).toBeTruthy();
  // C8-11: S2D installs go only through cluster runs by default - this spec is about the window
  await allowInstallsOutsideRuns(request, headers, clusterId);
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `Install for ${hostname}`, targetType: 'device', targetId: node.id, commandType: 'install_package',
    commandData: { packageId: crypto.randomUUID(), versionId: crypto.randomUUID() } } });
  expect(created.ok()).toBeTruthy();
  const jobId = (await created.json()).id;
  // the agent's poll: the run waits for a window
  await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers });

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}`, { waitUntil: 'domcontentloaded' });

  const line = page.getByTestId('cluster-install-window');
  await expect(line).toContainText('(1 waiting)');
  await line.getByTestId('cluster-install-now').click();
  const dialog = page.getByTestId('cluster-install-now-dialog');
  await expect(dialog).toContainText(`${hostname} is a node of failover cluster ${cluster} (3 nodes, S2D yes).`);
  await expect(dialog).toContainText('The install starts now, outside a maintenance window. The node is not restarted - restarts of cluster nodes are refused. Continue?');
  await expect(dialog).toContainText('if another node of the cluster is installing, this install waits for it');
  const confirm = dialog.getByTestId('cluster-install-now-confirm');
  await expect(confirm).toBeDisabled();   // the reason is required
  await dialog.getByLabel('Reason (required, audited)').fill('Critical out-of-band patch');
  await dialog.screenshot({ path: `screenshots/cluster-install-now-dialog-${scheme}.png` });
  await confirm.click();
  await expect(dialog).toBeHidden();

  // the run: who started it outside a window and why; the agent gets it at its next poll
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  const forced = page.getByTestId('cluster-install-forced');
  await expect(forced).toContainText('Started outside a maintenance window by ');
  await expect(forced).toContainText(': Critical out-of-band patch');
  await expect(page.getByTestId('cluster-install-wait')).toHaveCount(0);
  await expect(page.getByTestId('cluster-install-now')).toHaveCount(0);
  await page.getByRole('row').filter({ hasText: hostname }).screenshot({ path: `screenshots/cluster-install-now-run-${scheme}.png` });
  const poll = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers })).json();
  expect(poll.jobs.filter((j: { jobId: string }) => String(j.jobId) === jobId)).toHaveLength(1);
});
}
