import { test, expect, type Route } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// The node page's Vulnerabilities tab in the style guide (docs/UI-STYLE.md): sections instead of a
// card, line tabs with the counts (by update, all CVEs, each severity - critical red, high amber),
// severities as coloured text, icons instead of badges and emojis, older kernels as their own section,
// and the CVE list filtered and paged by the server. CI has no scan data, so the API is answered here.

const GROUPS = {
  count: 3,
  severity_counts: { CRITICAL: 1, HIGH: 1, MEDIUM: 1, LOW: 0, UNKNOWN: 0 },
  groups: [
    { fix_unit: 'openssl', fix_unit_version: '3.0.13-0ubuntu3', kernel_state: null, packages: ['libssl3', 'openssl'],
      cve_count: 2, fixable_count: 2, unknown_fix_count: 0, critical: 1, high: 1, medium: 0, low: 0,
      max_severity: 'CRITICAL', max_cvss: 9.8, exploited_count: 1 },
    { fix_unit: 'linux', fix_unit_version: '7.0.0-44.44', kernel_state: 'pending', packages: ['linux-image-7.0.0-44-generic'],
      cve_count: 1, fixable_count: 0, unknown_fix_count: 0, critical: 0, high: 0, medium: 1, low: 0,
      max_severity: 'MEDIUM', max_cvss: 5.5, exploited_count: 0 },
  ],
  old_kernels: [{ fix_unit: 'linux', fix_unit_version: '7.0.0-38.38', packages: ['linux-image-7.0.0-38-generic', 'linux-modules-7.0.0-38-generic'] }],
  scan: { running_scan: null, last_completed_scan: { completed_at: new Date().toISOString(), status: 'completed', packages_scanned: 10, error_packages: 0 } },
  windows_updates: null,
};

const CVES = [
  { cve_id: 'CVE-2026-0001', software_name: 'openssl', software_version: '3.0.13-0ubuntu3', packages: ['libssl3'], severity: 'CRITICAL',
    cvss_score: 9.8, cvss_vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H', fixed_version: '3.0.13-0ubuntu3.1', fix_status: 'fixed', exploited: true },
  { cve_id: 'CVE-2026-0002', software_name: 'openssl', software_version: '3.0.13-0ubuntu3', packages: ['libssl3'], severity: 'HIGH',
    cvss_score: 7.5, cvss_vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H', fixed_version: '3.0.13-0ubuntu3.1', fix_status: 'fixed' },
  { cve_id: 'CVE-2026-0003', software_name: 'linux', software_version: '7.0.0-44.44', packages: ['linux-image-7.0.0-44-generic'], severity: 'MEDIUM',
    cvss_score: 5.5, cvss_vector: 'CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:H', fixed_version: null, fix_status: 'none' },
];

test('node page: Vulnerabilities tab with line tabs, coloured severities and older kernels', async ({ page, request }) => {
  const hostname = `e2e-node-vulns-layout-${Date.now()}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, system: { os: { name: 'Ubuntu 26.04 LTS' } },
    hardware: { cpu: { name: 'Test CPU', cores: 2 }, ram: { totalGB: 4 } },
  } })).ok()).toBeTruthy();

  const listRequests: URL[] = [];
  await page.route('**/api/v1/vulnerabilities/node/**', (route: Route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/groups')) return route.fulfill({ json: { node: { id: 'x', hostname }, ...GROUPS } });
    listRequests.push(url);
    const severity = url.searchParams.get('severity');
    const q = (url.searchParams.get('q') || '').toLowerCase();
    const matching = CVES.filter((v) => (!severity || v.severity === severity) && (!q || v.software_name.includes(q) || v.cve_id.toLowerCase().includes(q)));
    const limit = Number(url.searchParams.get('limit') || 1000);
    return route.fulfill({ json: { node: { id: 'x', hostname }, vulnerabilities: matching.slice(0, limit), count: 3,
      severity_counts: GROUPS.severity_counts, matching: matching.length, offset: 0 } });
  });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  await page.goto(`/nodes/${hostname}?tab=vulnerabilities`, { waitUntil: 'domcontentloaded' });
  const panel = page.getByRole('tabpanel', { name: /Vulnerabilities/ });
  await expect(panel.getByRole('heading', { name: 'Known vulnerabilities' })).toBeVisible();
  await expect(panel.locator('[data-slot=card]')).toHaveCount(0);  // sections, not boxes
  await expect(panel.getByText(/^Data from the scan of/)).toBeVisible();  // one line, no box

  // line tabs with the counts; critical red and high amber when there are any; no Unknown tab without one
  const filters = panel.getByRole('tablist', { name: 'Show vulnerabilities' });
  await expect(filters.getByRole('tab', { name: 'By update 2' })).toHaveAttribute('aria-selected', 'true');
  await expect(filters.getByRole('tab', { name: 'All CVEs 3' })).toBeVisible();
  await expect(filters.getByRole('tab', { name: 'Critical 1' })).toHaveClass(/text-red-500/);
  await expect(filters.getByRole('tab', { name: 'High 1' })).toHaveClass(/text-amber-500/);
  await expect(filters.getByRole('tab', { name: 'Low 0' })).not.toHaveClass(/text-(red|amber)-500/);
  await expect(filters.getByRole('tab', { name: /^Unknown/ })).toHaveCount(0);

  // by update: severities and the exploited count as coloured text, the pending kernel in amber
  const openssl = panel.getByRole('row', { name: /openssl/ });
  await expect(openssl.getByText('1 exploited')).toHaveClass(/text-red-500/);
  await expect(openssl.getByText('1 Critical')).toHaveClass(/text-red-500/);
  await expect(panel.getByRole('row', { name: /linux/ }).getByText('Reboot pending')).toHaveClass(/text-amber-500/);

  // older kernels: their own section, not counted, listed when opened
  await expect(panel.getByRole('heading', { name: 'Older kernels, not running (1)' })).toBeVisible();
  await panel.getByText('Show the 1 kernels').click();
  await expect(panel.getByRole('cell', { name: '7.0.0-38.38' })).toBeVisible();

  // a severity tab asks the server for that severity (a page of it) and goes into the URL
  await filters.getByRole('tab', { name: 'High 1' }).click();
  await expect(page).toHaveURL(/view=cves&severity=HIGH/);
  await expect(panel.getByRole('row', { name: /CVE-2026-0002/ }).getByText('High', { exact: true })).toHaveClass(/text-amber-500/);
  await expect(panel.getByRole('row', { name: /CVE-2026-0001/ })).toHaveCount(0);
  expect(listRequests.some((u) => u.searchParams.get('severity') === 'HIGH' && u.searchParams.get('limit') === '100')).toBeTruthy();

  // the search goes to the server once typing pauses
  await filters.getByRole('tab', { name: 'All CVEs 3' }).click();
  await panel.getByRole('searchbox', { name: 'Search CVE or software' }).fill('linux');
  await expect(panel.getByRole('row', { name: /CVE-2026-0003/ })).toBeVisible();
  await expect(panel.getByRole('row', { name: /CVE-2026-0001/ })).toHaveCount(0);
  await expect(page).toHaveURL(/q=linux/);
  expect(listRequests.some((u) => u.searchParams.get('q') === 'linux')).toBeTruthy();
  // a filtered list says so, and one click shows all again
  await expect(panel.getByText('1 of 3 CVEs shown, filtered by search "linux".')).toBeVisible();
  await page.goto(`/nodes/${hostname}?tab=vulnerabilities&view=cves&q=CVE-2026-0002&severity=HIGH`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('1 of 3 CVEs shown, filtered by High, search "CVE-2026-0002".')).toBeVisible();
  await page.getByRole('button', { name: 'Show all CVEs' }).click();
  await expect(page.getByRole('row', { name: /CVE-2026-0001/ })).toBeVisible();
  await expect(page.getByRole('searchbox', { name: 'Search CVE or software' })).toHaveValue('');
  await expect(page.getByText(/CVEs shown, filtered by/)).toHaveCount(0);
  await expect(page).not.toHaveURL(/severity=|q=/);

  // icons, not emojis
  const text = await panel.innerText();
  expect(text.match(/\p{Extended_Pictographic}/gu) ?? []).toEqual([]);

  // a link to one severity opens it
  await page.goto(`/nodes/${hostname}?tab=vulnerabilities&view=cves&severity=CRITICAL`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('tablist', { name: 'Show vulnerabilities' }).getByRole('tab', { name: 'Critical 1' })).toHaveAttribute('aria-selected', 'true');
  // an exploited CVE row carries the Exploited badge (the group rows keep their count as red text, above)
  await expect(page.getByRole('row', { name: /CVE-2026-0001/ }).getByText('Exploited', { exact: true })).toHaveClass(/bg-red-700/);
});
