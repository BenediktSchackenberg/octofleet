import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Configuration posture: the node is picked by a server search (not the whole fleet), it is kept
// in the URL, the drift is a table and the snapshot's overview is fact groups with states as colour.
test('config posture: pick a node, drift table, snapshot facts', async ({ page, request }) => {
  const hostname = `e2e-posture-${Date.now().toString(36)}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Standard' } } } })).ok()).toBeTruthy();
  const snapshot = (rdp: boolean) => ({
    nodeId: hostname, snapshotType: 'full', osInfo: { productName: 'Windows Server 2025 Standard', buildNumber: '26100' },
    installedPackages: [{ name: 'Contoso Tool', version: '1.0' }], runningServices: [{ name: 'Spooler', displayName: 'Print Spooler', status: 'Running', startType: 'Automatic' }],
    configSettings: { firewallEnabled: true, rdpEnabled: rdp }, openPorts: [{ port: 3389, protocol: 'TCP', address: '0.0.0.0' }],
  });
  for (const rdp of [false, true]) {
    expect((await request.post(`${API_URL}/api/v1/posture/snapshots`, { headers, data: snapshot(rdp) })).ok()).toBeTruthy();
  }

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/security/posture', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Configuration posture', level: 1 })).toBeVisible();

  await page.getByRole('combobox', { name: 'Node' }).fill(hostname);
  await page.getByRole('option', { name: new RegExp(hostname) }).click();
  await expect(page).toHaveURL(new RegExp(`node=${hostname}`));

  const drift = page.locator('section', { has: page.getByRole('heading', { name: 'Drift from the baseline' }) });
  await expect(drift.getByRole('row', { name: /rdpEnabled/ })).toBeVisible();

  const snap = page.locator('section', { has: page.getByRole('heading', { name: 'Snapshot', exact: true }) });
  await expect(snap.locator('dl > div', { hasText: 'Operating system' })).toContainText('Windows Server 2025 Standard');
  await expect(snap.locator('dl > div', { hasText: 'rdpEnabled' }).getByText('On')).toHaveClass(/text-red/);
  await snap.getByRole('tab', { name: /Open ports/ }).click();
  await expect(snap.getByRole('row', { name: /3389/ })).toBeVisible();

  // a reload opens the same node
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.locator('section', { has: page.getByRole('heading', { name: 'Snapshot', exact: true }) })).toBeVisible();
});
