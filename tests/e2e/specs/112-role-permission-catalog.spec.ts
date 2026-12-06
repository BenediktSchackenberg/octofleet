import { test, expect } from '@playwright/test';
import { login, getAuthHeaders, API_URL } from './helpers';

// The role editor offers exactly the permissions the server checks (GET /permissions/all) - among
// them terminal:write for the remote shell and screen, which it could not give before.
test('role editor offers the server permission catalog', async ({ page, request }) => {
  const res = await request.get(`${API_URL}/api/v1/permissions/all`, { headers: await getAuthHeaders() });
  expect(res.ok()).toBeTruthy();
  const server: string[] = (await res.json()).permissions;
  expect(server).toContain('terminal:write');
  expect(server).not.toContain('terminal:access');

  await login(page);
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/users');
  await page.getByRole('tab', { name: /Roles/ }).click();
  await page.getByRole('button', { name: /Create Role/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.locator('[data-permission="terminal:write"]')).toBeVisible();
  const offered = await dialog.locator('[data-permission]').evaluateAll((els) => els.map((e) => e.getAttribute('data-permission')));
  expect([...offered].sort()).toEqual([...server].sort());
  // the category names come from the locale
  await expect(dialog.getByText('Remote shell and screen')).toBeVisible();
});
