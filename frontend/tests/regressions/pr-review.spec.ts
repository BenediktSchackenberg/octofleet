import { test, expect, type Page, type Route } from '@playwright/test';

const user = { id: 'review-user', username: 'review', is_active: true, is_superuser: true, roles: ['admin'] };
const node = { id: '00000000-0000-0000-0000-000000000001', node_id: 'agent-123', hostname: 'srv-prod',
  os_name: 'Ubuntu', os_version: '24.04', groups: [], tags: [], last_seen: new Date().toISOString(), is_online: true };
const json = (route: Route, body: unknown) => route.fulfill({ json: body });

test.beforeEach(async ({ page }) => {
  await page.addInitScript((account) => {
    localStorage.setItem('token', 'synthetic-review-token');
    localStorage.setItem('user', JSON.stringify(account));
    localStorage.setItem('locale', 'en');
  }, user);
  // Catch all API requests: these tests cannot issue jobs or touch a running backend.
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/me')) return json(route, user);
    if (path.endsWith('/auth/permissions')) return json(route, { permissions: ['*'] });
    if (path.endsWith(`/nodes/${node.id}`)) return json(route, node);
    if (path.endsWith('/nodes/tree')) return route.fulfill({ status: 404, json: { detail: 'No fleet tree in this fixture' } });
    if (path.endsWith('/nodes/pick')) return json(route, { nodes: [], matched: 0, total: 1 });
    if (path.endsWith('/nodes')) return json(route, { nodes: [node], total: 1 });
    if (path.includes('/inventory/')) return route.fulfill({ status: 404, json: { detail: 'No inventory in this fixture' } });
    if (path.endsWith('/alerts') || path.endsWith('/alert-history')) return json(route, []);
    if (path.endsWith('/groups') || path.endsWith('/packages') || path.endsWith('/tags')) return json(route, []);
    if (path.endsWith('/jobs')) return json(route, { jobs: [], total: 0, command_types: [],
      counts: { total: 0, running: 0, pending: 0, failed: 0, success: 0, cancelled: 0 } });
    return json(route, {});
  });
});

test('remote node-ID matches remain selectable when the label is a different hostname', async ({ page }) => {
  await page.route('**/api/v1/nodes/pick?*', (route) => {
    const q = new URL(route.request().url()).searchParams.get('q');
    return json(route, { nodes: q === 'agent-123' ? [node] : [], matched: q === 'agent-123' ? 1 : 0, total: 1 });
  });
  await page.goto('/jobs');
  await page.getByRole('button', { name: /new job/i }).first().click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('combobox', { name: 'Device', exact: true }).fill('agent-123');
  await dialog.getByRole('option', { name: /srv-prod/ }).click();
  await expect(dialog.getByText('srv-prod', { exact: true })).toBeVisible();
});

const cves = Array.from({ length: 1105 }, (_, i) => ({ cve_id: `CVE-2026-${1000 + i}`,
  software_name: 'linux', software_version: '6.8', severity: 'HIGH', cvss_score: 7.5,
  packages: ['linux-image-generic'], fixed_version: '6.9', fix_status: 'fixed' }));

async function vulnerabilities(page: Page, failSecondPageOnce = false) {
  const requests: URL[] = [];
  let failed = false;
  await page.route('**/api/v1/vulnerabilities/node/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/groups')) return json(route, {
      node, count: cves.length, severity_counts: { CRITICAL: 0, HIGH: cves.length, MEDIUM: 0, LOW: 0, UNKNOWN: 0 },
      groups: [{ fix_unit: 'linux', fix_unit_version: '6.8', packages: ['linux-image-generic'], cve_count: cves.length,
        high: cves.length, critical: 0, medium: 0, low: 0, fixable_count: cves.length, unknown_fix_count: 0 }],
    });
    requests.push(url);
    const limit = Number(url.searchParams.get('limit') ?? 1000);
    const offset = Number(url.searchParams.get('offset') ?? 0);
    if (failSecondPageOnce && offset === 100 && !failed) {
      failed = true;
      return route.fulfill({ status: 503, json: { detail: 'Temporary test failure' } });
    }
    if (limit > 1000) return route.fulfill({ status: 422, json: { detail: 'limit must be <= 1000' } });
    const q = url.searchParams.get('q') ?? '';
    const rows = cves.filter((c) => c.cve_id.includes(q));
    return json(route, { node, vulnerabilities: rows.slice(offset, offset + limit), count: cves.length, matching: rows.length });
  });
  return requests;
}

for (const view of ['cves', 'groups']) {
  test(`${view}: reads beyond 1000 CVEs using bounded pages, without duplicates`, async ({ page }) => {
    const requests = await vulnerabilities(page);
    await page.goto(`/nodes/${node.id}?tab=vulnerabilities&view=${view}`);
    if (view === 'groups') await page.getByRole('cell', { name: /^linux 6.8/ }).click();
    const rows = page.getByRole('link', { name: /^CVE-2026-/ });
    await expect(rows).toHaveCount(100);
    for (let count = 200; count <= 1200; count += 100) {
      await page.getByRole('button', { name: /^Show \d+ more/ }).click();
      await expect(rows).toHaveCount(Math.min(count, 1105));
    }
    await expect(page.getByRole('button', { name: /^Show \d+ more/ })).toHaveCount(0);
    // StrictMode can issue the first request twice; each displayed CVE must still occur once.
    expect(new Set(await rows.allTextContents()).size).toBe(1105);
    expect([...new Set(requests.filter((u) => u.searchParams.has('offset')).map((u) => Number(u.searchParams.get('offset'))))])
      .toEqual(Array.from({ length: 12 }, (_, i) => i * 100));
    expect(requests.every((u) => Number(u.searchParams.get('limit')) <= 1000)).toBeTruthy();
    if (view === 'cves') {
      await page.getByRole('searchbox', { name: 'Search CVE or software' }).fill('CVE-2026-2104');
      await expect(rows).toHaveCount(1);
      await expect(rows).toContainText('CVE-2026-2104');
      expect(requests.at(-1)?.searchParams.get('offset')).toBe('0');
    }
  });
}

test('a failed next page preserves the CVEs and retries the same offset', async ({ page }) => {
  const requests = await vulnerabilities(page, true);
  await page.goto(`/nodes/${node.id}?tab=vulnerabilities&view=cves`);
  const rows = page.getByRole('link', { name: /^CVE-2026-/ });
  await expect(rows).toHaveCount(100);
  const more = page.getByRole('button', { name: /^Show \d+ more/ });
  const failed = page.waitForResponse((response) => response.status() === 503);
  await more.click();
  await failed;
  await expect(rows).toHaveCount(100);
  await expect(more).toBeEnabled();
  await more.click();
  await expect(rows).toHaveCount(200);
  expect(requests.filter((url) => url.searchParams.get('offset') === '100')).toHaveLength(2);
});

test('a retired Linux Logs bookmark opens Performance Overview', async ({ page }) => {
  await page.goto(`/nodes/${node.id}?tab=performance&perf=logs`);
  await expect(page.getByRole('button', { name: 'Overview', exact: true })).toHaveClass(/border-primary/);
  await expect(page).not.toHaveURL(/perf=logs/);
});

test('Windows keeps its Performance Logs tab and bookmark', async ({ page }) => {
  await page.route(`**/api/v1/nodes/${node.id}`, (route) => json(route, { ...node, os_name: 'Microsoft Windows Server 2022' }));
  await page.goto(`/nodes/${node.id}?tab=performance&perf=logs`);
  await expect(page.getByRole('button', { name: /^Logs \(/ })).toHaveClass(/border-primary/);
  await expect(page).toHaveURL(/perf=logs/);
});

test('node page: a node that holds a cluster address says so, the cluster name linked by its row UUID', async ({ page }) => {
  const asked: string[] = [];
  await page.route((url) => url.pathname.endsWith('/api/v1/discovered/cluster-addresses'), (route) => {
    asked.push(new URL(route.request().url()).searchParams.get('node') ?? '');
    return json(route, { addresses: [{ ip: '10.0.0.25', id: '00000000-0000-0000-0000-0000000000c1', name: 'CLU-01' }] });
  });
  await page.goto(`/nodes/${node.id}`);
  const line = page.getByTestId('node-cluster-addresses');
  await expect(line).toHaveText('Also holds the failover cluster address 10.0.0.25 (CLU-01)');
  await expect(line.getByRole('link')).toHaveAttribute('href', '/discovered?row=00000000-0000-0000-0000-0000000000c1');
  expect(asked).toContain(node.id);
});
