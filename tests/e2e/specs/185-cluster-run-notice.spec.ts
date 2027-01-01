import { test, expect } from '@playwright/test';
import { act, check, cluster, reply, take } from './cluster-run-agent';
import { API_URL, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

// Whoever started a run learns on every page that it waits for them and how it ended: a popup once, and one entry in the
// bell that follows the run. A role that did not move says why, with the events of the nodes. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster run: bell and popup of its starter, why a role did not move (${scheme})`, async ({ page, request }) => {
  const tag = `${scheme}n-${Date.now()}`;
  const { headers, clusterId, name, first, order, windows } = await cluster(request, tag);
  const names = order;
  try {
    for (const hostname of names) {
      expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname, nodeId: hostname,
        system: { os: { name: 'Microsoft Windows Server 2025 Datacenter', agentVersion: '0.12.2.0', agentCapabilities: ['cluster_events'] } } } })).ok()).toBeTruthy();
    }
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.addInitScript(() => localStorage.setItem('locale', 'en'));
    const events = async (hostname: string, list: object[] = []) =>
      reply(request, await take(request, hostname, 'cluster_events'), { kind: 'cluster_events_result', events: list, logs: [{ log: 'System', count: list.length }] });

    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } });
    expect(started.ok()).toBeTruthy();
    const runId = (await started.json()).id as string;
    expect(await check(request, first)).toBe('drain');
    for (const hostname of names) await events(hostname);

    // another page: the popup, with the way to the run
    await page.goto('/nodes', { waitUntil: 'domcontentloaded' });
    const popup = page.locator('[data-sonner-toast]').filter({ hasText: name });
    await expect(popup).toContainText(`Cluster run of ${name} waits for you`, { timeout: 20_000 });
    await expect(popup).toContainText(`Drain on ${first}`);
    await page.screenshot({ path: `screenshots/cluster-run-notice-popup-${scheme}.png` });
    const entry = page.getByRole('link').filter({ hasText: name });
    await page.getByTestId('notifications-bell').click();
    await expect(entry).toHaveCount(1);
    await expect(entry).toContainText(`Drain on ${first}`);
    await expect(page.getByTestId('notifications-panel')).toHaveCSS('opacity', '1');
    await page.screenshot({ path: `screenshots/cluster-run-notice-bell-${scheme}.png` });

    // after a reload the bell still has it, the popup does not come again
    await page.reload({ waitUntil: 'domcontentloaded' });
    const asked = page.waitForResponse((r) => r.url().endsWith('/api/v1/notices') && r.ok());
    await asked;
    await page.getByTestId('notifications-bell').click();
    await expect(entry).toHaveCount(1);
    await expect(popup).toHaveCount(0);

    // the run's page: confirmed there, the entry is gone; the drain says what it waits for
    await entry.click();
    await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/${runId}$`));
    await page.getByTestId('cluster-run-confirm-step').click();
    const drain = await take(request, first, 'cluster_step');
    expect((await request.post(`${API_URL}/api/v1/jobs/instances/${drain.instanceId}/progress`, { headers, data: {
      roles: [{ name: 'Cluster Group', type: 1 }], resources: [{ name: 'Health', type: 'Health Service', role: 'SDDC Group', state: 130 }] } })).ok()).toBeTruthy();
    await expect(page.getByTestId('cluster-run-drain-wait')).toContainText('Health (SDDC Group): going offline', { timeout: 15_000 });
    await expect(page.getByTestId('cluster-run-drain-wait')).toContainText('Still on the node: Cluster Group');
    await page.screenshot({ path: `screenshots/cluster-run-drain-wait-${scheme}.png`, fullPage: true });

    // it fails: no popup on its own page, the nodes' events with the hint and its source
    await act(request, first, 'failed', {}, drain);
    await events(first, [{ id: 21024, time: new Date().toISOString(), level: 2, provider: 'Microsoft-Windows-Hyper-V-VMMS', recordId: 5,
      log: 'Microsoft-Windows-Hyper-V-VMMS-Admin', text: "VM1 stays on its node. (0x8007000E)" }]);
    for (const hostname of names.filter((n) => n !== first)) await events(hostname);
    const why = page.getByTestId('cluster-run-events');
    await expect(why.getByTestId('cluster-run-event')).toContainText('0x8007000E', { timeout: 15_000 });
    await expect(why.getByTestId('cluster-run-event')).toContainText('21024');
    await expect(why.getByTestId('cluster-run-event-hint')).toContainText('did not have enough free memory');
    await expect(why.getByRole('link', { name: 'Microsoft Learn' })).toBeVisible();
    await expect(why.getByTestId('cluster-run-event-none')).toContainText('No errors or warnings');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({ path: `screenshots/cluster-run-events-${scheme}.png`, fullPage: true });
    await page.getByTestId('notifications-bell').click();
    await expect(entry.filter({ hasText: 'failed' })).toHaveCount(1, { timeout: 20_000 });
    await expect(popup).toHaveCount(0);
    await expect(page.getByTestId('notifications-panel')).toHaveCSS('opacity', '1');
    await page.screenshot({ path: `screenshots/cluster-run-notice-failed-${scheme}.png` });
  } finally {
    for (const w of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${w}`, { headers });
  }
});
}
