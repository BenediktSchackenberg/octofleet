import { test, expect, type Page } from '@playwright/test';
import { API_URL, getAuthHeaders, fetchRouted } from './helpers';

// Agents behind what this server serves: the node header says so in amber with the reason in the hover
// text, Admin -> Agents counts them and marks the rows, the Nodes list filters them; the release section
// shows what the server serves and the GitHub mirror's state. The CI stack serves the Linux agent only and
// has the mirror off, so a Linux node with an old agent is outdated for real; the mirror's states and the
// MSI cases are fixtures.

async function push(request: any, host: string, os: string, version: string, installation?: object) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const system: any = { os: { name: os, agentVersion: version } };
  if (installation) system.agentInstallation = installation;
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname: host, nodeId: host, system } })).ok()).toBeTruthy();
  return (await (await request.get(`${API_URL}/api/v1/nodes/${host}`, { headers })).json());
}

async function english(page: Page) {
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
}

test('node header: outdated Linux agent in amber, why in the hover text', async ({ page, request }) => {
  const latest = (await (await request.get(`${API_URL}/api/v1/agent/releases/linux/latest`)).json()).version;
  const node = await push(request, `e2e-outdated-lx-${Date.now().toString(36)}`, 'Debian GNU/Linux 13 (trixie)', '0.0.1-linux');
  await english(page);
  await page.goto(`/nodes/${node.id}`, { waitUntil: 'domcontentloaded' });
  const hint = page.getByTestId('agent-outdated');
  await expect(hint).toHaveText(`agent 0.0.1-linux - update available (${latest})`);
  await expect(hint).toHaveClass(/text-amber-500/);
  // waiting for the next check, or "should have updated by" once 6 h have passed since the server began serving it
  await expect(hint).toHaveAttribute('title', /every 6 hours/);
});

test('node header: a failed MSI upgrade and an MSI agent without a newer MSI', async ({ page, request }) => {
  const host = `E2E-OUTDATED-MSI-${Date.now()}`;
  const node = await push(request, host, 'Microsoft Windows Server 2025 Standard', '0.9.6', {
    method: 'msi', deployedBy: [], evidence: [], errors: [],
    selfUpdate: { mode: 'msi', version: '0.9.8', result: 'failed', at: '2026-12-08T09:30:00Z', message: 'Error 1603 during the upgrade' } });
  let update: object = { outdated: true, latest: '0.9.8', package: 'msi', reason: null, since: '2026-12-08T08:00:00Z' };
  await page.route(new RegExp(`/api/v1/nodes/${node.id}$`), async (route) => {
    const real = await fetchRouted(route);
    if (real) await route.fulfill({ response: real.response, json: { ...real.json, agent_update: update } });
  });
  await english(page);
  await page.goto(`/nodes/${node.id}`, { waitUntil: 'domcontentloaded' });
  const hint = page.getByTestId('agent-outdated');
  await expect(hint).toHaveText('agent 0.9.6 - update available (0.9.8)');
  await expect(hint).toHaveAttribute('title', /The last update to 0\.9\.8 failed on .*\nError 1603 during the upgrade/);

  update = { outdated: true, latest: '0.9.8', package: 'msi', reason: 'no_newer_msi', since: null };
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('agent-outdated')).toHaveAttribute('title', /this server has no newer MSI/);
});

test('admin agents: summary, row marker and outdated filter', async ({ page, request }) => {
  // a new node is in the agent list after the monitor's next directory refresh (at most a minute)
  test.setTimeout(150_000);
  const stamp = Date.now().toString(36);
  const latest = (await (await request.get(`${API_URL}/api/v1/agent/releases/linux/latest`)).json()).version;
  await push(request, `e2e-agents-old-${stamp}`, 'Debian GNU/Linux 13 (trixie)', '0.0.1-linux');
  await push(request, `e2e-agents-cur-${stamp}`, 'Debian GNU/Linux 13 (trixie)', latest);
  await english(page);
  await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
  const summary = page.getByTestId('agents-outdated-summary');
  await expect(summary).toHaveText(/^\d+ of \d+ agents outdated$/);
  await page.getByPlaceholder(/search/i).fill(`e2e-agents-*-${stamp}`);
  // the node directory picks up new nodes within seconds; the page refreshes every 5 s
  const oldRow = page.locator('button[aria-pressed]').filter({ hasText: `e2e-agents-old-${stamp}` });
  await expect(oldRow.getByTestId('agent-outdated-marker')).toHaveText('Outdated', { timeout: 100_000 });
  await expect(oldRow.getByTestId('agent-outdated-marker')).toHaveAttribute('title', `Update available: ${latest}`);
  const currentRow = page.locator('button[aria-pressed]').filter({ hasText: `e2e-agents-cur-${stamp}` });
  await expect(currentRow).toBeVisible();
  await expect(currentRow.getByTestId('agent-outdated-marker')).toHaveCount(0);
  await expect(summary).toHaveClass(/text-amber-500/);
  await summary.click();
  await expect(summary).toHaveAttribute('aria-pressed', 'true');
  await expect(currentRow).toHaveCount(0);
  await expect(oldRow).toBeVisible();
});

test('nodes list: filter "Agent outdated"', async ({ page, request }) => {
  const stamp = Date.now().toString(36);
  const latest = (await (await request.get(`${API_URL}/api/v1/agent/releases/linux/latest`)).json()).version;
  await push(request, `e2e-nodes-old-${stamp}`, 'Debian GNU/Linux 13 (trixie)', '0.0.1-linux');
  await push(request, `e2e-nodes-cur-${stamp}`, 'Debian GNU/Linux 13 (trixie)', latest);
  await english(page);
  await page.goto('/nodes', { waitUntil: 'domcontentloaded' });
  await page.getByPlaceholder('Search...').fill(`e2e-nodes-`);
  await expect(page.getByText(`e2e-nodes-cur-${stamp}`, { exact: true })).toBeVisible();
  const filter = page.getByTestId('nodes-agent-outdated-filter');
  await expect(filter).toHaveText(/^Agent outdated \(\d+\)$/);
  await filter.click();
  await expect(page).toHaveURL(/[?&]agent=outdated/);
  await expect(filter).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByText(`e2e-nodes-old-${stamp}`, { exact: true })).toBeVisible();
  await expect(page.getByText(`e2e-nodes-cur-${stamp}`, { exact: true })).toHaveCount(0);
  await filter.click();
  await expect(page).not.toHaveURL(/agent=outdated/);
  await expect(page.getByText(`e2e-nodes-cur-${stamp}`, { exact: true })).toBeVisible();
});

const MIRROR_FAILING = {
  enabled: true, repository: 'BenediktSchackenberg/octofleet', publisher: 'CN=Open Source Developer Jan-Benedikt Schackenberg',
  served: { zip: { version: '0.9.6', source: 'admin', since: '2026-11-30T10:00:00Z' },
            msi: { version: '0.9.6', source: 'admin', since: '2026-11-30T10:00:00Z' },
            linux: { version: '0.5.5-linux', since: '2026-11-30T10:00:00Z' } },
  mirror: { checked_at: '2026-12-09T10:00:00Z', succeeded_at: null, running: false, retry_after: null, notes: null, held: [],
            error: 'GitHub not reachable or no answer: ConnectError: [Errno -3] Temporary failure in name resolution' },
  github: { version: '0.9.8', published_at: '2026-12-08T10:00:00Z', newer_than_served: ['msi', 'zip'] },
};

test('admin agents: release section with the mirror status and "Check now"', async ({ page }) => {
  await english(page);
  // the CI stack: mirror off, only the Linux agent served
  await page.goto('/admin/agents', { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('agent-releases');
  await expect(section).toContainText('Agent releases on this server');
  await expect(section).toContainText('Turned off by the server configuration (AGENT_RELEASE_MIRROR=off)');
  await expect(section.getByRole('button', { name: 'Check now' })).toBeDisabled();

  // a failing mirror: the error, and GitHub's newer release against what is served
  await page.route('**/api/v1/admin/agent-releases', (route) => route.fulfill({ json: MIRROR_FAILING }));
  let checks = 0;
  await page.route('**/api/v1/admin/agent-releases/check', (route) => {
    checks += 1;
    route.fulfill({ json: { started: false, reason: 'running', status: MIRROR_FAILING } });
  });
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(section).toContainText('0.9.6 · agent-releases folder');
  await expect(section).toContainText('0.5.5-linux');
  await expect(section).toContainText('Check failed');
  await expect(section).toContainText('Temporary failure in name resolution');
  await expect(section).toContainText('Newest release on GitHub: v0.9.8 - this server serves 0.9.6');
  await section.getByRole('button', { name: 'Check now' }).click();
  await expect(section).toContainText('A check is running.');
  expect(checks).toBe(1);

  // a working mirror: the MSI from the mirror, no GitHub warning
  await page.route('**/api/v1/admin/agent-releases', (route) => route.fulfill({ json: {
    ...MIRROR_FAILING,
    served: { ...MIRROR_FAILING.served, msi: { version: '0.9.8', source: 'mirror', since: '2026-12-09T10:01:00Z' } },
    mirror: { ...MIRROR_FAILING.mirror, error: null, succeeded_at: '2026-12-09T10:00:00Z' },
    github: { ...MIRROR_FAILING.github, newer_than_served: [] } } }));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(section).toContainText('0.9.8 · mirror');
  await expect(section).toContainText('Checked');
  await expect(section).not.toContainText('Newest release on GitHub: v0.9.8 -');
  await expect(section).toContainText('v0.9.8');
});
