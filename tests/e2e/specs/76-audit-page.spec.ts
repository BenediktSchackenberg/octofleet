import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Admin > Audit: no cards around the filter row and the table, actions as coloured text (no badges).
test('audit page: filter row and the shared table without cards, actions as text', async ({ page, request }) => {
  // an audited change (logging level there and back), so the list has entries
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const { level, access_log, slow_ms, components } = await (await request.get(`${API_URL}/api/v1/settings/logging`, { headers })).json();
  const setting = { level, access_log, slow_ms, components };
  const other = setting.level === 'debug' ? 'info' : 'debug';
  expect((await request.put(`${API_URL}/api/v1/settings/logging`, { headers, data: { ...setting, level: other } })).ok()).toBeTruthy();
  expect((await request.put(`${API_URL}/api/v1/settings/logging`, { headers, data: setting })).ok()).toBeTruthy();

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/audit', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.locator('main [data-slot="card"]')).toHaveCount(0);
  const row = page.getByRole('row', { name: /settings\.logging/ }).first();
  await expect(row).toBeVisible();
  await expect(row.locator('[data-slot="badge"]')).toHaveCount(0);
  await expect(row.getByText('settings.logging', { exact: true })).toHaveClass(/font-mono/);
});
