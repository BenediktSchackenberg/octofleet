import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The node page's "Show all security findings" opens /security/findings?node=<node UUID>: only that
// node's findings, the node's hostname as a removable chip, the filter kept in the URL. The page
// ignored the parameter and listed the whole fleet.
test('findings page: filtered by the node from the node page', async ({ page, request }) => {
  const tag = `${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const mine = `e2e-fnd-${tag}`;
  const other = `e2e-fnd-${tag}-other`;
  for (const host of [mine, other]) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname: host, nodeId: host, system: { os: { name: 'Microsoft Windows 11 Pro' } },
    } })).ok()).toBeTruthy();
    expect((await request.post(`${API_URL}/api/v1/agents/${host}/health`, { headers, data: {
      drop_count: 150, queue_depth: 3,
    } })).ok()).toBeTruthy();
  }
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${mine}`, { headers })).json();

  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${node.id}?tab=security`, { waitUntil: 'domcontentloaded' });
  const link = page.getByRole('link', { name: /Show all security findings/ });
  await expect(link).toHaveAttribute('href', `/security/findings?node=${node.id}`);
  await link.click();

  await expect(page).toHaveURL(new RegExp(`/security/findings\\?node=${node.id}`));
  const chip = page.getByTestId('findings-node-chip');
  await expect(chip).toContainText(mine);
  const list = page.getByTestId('findings-list');
  await expect(list).toContainText(mine);
  await expect(list).not.toContainText(other);

  // severity filter keeps the node filter in the URL
  await page.locator('select').first().selectOption('medium');
  await expect(page).toHaveURL(/severity=medium/);
  await expect(page).toHaveURL(new RegExp(`node=${node.id}`));

  // removing the chip shows all nodes again and drops ?node=
  await chip.getByRole('button').click();
  await expect(chip).toHaveCount(0);
  await expect(page).not.toHaveURL(/node=/);
  await expect(list).toContainText(other);
  await page.evaluate(() => localStorage.removeItem('locale'));
});

test('findings page: a node that does not exist says so instead of listing the fleet', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/security/findings?node=00000000-0000-0000-0000-000000000001', { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('findings-node-chip')).toContainText('not found');
  await expect(page.getByTestId('findings-list')).toHaveCount(0);
  await page.evaluate(() => localStorage.removeItem('locale'));
});
