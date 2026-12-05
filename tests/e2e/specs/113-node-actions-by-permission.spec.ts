import { test, expect, Page } from '@playwright/test';
import { login, getAuthHeaders, API_URL } from './helpers';

// The node page offers what the user may do: Remote (shell, screen) needs terminal:write, Run job
// jobs:create, Move to group groups:write - the server refuses them otherwise.
async function signIn(page: Page, username: string, password: string) {
  await page.goto('/login');
  await page.locator('input[type="text"], input[name="username"]').first().fill(username);
  await page.locator('input[type="password"], input[name="password"]').first().fill(password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 15000 });
}

test('node page actions follow the permissions', async ({ page, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const hostname = `e2e-node-actions-${Date.now()}`;
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows 11 Pro' } } },
  })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();

  // the admin sees all three
  await login(page);
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${node.id}`);
  await expect(page.getByRole('button', { name: 'Remote' })).toBeVisible();
  await page.getByRole('button', { name: 'More actions' }).click();
  await expect(page.getByRole('menuitem', { name: /Run command or script/ })).toBeVisible();
  await expect(page.getByRole('menuitem', { name: /Move to group/ })).toBeVisible();

  // a viewer (nodes:read, groups:read, jobs:read ...) sees none of them, but still Manage tags
  const username = `e2e-viewer-${Date.now()}`;
  const password = `Viewer-${Date.now()}-x9!`;
  const created = await request.post(`${API_URL}/api/v1/users`, { headers, data: { username, password } });
  expect(created.ok()).toBeTruthy();
  const uid = (await created.json()).id;
  expect((await request.post(`${API_URL}/api/v1/users/${uid}/roles/viewer`, { headers })).ok()).toBeTruthy();
  await page.evaluate(() => localStorage.clear());
  await signIn(page, username, password);
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${node.id}`);
  await expect(page.getByRole('heading', { level: 1 })).toContainText(hostname);
  await expect(page.getByRole('button', { name: 'Remote' })).toHaveCount(0);
  await page.getByRole('button', { name: 'More actions' }).click();
  await expect(page.getByRole('menuitem', { name: /Manage tags/ })).toBeVisible();
  await expect(page.getByRole('menuitem', { name: /Run command or script/ })).toHaveCount(0);
  await expect(page.getByRole('menuitem', { name: /Move to group/ })).toHaveCount(0);
});
