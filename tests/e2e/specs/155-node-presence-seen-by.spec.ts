import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Lab 2026-12-20 (carried back from the deploy branch): a lost agent's line on the node page wrapped inside
// "(seen by Neighbor 20.12.2026, 14:03)" - the date on one line, the time on the next. The "seen by" part is one line
// box; the line breaks before it, between whole parts. The presence answer is routed: only the layout is tested.
test('node page: a lost agent\'s "seen by" stays on one line on a narrow screen', async ({ page, request }) => {
  const hostname = `e2e-presence-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers,
    data: { hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter', agentVersion: '0.9.9' } } } })).ok()).toBeTruthy();
  const node = await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json();
  await page.route(/\/api\/v1\/nodes\/[^/]+\/presence$/, (route) => route.fulfill({ json: {
    agentRemovedAt: null, lost: true, evidence: { source: 'neighbor', at: '2026-12-20T13:03:00Z' } } }));
  await page.setViewportSize({ width: 360, height: 900 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${node.id}`, { waitUntil: 'domcontentloaded' });
  const seen = page.getByTestId('node-presence-seen-by');
  await expect(seen).toContainText('seen by Neighbor');
  expect(await seen.evaluate((e) => e.getClientRects().length)).toBe(1);
});
