import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Installed updates no device names (Windows lists them only as "Update"): the name the server looked up at
// Microsoft, muted, with where it is from as hover text, and the Update Catalog link kept. The CI stack answers the
// lookup from its fixture server (trimmed real Update Catalog and support pages): the cache rows are seeded through
// POST /vulnerabilities/kb-titles/lookup. And the setting on Vulnerabilities -> Scans. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`installed updates: names looked up at Microsoft, and the setting (${scheme})`, async ({ page, request }) => {
  const hostname = `e2e-kbname-${scheme}-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const post = async (path: string, data: object) => {
    const r = await request.post(`${API_URL}/api/v1${path}`, { headers, data });
    expect(r.ok(), `${path}: ${r.status()} ${await r.text()}`).toBeTruthy();
    return r.json();
  };
  await post('/inventory/system', { hostname, nodeId: hostname,
    os: { name: 'Microsoft Windows 11 Pro', version: '10.0', build: '26100.7462' } });
  await post('/inventory/hardware', { hostname, nodeId: hostname, cpu: { name: 'Test CPU', architecture: 'x64' } });
  await post('/inventory/hotfixes', { hostname, nodeId: hostname, hotfixes: [
    { hotfixId: 'KB5143579', description: 'Security Update', installedOn: '2026-12-10' },
    { hotfixId: 'KB5050575', description: 'Update', installedOn: '2025-07-08' },
  ] });
  await post('/vulnerabilities/kb-titles/lookup', { kbs: ['KB5143579', 'KB5050575'] });

  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1440, height: 1600 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=updates`, { waitUntil: 'domcontentloaded' });

  const row = (kb: string) => page.locator('tr', { has: page.getByText(kb, { exact: true }) }).first();
  const catalog = row('KB5143579').getByTestId('hotfix-looked-up');
  await catalog.scrollIntoViewIfNeeded();
  // the catalog's row for this node: 24H2 (build 26100) on x64
  await expect(catalog).toContainText('2026-12 Cumulative Update for Windows 11, version 24H2 for x64-based Systems (KB5143579) (26100.10251)');
  await expect(catalog).toHaveAttribute('title', /Name from the Microsoft Update Catalog/);
  await expect(catalog).toHaveClass(/text-muted-foreground/);
  // the long name is cut, the link is not: it ends inside the cell
  const [cell, link] = [await catalog.boundingBox(), await catalog.getByRole('link', { name: 'Update Catalog' }).boundingBox()];
  expect(link!.x + link!.width).toBeLessThanOrEqual(cell!.x + cell!.width);
  await expect(catalog.getByRole('link', { name: 'Update Catalog' }))
    .toHaveAttribute('href', /catalog\.update\.microsoft\.com\/Search\.aspx\?q=KB5143579/);
  const support = row('KB5050575').getByTestId('hotfix-looked-up');
  await expect(support).toContainText('KB5050575: Out of Box Experience update for Windows 11, version 24H2');
  await expect(support).toHaveAttribute('title', /Name from Microsoft Support/);
  await expect(row('KB5143579')).toContainText('Cumulative update');  // the type follows the looked-up name
  await page.screenshot({ path: `screenshots/155-kb-names-node-${scheme}.png`, fullPage: false });

  // the setting, next to the MSRC interval; off and on again
  await page.goto('/vulnerabilities?tab=scans', { waitUntil: 'domcontentloaded' });
  const block = page.getByTestId('kb-names');
  await block.scrollIntoViewIfNeeded();
  const toggle = block.getByTestId('kb-names-switch');
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await expect(block.getByTestId('kb-names-state')).toContainText(/Names found: [1-9]/);
  await page.screenshot({ path: `screenshots/155-kb-names-setting-${scheme}.png`, fullPage: false });
  try {
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-checked', 'false');
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('kb-names-switch')).toHaveAttribute('aria-checked', 'false');
    await page.getByTestId('kb-names-switch').click();
    await expect(page.getByTestId('kb-names-switch')).toHaveAttribute('aria-checked', 'true');
  } finally {
    await request.put(`${API_URL}/api/v1/vulnerabilities/kb-titles/setting`, { headers, data: { enabled: true } });
  }
});
}
