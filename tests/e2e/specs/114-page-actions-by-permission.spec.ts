import { test, expect, Page } from '@playwright/test';
import { login, getAuthHeaders, API_URL } from './helpers';

// Write buttons on the list pages are shown only to users the server lets do it.
const ACTIONS: [string, 'button' | 'link', RegExp][] = [
  ['/nodes', 'button', /^Add Device$/],
  ['/settings', 'button', /^Add device$/],
  ['/compliance', 'link', /^Create baseline$/],
  ['/compliance', 'button', /^Evaluate all$/],
  ['/services', 'button', /^New service$/],
  ['/provisioning', 'button', /^New job$/],
  ['/remediation', 'button', /^Run auto-fix$/],
  ['/remediation', 'button', /^Check only$/],
  ['/vulnerabilities', 'button', /^Start scan$/],
];

async function signIn(page: Page, username: string, password: string) {
  await page.goto('/login');
  await page.locator('input[type="text"], input[name="username"]').first().fill(username);
  await page.locator('input[type="password"], input[name="password"]').first().fill(password);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 15000 });
}

test('list page write actions follow the permissions', async ({ page, request }) => {
  test.setTimeout(120_000);
  await login(page);
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  for (const [url, role, name] of ACTIONS) {
    await page.goto(url);
    await expect(page.getByRole(role, { name }).first(), `admin: ${url} ${name}`).toBeVisible({ timeout: 15000 });
  }

  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const username = `e2e-viewer-pages-${Date.now()}`;
  const password = `Viewer-${Date.now()}-x9!`;
  const created = await request.post(`${API_URL}/api/v1/users`, { headers, data: { username, password } });
  expect(created.ok()).toBeTruthy();
  const uid = (await created.json()).id;
  expect((await request.post(`${API_URL}/api/v1/users/${uid}/roles/viewer`, { headers })).ok()).toBeTruthy();
  await page.evaluate(() => localStorage.clear());
  await signIn(page, username, password);
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  for (const [url, role, name] of ACTIONS) {
    await page.goto(url);
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible({ timeout: 15000 });
    await expect(page.getByRole(role, { name }), `viewer: ${url} ${name}`).toHaveCount(0);
  }
});
