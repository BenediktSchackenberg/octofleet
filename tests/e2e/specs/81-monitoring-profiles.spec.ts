import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, answerConfirm } from './helpers';

// Monitoring profiles: line tabs, the fleet defaults as settings rows, profiles in the shared table,
// the shared dialogs, and the node is assigned with the server-search picker (no full node list).
test('monitoring profiles: create, assign to a node by search, list, delete', async ({ page, request }) => {
  const tag = Date.now().toString(36);
  const hostname = `e2e-profile-node-${tag}`, name = `e2e-profile-${tag}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 24.04 LTS' } } } })).ok()).toBeTruthy();

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  const nodeList = page.waitForRequest((r) => /\/api\/v1\/nodes(\?|$)/.test(r.url()), { timeout: 3000 }).then(() => true).catch(() => false);
  await page.goto('/security/profiles', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Monitoring profiles', level: 1 })).toBeVisible();
  await expect(page.getByTestId('fleet-performance-seconds')).toBeVisible();
  expect(await nodeList).toBe(false);

  await page.getByRole('button', { name: 'New profile' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name', { exact: true }).fill(name);
  await dialog.getByLabel('Process monitor').check();
  await dialog.getByRole('button', { name: 'Create', exact: true }).click();
  const row = page.getByRole('row', { name: new RegExp(name) });
  await expect(row).toContainText('Process monitor');

  await row.getByRole('button', { name: 'Assign' }).click();
  const assign = page.getByRole('dialog');
  await assign.getByRole('combobox', { name: 'Node' }).fill(hostname);
  await assign.getByRole('option', { name: new RegExp(hostname) }).click();
  await assign.getByRole('button', { name: 'Assign', exact: true }).click();
  await expect(row).toContainText(hostname);

  await page.getByRole('tab', { name: /Assignments/ }).click();
  await expect(page).toHaveURL(/tab=assignments/);
  await page.getByRole('button', { name: `Remove the assignment of ${hostname}` }).click();
  await answerConfirm(page, 'profile-unassign-confirm', true, `Remove the profile ${name} from ${hostname}?`);
  await expect(page.getByRole('row', { name: new RegExp(hostname) })).toHaveCount(0);

  await page.getByRole('tab', { name: /Profiles/ }).click();
  await page.getByRole('button', { name: `Delete ${name}` }).click();
  await answerConfirm(page, 'profile-delete-confirm', true, `Delete the monitoring profile ${name}?`);
  await expect(page.getByRole('row', { name: new RegExp(name) })).toHaveCount(0);
});
