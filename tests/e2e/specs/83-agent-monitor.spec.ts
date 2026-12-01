import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Agent monitor: the agent states as line tabs with counts (no tiles), no cards, the activity in the
// shared table; a tab filters the agent list.
test('agent monitor: state tabs, no cards, activity table', async ({ page, request }) => {
  const hostname = `e2e-agentmon-${Date.now().toString(36)}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 24.04 LTS' } } } })).ok()).toBeTruthy();

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  const tabs = page.getByRole('tablist', { name: /status/i });
  await expect(tabs.getByRole('tab')).toHaveCount(3);
  await expect(page.locator('main [data-slot="card"]')).toHaveCount(0);
  await tabs.getByRole('tab').nth(2).click();
  await expect(tabs.getByRole('tab').nth(2)).toHaveAttribute('aria-selected', 'true');
  await tabs.getByRole('tab').first().click();
  await expect(page.locator('table').first()).toBeVisible();
});
