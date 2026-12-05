import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Operate -> Patches: an approved update can be taken back. "Withdraw approval" asks the server what it
// would stop (dry run) and says it in the confirmation; afterwards the update is "Not approved" and the
// queued installation is cancelled. An excluded update gets "Withdraw exclusion".
test('Patches: withdraw an approval with the count of queued installs, and withdraw an exclusion', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const host = `e2e-withdraw-${Date.now()}`;
  const kb = `KB54${Math.floor(10000 + Math.random() * 89999)}`;
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: host, nodeId: host, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json();
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: host, scan: { status: 'succeeded' },
    patches: [{ kb_id: kb, title: `E2E withdraw (${kb})`, severity: 'critical', category: 'security' }] } })).ok()).toBeTruthy();
  const items = (await (await request.get(`${API_URL}/api/v1/patches/catalog?search=${kb}`, { headers })).json()).items;
  const entry = items.find((p: { kb_id: string }) => p.kb_id === kb);
  expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${entry.id}/approve`, { headers })).ok()).toBeTruthy();
  // a queued installation of it (the node page's "Install"), not fetched by the agent
  const job = await (await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: 'Install', targetType: 'device', targetId: node.id, commandType: 'patch_install', commandData: { kb_ids: [kb] } } })).json();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/patches', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Patch management' })).toBeVisible();
  await page.getByTestId('patches-search').fill(kb);
  const row = page.getByTestId(`patch-row-${kb}`);
  await expect(row).toContainText('Approved');

  // the confirmation names what it stops
  await row.getByRole('button', { name: 'Withdraw approval' }).click();
  const dialog = page.getByTestId('stop-installs-dialog');
  await expect(dialog.getByRole('heading', { name: `Withdraw the approval of ${kb}?` })).toBeVisible();
  await expect(dialog.getByTestId('stop-installs-counts')).toContainText('Queued installations it stops: 1');
  // Cancel changes nothing
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(row).toContainText('Approved');
  await row.getByRole('button', { name: 'Withdraw approval' }).click();
  await expect(dialog.getByTestId('stop-installs-counts')).toContainText('Queued installations it stops: 1');
  await dialog.getByRole('button', { name: 'Withdraw approval' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText('Queued installations stopped: 1.')).toBeVisible();

  // the state after it: not approved, Approve offered again, the installation cancelled
  await expect(row).toContainText('Not approved');
  await expect(row.getByRole('button', { name: 'Approve' })).toBeVisible();
  await expect(row.getByRole('button', { name: 'Withdraw approval' })).toHaveCount(0);
  const instances = (await (await request.get(`${API_URL}/api/v1/jobs/${job.id}`, { headers })).json()).instances;
  expect(instances.map((i: { status: string }) => i.status)).toEqual(['cancelled']);

  // exclude (not approved: no confirmation), then withdraw the exclusion
  await row.getByRole('button', { name: 'Exclude' }).click();
  await expect(row).toContainText('Excluded');
  await row.getByRole('button', { name: 'Withdraw exclusion' }).click();
  await expect(row).toContainText('Not approved');
  await expect(row.getByRole('button', { name: 'Approve' })).toBeVisible();

  // the page in the style guide: line tabs with counts, no tiles
  await expect(page.getByRole('tab', { name: /^Catalog/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('[data-slot="card"]')).toHaveCount(0);
});
