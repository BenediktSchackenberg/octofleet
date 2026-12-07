import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The Windows Updates tab with drivers excluded for the node ("Include driver updates" off): the effective
// setting with its source, "Include drivers this time" on the search, drivers listed by such a search with
// their class, superseded updates hidden behind a toggle, and "Clear drivers" (names and IDs invented).
const GPU = 'PCI\\VEN_8086&DEV_A7A0';
const driver = (n: number, version: string, date: string, cls = 'Extension') => ({
  kb_id: `UPDATE-e2ed000${n}`, title: `Intel Corporation - ${cls} - ${version}`, category: 'driver',
  update_id: `e2ed000${n}-0000-4000-8000-000000000001`,
  driver: { hardware_id: GPU, model: 'Intel(R) Graphics', class: cls, provider: 'Intel Corporation', ver_date: date },
});
const PATCHES = [
  { kb_id: 'KB5990012', title: '2026-12 Cumulative Update (KB5990012)', category: 'security', severity: 'Critical',
    update_id: 'e2ec1200-0000-4000-8000-000000000001', superseded_ids: ['e2ec1100-0000-4000-8000-000000000001'] },
  { kb_id: 'KB5990011', title: '2026-11 Cumulative Update (KB5990011)', category: 'security', severity: 'Critical',
    update_id: 'e2ec1100-0000-4000-8000-000000000001' },
  driver(1, '32.0.101.7092', '2026-10-02'), driver(2, '32.0.101.7085', '2026-09-04'),
  { ...driver(3, '0.1.31.0', '2026-09-30', 'Firmware'), title: 'Dell Inc. - Firmware - 0.1.31.0' },
];

export async function driverNode(request: import('@playwright/test').APIRequestContext, name: string) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  expect((await request.put(`${API_URL}/api/v1/patches/update-settings/nodes/${name}`, { headers, data: { include_drivers: false } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: name, patches: PATCHES,
    scan: { status: 'succeeded', source: 'wsus', server: 'https://updates.example.test:8531', drivers_this_time: true,
      policy: { drivers_excluded: false, online_blocked: false, blocked: false,
        drivers_excluded_by: [{ policy: 'excludeWuDriversInQualityUpdate', origin: 'gpo' }] } },
  } })).ok()).toBeTruthy();
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
});

test('Updates tab: drivers excluded, a search with drivers this time, superseded hidden, clear drivers', async ({ page, request }) => {
  const name = `e2e-drivers-${Date.now()}`;
  await driverNode(request, name);
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const list = page.getByTestId('available-updates');
  await expect(list.getByTestId('driver-setting-effective')).toHaveText('Excluded - set on this node');
  await expect(list.getByTestId('drivers-this-time')).toBeVisible();
  // the option on the search, as drivers are excluded
  await expect(page.getByTestId('search-with-drivers')).toContainText('Include drivers this time');
  // superseded: the November update and the older extension driver are hidden, the toggle lists them
  await expect(list.locator('tbody tr')).toHaveCount(3);
  await expect(list).toContainText('Dell Inc. - Firmware - 0.1.31.0');
  await expect(list).toContainText('Driver · Firmware');
  await list.getByTestId('show-superseded').click();
  await expect(list.locator('tbody tr[data-superseded="true"]')).toHaveCount(2);
  await expect(list.locator('tbody tr[data-superseded="true"]').first()).toContainText('Superseded by');
  await expect(list.locator('tbody tr[data-superseded="true"] button[role="checkbox"]')).toHaveCount(0);  // never selected
  // each superseded update right below the one that replaces it
  const rows = list.locator('tbody tr');
  const texts = await rows.allInnerTexts();
  const at = (s: string) => texts.findIndex((r) => r.includes(s));
  expect(at('KB5990011')).toBe(at('KB5990012') + 1);
  expect(at('32.0.101.7085')).toBe(at('32.0.101.7092') + 1);
  // the driver's device under its title, not only on hover
  await expect(rows.nth(at('32.0.101.7092')).getByTestId('update-device')).toHaveText('Intel(R) Graphics');
  await expect(rows.nth(at('KB5990012')).getByTestId('update-device')).toHaveCount(0);
  // the drivers can be selected one by one
  await expect(list.getByRole('checkbox', { name: /Intel Corporation - Extension - 32.0.101.7092/ })).toBeVisible();
  // Clear drivers: the driver rows go
  await list.getByTestId('clear-drivers').click();
  await expect(list.getByTestId('clear-drivers')).toHaveCount(0);
  await expect(list).not.toContainText('Firmware');
  await expect(list).toContainText('2026-12 Cumulative Update');
});

test('Updates tab: the node follows its group, the fleet default is set on Fleet updates', async ({ page, request }) => {
  const name = `e2e-drivers-g-${Date.now()}`;
  await driverNode(request, name);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  await request.put(`${API_URL}/api/v1/patches/update-settings/nodes/${name}`, { headers, data: { include_drivers: null } });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  // the node's last search reported a Group Policy that excludes drivers: said after "Included"
  await expect(page.getByTestId('driver-setting-effective')).toHaveText(
    /^Included - (default|fleet default) - a client policy on this node excludes them$/);
  await page.goto('/patches/updates', { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('driver-setting-fleet')).toContainText('Driver updates (fleet default)');
});

test('Updates tab: drivers included by the setting, but a client policy excludes them - said next to it', async ({ page, request }) => {
  const name = `e2e-drvpol-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: name, patches: [PATCHES[0]],
    scan: { status: 'succeeded', source: 'wsus', server: 'https://updates.example.test:8531',
      policy: { drivers_excluded: true, online_blocked: false, blocked: false,
        drivers_excluded_by: [{ policy: 'excludeWuDriversInQualityUpdate', origin: 'gpo' }] } },
  } })).ok()).toBeTruthy();
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const setting = page.getByTestId('available-updates').getByTestId('driver-setting-effective');
  await expect(setting).toHaveText(/^Included - (default|fleet default) - a client policy on this node excludes them$/);
});

test('Updates tab: a long driver class is cut in its column, not run into "Found on"', async ({ page, request }) => {
  const name = `e2e-drvcls-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname: name, nodeId: name, system: { os: { name: 'Microsoft Windows 11 Pro' } } } })).ok()).toBeTruthy();
  const apo = { ...driver(4, '1.0.4.55794', '2026-05-14', 'AudioProcessingObject'),
    title: 'Microsoft Corporation AudioProcessingObject Driver Update (1.0.4.55794)' };
  expect((await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers, data: {
    node_id: name, patches: [apo], scan: { status: 'succeeded', source: 'windows_update', drivers_this_time: true },
  } })).ok()).toBeTruthy();
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const cell = page.getByTestId('available-updates').locator('tbody tr').first().locator('td').nth(3);
  await expect(cell).toContainText('Driver · AudioProcessingObject');
  // nothing sticks out of the cell (before: the class ran over the date next to it)
  expect(await cell.evaluate((td) => td.scrollWidth <= td.clientWidth)).toBe(true);
  await expect(cell.getByTestId('update-type')).toHaveAttribute('title', 'Driver · AudioProcessingObject');
});
