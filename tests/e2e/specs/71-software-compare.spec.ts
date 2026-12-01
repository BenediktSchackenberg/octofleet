import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Software compare in the style guide's form: a search line, the result as a section with the
// versions as facts and the nodes in the shared table, the compared name in the URL, texts via i18n.
test('software compare: versions per node from the server, name in the URL', async ({ page, request }) => {
  const tag = Date.now().toString(36);
  const app = `E2E Compare App ${tag}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  for (const [i, version] of ['2.0', '1.0'].entries()) {
    const hostname = `e2e-compare-${tag}-${i}`;
    const r = await request.post(`${API_URL}/api/v1/inventory/full`, {
      headers, data: { hostname, nodeId: hostname, software: { software: [{ name: app, version, publisher: 'Contoso' }] } },
    });
    expect(r.ok()).toBeTruthy();
  }

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/software-compare', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Software compare', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Installed on the most nodes' })).toBeVisible();
  await expect(page.locator('main')).not.toContainText('📊');

  await page.getByRole('searchbox', { name: 'Application name' }).fill(app);
  await page.getByRole('button', { name: 'Compare', exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`software=${encodeURIComponent(app).replace(/%20/g, '(\\+|%20)')}`));

  const section = page.locator('section', { has: page.getByRole('heading', { name: `Versions of "${app}"` }) });
  await expect(section.getByRole('status')).toContainText('2 different versions');
  await expect(section.locator('dl > div', { hasText: '2.0' })).toContainText('1');
  await expect(section.getByRole('row', { name: new RegExp(`e2e-compare-${tag}-0`) })).toContainText('2.0');
  await expect(section.getByRole('link', { name: `e2e-compare-${tag}-1` })).toHaveAttribute('href', /\/nodes\/[^/]+\?tab=software$/);

  // a reload keeps the comparison
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: `Versions of "${app}"` })).toBeVisible();
});
