import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Updates tab's *Update client* says which client policies Octofleet's own search applied (drivers excluded
// and by which policy, Microsoft Update online blocked): the agent reports them with the scan (names invented).
const services = ['wuauserv', 'UsoSvc', 'BITS'].map((name) => ({ name, installed: true, state: 'Running', startType: 'Manual' }));

async function node(request: import('@playwright/test').APIRequestContext, name: string, policy: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, system: { os: { name: 'Microsoft Windows 11 Pro' } },
    security: { updateClient: {
      policies: [
        { key: 'WindowsUpdate', name: 'WUServer', value: 'https://updates.example.test:8531', origin: 'gpo' },
        { key: 'AU', name: 'UseWUServer', value: 1, origin: 'gpo' },
        { key: 'WindowsUpdate', name: 'ExcludeWUDriversInQualityUpdate', value: 1, origin: 'gpo' },
        { key: 'WindowsUpdate', name: 'DisableWindowsUpdateAccess', value: 1, origin: 'gpo' },
      ],
      services: [], autoUpdate: { serviceEnabled: true, notificationLevel: 4, lastSearchSuccess: null, lastInstallSuccess: null },
      windowsServices: services, rebootPending: false, configMgrClient: false, wsusServer: false,
      groupPolicyObjects: ['Workstation updates'], groupPolicyCacheRead: true, osBuild: 26100, osEdition: 'Professional', errors: [],
    } },
  } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: name, scan: { status: 'succeeded', source: 'wsus', server: 'https://updates.example.test:8531', policy },
    patches: [{ kb_id: 'KB5990001', title: '2026-12 Cumulative Update (KB5990001)', category: 'security', severity: 'Critical' }],
  } })).ok()).toBeTruthy();
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
});

test('Update client: the policies Octofleet\'s search applied', async ({ page, request }) => {
  const name = `e2e-wupol-${Date.now()}`;
  await node(request, name, { drivers_excluded: true, online_blocked: true, blocked: false, drivers_excluded_by: [
    { policy: 'excludeWuDriversInQualityUpdate', origin: 'gpo' }, { policy: 'dontSearchWindowsUpdate', origin: 'gpo' }] });
  await page.goto(`/nodes/${name}?tab=updates&updates=client`, { waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('update-client-search-policy');
  await expect(line.locator('[data-policy="driversExcluded"]')).toHaveText(
    'Drivers excluded by policy: Do not include drivers with Windows Updates · Group Policy; Turn off Windows Update device driver searching · Group Policy');
  await expect(line.locator('[data-policy="onlineBlocked"]')).toHaveText('Microsoft Update online blocked by policy: searches and installs only through the WSUS server');
  await expect(line.locator('[data-policy="blocked"]')).toHaveCount(0);
});

test('Update client: a search blocked by policy is red', async ({ page, request }) => {
  const name = `e2e-wupolb-${Date.now()}`;
  await node(request, name, { drivers_excluded: false, online_blocked: true, blocked: true, drivers_excluded_by: [] });
  await page.goto(`/nodes/${name}?tab=updates&updates=client`, { waitUntil: 'domcontentloaded' });
  const line = page.getByTestId('update-client-search-policy');
  await expect(line.locator('[data-policy="blocked"]')).toContainText('Blocked by policy');
  await expect(line.locator('[data-policy="driversIncluded"]')).toHaveText('Drivers included - no policy excludes them');
  await expect(line.locator('[data-policy="onlineBlocked"]')).toHaveCount(0);
});

// the agent's automatic search blocked by policy keeps the last search (no failed search): said apart, in the page font
test('Updates: a search blocked by policy - the reason in the page font, not monospace', async ({ page, request }) => {
  const name = `e2e-wupolf-${Date.now()}`;
  await node(request, name, { drivers_excluded: false, online_blocked: true, blocked: true, drivers_excluded_by: [] });
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: name, scan: { status: 'failed', source: 'windows_update', error: 'Blocked by policy: no WSUS server is configured',
      policy: { drivers_excluded: false, online_blocked: true, blocked: true, drivers_excluded_by: [] } },
    patches: [],
  } })).ok()).toBeTruthy();
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const reason = page.getByTestId('patch-scan-blocked');
  await expect(reason).toContainText("The agent's automatic search");
  await expect(reason).toContainText('was blocked by policy - not counted as failed; the list is from the last search that ran.');
  await expect(reason).toHaveAttribute('title', 'Blocked by policy: no WSUS server is configured');
  await expect(page.getByTestId('patch-scan-error')).toHaveCount(0);
  expect(await reason.evaluate((el) => getComputedStyle(el).fontFamily)).toBe(
    await page.locator('body').evaluate((el) => getComputedStyle(el).fontFamily));
});
