import { test, expect } from '@playwright/test';
import { fetchRouted } from './helpers';

// The fleet Vulnerabilities page in the style guide (docs/UI-STYLE.md): the numbers once in a summary,
// line tabs, one table per list; rows open the object - a node its Vulnerabilities tab, an update its
// CVEs and nodes (a count per CVE, the nodes a page at a time), a CVE the fleet lookup.
const NODE = 'e2e-fleet-node';
// Links go by the node UUID: node pages resolve UUIDs and agent IDs, and an agent ID can differ from the hostname.
const NODE_ID = '00000000-0000-0000-0000-000000000002';
const UPDATE = { software_name: 'e2e-fleet-update', software_version: '2.0-1' };

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/vulnerabilities/summary', async (route) => {
    const routed = await fetchRouted(route);
    if (!routed) return;
    await route.fulfill({ json: { ...routed.json, severity_counts: { CRITICAL: 2, HIGH: 5, MEDIUM: 7, LOW: 1 }, affected_nodes: 1,
      top_cves: [{ cve_id: 'CVE-2026-0001', software_name: UPDATE.software_name, cvss_score: 9.8,
        cvss_vector: 'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H', severity: 'CRITICAL', description: 'e2e', affected_nodes: 1 }] } });
  });
  await page.route('**/api/v1/vulnerabilities/by-node*', (route) => route.fulfill({ json: { total: 1, limit: 100, offset: 0, nodes: [{
    id: NODE_ID, hostname: NODE, os_type: 'Ubuntu 24.04', last_seen: null,
    total_vulns: 15, critical: 2, high: 5, medium: 7, low: 1, max_cvss: 9.8, max_severity: 'CRITICAL', affected_software_count: 1,
    max_cvss_cve: 'CVE-2026-0001', max_cvss_unit: UPDATE.software_name, max_cvss_severity: 'CRITICAL', max_cvss_vector: null,
  }] } }));
  await page.route('**/api/v1/vulnerabilities/by-software', (route) => route.fulfill({ json: { software: [{
    ...UPDATE, vuln_count: 15, max_cvss: 9.8, max_cvss_vector: null, max_severity: 'CRITICAL', critical: 2, high: 5, affected_nodes: 1,
  }] } }));
  await page.route('**/api/v1/vulnerabilities/by-software/cves*', (route) => route.fulfill({ json: {
    count: 1, update_offered_nodes: 1, fix_offered_nodes: 1, vulnerabilities: [{
    cve_id: 'CVE-2026-0001', affected_nodes: 1, fix_offered_nodes: 1, packages: ['libe2e'], description: 'e2e', cvss_score: 9.8, cvss_vector: null,
    severity: 'CRITICAL', published_date: null, fixed_version: '2.0-2', fix_status: 'fixed', exploited: false,
  }] } }));
  await page.route('**/api/v1/vulnerabilities/by-software/nodes*', (route) => route.fulfill({ json: { total: 1, nodes: [{
    node_id: NODE_ID, hostname: NODE, os_name: 'Ubuntu', os_version: '24.04', cves: 15,
    offered_version: '2.0-2', fixes: 15,
  }] } }));
  await page.route('**/api/v1/vulnerabilities/fix-offered*', (route) => route.fulfill({ json: { nodes: 1, updates: 1, software: [{
    ...UPDATE, vuln_count: 15, max_cvss: 9.8, max_cvss_vector: null, max_severity: 'CRITICAL', critical: 2, high: 5, affected_nodes: 1,
    update_offered_nodes: 1,
  }] } }));
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate(() => localStorage.setItem('locale', 'en'));
});

test.afterEach(async ({ page }) => {
  await page.evaluate(() => localStorage.removeItem('locale'));
});

test('summary once, line tabs, a node row opens the node', async ({ page }) => {
  await page.goto('/vulnerabilities', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Vulnerabilities', exact: true })).toBeVisible();
  await expect(page.getByText('CVEs by severity')).toBeVisible();
  for (const name of ['Nodes', 'Updates', 'Top CVEs', 'Scans']) await expect(page.getByRole('tab', { name: new RegExp(`^${name}`) })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Overview' })).toHaveCount(0);

  // critical opens the nodes that have critical CVEs
  await page.getByRole('button', { name: '2', exact: true }).click();
  await expect(page).toHaveURL(/tab=nodes&severity=critical/);
  await expect(page.getByRole('button', { name: /Only nodes with Critical CVEs/ })).toBeVisible();

  await page.getByRole('row', { name: new RegExp(NODE) }).getByRole('cell').nth(1).click();
  await expect(page).toHaveURL(new RegExp(`/nodes/${NODE_ID}\\?tab=vulnerabilities`));
});

test('an update opens its CVEs with node counts and its nodes', async ({ page }) => {
  await page.goto('/vulnerabilities?tab=software', { waitUntil: 'domcontentloaded' });
  await page.getByRole('row', { name: new RegExp(UPDATE.software_name) }).click();
  await expect(page.getByText('CVEs (1)')).toBeVisible();
  await expect(page.getByText('Affected nodes (1)')).toBeVisible();
  await expect(page.getByRole('link', { name: NODE })).toHaveAttribute('href',
    `/nodes/${NODE_ID}?tab=vulnerabilities&unit=${UPDATE.software_name}&unit_version=${encodeURIComponent(UPDATE.software_version)}`);
  await expect(page).toHaveURL(/software=e2e-fleet-update/);
});

test('a top CVE opens the fleet lookup', async ({ page }) => {
  await page.goto('/vulnerabilities?tab=cves', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'CVE-2026-0001' }).click();
  await expect(page).toHaveURL(/cve=CVE-2026-0001/);
});

test('fixes: the summary opens the updates offered now; an update says on how many nodes its fix is offered', async ({ page }) => {
  await page.goto('/vulnerabilities', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: '1 nodes · 1 vulnerable updates' }).click();
  await expect(page).toHaveURL(/tab=software&view=offered/);
  await expect(page.getByRole('tab', { name: /^Update available/ })).toHaveAttribute('data-state', 'active');
  await page.getByRole('row', { name: new RegExp(UPDATE.software_name) }).click();
  await expect(page.getByText('The fix is offered on 1 of 1 nodes')).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'Nodes with the fix' })).toBeVisible();
  await expect(page.getByRole('cell', { name: '2.0-2' }).last()).toBeVisible();
});
