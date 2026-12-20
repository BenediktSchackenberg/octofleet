import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off; the admin settings are global
runAlone('failover-clusters');

// Automatic runs: off by default and refused before N successful confirmed runs (the button is disabled, the count and
// the reason are shown, the API answers 409); the cluster's pre/post scripts (admins); Settings -> Failover clusters:
// N and the time limits per step. Light and dark.
for (const scheme of ['light', 'dark'] as const) {
test(`cluster run: automatic runs refused before N confirmed runs, scripts, time limits (${scheme})`, async ({ page, request }) => {
  const tag = `${scheme}-${Date.now()}`;
  const name = `E2E-AUTO-${tag}`;
  const clusterId = crypto.randomUUID();
  const [n1, n2] = ['a', 'b'].map((x) => `e2e-au${x}-${tag}`);
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const parts = {
    nodes: { ok: true, ms: 8, items: [{ name: n1, state: 0, stateName: 'Up' }, { name: n2, state: 0, stateName: 'Up' }] },
    roles: { ok: true, ms: 12, items: [] },
  };
  for (const hostname of [n1, n2]) {
    const local = { readAt: new Date().toISOString(), totalMb: 262144, freeMb: 131072, vms: [],
                    policy: { locked: false, reason: 'full language mode' } };
    const cluster = { member: true, state: 'member', name, nodes: [n1, n2], s2d: false, error: null, runVersion: 3, local,
                      inventory: { id: clusterId, idSource: 'wmi', name, s2d: false, readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));

  try {
    // the cluster page: off, 0 of 3, the button disabled with the reason; no "Automatic run" button
    await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
    const block = page.getByTestId('cluster-run-auto-block');
    await block.getByTestId('cluster-run-auto-summary').click();   // C9-5: expandable
    await expect(block.getByTestId('cluster-run-auto-state')).toHaveAttribute('data-on', 'false');
    await expect(block.getByTestId('cluster-run-auto-count')).toHaveText('0 of 3 successful confirmed runs');
    await expect(block.getByTestId('cluster-run-auto-on')).toBeDisabled();
    await expect(block).toContainText('Automatic runs can be switched on after 3 successful confirmed runs of this cluster.');
    await expect(page.getByTestId('cluster-run-auto')).toHaveCount(0);
    const refused = await request.put(`${API_URL}/api/v1/clusters/${clusterId}/auto`, { headers, data: { on: true } });
    expect(refused.status()).toBe(409);
    expect((await refused.json()).refusals[0].code).toBe('auto_needs_confirmed_runs');

    // the scripts (admin): edit, save - the page then shows their length, not their text
    await expect(block.getByTestId('cluster-run-scripts')).toContainText('pre: none');
    await block.getByTestId('cluster-run-scripts-edit').click();
    await block.getByTestId('cluster-run-script-pre').fill("Write-Output 'pre check'");
    await block.getByTestId('cluster-run-scripts-save').click();
    await expect(page.getByText('Scripts saved')).toBeVisible();
    await expect(block.getByTestId('cluster-run-scripts')).toContainText(`pre: set (${"Write-Output 'pre check'".length} characters)`);
    await expect(block.getByTestId('cluster-run-scripts')).toContainText('post: none');
    await block.screenshot({ path: `screenshots/cluster-run-auto-${scheme}.png` });

    // Settings -> Failover clusters: N and the time limits
    await page.goto('/settings/failover-clusters', { waitUntil: 'domcontentloaded' });
    const admin = page.getByTestId('cluster-run-admin-settings');
    await expect(admin.getByTestId('cluster-run-admin-required')).toHaveValue('3');
    await expect(admin.getByTestId('cluster-run-timeout-drain')).toHaveAttribute('placeholder', '30');
    await admin.getByTestId('cluster-run-timeout-drain').fill('45');
    await expect(admin.getByTestId('cluster-run-health-wait-minWaitSeconds')).toHaveAttribute('placeholder', '60');
    await admin.getByTestId('cluster-run-health-wait-healthyReads').fill('4');
    await admin.getByTestId('cluster-run-admin-save').click();
    await expect(page.getByText('Cluster run settings saved')).toBeVisible();
    const saved = await (await request.get(`${API_URL}/api/v1/settings/cluster-runs`, { headers })).json();
    expect(saved.effectiveTimeouts.drain).toBe(45);
    expect(saved.effectiveHealthWait).toEqual({ minWaitSeconds: 60, healthyReads: 4, readIntervalSeconds: 30, stuckMinutes: 20 });
    await admin.screenshot({ path: `screenshots/cluster-run-admin-${scheme}.png` });
  } finally {
    await request.put(`${API_URL}/api/v1/settings/cluster-runs`, { headers, data: { confirmedRunsRequired: 3, timeouts: {}, healthWait: {} } });
  }
});
}
