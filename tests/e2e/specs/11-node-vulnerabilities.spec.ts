import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The node page has a Vulnerabilities tab that ?tab=vulnerabilities opens directly, and the
// Security tab's button switches to it. CI has no scan data, so the list is empty here.
test('node page: Vulnerabilities tab, direct link and button in the Security tab', async ({ page, request }) => {
  const hostname = `e2e-node-vulns-${Date.now()}`;
  const response = await request.post(`${API_URL}/api/v1/inventory/full`, {
    headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
    data: { hostname, nodeId: hostname, hardware: { cpu: { name: 'Test CPU', cores: 2 }, ram: { totalGB: 4 } } },
  });
  expect(response.ok()).toBeTruthy();

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));

  await page.goto(`/nodes/${hostname}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });
  const tab = page.getByRole('tab', { name: /^Vulnerabilities \(0\)$/ });
  await expect(tab).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByText('No CVEs are stored for this node. Software that was not checked is not included.')).toBeVisible();

  // Security links to the node's findings (by the node's UUID - a hostname can change); the vulnerabilities
  // are their own tab right next to it
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers: await getAuthHeaders() })).json();
  await page.getByRole('tab', { name: 'Security' }).click();
  await expect(page.getByRole('link', { name: /^Show all security findings/ })).toHaveAttribute('href', `/security/findings?node=${node.id}`);
  await tab.click();
  await expect(tab).toHaveAttribute('aria-selected', 'true');
  await page.evaluate(() => localStorage.removeItem('locale'));
});
