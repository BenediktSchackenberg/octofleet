import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// Settings -> Failover clusters Off (spec 146) hides the cluster pages: never at the same time as the specs that open them
runAlone('failover-clusters');

// Settings -> Failover clusters (Auto / On / Off): Auto without a known cluster hides Fleet -> Clusters, Auto with one
// shows it, Off hides the link and the pages (the route says so, with the link to the setting) and the agents' live-data
// answer says clusterDetail: false. Light and dark.
const SETTING = `${API_URL}/api/v1/settings/failover-clusters`;
const AGENT = { 'X-API-Key': process.env.TEST_API_KEY || 'ci-test-api-key', 'Content-Type': 'application/json' };

async function setMode(request: APIRequestContext, mode: 'auto' | 'on' | 'off') {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const r = await request.put(SETTING, { headers, data: { mode } });
  expect(r.ok()).toBeTruthy();
  return r.json();
}

/** Fleet's sub-items are listed while a Fleet page is open */
async function clustersLink(page: Page) {
  await page.goto('/nodes', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('nav a[href="/nodes"]').first()).toBeVisible();
  return page.locator('nav a[href="/clusters"]');
}

async function pushCluster(request: APIRequestContext, tag: string) {
  const host = `e2e-cset-${tag}`;
  const cluster = { member: true, state: 'member', name: `E2E-SET-${tag}`, nodes: [host], s2d: false, error: null,
    inventory: { id: crypto.randomUUID(), idSource: 'wmi', name: `E2E-SET-${tag}`, s2d: false, readAt: new Date().toISOString(),
                 parts: { nodes: { ok: true, ms: 5, items: [{ name: host, state: 0, stateName: 'Up' }] } } } };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers: AGENT, data: {
    hostname: host, nodeId: host, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  return host;
}

test.describe.configure({ mode: 'serial' });

for (const scheme of ['light', 'dark'] as const) {
test(`failover cluster setting: Auto, Off, the page and the agents' switch (${scheme})`, async ({ page, request }) => {
  const tag = `${scheme}-${Date.now()}`;
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  try {
    // Auto (the default) without a known cluster: no link. A fresh database has none; later in a full run another spec
    // may have reported one, then this step shows the server's answer as it would be without (clustersKnown false).
    const before = await setMode(request, 'auto');
    expect(before.default).toBe('auto');
    if (before.clustersKnown) {
      await page.route('**/api/v1/settings/failover-clusters', (route) =>
        route.fulfill({ json: { ...before, clustersKnown: false, shown: false } }));
    }
    await expect(await clustersLink(page)).toHaveCount(0);
    await page.unroute('**/api/v1/settings/failover-clusters');

    // a node reports a cluster: Auto shows Fleet -> Clusters
    const host = await pushCluster(request, tag);
    const auto = await setMode(request, 'auto');
    expect([auto.clustersKnown, auto.shown]).toEqual([true, true]);
    await expect(await clustersLink(page)).toHaveCount(1);

    // Settings -> Failover clusters: switch to Off on the page
    await page.goto('/settings/failover-clusters', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1, name: 'Failover clusters' })).toBeVisible();
    const box = page.getByTestId('cluster-setting');
    await expect(box.getByRole('radio', { name: /Auto \(default\)/ })).toBeChecked();
    await expect(page.getByTestId('cluster-setting-state')).toHaveText(
      'A node has reported a failover cluster. Fleet -> Clusters is shown.');
    await expect(box).toContainText('Octofleet never restarts a cluster node');
    await expect(box).toContainText('only in a maintenance window');
    await page.getByTestId('cluster-setting').screenshot({ path: `screenshots/cluster-setting-${scheme}.png` });
    await box.getByRole('radio', { name: /^Off/ }).check();
    await box.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByTestId('cluster-setting-state')).toContainText('Fleet -> Clusters is hidden.');
    // the sidebar follows at once (no reload)
    await expect(page.locator('nav a[href="/clusters"]')).toHaveCount(0);

    // Off: no link, the page says so with the link to the setting
    await expect(await clustersLink(page)).toHaveCount(0);
    await page.goto('/clusters', { waitUntil: 'domcontentloaded' });
    const off = page.getByTestId('clusters-off');
    await expect(off).toContainText('Failover clusters are turned off in Settings.');
    await expect(off.getByRole('link', { name: 'Open the setting' })).toHaveAttribute('href', '/settings/failover-clusters');
    await expect(page.getByTestId('clusters-table')).toHaveCount(0);
    await off.screenshot({ path: `screenshots/clusters-off-${scheme}.png` });

    // the agent's config (its live-data answer) says: no cluster details
    const live = await request.post(`${API_URL}/api/v1/live-data`, { headers: AGENT, data: {
      nodeId: host, metrics: { cpuPercent: 3, memoryPercent: 40, diskPercent: 50 } } });
    expect(live.ok()).toBeTruthy();
    expect((await live.json()).clusterDetail).toBe(false);

    // the audit has the change
    const audit = await request.get(`${API_URL}/api/v1/audit?action=settings.failover_clusters&limit=5`, {
      headers: await getAuthHeaders() });
    expect(audit.ok()).toBeTruthy();
    expect((await audit.json()).entries.length).toBeGreaterThan(0);
  } finally {
    await setMode(request, 'auto');
  }
});
}
