import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Updates beyond WSUS on a Windows node's Updates tab: "Also search Microsoft Update (ignores WSUS)" next to the
// search (WSUS nodes only, off), the comparison's updates in one collapsed block below the list (absent without
// a comparison), the list's header "via WSUS (approved updates only)", "behind Microsoft" in the search line
// from MSRC rows the test imports (made-up documents 1997-Nov / 1997-Dec for Windows 11 26H2, very low
// revisions), and "WSUS offers none" in the driver line. Names, KBs and IDs are invented.
const PRODUCT = '21946'; // MSRC: Windows 11 Version 26H2 for x64-based Systems (build 26300)
const WSUS = 'https://wsus.example.com:8531';
const update = (kb: string, title: string, n: number, extra = {}) => ({
  kb_id: kb, title, category: 'security', severity: 'Important', update_id: `e2eb0${n}00-0000-4000-8000-000000000001`, ...extra,
});
const CU_NOV = update('KB9970011', '1997-11 Cumulative Update for Windows 11 Version 26H2 (KB9970011)', 1);
const CU_DEC = update('KB9970012', '1997-12 Cumulative Update for Windows 11 Version 26H2 (KB9970012)', 2, { release_date: '1997-12-09', severity: 'Critical' });
const NET = update('KB9970013', '.NET Framework 4.8.1 update (KB9970013)', 3, { release_date: '1997-12-09' });

const msrcDocument = (id: string, released: string, kb: string | null, revision: number) => ({
  DocumentTitle: { Value: `${id} Security Updates` },
  DocumentTracking: { Identification: { ID: { Value: id } }, InitialReleaseDate: released, CurrentReleaseDate: released },
  Vulnerability: kb ? [{
    CVE: `CVE-1997-99${revision}`, Title: { Value: 'Test vulnerability' },
    ProductStatuses: [{ ProductID: [PRODUCT], Type: 3 }],
    Threats: [{ Type: 3, Description: { Value: 'Important' }, ProductID: [PRODUCT] }],
    CVSSScoreSets: [{ BaseScore: 7.8, ProductID: [PRODUCT] }],
    Remediations: [{ Description: { Value: kb }, ProductID: [PRODUCT], Type: 2, SubType: 'Security Update', FixedBuild: `10.0.26300.${revision}` }],
    RevisionHistory: [{ Number: '1.0', Date: released }],
  }] : [],
});

async function headers() {
  return { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
}

async function msrc(request: APIRequestContext, withFixes: boolean) {
  const h = await headers();
  for (const [id, released, kb, revision] of [['1997-Nov', '1997-11-11T08:00:00Z', '9970011', 100], ['1997-Dec', '1997-12-09T08:00:00Z', '9970012', 200]] as const) {
    const r = await request.post(`${API_URL}/api/v1/vulnerabilities/msrc/documents`, { headers: h, data: msrcDocument(id, released, withFixes ? kb : null, revision) });
    expect(r.ok(), await r.text()).toBeTruthy();
  }
}

async function windowsNode(request: APIRequestContext, name: string, build: string, source: 'wsus' | 'windows_update', comparison?: object) {
  const h = await headers();
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers: h, data: {
    hostname: name, nodeId: name, system: { os: { name: 'Microsoft Windows 11 Pro', version: '10.0', build } } } })).ok()).toBeTruthy();
  const r = await request.post(`${API_URL}/api/v1/patches/scan-results`, { headers: h, data: {
    node_id: name, patches: [CU_NOV],
    scan: { status: 'succeeded', source, server: source === 'wsus' ? WSUS : null,
      policy: { drivers_excluded: false, drivers_excluded_by: [], online_blocked: false, blocked: false } },
    ...(comparison ? { comparison } : {}),
  } });
  expect(r.ok(), await r.text()).toBeTruthy();
}

test.beforeAll(async ({ request }) => { await msrc(request, true); });
test.afterAll(async ({ request }) => { await msrc(request, false); });
test.beforeEach(async ({ page }) => { await page.addInitScript(() => localStorage.setItem('locale', 'en')); });

test('WSUS node with a comparison: tick box off, collapsed block below the list, status line facts, driver note', async ({ page, request }) => {
  const name = `e2e-beyond-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'succeeded', duration_seconds: 61.2, updates: [CU_DEC, CU_NOV, NET] });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });

  // the tick box: shown on a WSUS Windows node, off by default
  const compare = page.getByTestId('search-compare-mu');
  await expect(compare).toContainText('Also search Microsoft Update (ignores WSUS)');
  await expect(compare.getByRole('checkbox')).not.toBeChecked();

  // the status line: what the list is, and behind Microsoft (the KB on hover)
  const status = page.getByTestId('patch-scan-status');
  await expect(status.getByTestId('patch-scan-source')).toHaveText('via WSUS (approved updates only)');
  await expect(status.getByTestId('patch-scan-source')).not.toHaveClass(/text-amber-500/);
  await expect(status.getByTestId('patch-scan-source')).toHaveAttribute('title', new RegExp(`WSUS server: ${WSUS.replace(/[.:/]/g, '\\$&')}`));
  const behind = status.getByTestId('behind-microsoft');
  await expect(behind).toHaveText('Microsoft: Dec 1997 (1 month behind)');
  await expect(behind).toHaveAttribute('title', /KB9970012 \(Dec 1997, build 10\.0\.26300\.200\) - this node: build 10\.0\.26300\.150/);

  // the list is unchanged: only what WSUS offered
  const list = page.getByTestId('available-updates');
  await expect(list.locator('table').first().locator('tbody tr')).toHaveCount(1);
  await expect(list.locator('table').first()).toContainText('KB9970011');

  // the comparison: one block below the list, closed; only what WSUS did not offer, no checkboxes
  const block = list.getByTestId('not-offered-by-wsus');
  await expect(block).toBeVisible();
  expect(await block.getAttribute('open')).toBeNull();
  await expect(block.locator('summary')).toContainText(/Not offered by WSUS \(2\) - from a Microsoft Update search on \d/);
  await expect(block.locator('table')).toBeHidden();
  await block.locator('summary').click();
  await expect(block.locator('tbody tr')).toHaveCount(2);
  await expect(block.locator('tbody tr').first()).toContainText('KB9970012');
  await expect(block.locator('tbody tr').first()).toContainText('critical');
  await expect(block).not.toContainText('KB9970011');
  await expect(block.getByRole('checkbox')).toHaveCount(0);
  await expect(block).toContainText('Detection only');

  // drivers included, the WSUS search found none: said in the driver line
  await expect(list.getByTestId('driver-setting-effective')).toHaveText('Included - default - WSUS offers none');
});

test('no comparison: no block; up to date with Microsoft; Windows Update node: no tick box, no driver note', async ({ page, request }) => {
  const wsus = `e2e-beyond-n-${Date.now()}`;
  await windowsNode(request, wsus, '26300.200', 'wsus');
  await page.goto(`/nodes/${wsus}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const list = page.getByTestId('available-updates');
  await expect(list.locator('tbody tr')).toHaveCount(1);
  await expect(list.getByTestId('not-offered-by-wsus')).toHaveCount(0);
  await expect(list.getByTestId('not-offered-by-wsus-failed')).toHaveCount(0);
  await expect(page.getByTestId('behind-microsoft')).toHaveText('Microsoft: up to date (Dec 1997)');
  await expect(page.getByTestId('search-compare-mu')).toBeVisible();

  const wu = `e2e-beyond-wu-${Date.now()}`;
  await windowsNode(request, wu, '26300.150', 'windows_update');
  await page.goto(`/nodes/${wu}?tab=updates`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('patch-scan-source')).toHaveText('via Windows Update');
  await expect(page.getByTestId('available-updates').locator('tbody tr')).toHaveCount(1);
  await expect(page.getByTestId('search-compare-mu')).toHaveCount(0);
  await expect(page.getByTestId('driver-setting-wsus-none')).toHaveCount(0);
});

test('a failed comparison is one line with its reason; the list stays', async ({ page, request }) => {
  const name = `e2e-beyond-f-${Date.now()}`;
  await windowsNode(request, name, '26300.150', 'wsus', { status: 'failed', reason: 'no_connection', error: '0x8024402C: The server name could not be resolved' });
  await page.goto(`/nodes/${name}?tab=updates`, { waitUntil: 'domcontentloaded' });
  const list = page.getByTestId('available-updates');
  await expect(list.getByTestId('not-offered-by-wsus-failed')).toContainText('failed: no connection to Microsoft Update');
  await expect(list.getByTestId('not-offered-by-wsus-failed')).toHaveAttribute('title', /0x8024402C/);
  await expect(list.getByTestId('not-offered-by-wsus')).toHaveCount(0);
  await expect(list.locator('tbody tr')).toHaveCount(1);
});
