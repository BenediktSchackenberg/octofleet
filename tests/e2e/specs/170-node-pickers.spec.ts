import { test, expect, APIRequestContext, Page } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Node pickers search on the server (/nodes/pick, docs/UI-STYLE.md): the security activity node filter and a
// service's Add node dialog find a node by part of its hostname and never load /nodes, the whole fleet.

async function json(request: APIRequestContext, method: 'post' | 'get', path: string, data?: unknown) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const res = await request[method](`${API_URL}/api/v1${path}`, { headers, data });
  expect(res.ok(), `${method} ${path}: ${res.status()}`).toBeTruthy();
  return res.json();
}

/** the requests for the whole node list (/api/v1/nodes, with or without a query) from now on */
function fleetLoads(page: Page): string[] {
  const urls: string[] = [];
  page.on('request', (r) => { if (/\/api\/v1\/nodes(\?|$)/.test(r.url())) urls.push(r.url()); });
  return urls;
}

test.describe('node pickers', () => {
  const tag = `${Date.now()}`;
  const host = `e2e-nodepick-${tag}`;
  let nodeUuid: string;
  let classId: string | undefined;
  let serviceId: string | undefined;

  test.beforeAll(async ({ request }) => {
    await json(request, 'post', '/inventory/full', { hostname: host, nodeId: host, system: { os: { name: 'Debian GNU/Linux' } } });
    nodeUuid = (await json(request, 'get', `/nodes/${host}`)).id;
    classId = (await json(request, 'post', '/service-classes', { name: `e2e-nodepick-tpl-${tag}` })).id;
    serviceId = (await json(request, 'post', '/services', { classId, name: `e2e-nodepick-svc-${tag}` })).id;
  });

  test.afterAll(async ({ request }) => {
    const headers = await getAuthHeaders();
    if (serviceId) await request.delete(`${API_URL}/api/v1/services/${serviceId}`, { headers });
    if (classId) await request.delete(`${API_URL}/api/v1/service-classes/${classId}`, { headers });
  });

  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  });

  test('service: Add node finds the node by search, adds it, then no longer offers it', async ({ page, request }) => {
    const loads = fleetLoads(page);
    await page.goto(`/services/${serviceId}`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: /Add node/ }).click();
    const picker = page.getByPlaceholder('Search by name or node ID');
    await picker.fill(`nodepick-${tag}`);
    await expect(page.getByRole('option', { name: new RegExp(host) })).toBeVisible();
    await page.getByRole('option', { name: new RegExp(host) }).click();
    await page.getByRole('button', { name: 'Add node', exact: true }).click();
    await expect(page.getByRole('link', { name: host })).toBeVisible();
    const service = await json(request, 'get', `/services/${serviceId}`);
    expect(service.nodes.map((n: { node_id: string }) => n.node_id)).toEqual([nodeUuid]);
    // the node is in the service now: searching it again finds nothing to add
    await page.getByRole('button', { name: /Add node/ }).click();
    await page.getByPlaceholder('Search by name or node ID').fill(`nodepick-${tag}`);
    await expect(page.getByRole('listbox')).toContainText('Nothing found');
    expect(loads).toEqual([]);
  });

  test('security activity: the node filter is found by search and filters by the agent node ID', async ({ page }) => {
    const loads = fleetLoads(page);
    await page.goto('/security/activity', { waitUntil: 'domcontentloaded' });
    const picker = page.getByPlaceholder('All nodes - or search by name or node ID');
    await picker.fill(`nodepick-${tag}`);
    await expect(page.getByRole('option', { name: new RegExp(host) })).toBeVisible();
    const filtered = page.waitForRequest((r) => r.url().includes('/security/activity/files') && r.url().includes(`node_id=${host}`));
    await page.getByRole('option', { name: new RegExp(host) }).click();
    await filtered;
    // clearing the filter shows all nodes again
    const all = page.waitForRequest((r) => r.url().includes('/security/activity/files') && !r.url().includes('node_id='));
    await page.getByRole('button', { name: 'Choose another Node' }).click();
    await all;
    expect(loads).toEqual([]);
  });
});
