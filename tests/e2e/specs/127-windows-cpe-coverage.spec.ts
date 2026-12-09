import { test, expect, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// A node's Vulnerabilities tab tells the truth: a node no scan has covered yet says "Not scanned yet" (not "0" from
// a scan that ran before it existed), and a scanned node with programs the scan skipped says how many next to the
// count - "(0)" is never shown alone. The node's two programs have no publisher (not checked; CI needs no network);
// names are invented. CI's automatic scans are due after a day, so the node stays unscanned until "Scan now".
async function windowsNode(request: APIRequestContext, hostname: string) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  for (const [path, body] of [
    ['system', { os: { name: 'Microsoft Windows Server 2025 Standard', version: '10.0', build: '26100.32522' } }],
    ['software', { programs: [{ name: 'Contoso Lab Monitor', version: '2.4.1' }, { name: 'Fabrikam Label Printer', version: '7.0.3' }] }],
  ] as const) {
    const r = await request.post(`${API_URL}/api/v1/inventory/${path}`, { headers, data: { hostname, nodeId: hostname, ...body } });
    expect(r.ok(), await r.text()).toBeTruthy();
  }
}

test('a new node is not scanned yet; after its scan the skipped programs are named next to the count', async ({ page, request }) => {
  const hostname = `e2e-cpe-coverage-${Date.now()}`;
  await windowsNode(request, hostname);
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/nodes/${hostname}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });

  const tab = page.getByRole('tab', { name: /^Vulnerabilities \(/ });
  const panel = page.getByRole('tabpanel', { name: /Vulnerabilities/ });
  await expect(tab).toHaveText('Vulnerabilities (not scanned)');
  await expect(panel.getByRole('status').filter({ hasText: /^Not scanned yet - the node was added at / })).toBeVisible();
  await expect(panel.getByText(/^Data from the scan of/)).toHaveCount(0);
  await expect(panel.getByText('No CVEs are stored for this node', { exact: false })).toHaveCount(0);

  await panel.getByRole('button', { name: 'Scan now' }).click();
  await expect(page.getByText('Scan finished: 0 software versions checked.')).toBeVisible({ timeout: 30_000 });
  await expect(tab).toHaveText('Vulnerabilities (0 · 2 not checked)', { timeout: 10_000 });
  await expect(panel.getByText(/^Data from the scan of this node at /)).toBeVisible();

  // the line next to the count opens the programs with the reason; admins get the mapping page
  const toggle = panel.getByTestId('not-checked-toggle');
  await expect(toggle).toHaveText('2 of 2 programs not checked');
  await expect(panel.getByRole('link', { name: 'Map programs to NVD products' })).toHaveAttribute('href', '/settings/vulnerability-mappings');
  await toggle.click();
  const list = panel.getByTestId('not-checked-list');
  await expect(list.getByRole('row')).toHaveCount(3);
  await expect(list.getByRole('row', { name: /Contoso Lab Monitor 2\.4\.1 - Publisher is missing/ })).toBeVisible();
  await expect(list.getByRole('row', { name: /Fabrikam Label Printer 7\.0\.3/ })).toBeVisible();
  await toggle.click();
  await expect(list).toHaveCount(0);
});

test('German: the tab label and the line say the same', async ({ page, request }) => {
  const hostname = `e2e-cpe-coverage-de-${Date.now()}`;
  await windowsNode(request, hostname);
  await page.addInitScript(() => localStorage.setItem('locale', 'de'));
  await page.goto(`/nodes/${hostname}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('tab', { name: /^Schwachstellen \(/ })).toHaveText('Schwachstellen (nicht gescannt)');
  await expect(page.getByRole('status').filter({ hasText: /^Noch nicht gescannt/ })).toBeVisible();
});
