import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Compliance in the style guide's form: the state as facts (no tiles), baselines in the shared
// table with a small Evaluate action, texts via i18n.
test('compliance: facts instead of tiles, baselines table, evaluate one', async ({ page, request }) => {
  const name = `e2e-baseline-${Date.now().toString(36)}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const created = await request.post(`${API_URL}/api/v1/baselines`, { headers, data: { name, description: 'E2E', baseline_type: 'software', rules: [] } });
  expect(created.ok()).toBeTruthy();
  const id = (await created.json()).id;

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/compliance', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Compliance dashboard', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Open drifts' })).toBeVisible();
  await expect(page.getByRole('link', { name: /View drift events/ })).toHaveAttribute('href', '/compliance/drift');

  const row = page.getByRole('row', { name: new RegExp(name) });
  await expect(row.getByRole('link', { name })).toHaveAttribute('href', `/compliance/baselines/${id}`);
  const evaluated = page.waitForResponse((r) => r.url().includes(`/baselines/${id}/evaluate`));
  await row.getByRole('button', { name: 'Evaluate' }).click();
  expect((await evaluated).status()).toBeLessThan(500);

  // the baseline's page: facts instead of tiles, no cards or solid badges
  await page.goto(`/compliance/baselines/${id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible();
  await expect(page.locator('dl > div', { hasText: 'Rules' })).toContainText('0');
  await expect(page.locator('main [data-slot="card"], main [data-slot="badge"]')).toHaveCount(0);

  await request.delete(`${API_URL}/api/v1/baselines/${id}`, { headers });
});
