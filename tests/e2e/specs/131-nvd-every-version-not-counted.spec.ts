import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// NVD entries that name every version of a product (backend/nvd_unbounded.py) on the node's Vulnerabilities tab:
// a Windows node with Chrome 158.0.8127.109, scanned against the CI stack's NVD fixture. CVE-2026-148091 (a range up
// to 159.0.8154.58) counts; CVE-2012-4930 (Chrome "*", 2012) is listed apart in its own section, with the reason, and
// not counted - the tab's count and the CVE list have only the ranged one.
const RUN = Date.now().toString(36);
const COUNTED = 'CVE-2026-148091';
const APART = 'CVE-2012-4930';

async function api(request: APIRequestContext, method: 'get' | 'post', path: string, data?: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const r = await request[method](`${API_URL}/api/v1${path}`, { headers, data });
  expect(r.ok(), `${path}: ${await r.text()}`).toBeTruthy();
  return r.json();
}

const hostname = `e2e-every-version-${RUN}`;
// the same CVE on two side-by-side Chrome versions: one CVE, two findings - the heading names both numbers
const hostname2 = `e2e-every-version-two-${RUN}`;

test.describe.configure({ mode: 'serial' });

test.beforeAll(async ({ request }) => {
  test.setTimeout(300_000);  // a fresh stack: the store's first import comes first
  await expect.poll(async () => {
    const state = await api(request, 'get', '/vulnerabilities/store');
    if (!state.store.ready) await api(request, 'post', '/vulnerabilities/store/import');
    return state.store.ready;
  }, { timeout: 240_000, intervals: [2_000] }).toBe(true);
  const common = { hostname, nodeId: hostname };
  await api(request, 'post', '/inventory/system', { ...common, os: { name: 'Microsoft Windows 11 Pro', version: '10.0', build: '26200.7462' } });
  await api(request, 'post', '/inventory/software', { ...common, programs: [{ name: 'Google Chrome', version: '158.0.8127.109', publisher: 'Google LLC' }] });
  let scanId = 0;
  await expect.poll(async () => {  // another scan may be running
    const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
    const r = await request.post(`${API_URL}/api/v1/vulnerabilities/scan?node=${hostname}`, { headers, data: {} });
    if (r.ok()) scanId = (await r.json()).scan_id;
    return scanId;
  }, { timeout: 120_000 }).toBeGreaterThan(0);
  await expect.poll(async () => (await api(request, 'get', `/vulnerabilities/scans/${scanId}`)).status, { timeout: 120_000 }).toBe('completed');
  await expect.poll(async () => (await api(request, 'get', `/vulnerabilities/node/${hostname}/groups`)).count, { timeout: 60_000 }).toBe(1);

  const common2 = { hostname: hostname2, nodeId: hostname2 };
  await api(request, 'post', '/inventory/system', { ...common2, os: { name: 'Microsoft Windows 11 Pro', version: '10.0', build: '26200.7462' } });
  await api(request, 'post', '/inventory/software', { ...common2, programs: [
    { name: 'Google Chrome', version: '158.0.8127.109', publisher: 'Google LLC' },
    { name: 'Google Chrome', version: '158.0.8127.110', publisher: 'Google LLC' },
  ] });
  let scanId2 = 0;
  await expect.poll(async () => {
    const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
    const r = await request.post(`${API_URL}/api/v1/vulnerabilities/scan?node=${hostname2}`, { headers, data: {} });
    if (r.ok()) scanId2 = (await r.json()).scan_id;
    return scanId2;
  }, { timeout: 120_000 }).toBeGreaterThan(0);
  await expect.poll(async () => (await api(request, 'get', `/vulnerabilities/scans/${scanId2}`)).status, { timeout: 120_000 }).toBe('completed');
  await expect.poll(async () => (await api(request, 'get', `/vulnerabilities/node/${hostname2}`)).not_counted?.findings?.length ?? 0,
    { timeout: 60_000 }).toBe(2);
});

for (const scheme of ['light', 'dark'] as const) {
  test(`node Vulnerabilities tab: "every version" CVE listed apart with its reason (${scheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    await page.goto(`/nodes/${hostname}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });
    const section = page.getByTestId('not-counted-section');
    await expect(section.getByRole('heading', { name: 'Not counted: NVD lists every version (1)' })).toBeVisible({ timeout: 30_000 });
    await expect(section).toContainText('They do not count in the numbers above');
    await section.getByText('Show the 1 findings').click();
    const row = section.getByTestId('not-counted-row');
    await expect(row).toHaveCount(1);
    await expect(row).toContainText(APART);
    await expect(row).toContainText('Google Chrome');
    await expect(row).toContainText('158.0.8127.109');
    await expect(row).toContainText('NVD lists every version of Google Chrome for this 2012 CVE, without a version range.');
    await expect(row).toContainText('release lines later');
    // the counted list has only the ranged CVE
    await expect(page.getByRole('tab', { name: /Vulnerabilities \(1/ })).toBeVisible();
    await section.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `screenshots/nvd-every-version-not-counted-${scheme}.png`, fullPage: true });

    await page.goto(`/nodes/${hostname}?tab=vulnerabilities&view=cves`, { waitUntil: 'domcontentloaded' });
    const panel = page.getByRole('tabpanel').first();
    await expect(panel.getByRole('link', { name: COUNTED })).toBeVisible({ timeout: 30_000 });
    // not among the counted CVEs (the section apart is closed: its links are hidden), only in the section
    await expect(page.getByRole('link', { name: APART })).toHaveCount(0);
    const apart = page.getByTestId('not-counted-section');
    await apart.getByText('Show the 1 findings').click();
    await expect(page.getByRole('link', { name: APART })).toHaveCount(1);
    await expect(apart.getByRole('link', { name: APART })).toHaveCount(1);
  });
}

test('one CVE on two programs: the heading counts CVEs and findings', async ({ page, request }) => {
  const data = await api(request, 'get', `/vulnerabilities/node/${hostname2}`);
  expect(data.not_counted.count).toBe(1);  // distinct CVEs
  expect(data.not_counted.findings.map((f: { cve_id: string }) => f.cve_id)).toEqual([APART, APART]);
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname2}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('not-counted-section');
  await expect(section.getByRole('heading', { name: 'Not counted: NVD lists every version (1 CVEs, 2 findings)' })).toBeVisible({ timeout: 30_000 });
  await section.getByText('Show the 2 findings').click();
  await expect(section.getByTestId('not-counted-row')).toHaveCount(2);
});
