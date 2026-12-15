import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// "Turn off access to all Windows Update features" without WSUS: the agent's automatic search (at its start, every
// 6 h) is blocked. It keeps the last search that ran - its list, time and status - and is no failed search: the node
// page and Fleet updates say it apart. Light and dark. Invented names.
const BLOCKED = { drivers_excluded: false, drivers_excluded_by: [], online_blocked: true, blocked: true };
const CU = { kb_id: 'KB5990002', title: '2026-12 Cumulative Update (KB5990002)', category: 'security', severity: 'Critical' };

async function scan(request: import('@playwright/test').APIRequestContext, name: string, data: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const r = await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: { node_id: name, ...data } });
  expect(r.ok(), await r.text()).toBeTruthy();
}

async function windowsNode(request: import('@playwright/test').APIRequestContext, name: string) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
}

for (const scheme of ['light', 'dark'] as const) {
test(`An automatic search blocked by policy keeps the last search (${scheme})`, async ({ page, request }) => {
  const name = `pc-blocked-${scheme}-${Date.now()}`;
  await windowsNode(request, name);
  await scan(request, name, { scan: { status: 'succeeded', source: 'windows_update', policy: { ...BLOCKED, online_blocked: false, blocked: false, policy_overridden: true } }, patches: [CU] });
  await scan(request, name, { scan: { status: 'failed', source: 'windows_update', policy: BLOCKED,
    error: 'Blocked by policy: "Turn off access to all Windows Update features" is enabled and no WSUS server is configured' }, patches: [] });
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const status = page.getByTestId('patch-scan-status');
  await expect(status).toContainText('Succeeded');
  await expect(status).toContainText('Pending updates: 1');
  const blocked = page.getByTestId('patch-scan-blocked');
  await expect(blocked).toContainText('was blocked by policy - not counted as failed; the list is from the last search that ran.');
  await expect(page.getByTestId('patch-scan-error')).toHaveCount(0);
  await expect(page.getByText('KB5990002').first()).toBeVisible();
  await page.screenshot({ path: `screenshots/blocked-auto-search-node-${scheme}.png` });

  await page.goto(`/patches/updates?q=${encodeURIComponent(name)}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('fleet-search-blocked')).toContainText('Automatic search blocked by policy');
  await page.screenshot({ path: `screenshots/blocked-auto-search-fleet-${scheme}.png` });
});
}

test('An automatic search blocked by policy without an earlier search', async ({ page, request }) => {
  const name = `pc-blocked-new-${Date.now()}`;
  await windowsNode(request, name);
  await scan(request, name, { scan: { status: 'failed', source: 'windows_update', policy: BLOCKED, error: 'Blocked by policy' }, patches: [] });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('patch-scan-status')).toContainText('Automatic search blocked');
  await expect(page.getByTestId('patch-scan-blocked')).toContainText(
    'is blocked by policy and no search has run yet - search with "Ignore the Windows Update policy (this search only)".');
});
