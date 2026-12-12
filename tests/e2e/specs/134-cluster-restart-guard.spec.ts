import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Octofleet never restarts a failover cluster node: the node page says so (warning tone) next to a disabled Reboot
// button with the reason as its tooltip; Fleet updates shows the reason instead of a Reboot button. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster node: no Reboot, the reason on the node page and in Fleet updates (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hostname = `e2e-clu-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: {
      os: { name: 'Microsoft Windows Server 2025 Datacenter' },
      services: { total: 1, running: 1, services: [{ name: 'ClusSvc', state: 'Running', startMode: 'Auto' }] },
      cluster: { member: true, state: 'member', name: 'CLU-S2D', nodes: ['NODE-A', 'NODE-B', 'NODE-C'], s2d: true, error: null },
    } } })).ok()).toBeTruthy();
  // a pending update that needs a restart: an ordinary node would get a Reboot button in Fleet updates
  const kb = `KB59${String(Date.now()).slice(-5)}`;
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: hostname, scan: { status: 'succeeded', source: 'wsus' },
    patches: [{ kb_id: kb, title: `2026-12 Cumulative Update (${kb})`, category: 'security', severity: 'Critical',
                reboot_behavior: 'always' }] } })).ok()).toBeTruthy();

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}`, { waitUntil: 'domcontentloaded' });

  const line = page.getByTestId('cluster-node');
  await expect(line).toHaveText('Cluster node of CLU-S2D (S2D) - Octofleet does not restart it; restart it with your cluster procedure');
  await expect(line).toHaveClass(/text-amber-700/);   // the warning tone (dark: amber-400)
  await expect(line).toHaveAttribute('title', 'CLU-S2D (NODE-A, NODE-B, NODE-C)');
  const reboot = page.getByRole('button', { name: 'Reboot', exact: true });
  await expect(reboot).toBeDisabled();
  await expect(page.getByTestId('reboot-disabled-cluster')).toHaveAttribute('title', /does not restart failover cluster nodes/);
  const color = await line.evaluate((el) => getComputedStyle(el).color);
  // amber-700 on the light page, amber-400 on the dark one: never the default text color
  expect(color).not.toBe(await page.locator('body').evaluate((el) => getComputedStyle(el).color));
  await page.getByTestId('cluster-node').locator('xpath=..').screenshot({ path: `screenshots/cluster-node-line-${scheme}.png` });

  await page.goto(`/patches/updates?q=${hostname}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: hostname });
  await expect(row.getByTestId('fleet-cluster-node')).toHaveText('Cluster node - no restart');
  await expect(row.getByTestId('fleet-cluster-node')).toHaveAttribute('title', /Cluster node of CLU-S2D \(S2D\)/);
  await expect(row.getByRole('button', { name: `Reboot ${hostname}` })).toHaveCount(0);
  await row.screenshot({ path: `screenshots/cluster-node-fleet-${scheme}.png` });
});
}
