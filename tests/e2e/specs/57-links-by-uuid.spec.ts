import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Links to things that can be renamed carry their UUID, never their name: a node's hostname and its
// agent ID can change (rename, re-install), a tag can be renamed. Old links by agent ID or hostname
// still open the node and move to its UUID URL, so bookmarks and favorites stay valid.
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/;

test('a node opened by agent ID or hostname moves to its UUID; lists link by UUID', async ({ page, request }) => {
  const suffix = Date.now();
  const agentId = `e2e-uuid-agent-${suffix}`;
  const hostname = `e2e-uuid-host-${suffix}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: agentId, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    hardware: { cpu: { name: 'Test CPU', cores: 2 }, ram: { totalGB: 4 } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${agentId}`, { headers })).json();
  expect(node.id).toMatch(UUID);

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => { localStorage.setItem('locale', 'en'); localStorage.setItem('octofleet-nodes-view', 'list'); });

  // by agent ID and by hostname: the same page, under the UUID, with the tab kept (a hostname used to
  // open the page while its requests by hostname failed with a "not found" toast)
  for (const ref of [agentId, hostname]) {
    await page.goto(`/nodes/${ref}?tab=services`, { waitUntil: 'domcontentloaded' });
    await expect(page).toHaveURL(`/nodes/${node.id}?tab=services`);
    await expect(page.getByRole('heading', { name: hostname })).toBeVisible();
    await expect(page.getByRole('tab', { name: /^Services/ })).toHaveAttribute('aria-selected', 'true');
    // resolved before the page loads: no request by name, so no error toast
    await expect(page.getByText(/not found/i)).toHaveCount(0);
  }

  // the Nodes list links the node by its UUID, and the link opens it
  await page.goto('/nodes', { waitUntil: 'domcontentloaded' });
  await page.getByPlaceholder('Search...').fill(hostname);
  const link = page.locator('tbody tr td a', { hasText: hostname });
  await expect(link).toHaveAttribute('href', `/nodes/${node.id}`);
  await link.click();
  await expect(page).toHaveURL(`/nodes/${node.id}`);

  // the Shell page names the node, not its ID - in the page and in the top bar's breadcrumb. The breadcrumb loads the
  // name a moment later, so each is checked on its own (one locator for both found two links when it was quicker)
  await page.goto(`/nodes/${node.id}/shell`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('main').getByRole('link', { name: hostname })).toHaveAttribute('href', `/nodes/${node.id}`);
  await expect(page.getByRole('banner').getByRole('link', { name: hostname })).toHaveAttribute('href', `/nodes/${node.id}`);

  await page.evaluate(() => { localStorage.removeItem('locale'); localStorage.removeItem('octofleet-nodes-view'); });
});
