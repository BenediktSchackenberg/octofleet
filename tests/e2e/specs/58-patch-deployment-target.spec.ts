import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// New patch deployment: the target is chosen explicitly - a ring with a group (a ring without one cannot
// be picked), or all Windows nodes as a choice of its own that needs a confirmation naming the count.
// The summary says how many Windows nodes the deployment reaches before it is created.
test('patch deployment: explicit target, node count, all nodes only after confirmation', async ({ page, request }) => {
  const tag = `${Date.now()}`;
  const host = `e2e-deploy-win-${tag}`;
  const kb = `KB56${tag.slice(-5)}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: host, nodeId: host, system: { os: { name: 'Microsoft Windows Server 2025 Standard' } } } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: host, scan: { status: 'succeeded' },
    patches: [{ kb_id: kb, title: `E2E deployment update (${kb})`, severity: 'critical', category: 'security' }] } })).ok()).toBeTruthy();
  const catalog = await (await request.get(`${API_URL}/api/v1/patches/catalog?search=${kb}`, { headers })).json();
  const patchId = catalog.items.find((p: { kb_id: string }) => p.kb_id === kb).id;
  expect((await request.patch(`${API_URL}/api/v1/patches/catalog/${patchId}/approve`, { headers })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json();
  const group = (await (await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name: `e2e-deploy-${tag}` } })).json()).group.id;
  expect((await request.post(`${API_URL}/api/v1/groups/${group}/members`, { headers, data: { nodeIds: [node.id] } })).ok()).toBeTruthy();
  const ring = (await (await request.post(`${API_URL}/api/v1/patches/rings`, { headers, data: { name: `e2e-ring-${tag}`, node_group_id: group } })).json()).id;
  const bare = (await (await request.post(`${API_URL}/api/v1/patches/rings`, { headers, data: { name: `e2e-bare-${tag}` } })).json()).id;
  try {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto('/patches/deployments/new', { waitUntil: 'domcontentloaded' });
    await page.locator('label').filter({ hasText: kb }).locator('input[type="checkbox"]').check();
    await page.getByRole('button', { name: 'Next' }).click();
    await page.getByPlaceholder('e.g. March 2026 Security Updates').fill(`E2E ${tag}`);

    // no target chosen: no next step; a ring without a group cannot be chosen
    const target = page.getByLabel('Target');
    await expect(page.getByRole('button', { name: 'Next' })).toBeDisabled();
    await expect(target.locator('option', { hasText: `e2e-bare-${tag}` })).toBeDisabled();
    await expect(target.locator('option', { hasText: `e2e-bare-${tag}` })).toContainText('no group');

    // all nodes: the count is shown and must be confirmed before Create is possible
    await target.selectOption({ label: 'All Windows nodes' });
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(page.getByTestId('deployment-node-count')).toContainText(/Installs on \d+ Windows nodes\./);
    const create = page.getByRole('button', { name: /Create deployment/i });
    await expect(create).toBeDisabled();
    await expect(page.getByText(/Yes, install on all \d+ Windows nodes of the fleet/)).toBeVisible();
    await page.getByRole('button', { name: 'Back' }).click();

    // the ring: its group's Windows node
    await target.selectOption(ring);
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(page.getByTestId('deployment-node-count')).toHaveText('Installs on 1 Windows nodes.');
    await expect(create).toBeEnabled();
    await create.click();
    await page.waitForURL(/\/patches\/deployments\/[0-9a-f-]{36}$/);
    const id = page.url().split('/').pop();
    const detail = await (await request.get(`${API_URL}/api/v1/patches/deployments/${id}`, { headers })).json();
    expect(detail.results.map((r: { node_id: string }) => r.node_id)).toEqual([node.id]);
    // the ring now has a deployment: it is kept (409), not a server error
    expect((await request.delete(`${API_URL}/api/v1/patches/rings/${ring}`, { headers })).status()).toBe(409);
  } finally {
    await request.delete(`${API_URL}/api/v1/patches/rings/${bare}`, { headers });
    await request.delete(`${API_URL}/api/v1/groups/${group}?confirm=true`, { headers });
  }
});
