import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Patch catalog entry: facts instead of a box, the shared table, the node links to its Updates tab,
// texts via i18n.
test('patch catalog entry: facts and the shared table', async ({ page, request }) => {
  const kb = `KB9${Date.now().toString().slice(-6)}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const created = await request.post(`${API_URL}/api/v1/patches/catalog`, { headers, data: { kb_id: kb, title: `E2E update ${kb}`, severity: 'critical', category: 'security' } });
  expect(created.ok()).toBeTruthy();
  const id = (await created.json()).id;

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/patches/catalog?id=${id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: `E2E update ${kb}`, level: 1 })).toBeVisible();
  await expect(page.locator('dl > div', { hasText: 'State' })).toContainText('Waiting for approval');
  await expect(page.locator('dl > div', { hasText: 'Severity' }).getByText('critical')).toHaveClass(/text-red/);
  await expect(page.getByRole('heading', { name: /Nodes \(\d+\)/ })).toBeVisible();
  await expect(page.locator('main .rounded-xl')).toHaveCount(0);
});
