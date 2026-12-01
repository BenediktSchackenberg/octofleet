import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The UI does not show actions the user cannot perform: a user with the viewer role reaches the
// jobs, groups, packages and repository pages (read permissions) but sees none of their write
// buttons; the admin sees them.
const PAGES: [string, RegExp][] = [
  ['/jobs', /New job/],
  ['/groups', /New group|Create group/],
  ['/repo', /Upload/],
  ['/packages', /Neues Paket|New package/],
];

test('viewer: no write actions on read-only pages', async ({ browser, request }) => {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const name = `e2e-viewer-${Date.now()}`;
  const password = `Viewer-${Date.now()}9!`;
  const created = await request.post(`${API_URL}/api/v1/users`, { headers, data: { username: name, password } });
  expect(created.ok()).toBeTruthy();
  const id = (await created.json()).id;
  expect((await request.post(`${API_URL}/api/v1/users/${id}/roles/viewer`, { headers })).ok()).toBeTruthy();

  // the admin (stored session) sees the buttons - so the check below is not vacuous
  const adminCtx = await browser.newContext({ storageState: './auth-state.json' });
  const admin = await adminCtx.newPage();
  await admin.addInitScript(() => localStorage.setItem('locale', 'en'));
  for (const [path, label] of PAGES) {
    await admin.goto(path, { waitUntil: 'domcontentloaded' });
    await expect(admin.getByRole('button', { name: label }).first(), path).toBeVisible();
  }
  await adminCtx.close();

  const ctx = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  const page = await ctx.newPage();
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/login');
  await page.locator('input[type="text"], input[name="username"]').first().fill(name);
  await page.locator('input[type="password"], input[name="password"]').first().fill(password);
  await page.click('button[type="submit"]');
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 15000 });
  for (const [path, label] of PAGES) {
    await page.goto(path, { waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('networkidle');
    await expect(page.getByRole('button', { name: label }), path).toHaveCount(0);
  }
  await ctx.close();
  await request.delete(`${API_URL}/api/v1/users/${id}`, { headers });
});
