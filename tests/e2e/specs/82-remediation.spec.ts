import { test, expect } from '@playwright/test';

// Auto-fix: the numbers as facts, line tabs, state tabs with counts, a check-only run shows its
// result as facts (no alert()), texts via i18n.
test('auto-fix: facts, tabs and a check-only run', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
  await page.goto('/remediation', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Auto-fix', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Jobs', exact: true })).toBeVisible();
  await expect(page.getByRole('tablist', { name: 'State' }).getByRole('tab', { name: /^All/ })).toHaveAttribute('aria-selected', 'true');

  page.on('dialog', () => { throw new Error('no alert() expected'); });
  await page.getByRole('button', { name: 'Check only' }).click();
  await expect(page.getByRole('heading', { name: 'Check result (nothing created)' })).toBeVisible();

  await page.getByRole('tab', { name: /Packages/ }).click();
  await expect(page).toHaveURL(/tab=packages/);
  await expect(page.getByRole('heading', { name: 'Fix packages' })).toBeVisible();
  const text = await page.locator('main').innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);
});

// The Node column shows the node's name, linked by its ID; a deleted node (no name) keeps its short ID.
test('auto-fix: jobs name their node', async ({ page }) => {
  const id = '0f8e2c1a-1111-4222-8333-944455556666';
  const gone = '7b7b7b7b-1111-4222-8333-944455556666';
  const job = (n: number, nodeId: string, hostname: string | null) => ({
    id: n, vulnerability_id: n, remediation_package_id: 1, rule_id: 1, node_id: nodeId, hostname,
    software_name: 'Some App 1.0', software_version: '1.0', cve_id: 'CVE-2026-0001', cve_ids: ['CVE-2026-0001'],
    status: 'success', requires_approval: false, created_at: '2026-12-11T14:11:12Z', architecture: null,
  });
  await page.route(/\/api\/v1\/remediation\/jobs(\?|$)/, (route) =>
    route.request().method() === 'GET'
      ? route.fulfill({ json: { jobs: [job(2, id, 'NODE-NAME-01'), job(1, gone, null)], cve_sources: {} } })
      : route.continue());
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/remediation', { waitUntil: 'domcontentloaded' });
  const link = page.getByTestId('autofix-node');
  await expect(link).toHaveCount(1);
  await expect(link).toHaveText('NODE-NAME-01');
  await expect(link).toHaveAttribute('href', `/nodes/${id}`);
  await expect(page.getByRole('main')).toContainText('7b7b7b7b…');
});
