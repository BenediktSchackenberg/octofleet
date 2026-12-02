import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Node page leftovers (docs/UI-STYLE.md rule 7, "empty is one line"): App Control names what the agent did
// not report in one line instead of a "No data" group each; the Updates tab is sections, not cards; the
// Sensors tab of a Linux node is one line (no Windows sensor introduction), and the agent's state there
// follows the node status (5 minutes / an hour), not a rule of its own.
test('node page: App Control, Updates and Sensors without empty boxes', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const windows = `e2e-empty-win-${Date.now()}`;
  const linux = `e2e-empty-lnx-${Date.now()}`;
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: windows, nodeId: windows, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' } },
    security: { audit: { processCreation: true, commandLine: false, processMonitorSource: 'audit4688' },
                firewall: { profiles: [{ name: 'Domain', enabled: true }] } },
  } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: linux, nodeId: linux, system: { os: { name: 'Ubuntu 24.04.3 LTS' } },
  } })).ok()).toBeTruthy();
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  // App Control: the reported group, one line for the rest
  await page.goto(`/nodes/${windows}?tab=security`, { waitUntil: 'domcontentloaded' });
  const groups = page.getByTestId('app-control-groups');
  await expect(groups.getByTestId('node-audit')).toContainText('Process auditing');
  await expect(groups.getByTestId('app-control-missing'))
    .toHaveText('Not reported by this agent: App Control for Business (WDAC), AppLocker, Virtualization-based security.');
  await expect(groups).not.toContainText('No data');

  // Updates: sections with a line above the title, no cards
  await page.getByRole('tab', { name: /^Updates/ }).click();
  const updates = page.getByRole('tabpanel').first();
  await expect(updates.getByRole('heading', { level: 2, name: 'Available updates (0)' })).toBeVisible();
  await expect(updates.getByRole('heading', { level: 2, name: 'Installed updates', exact: true })).toBeVisible();
  await expect(updates.locator('[data-slot="card"]')).toHaveCount(0);

  // Sensors on Linux: one line
  await page.goto(`/nodes/${linux}?tab=sensors`, { waitUntil: 'domcontentloaded' });
  const none = page.getByTestId('sensors-none');
  await expect(none).toHaveText('This Linux node reports no event sensors (the Linux agent has none yet).');
  await expect(page.getByText(/The Windows agent can watch/)).toHaveCount(0);

  // Sensors on Windows: the introduction and the agent's state (by the node status rule: just reported = online)
  expect((await request.post(`${API_URL}/api/v1/agents/${windows}/capabilities`, { headers, data: {
    sensors: { process_monitor: true }, agent_version: '0.9.0', os_type: 'Windows',
  } })).ok()).toBeTruthy();
  await page.goto(`/nodes/${windows}?tab=sensors`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByText(/The Windows agent can watch/)).toBeVisible();
  await expect(page.getByTestId('sensors-agent-status')).toHaveText('Online');
  await page.evaluate(() => localStorage.removeItem('locale'));
});
